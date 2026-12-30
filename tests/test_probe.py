"""진단 모드 - 코드가 뜻하는 바가 표(`PROBE_CODES.md`)와 어긋나지 않게 못박는다.

여기서 지켜야 할 것이 보통 시험과 다르다. 이 코드는 **사람이 손으로 옮겨
적어 나에게 전달**되므로, 값이 조용히 바뀌면 옛 결과를 새 표로 읽어 정반대
결론이 난다. 그래서 구간 경계와 `0`(재지 못함)의 뜻을 직접 시험한다.
"""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import probe

# 사내 실제 모양을 본떴다.
MOUNTS = """\
/dev/sda2 / xfs rw,relatime 0 0
ecfiler:/vol/cae /user/cae nfs4 rw,relatime,vers=4.1,rsize=1048576,wsize=1048576,nconnect=4 0 0
ecfiler:/vol/old /user/old nfs rw,relatime,vers=3,rsize=65536,noac,nordirplus 0 0
nas03:/vol/backup /user/backup nfs4 rw,relatime,vers=4.0,rsize=131072 0 0
"""


class BucketTests(unittest.TestCase):
    """구간 나누기. 여기가 틀리면 모든 코드가 한 칸씩 밀린다."""

    def test_edges_are_exclusive_upper_bounds(self):
        self.assertEqual(probe.bucket(0, [10, 20, 30]), 1)
        self.assertEqual(probe.bucket(9.99, [10, 20, 30]), 1)
        self.assertEqual(probe.bucket(10, [10, 20, 30]), 2)
        self.assertEqual(probe.bucket(29.99, [10, 20, 30]), 3)
        self.assertEqual(probe.bucket(30, [10, 20, 30]), 4)

    def test_missing_value_is_zero_not_one(self):
        """'재지 못함'과 '가장 낮은 구간'을 섞으면 없는 사실을 지어내게 된다."""

        self.assertEqual(probe.bucket(None, [10, 20]), 0)


class MountReadingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = Path(self.tmp.name) / "mounts"
        self.source.write_text(MOUNTS, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _codes(self, path):
        checks = probe.environment_checks(Path(path), mount_source=self.source)
        return {check.letter: check.digit for check in checks}

    def test_longest_mount_point_wins(self):
        mount = probe.mount_for(Path("/user/cae/deep/x"), source=self.source)
        self.assertEqual(mount["origin"], "ecfiler:/vol/cae")

    def test_modern_nfs4_reads_as_expected(self):
        codes = self._codes("/user/cae/과제A")
        self.assertEqual(codes["A"], 1)   # nfs4
        self.assertEqual(codes["B"], 1)   # v4.1
        self.assertEqual(codes["C"], 3)   # nconnect=4
        self.assertEqual(codes["D"], 4)   # rsize 1M
        self.assertEqual(codes["F"], 1)   # 속성 캐시 기본
        self.assertEqual(codes["G"], 1)   # readdirplus 사용

    def test_the_slow_combination_is_visible(self):
        """noac + nordirplus + v3 - 느린 이유를 코드만 보고 짚을 수 있어야 한다."""

        codes = self._codes("/user/old/x")
        self.assertEqual(codes["A"], 2)   # nfs3
        self.assertEqual(codes["B"], 3)   # v3
        self.assertEqual(codes["C"], 1)   # nconnect 없음
        self.assertEqual(codes["F"], 2)   # noac
        self.assertEqual(codes["G"], 2)   # nordirplus

    def test_local_filesystem_is_not_reported_as_nfs(self):
        codes = self._codes("/var/tmp")
        self.assertEqual(codes["A"], 3)
        self.assertEqual(codes["C"], 4)   # NFS 아님
        self.assertEqual(codes["G"], 4)

    def test_unknown_environment_says_so_instead_of_guessing(self):
        missing = Path(self.tmp.name) / "nope"
        checks = probe.environment_checks(Path("/user/cae/x"), mount_source=missing)
        codes = {check.letter: check.digit for check in checks}
        self.assertEqual(codes["A"], 0)
        self.assertEqual(codes["B"], 0)


class FilerTests(unittest.TestCase):
    def test_filer_is_the_part_before_the_colon(self):
        self.assertEqual(probe.filer_of("ecfiler:/vol/cae"), "ecfiler")
        self.assertEqual(probe.filer_of("ecfiler2:/vol/cae"), "ecfiler2")

    def test_local_device_has_no_filer_part(self):
        self.assertEqual(probe.filer_of("/dev/sdb1"), "/dev/sdb1")

    def test_peers_are_chosen_by_volume_and_filer(self):
        class FakeAccount:
            def __init__(self, path):
                self.path = path

        volumes = {
            "/t": "ecfiler:/vol/cae",
            "/same-vol": "ecfiler:/vol/cae",      # 같은 볼륨 - 짝이 아니다
            "/same-filer": "ecfiler:/vol/proj",   # 같은 파일러 다른 볼륨
            "/other": "nas03:/vol/backup",        # 다른 파일러
        }
        # 개발 PC 에서는 `str(Path("/t"))` 가 `	` 가 된다 - 구분자만 맞춰 준다.
        def lookup(path):
            return volumes[str(path).replace("\\", "/")]

        existing = set(volumes)

        with patch.object(
            Path, "exists", lambda self: str(self).replace("\\", "/") in existing
        ):
            same, other = probe.find_peers(
                Path("/t"),
                [FakeAccount(p) for p in ("/same-vol", "/same-filer", "/other")],
                lookup,
            )
        self.assertEqual(same, "/same-filer")
        self.assertEqual(other, "/other")

    def test_no_peer_means_none_not_a_wrong_guess(self):
        same, other = probe.find_peers(
            Path("/t"), [], lambda path: "ecfiler:/vol/cae"
        )
        self.assertIsNone(same)
        self.assertIsNone(other)


class CodeStringTests(unittest.TestCase):
    def _result(self, pairs):
        return probe.ProbeResult(
            checks=[probe.Check(letter, "", digit) for letter, digit in pairs]
        )

    def test_codes_are_grouped_in_fours(self):
        result = self._result([("A", 1), ("B", 2), ("C", 3), ("D", 4), ("E", 5)])
        self.assertEqual(probe.code_string(result.checks), "A1B2C3D4 E5")

    def test_checksum_catches_a_single_wrong_character(self):
        first = probe.checksum("A1B2C3D4")
        second = probe.checksum("A1B2C4D4")
        self.assertNotEqual(first, second)

    def test_checksum_catches_transposed_characters(self):
        """자리를 바꿔 적는 것이 손으로 옮길 때 가장 흔한 실수다."""

        self.assertNotEqual(probe.checksum("A1B2"), probe.checksum("B2A1"))

    def test_checksum_ignores_spacing_only(self):
        """읽기 좋으라고 넣은 띄어쓰기가 검사합을 바꾸면 안 된다."""

        self.assertEqual(probe.checksum("A1B2C3D4 E5"), probe.checksum("A1B2C3D4E5"))

    def test_transfer_block_carries_the_version(self):
        """표가 바뀌면 옛 코드를 새 표로 읽게 된다 - 버전이 그것을 막는다."""

        text = probe.format_transfer(self._result([("A", 1)]))
        self.assertIn(f"PROBE v{probe.CODE_VERSION}", text)
        self.assertIn("CODE A1 #", text)

    def test_values_appear_only_when_present(self):
        checks = [
            probe.Check("A", "", 1, raw="ecfiler:/vol/cae"),
            probe.Check("B", "", 2),
        ]
        self.assertEqual(probe.value_line(checks), "A=ecfiler:/vol/cae")

    def test_cpu_values_are_prefixed_so_the_tables_do_not_collide(self):
        """`CODE` 의 A 와 `CPU` 의 A 는 다른 값이다 - VAL 에서 섞이면 안 된다."""

        checks = [probe.Check("A", "", 2, raw="20/10")]
        self.assertEqual(probe.value_line(checks, prefix="c"), "cA=20/10")

    def test_cpu_table_gets_its_own_line_and_checksum(self):
        result = probe.ProbeResult(
            checks=[probe.Check("A", "", 1)],
            cpu=[probe.Check("A", "", 3)],
        )
        lines = probe.format_transfer(result).splitlines()
        self.assertTrue(any(line.startswith("CODE ") for line in lines))
        cpu_line = [line for line in lines if line.startswith("CPU ")][0]
        # 같은 글자라도 값이 달라 검사합이 갈린다 - 두 줄을 섞어 적으면 걸린다.
        self.assertIn("A3", cpu_line)


class SubdirPickingTests(unittest.TestCase):
    def test_only_immediate_children_are_candidates(self):
        entries = [
            ("/acct", 900),
            ("/acct/a", 500),
            ("/acct/b", 300),
            ("/acct/a/deep", 400),   # 손자 - 짝이 되면 안 된다
        ]
        picked = probe.largest_subdirs(entries, "/acct", 2)
        self.assertEqual(picked, ["/acct/a", "/acct/b"])

    def test_largest_first_so_the_pair_is_comparable(self):
        entries = [("/acct/small", 1), ("/acct/big", 100), ("/acct/mid", 50)]
        self.assertEqual(
            probe.largest_subdirs(entries, "/acct", 2), ["/acct/big", "/acct/mid"]
        )

    def test_too_few_children_gives_what_exists(self):
        self.assertEqual(probe.largest_subdirs([("/acct/only", 5)], "/acct", 2),
                         ["/acct/only"])

    def test_it_descends_when_the_top_level_has_only_one_child(self):
        """실기에서 이 경우가 나왔다 - 그때 K 와 프로세스 축이 통째로 0이 됐다."""

        entries = [
            ("/acct", 900),
            ("/acct/only", 900),          # 깊이 1에 하나뿐
            ("/acct/only/a", 500),
            ("/acct/only/b", 400),        # 깊이 2에는 둘
        ]
        self.assertEqual(
            probe.largest_subdirs(entries, "/acct", 2),
            ["/acct/only/a", "/acct/only/b"],
        )

    def test_the_shallowest_level_that_works_is_used(self):
        """깊이 내려갈수록 조각이 작아져 동시 실행이 겹치지 않는다."""

        entries = [
            ("/acct/a", 500),
            ("/acct/b", 400),
            ("/acct/a/x", 300),
            ("/acct/a/y", 200),
        ]
        self.assertEqual(
            probe.largest_subdirs(entries, "/acct", 2), ["/acct/a", "/acct/b"]
        )

    def test_nothing_below_gives_an_empty_list(self):
        self.assertEqual(probe.largest_subdirs([("/acct", 1)], "/acct", 2), [])


class TimedWalkTests(unittest.TestCase):
    """조각은 항상 같은 길이여야 비교가 성립한다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ("a", "b"):
            target = self.root / name
            target.mkdir()
            for index in range(20):
                (target / f"f{index}").write_bytes(b"x" * 100)

    def tearDown(self):
        self.tmp.cleanup()

    def test_small_tree_still_fills_the_slice(self):
        """작은 트리가 순식간에 끝나면 동시 실행이 겹치지도 않는다.

        그러면 "간섭이 없다"는 잘못된 결론이 나므로, 시간이 남으면 다시 걷는다."""

        piece = probe.timed_walk(str(self.root), workers=1, limit_seconds=0.5)
        self.assertGreaterEqual(piece.seconds, 0.4)
        self.assertGreater(piece.items, 40)

    def test_rate_is_items_per_second(self):
        piece = probe.Slice(seconds=2.0, items=100)
        self.assertEqual(piece.rate, 50.0)

    def test_zero_length_slice_does_not_divide_by_zero(self):
        self.assertEqual(probe.Slice(seconds=0.0, items=10).rate, 0.0)


class FullProbeTests(unittest.TestCase):
    """전체가 한 번은 실제로 돌아야 한다 (조각을 아주 짧게 해서)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ("alpha", "beta"):
            target = self.root / name / "inner"
            target.mkdir(parents=True)
            for index in range(10):
                (target / f"f{index}.dat").write_bytes(b"x" * 2048)

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_letter_appears_exactly_once(self):
        result = probe.run_probe(
            str(self.root), slice_seconds=0.05, quick=True, du_timeout=20
        )
        letters = [check.letter for check in result.checks]
        self.assertEqual(letters, sorted(letters), "코드는 알파벳 순이어야 한다")
        self.assertEqual(len(letters), len(set(letters)), "중복된 글자가 있다")
        self.assertEqual(set(letters), set("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))

    def test_digits_stay_in_range(self):
        result = probe.run_probe(
            str(self.root), slice_seconds=0.05, quick=True, du_timeout=20
        )
        for check in result.checks:
            with self.subTest(letter=check.letter):
                self.assertIn(check.digit, range(0, 6), f"{check.letter}={check.digit}")

    def test_peer_checks_are_zero_when_there_is_no_peer(self):
        """짝이 없으면 짐작으로 채우지 않는다."""

        result = probe.run_probe(
            str(self.root), slice_seconds=0.05, quick=True, du_timeout=20
        )
        self.assertEqual(result.by_letter("L").digit, 0)
        self.assertEqual(result.by_letter("M").digit, 0)

    def test_tree_shape_is_measured(self):
        result = probe.run_probe(
            str(self.root), slice_seconds=0.05, quick=True, du_timeout=20
        )
        # 파일 20개 - 가장 낮은 구간
        self.assertEqual(result.by_letter("Q").digit, 1)
        self.assertEqual(result.by_letter("T").digit, 1)   # 하드링크 없음
        self.assertEqual(result.by_letter("U").digit, 1)   # 읽기 실패 없음

    def test_transfer_block_is_short_enough_to_copy_by_hand(self):
        result = probe.run_probe(
            str(self.root), slice_seconds=0.05, quick=True, du_timeout=20
        )
        text = probe.format_transfer(result)
        self.assertLessEqual(len(text.splitlines()), 4)
        for line in text.splitlines():
            self.assertLess(len(line), 200, f"옮겨 적기에 너무 깁니다: {line}")


CPUINFO = """processor	: 0
physical id	: 0
core id		: 0
siblings	: 4

processor	: 1
physical id	: 0
core id		: 1
siblings	: 4

processor	: 2
physical id	: 0
core id		: 0
siblings	: 4

processor	: 3
physical id	: 0
core id		: 1
siblings	: 4
"""


class CpuTopologyTests(unittest.TestCase):
    """논리 CPU 수만으로는 부족하다 - 하이퍼스레딩이면 절반이 진짜 코어다."""

    def test_physical_cores_are_counted_by_socket_and_core_pairs(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        source = Path(tmp.name) / "cpuinfo"
        source.write_text(CPUINFO, encoding="utf-8")

        def fake_path(value):
            return source if str(value) == "/proc/cpuinfo" else Path(value)

        with patch("smvwp.probe.Path", side_effect=fake_path):
            with patch("os.cpu_count", return_value=4):
                topology = probe.cpu_topology()
        # 논리 4개인데 (소켓, 코어) 쌍은 2개 - 하이퍼스레딩이다.
        self.assertEqual(topology["logical"], 4)
        self.assertEqual(topology["physical"], 2)
        self.assertAlmostEqual(topology["threads_per_core"], 2.0)

    def test_missing_cpuinfo_says_unknown_instead_of_guessing(self):
        with patch("smvwp.probe.Path", side_effect=lambda p: Path("/nope/nope")):
            topology = probe.cpu_topology()
        self.assertIsNone(topology["physical"])


class CpuMeterTests(unittest.TestCase):
    def test_busy_work_shows_up_as_about_one_core(self):
        """이 값이 '우리가 태우는 중'과 '기다리는 중'을 가른다. 바쁜 PC 는 코어 하나를 다 주지 않으므로 (2026-12-31 에
        0.3) 그동안 이 프로세스가 정말 쓴 CPU 와 견준다."""

        began, cpu = time.perf_counter(), time.process_time()
        with probe.CpuMeter() as meter:
            total = 0
            for index in range(2_000_000):
                total += index * index
        used = (time.process_time() - cpu) / (time.perf_counter() - began)
        self.assertIsNotNone(meter.result.cores)
        self.assertAlmostEqual(meter.result.cores, used, delta=0.2)

    def test_sleeping_shows_up_as_almost_no_cpu(self):
        with probe.CpuMeter() as meter:
            time.sleep(0.2)
        self.assertLess(meter.result.cores, 0.3)


class CheckBuilderTests(unittest.TestCase):
    """잰 값을 점검 글자로 바꾸는 부분. 측정 없이 값만 넣어 경계를 본다."""

    def tree(self, **overrides):
        values = dict(
            file_count=20, dir_count=4, max_depth_seen=3, hardlink_files=0,
            unreadable=0, root_size_kb=100, logical_bytes=100 * 1024,
        )
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_du_is_averaged_before_and_after(self):
        speed, size = probe._du_walk_checks(10.0, 30.0, 1000, 10.0, 1000)
        self.assertEqual(speed.raw, "10.0+30.0/10.0")
        self.assertEqual(speed.digit, 3)          # 평균 20초 / 순회 10초 = 2배 (2.0~4.0 구간)
        self.assertEqual(size.digit, 1)           # 크기 차이 0%

    def test_without_du_both_checks_are_unmeasured(self):
        speed, size = probe._du_walk_checks(None, None, None, 10.0, 1000)
        self.assertEqual((speed.digit, size.digit), (0, 0))

    def test_pair_without_a_partner_is_zero_not_a_guess(self):
        check = probe._pair_check("L", None, missing="짝이 될 계정이 없음")
        self.assertEqual((check.digit, check.note), (0, "짝이 될 계정이 없음"))
        self.assertEqual(probe._pair_check("K", 0.9).digit, 3)

    def test_tree_shape(self):
        q, r, s, t, u, v = probe._tree_checks(self.tree())
        self.assertEqual([c.letter for c in (q, r, s, t, u, v)], list("QRSTUV"))
        self.assertEqual((t.digit, u.digit, v.digit), (1, 1, 1))
        self.assertEqual(probe._tree_checks(self.tree(logical_bytes=0))[-1].digit, 0)

    def test_cache_drift_compares_the_two_single_thread_runs(self):
        checks = {c.letter: c for c in probe._sweep_checks([100.0, 150.0], (1, 2), 150.0)}
        self.assertEqual(checks["P"].raw, "50%")
        self.assertEqual(checks["O"].raw, "150/s")


class SaturationTests(unittest.TestCase):
    def test_the_last_real_gain_is_the_saturation_point(self):
        # x2 에서 늘고 x4 에서 멈췄다 -> 포화는 x2.
        self.assertEqual(
            probe._saturation_point([100, 190, 195, 193], [1, 2, 4, 8]), 2
        )

    def test_no_gain_at_all_means_one(self):
        self.assertEqual(
            probe._saturation_point([100, 101, 99, 102], [1, 2, 4, 8]), 1
        )

    def test_still_climbing_means_the_last_count(self):
        self.assertEqual(
            probe._saturation_point([100, 200, 400, 800], [1, 2, 4, 8]), 8
        )

    def test_every_sweep_value_has_a_digit(self):
        """스윕에 값을 더하고 표를 안 고치면 코드가 조용히 0(재지 못함)이 된다."""

        for count in set(probe.THREAD_SWEEP) | set(probe.PROCESS_SWEEP):
            with self.subTest(count=count):
                self.assertIn(count, probe.SATURATION_DIGITS)

    def test_the_sweep_reaches_toward_the_rpc_slot_ceiling(self):
        """실기 슬롯 상한이 128인데 8에서 끊으면 천장을 못 본다."""

        self.assertGreaterEqual(max(probe.THREAD_SWEEP), 32)

    def test_nothing_measured_is_none_not_one(self):
        self.assertIsNone(probe._saturation_point([], [1, 2]))
        self.assertIsNone(probe._saturation_point([0, 0], [1, 2]))


class CpuChecksTests(unittest.TestCase):
    """`CPU` 줄의 뜻이 표와 어긋나지 않게."""

    def _checks(self, **kwargs):
        values = dict(
            topology={"logical": 32, "physical": 16, "threads_per_core": 2.0},
            single=probe.CpuUse(cores=0.2, system_iowait=40.0),
            parallel=probe.CpuUse(cores=0.6, system_iowait=45.0),
            thread_rates=[100.0, 150.0],
            thread_counts=[1, 4],
            process_rates=[],
            process_counts=[],
        )
        values.update(kwargs)
        checks = probe.cpu_checks(**values)
        return {check.letter: check.digit for check in checks}

    def test_waiting_looks_different_from_burning_cpu(self):
        waiting = self._checks(
            single=probe.CpuUse(cores=0.15), parallel=probe.CpuUse(cores=0.4)
        )
        burning = self._checks(
            single=probe.CpuUse(cores=0.95), parallel=probe.CpuUse(cores=3.8)
        )
        self.assertEqual(waiting["C"], 1)    # 대부분 기다림
        self.assertEqual(burning["C"], 3)    # 한 코어를 거의 다 씀
        self.assertEqual(waiting["D"], 1)
        self.assertEqual(burning["D"], 3)

    def test_processes_clearly_faster_points_at_the_gil(self):
        codes = self._checks(
            thread_rates=[100.0, 120.0],
            process_rates=[100.0, 400.0],
            process_counts=[1, 4],
        )
        self.assertEqual(codes["G"], 1)   # 프로세스가 1.2배 이상

    def test_processes_no_better_points_away_from_python(self):
        codes = self._checks(
            thread_rates=[100.0, 200.0],
            process_rates=[100.0, 195.0],
            process_counts=[1, 4],
        )
        self.assertEqual(codes["G"], 2)   # 비슷 -> 파이썬 쪽이 아니다

    def test_no_process_measurement_stays_zero(self):
        codes = self._checks()
        self.assertEqual(codes["F"], 0)
        self.assertEqual(codes["G"], 0)

    def test_hyperthreading_is_visible(self):
        codes = self._checks()
        self.assertEqual(codes["B"], 2)
        plain = self._checks(
            topology={"logical": 16, "physical": 16, "threads_per_core": 1.0}
        )
        self.assertEqual(plain["B"], 1)


class ProcessSweepTests(unittest.TestCase):
    def test_fork_is_required_and_reported_honestly(self):
        """윈도우에는 fork 가 없다 - 없는 것을 있다고 하면 안 된다."""

        self.assertIsInstance(probe.can_fork(), bool)

    def test_share_walks_every_subtree_at_least_once(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name in ("a", "b"):
            (root / name).mkdir()
            (root / name / "f.dat").write_bytes(b"x" * 100)

        items, unreadable = probe._walk_share(
            ([str(root / "a"), str(root / "b")], 1, None)
        )
        self.assertEqual(unreadable, 0)
        self.assertGreaterEqual(items, 4)   # 디렉터리 2 + 파일 2


class DuComparisonTests(unittest.TestCase):
    """H 는 `du` 를 앞뒤로 재서 평균한다 - 한쪽만 재면 캐시가 승패를 정한다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ("a", "b"):
            (self.root / name).mkdir()
            (self.root / name / "f.dat").write_bytes(b"x" * 4096)

    def tearDown(self):
        self.tmp.cleanup()

    def test_du_runs_before_and_after_the_walk(self):
        calls = []

        def fake_du(path, timeout):
            calls.append(time.perf_counter())
            return 10.0, 1234

        with patch.object(probe, "run_du_sk", side_effect=fake_du):
            result = probe.run_probe(
                str(self.root), slice_seconds=0.05, quick=True
            )
        self.assertEqual(len(calls), 2, "du 는 앞뒤로 한 번씩 돌아야 한다")
        self.assertIn("+", result.by_letter("H").raw or "")

    def test_average_is_used_not_just_the_second_run(self):
        """앞이 10초, 뒤가 30초면 20초로 본다 - 뒤만 쓰면 du 가 유리해진다."""

        times = iter([(10.0, 1000), (30.0, 1000)])

        def fake_du(path, timeout):
            return next(times)

        with patch.object(probe, "run_du_sk", side_effect=fake_du):
            result = probe.run_probe(
                str(self.root), slice_seconds=0.05, quick=True
            )
        raw = result.by_letter("H").raw
        self.assertEqual(raw.split("/")[0], "10.0+30.0")

    def test_missing_du_leaves_the_check_unmeasured(self):
        with patch.object(probe, "run_du_sk", return_value=(None, None)):
            result = probe.run_probe(
                str(self.root), slice_seconds=0.05, quick=True
            )
        self.assertEqual(result.by_letter("H").digit, 0)


class SubtreePickingFromDiskTests(unittest.TestCase):
    """짝은 파일시스템에서 직접 고른다 - 경로 표기 때문에 실패하면 안 된다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "acct"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_two_children_are_found(self):
        for name in ("a", "b"):
            (self.root / name).mkdir()
        picked = probe.pick_subtrees(str(self.root), 2)
        self.assertEqual([Path(p).name for p in picked], ["a", "b"])

    def test_it_descends_when_the_root_has_only_one_child(self):
        """실기에서 K 와 프로세스 축이 두 번 다 0이 됐던 경우."""

        for name in ("x", "y", "z"):
            (self.root / "LAYOUT" / name).mkdir(parents=True)
        picked = probe.pick_subtrees(str(self.root), 2)
        self.assertEqual(len(picked), 2)
        for path in picked:
            self.assertEqual(Path(path).parent.name, "LAYOUT")

    def test_snapshot_directories_are_never_candidates(self):
        """스냅숏을 짝으로 재면 같은 데이터를 두 번 읽으며 속도를 잰다."""

        (self.root / ".snapshot").mkdir()
        (self.root / "real").mkdir()
        picked = probe.pick_subtrees(str(self.root), 2)
        self.assertEqual([Path(p).name for p in picked], ["real"])

    def test_bigger_subtrees_come_first(self):
        """한쪽이 먼저 끝나 버리면 동시 실행 비교가 성립하지 않는다."""

        for name in ("small", "big"):
            (self.root / name).mkdir()
        sizes = {str(self.root / "small"): 1, str(self.root / "big"): 999}
        picked = probe.pick_subtrees(str(self.root), 2, sizes=sizes)
        self.assertEqual([Path(p).name for p in picked], ["big", "small"])

    def test_no_subdirectories_gives_an_empty_list(self):
        (self.root / "just_a_file").write_bytes(b"x")
        self.assertEqual(probe.pick_subtrees(str(self.root), 2), [])

    def test_unreadable_root_does_not_raise(self):
        self.assertEqual(probe.pick_subtrees(str(self.root / "nope"), 2), [])


class DuExclusionTests(unittest.TestCase):
    def test_du_skips_the_same_directories_the_walk_skips(self):
        """`du` 만 스냅숏을 세면 J(크기 일치)가 거짓으로 어긋난다.

        실기에서 두 번 다 0.543% 로 **같은** 차이가 나왔다 - 경합이라면 값이
        흔들렸을 것이므로, 규칙이 어긋나 있다는 신호였다."""

        from smvwp.detail_scan import SNAPSHOT_DIR_NAMES

        argv = probe.du_command("/target")
        for name in SNAPSHOT_DIR_NAMES:
            self.assertIn(f"--exclude={name}", argv)

    def test_the_path_comes_after_a_double_dash(self):
        """`-` 로 시작하는 경로가 옵션으로 먹히면 엉뚱한 곳을 잰다."""

        argv = probe.du_command("-weird")
        self.assertEqual(argv[-2:], ["--", "-weird"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
