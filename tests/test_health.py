"""프로젝트 계정 건강 검사 - 백업이 된 과제와 안 된 과제.

## 여기서 가장 조심하는 것

**"지워도 된다"고 말하지 않는다.** 우리가 대조하는 것은 이름과 크기지 내용이
아니다. 같은 이름이 비슷한 크기로 백업 계정에 있다는 것은 강한 정황이지만
증거는 아니고, 그것을 "안전하다"로 옮겼다가 틀리면 이 도구가 만들 수 있는
가장 나쁜 사고가 된다.

그래서 '정리 후보'까지만 말하고, 비울 수 있는 양도 **확인된 것만** 센다.

## 그리고 급한 쪽은 반대다

백업이 **안 된** run 디렉터리가 더 급하다. 지금 사라지면 복구할 곳이 없다.
목록에서 그것이 위로 오는지 본다.
"""

import unittest

from smvwp import health

GB = 1024 * 1024


def project(**extra):
    """`과제A/LAYOUT/01_run_0908` 한 벌."""

    base = {
        "/proj/과제A": 900 * GB,
        "/proj/과제A/LAYOUT": 800 * GB,
        "/proj/과제A/LAYOUT/01_run_0908": 700 * GB,
    }
    base.update(extra)
    return base


def check(project_sizes, backup_sizes):
    return health.check_account(
        "a1", "layout_proj", "/proj", project_sizes, backup_sizes
    )


class MatchingTests(unittest.TestCase):
    def test_a_backed_up_run_is_recognised(self):
        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 300 * GB},
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].status, health.BACKED_UP)

    def test_the_layout_of_the_backup_account_need_not_match(self):
        """백업 계정의 층 구조가 같다는 보장이 없다.

        상대 경로를 그대로 맞추면 구조가 조금만 달라도 전부 '백업 안 됨'으로
        뒤집힌다."""

        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/2026/아무데나/깊은곳/01_run_0908": 300 * GB},
        )
        self.assertEqual(items[0].status, health.BACKED_UP)

    def test_the_task_name_breaks_a_tie(self):
        """run 이름은 과제마다 다시 쓰일 수 있다 - 과제명까지 맞으면 확실하다."""

        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {
                "/bak/과제B/01_run_0908": 10 * GB,
                "/bak/과제A/01_run_0908": 300 * GB,
            },
        )
        self.assertEqual(items[0].mirror_path, "/bak/과제A/01_run_0908")
        self.assertEqual(items[0].status, health.BACKED_UP)

    def test_the_closest_path_breaks_a_tie_when_runs_sit_deep(self):
        """run 이 깊으면 계정 루트 바로 아래는 과제가 아니라 묶음 폴더일 수 있다 - 그래도
        경로의 폴더 이름이 더 많이 겹치는 쪽을 고른다."""

        items = check(
            {"/proj/grp": 900 * GB, "/proj/grp/taskB/LAYOUT/01_run_0908": 300 * GB,
             "/proj/grp/taskB/LAYOUT/01_run_0908/BACKUP": 300 * GB},
            {"/bak/grp/taskC/01_run_0908": 300 * GB,
             "/bak/grp/taskB/01_run_0908": 300 * GB},
        )
        self.assertEqual(items[0].mirror_path, "/bak/grp/taskB/01_run_0908")

    def test_a_missing_mirror_is_flagged(self):
        """이쪽이 더 급하다 - 지금 사라지면 복구할 곳이 없다."""

        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/딴것/99_run_0101": 5 * GB},
        )
        self.assertEqual(items[0].status, health.MISSING)
        self.assertTrue(items[0].risky)

    def test_a_short_copy_is_flagged(self):
        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 40 * GB},
        )
        self.assertEqual(items[0].status, health.PARTIAL)
        self.assertTrue(items[0].risky)

    def test_a_slightly_different_size_is_still_backed_up(self):
        """몇 KB 어긋난다고 매일 경고하면 아무도 안 본다."""

        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": int(300 * GB * 0.97)},
        )
        self.assertEqual(items[0].status, health.BACKED_UP)

    def test_a_bigger_backup_is_fine(self):
        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 400 * GB},
        )
        self.assertEqual(items[0].status, health.BACKED_UP)


class StageTests(unittest.TestCase):
    def test_a_run_without_a_backup_dir_is_not_a_problem(self):
        """아직 백업 단계 전이다. 진행 중인 과제의 정상 상태다."""

        items = check(project(**{"/proj/과제A/LAYOUT/01_run_0908/SIGNOFF": 10 * GB}),
                      {"/bak/아무것": 1})
        self.assertEqual(items[0].status, health.NO_BACKUP_DIR)
        self.assertFalse(items[0].risky)

    def test_a_run_whose_inside_was_not_recorded_is_unknown_not_before_backup(self):
        """run 아래가 기록에 하나도 없으면 BACKUP 이 없는지 못 본 것인지 모른다.

        깊이 3 의 run 은 예전 스캔(과 du 엔진)에서 늘 이랬다 - 그것을 'BACKUP 전'
        이라고 하면 백업이 다 된 과제도 '아직 할 것 없음' 으로 읽힌다."""

        items = check(project(), {"/bak/과제A/01_run_0908": 700 * GB})
        self.assertEqual(items[0].status, health.UNSEEN)
        self.assertFalse(items[0].risky)
        self.assertEqual(items[0].reclaimable_kb, 0)

    def test_without_a_linked_account_no_judgement_is_made(self):
        """연결이 없는 것과 백업이 없는 것은 다른 이야기다."""

        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}), None
        )
        self.assertEqual(items[0].status, health.NO_LINK)
        self.assertFalse(items[0].risky)

    def test_a_linked_but_unscanned_account_is_not_the_same_as_unlinked(self):
        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}), {}
        )
        self.assertEqual(items[0].status, health.MISSING)

    def test_paths_that_are_not_run_dirs_are_ignored(self):
        items = check({"/proj/과제A": 900 * GB, "/proj/과제A/LAYOUT": 800 * GB}, {})
        self.assertEqual(items, [])


class ScanToVerdictTests(unittest.TestCase):
    """실제 순회가 남긴 줄로 대조한다 - 기본 깊이(3)에서 백업이 된 run 이 보이는가.

    파일은 수백 KB 로 둔다. 리눅스는 폴더도 블록(4KB)을 차지해 BACKUP 폴더 몫이
    대조 크기에 들어가는데, 파일이 몇 KB 면 그 4KB 만으로 95% 에 못 미쳐 '일부' 가
    된다 (CI 에서만 실패하던 것 - 윈도우는 폴더 크기가 0). 실제 BACKUP 은 GB 단위다."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        for root in ("proj", "bak"):
            run = base / root / "taskA" / "LAYOUT" / "01_run_0908"
            for item, size in (("gds_v1", 800_000), ("lvs", 400_000)):
                (run / "BACKUP" / item).mkdir(parents=True)
                (run / "BACKUP" / item / "f.bin").write_bytes(b"x" * size)
        for root in ("proj", "bak"):
            deep = base / root / "grp" / "team" / "taskB" / "LAYOUT" / "05_run_1120" / "BACKUP" / "gds"
            deep.mkdir(parents=True)
            (deep / "f.bin").write_bytes(b"x" * 600_000)
        signoff = base / "proj" / "taskA" / "LAYOUT" / "02_run_1001" / "SIGNOFF"
        signoff.mkdir(parents=True)
        (signoff / "f.txt").write_bytes(b"x")
        self.proj, self.bak = str(base / "proj"), str(base / "bak")

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_depth_gives_a_precise_verdict(self):
        from smvwp import walker
        from smvwp.config import DEFAULT_DETAIL_SCAN_MAX_DEPTH

        def sizes(root):
            outcome = walker.walk_tree(root, max_depth=DEFAULT_DETAIL_SCAN_MAX_DEPTH)
            return {path.replace("\\", "/"): kb for path, kb in outcome.entries}

        items = health.check_account("a1", "proj", self.proj.replace("\\", "/"),
                                     sizes(self.proj), sizes(self.bak))
        verdict = {item.label: (item.status, item.match_by) for item in items}
        self.assertEqual(verdict["taskA / 01_run_0908"], (health.BACKED_UP, health.MATCH_ITEMS))
        self.assertEqual(verdict["taskA / 02_run_1001"][0], health.NO_BACKUP_DIR)
        deep = next(item for item in items if item.run_path.endswith("05_run_1120"))
        self.assertEqual((deep.status, deep.match_by), (health.BACKED_UP, health.MATCH_ITEMS))


class ReclaimTests(unittest.TestCase):
    def test_only_confirmed_backups_count_towards_what_can_be_freed(self):
        """확인 안 된 것을 더하면 '이만큼 비울 수 있다'가 실제보다 커진다."""

        confirmed = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 300 * GB},
        )[0]
        risky = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/딴것": 1},
        )[0]
        self.assertEqual(confirmed.reclaimable_kb, 300 * GB)
        self.assertEqual(risky.reclaimable_kb, 0)

    def test_the_summary_adds_up_only_the_confirmed(self):
        good = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 300 * GB},
        )
        bad = health.check_account(
            "a2", "other", "/other",
            {
                "/other/과제B/LAYOUT/02_run_0101": 500 * GB,
                "/other/과제B/LAYOUT/02_run_0101/BACKUP": 200 * GB,
            },
            {},
        )
        summary = health.summarize([good, bad])
        self.assertEqual(summary.reclaimable_kb, 300 * GB)
        self.assertEqual(len(summary.cleanable), 1)
        self.assertEqual(len(summary.risky), 1)

    def test_coverage_is_reported_so_a_person_can_judge(self):
        """판정을 대신하지 않고 근거를 같이 준다."""

        item = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 150 * GB},
        )[0]
        self.assertAlmostEqual(item.coverage, 0.5)

    def test_coverage_is_unknown_when_there_is_nothing_to_compare(self):
        item = check(project(), {})[0]
        self.assertIsNone(item.coverage)


class OrderTests(unittest.TestCase):
    def test_risky_runs_come_first(self):
        """급한 것이 아래로 밀리면 목록 끝에서 안 보인다."""

        sizes = {
            "/proj/A/LAYOUT/01_run_0101": 100 * GB,
            "/proj/A/LAYOUT/01_run_0101/BACKUP": 90 * GB,
            "/proj/B/LAYOUT/02_run_0202": 100 * GB,
            "/proj/B/LAYOUT/02_run_0202/BACKUP": 90 * GB,
        }
        items = check(sizes, {"/bak/A/01_run_0101": 90 * GB})
        self.assertEqual(items[0].status, health.MISSING)
        self.assertEqual(items[0].label.split(" / ")[0], "B")

    def test_bigger_comes_first_within_a_status(self):
        sizes = {
            "/proj/small/LAYOUT/01_run_0101": 20 * GB,
            "/proj/small/LAYOUT/01_run_0101/BACKUP": 10 * GB,
            "/proj/huge/LAYOUT/02_run_0202": 900 * GB,
            "/proj/huge/LAYOUT/02_run_0202/BACKUP": 800 * GB,
        }
        items = check(sizes, {})
        self.assertEqual(items[0].label.split(" / ")[0], "huge")

    def test_the_label_says_which_task(self):
        """run 이름만 적으면 어느 과제인지 모른다."""

        items = check(project(), {})
        self.assertEqual(items[0].label, "과제A / 01_run_0908")




class ItemMatchingTests(unittest.TestCase):
    """`BACKUP` 아래 항목 이름으로 맞추는 쪽 (정밀).

    백업 계정에 그대로 남는 이름이 이것이다. 항목마다 따로 찾으므로 **무엇이
    안 갔는지**까지 말할 수 있다.
    """

    def with_items(self, **items):
        sizes = project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": sum(items.values())})
        for name, size in items.items():
            sizes[f"/proj/과제A/LAYOUT/01_run_0908/BACKUP/{name}"] = size
        return sizes

    def test_items_are_matched_one_by_one(self):
        items = check(
            self.with_items(designA=200 * GB, designB=100 * GB),
            {"/bak/designA": 200 * GB, "/bak/designB": 100 * GB},
        )
        self.assertEqual(items[0].match_by, health.MATCH_ITEMS)
        self.assertEqual(items[0].status, health.BACKED_UP)
        self.assertEqual(items[0].missing_items, [])

    def test_a_missing_item_is_named(self):
        """'덜 갔다' 로 끝내지 않고 무엇이 안 갔는지까지 말한다."""

        items = check(
            self.with_items(designA=200 * GB, designB=100 * GB),
            {"/bak/designA": 200 * GB},
        )
        self.assertEqual(items[0].status, health.PARTIAL)
        self.assertEqual(items[0].missing_items, ["designB"])

    def test_nothing_found_is_missing_not_partial(self):
        items = check(
            self.with_items(designA=200 * GB),
            {"/bak/전혀다른것": 5 * GB},
        )
        self.assertEqual(items[0].status, health.MISSING)

    def test_a_short_item_is_partial_even_if_all_names_are_there(self):
        """이름만 있고 내용이 덜 갔을 수 있다."""

        items = check(
            self.with_items(designA=200 * GB),
            {"/bak/designA": 20 * GB},
        )
        self.assertEqual(items[0].status, health.PARTIAL)

    def test_a_precise_match_is_not_marked_coarse(self):
        items = check(
            self.with_items(designA=200 * GB), {"/bak/designA": 200 * GB}
        )
        self.assertFalse(items[0].coarse)


class ManyRunsTests(unittest.TestCase):
    """2026-12-10 실기 화면 멈춤 - 화면은 `addWidget`, 다른 스레드는 `workflow.normalize`.

    대조가 run 마다 계정 경로 전부를 훑어 `BACKUP` 바로 아래를 골랐다 (run 수 x 경로 수). 창의 작업
    스레드에서 돌아 그동안 GIL 을 쥐고, 화면의 Qt 호출마다 GIL 을 기다리느라 멈췄다."""

    def sizes(self, runs, items=3):
        sizes = {"/proj/과제A": 9 * GB, "/proj/과제A/LAYOUT": 8 * GB}
        for run in range(runs):
            base = f"/proj/과제A/LAYOUT/{run:03d}_run_0908"
            sizes[base] = GB
            sizes[f"{base}/BACKUP"] = items * GB
            for item in range(items):
                sizes[f"{base}/BACKUP/design{run}_{item}"] = GB
        return sizes

    def test_the_account_is_walked_once_not_once_per_run(self):
        from unittest.mock import patch

        from smvwp import workflow

        sizes = self.sizes(runs=200)
        backup = {f"/bak/design{run}_{item}": GB for run in range(200) for item in range(3)}
        real = workflow.normalize
        calls = []
        with patch.object(workflow, "normalize", side_effect=lambda path: calls.append(1) or real(path)):
            items = check(sizes, backup)
        self.assertEqual(len(items), 200)
        self.assertTrue(all(item.status == health.BACKED_UP for item in items))
        self.assertLess(len(calls), 20 * len(sizes), "run 마다 계정 경로 전부를 훑었다")

    def test_the_items_under_backup_are_the_same_as_before(self):
        sizes = self.sizes(runs=3, items=2)
        sizes["/proj/과제A/LAYOUT/000_run_0908/BACKUP/design0_0/deeper"] = GB   # 한 단계만
        sizes["/proj/과제A/LAYOUT/000_run_0908/BACKUPS/other"] = GB             # 이름이 비슷한 이웃
        self.assertEqual(health._backup_items(sizes, "/proj/과제A/LAYOUT/000_run_0908/BACKUP/"),
                         {"design0_0": GB, "design0_1": GB})
        self.assertEqual(health._backup_items(sizes, "/proj/과제A/LAYOUT/000_run_0908/없음"), {})


class CoarseTests(unittest.TestCase):
    """깊이 제한 때문에 `BACKUP` 아래가 기록에 없을 때."""

    def test_it_falls_back_to_the_run_name(self):
        """깊이 때문에 못 본 것이지 백업이 없어서가 아니다 - 여기서 '없음' 이라고
        하면 멀쩡한 백업이 전부 경고가 된다."""

        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 300 * GB},
        )
        self.assertEqual(items[0].match_by, health.MATCH_RUN_NAME)
        self.assertEqual(items[0].status, health.BACKED_UP)

    def test_a_coarse_verdict_says_so(self):
        """성긴 판정을 정밀한 것처럼 내놓으면 '확인됨' 이 실제보다 강하게 읽힌다."""

        items = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 300 * GB},
        )
        self.assertTrue(items[0].coarse)

    def test_a_run_before_backup_is_not_called_coarse(self):
        """아직 BACKUP 이 없는 것은 판정을 안 한 것이지 성기게 한 것이 아니다."""

        items = check(project(), {})
        self.assertFalse(items[0].coarse)

    def test_the_summary_counts_coarse_verdicts(self):
        coarse = check(
            project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 300 * GB}),
            {"/bak/과제A/01_run_0908": 300 * GB},
        )
        summary = health.summarize([coarse])
        self.assertEqual(summary.coarse_count, 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()


class _ScannedPairCase(unittest.TestCase):
    """스캔을 한 번 마친 프로젝트 계정과, 연결된 백업 계정."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from smvwp import config as config_module, scan_store

        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.data_dir = root / "data"
        for name in ("proj", "backup"):
            (root / name).mkdir()
        self.config = config_module.load_config(self.data_dir)
        self.project = config_module.add_account(
            self.config, "layout_proj", str(root / "proj"), data_dir=self.data_dir,
            kind=config_module.ACCOUNT_KIND_PROJECT,
        )
        self.backup = config_module.add_account(
            self.config, "layout_backup", str(root / "backup"), data_dir=self.data_dir,
            kind=config_module.ACCOUNT_KIND_BACKUP,
        )
        config_module.set_backup_link(self.config, self.project.account_id, self.backup.account_id)
        self.scan_store = scan_store
        self.complete(self.project.account_id, 1, project())
        self.complete(self.backup.account_id, 1, {"/bk/과제A/01_run_0908": 700 * GB})

    def tearDown(self):
        self._tmp.cleanup()

    def complete(self, account_id, generation, sizes):
        with self.scan_store.session(self.data_dir) as conn:
            root = min(sizes, key=len)
            self.scan_store.save_tree_entries(conn, account_id, generation, list(sizes.items()), root)
            self.scan_store.mark_generation_completed(conn, account_id, generation)

    def reads(self, cache):
        from unittest.mock import patch

        with patch("smvwp.scan_store.laps.every", wraps=self.scan_store.laps.every) as read:
            summary = health.check_all(self.data_dir, self.config, cache=cache)
        return summary, read.call_count


class RememberedCheckTests(_ScannedPairCase):
    """`cache` 를 주면 세대와 계정 설정이 그대로인 동안 다시 읽지 않는다.

    대조는 계정마다 그 세대의 디렉터리를 전부 읽는다(경로 수만 개면 수 MB).
    홈은 이것을 창을 열 때와 15분마다 불렀는데, 스캔은 하루 한 번 끝나므로
    나머지는 같은 답을 NFS 에서 다시 읽는 것이었다. 실측(계정 20개): 한 번에 73MB."""

    def test_the_same_generations_are_not_read_again(self):
        cache = {}
        first, first_reads = self.reads(cache)
        again, again_reads = self.reads(cache)
        self.assertEqual(first_reads, 2)       # 프로젝트와 연결된 백업
        self.assertEqual(again_reads, 0)
        self.assertEqual(len(again.items), len(first.items))

    def test_a_finished_scan_is_read(self):
        cache = {}
        self.reads(cache)
        self.complete(self.backup.account_id, 2, {"/bk/과제A/01_run_0908": 700 * GB})
        _, reads = self.reads(cache)
        self.assertEqual(reads, 2)

    def test_a_changed_link_is_read(self):
        from smvwp import config as config_module

        cache = {}
        self.reads(cache)
        config_module.set_backup_link(self.config, self.project.account_id, "")
        summary, reads = self.reads(cache)
        # 연결을 끊으면 대조하지 않는다 - 백업 역할의 계정이 있어도 저절로 찾지 않는다 (2026-12-18).
        self.assertEqual(reads, 0)
        self.assertEqual(summary.items, [])


class StoredResultsTests(_ScannedPairCase):
    """야간 스캔이 끝날 때 남긴 대조 결과를, 입력이 같으면 창이 그대로 쓴다.

    `cache` 는 창 하나 안에서만 산다 - 창을 열 때마다 처음 한 번은 두 계정의
    디렉터리를 전부 읽었다 (계정 20개면 73MB). 입력(세대·연결·이름·경로)이 같으면
    답도 같으므로, 그 대조는 사람이 기다리지 않는 밤에 한 번 한다."""

    def items(self, summary):
        from dataclasses import asdict

        return [asdict(item) for item in summary.items]

    def saved(self):
        fresh, _ = self.reads(None)
        health.save_results(self.data_dir, self.config)
        return fresh

    def test_the_window_uses_what_the_scan_left(self):
        fresh = self.saved()
        summary, reads = self.reads(None)
        self.assertEqual(reads, 0)
        self.assertEqual(self.items(summary), self.items(fresh))
        self.assertTrue(summary.items)

    def test_reading_leaves_nothing_behind(self):
        self.reads(None)
        with self.scan_store.session(self.data_dir) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM health_results").fetchone()[0], 0)

    def test_a_renamed_account_is_compared_again(self):
        self.saved()
        self.project.name = "renamed"
        summary, reads = self.reads(None)
        self.assertGreater(reads, 0)
        self.assertEqual({item.account_name for item in summary.items}, {"renamed"})

    def test_a_newer_backup_scan_is_compared_again(self):
        self.saved()
        self.complete(self.backup.account_id, 2, {"/bk/과제A/01_run_0908": 700 * GB})
        _, reads = self.reads(None)
        self.assertGreater(reads, 0)

    def test_results_of_an_older_format_are_not_used(self):
        from unittest.mock import patch

        self.saved()
        with patch.object(health, "STORED_FORMAT", health.STORED_FORMAT + 1):
            _, reads = self.reads(None)
        self.assertGreater(reads, 0)


class WhileAScanRunsTests(_ScannedPairCase):
    """2026-12-25 22:50 실기 - 홈이 621초, 그중 백업 대조가 603.7초. 스캔이 계정을 하나 끝낼 때마다 세대가 바뀌어 창이
    수백만 줄을 스스로 다시 견줬다 - 그 스캔이 끝나며 어차피 남길 것을, 그 스캔이 쓰는 DB 에서."""

    def setUp(self):
        super().setUp()
        self.complete(self.project.account_id, 1, project(**{"/proj/과제A/LAYOUT/01_run_0908/BACKUP": 700 * GB}))
        health.save_results(self.data_dir, self.config)
        self.complete(self.backup.account_id, 2, {"/bk/과제A/01_run_0908": 1 * GB})      # 백업이 줄었다
        self.cache = {}

    def scan(self):
        from smvwp import scan_lock

        run_id = scan_lock.acquire_lock(self.data_dir, "cron")
        with self.scan_store.session(self.data_dir) as conn:
            self.scan_store.start_run(conn, run_id, "cron")
        return run_id

    def end(self, run_id, minutes_ago=0):
        from datetime import datetime, timedelta, timezone

        from smvwp import scan_lock

        at = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat()
        with self.scan_store.session(self.data_dir) as conn:
            self.scan_store.finish_run(conn, run_id, "completed")
            conn.execute("UPDATE scan_runs SET ended_at = ?", (at,))
            conn.commit()
        scan_lock.release_lock(self.data_dir, run_id)

    def window(self):
        """창이 본 것 `(백업됐다는 run 수, 자식이 다시 대조했나)`. 지난 바퀴를 견준 계정은 `self.older`."""

        from unittest.mock import patch

        with patch.object(health, "_compare_apart", side_effect=lambda *_args: health.check_all(
                self.data_dir, self.config)) as compared:
            summary = health.check_all(self.data_dir, self.config, cache=self.cache, apart=True)
        self.older = set(summary.older)
        return summary.count(health.BACKED_UP), compared.called

    def test_the_window_waits_for_what_the_scan_will_leave(self):
        self.assertEqual(self.window(), (0, True), "스캔이 없으면 스스로 견준다")
        self.assertEqual(self.older, set())
        self.cache.clear()
        run_id = self.scan()
        self.assertEqual(self.window(), (1, False), "도는 동안은 남겨 둔 것을")
        self.assertEqual(self.older, {self.project.account_id}, "지난 바퀴를 견준 것이라고 밝힌다")
        self.end(run_id)
        self.assertEqual(self.window(), (1, False), "막 끝났으면 지금 남기는 중이다")
        health.save_results(self.data_dir, self.config)
        self.assertEqual(self.window(), (0, False), "남기면 바로 그것을")
        self.assertEqual(self.older, set())

    def test_a_scan_that_ended_without_leaving_it_is_not_waited_for_long(self):
        run_id = self.scan()
        self.window()
        self.end(run_id, minutes_ago=health.SAVING_MINUTES + 1)
        self.assertEqual(self.window(), (0, True))

    def test_what_the_window_compared_itself_is_not_given_up_for_an_older_one(self):
        self.assertEqual(self.window(), (0, True))
        run_id = self.scan()
        self.assertEqual(self.window(), (0, False), "스스로 견준 것이 남겨 둔 것보다 새것이다")
        self.assertEqual(self.older, set())
        self.complete(self.backup.account_id, 3, {"/bk/과제A/01_run_0908": 700 * GB})
        self.assertEqual(self.window(), (0, False), "도는 동안은 손에 든 것을")
        self.assertEqual(self.older, {self.project.account_id})
        self.end(run_id, minutes_ago=health.SAVING_MINUTES + 1)
        self.assertEqual(self.window(), (1, True), "끝나고도 안 남겼으면 스스로")

    def test_results_of_an_older_format_are_not_waited_with(self):
        with self.scan_store.session(self.data_dir) as conn:
            conn.execute("UPDATE health_results SET input_key = ?",
                         ('[1, "%s", "layout_proj", "/proj", "x", 1, 1]' % self.project.account_id,))
            conn.commit()
        self.scan()
        self.assertEqual(self.window(), (0, True))

    def test_a_changed_setting_is_compared_even_while_a_scan_runs(self):
        self.scan()
        self.project.name = "renamed"
        self.assertEqual(self.window(), (0, True))


class SaveOnlyWhatChangedTests(_ScannedPairCase):
    """2026-12-11 실기 setup_cron - 준비의 '헬스체크 대조 남기기' 가 430초. `save_results` 는 남겨 둔
    결과를 보지 않고(`stored={}`) 프로젝트 · 백업 계정의 디렉터리를 늘 다 다시 읽었다 - 스캔이 끝날
    때마다(낮 스캔은 매시), 멈춘 스캔의 마무리에서, 준비에서 또. 그 긴 읽기는 그동안 남의 커밋도
    세운다. 입력이 같은 계정은 읽지 않고, 바뀐 것이 없으면 쓰지도 않는다."""

    LATER = "2099-01-01T00:00:00+00:00"

    def save(self, now=None):
        from unittest.mock import patch

        with patch("smvwp.scan_store.laps.every", wraps=self.scan_store.laps.every) as read, \
                patch.object(self.scan_store, "utc_now_iso", return_value=now or self.LATER):
            result = health.save_results(self.data_dir, self.config)
        return result, read.call_count

    def rows(self):
        with self.scan_store.session(self.data_dir) as conn:
            return {row["account_id"]: (row["input_key"], row["computed_at"]) for row in conn.execute(
                "SELECT account_id, input_key, computed_at FROM health_results")}

    def test_saving_again_with_nothing_new_reads_and_writes_nothing(self):
        result, reads = self.save(now="2026-12-11T00:00:00+00:00")
        self.assertEqual(reads, 2, "처음은 프로젝트와 연결된 백업")
        self.assertEqual((result.total, result.compared), (1, 1))
        before = self.rows()
        result, reads = self.save()
        self.assertEqual(reads, 0)
        self.assertEqual((result.total, result.compared), (1, 0))
        self.assertEqual(self.rows(), before, "다시 쓰지 않았다 (남긴 시각 그대로)")
        summary, reads = self.reads(None)
        self.assertEqual(reads, 0)
        self.assertTrue(summary.items)

    def test_a_finished_backup_scan_is_compared_again(self):
        self.save(now="2026-12-11T00:00:00+00:00")
        self.complete(self.backup.account_id, 2, {"/bk/과제A/01_run_0908": 700 * GB})
        result, reads = self.save()
        self.assertEqual(reads, 2)
        self.assertEqual(result.compared, 1)
        self.assertEqual(self.rows()[self.project.account_id][1], self.LATER)
        _summary, reads = self.reads(None)
        self.assertEqual(reads, 0, "창은 새로 남긴 것을 쓴다")

    def test_results_left_before_the_names_were_kept_read_only_the_project(self):
        """.11.4 까지 남긴 줄에는 '깊어도 남길 이름' 이 없다 - 대조는 그대로 쓰고 이름만 프로젝트에서."""

        self.save(now="2026-12-11T00:00:00+00:00")
        with self.scan_store.session(self.data_dir) as conn:
            conn.execute("UPDATE health_results SET watch_names = NULL")
            conn.commit()
        result, reads = self.save()
        self.assertEqual(reads, 1, "백업 계정은 다시 읽지 않는다")
        self.assertEqual(result.compared, 0)
        _result, reads = self.save()
        self.assertEqual(reads, 0)

    def test_an_account_no_longer_compared_is_dropped(self):
        self.save()
        self.project.enabled = False
        result, reads = self.save()
        self.assertEqual((result.total, reads), (0, 0))
        self.assertEqual(self.rows(), {})



class OneBackupSideForManyProjectsTests(_ScannedPairCase):
    """2026-12-14 실기 - 홈의 백업 대조 338.7초, 그동안 화면 멈춤 11.6 · 16.1 · 18.9초 (다른 스레드는
    `health._index_by_name` · `workflow.normalize`). 연결이 없는 프로젝트는 모두 같은 백업 쪽 계정
    전부에서 찾는데, 프로젝트마다 그 경로 전부를 다시 합치고 이름으로 묶었다 (프로젝트 수 x 백업
    경로 수). 같은 백업 쪽이면 한 번만 묶는다."""

    def setUp(self):
        from smvwp import config as config_module

        super().setUp()
        root = self.data_dir.parent
        self.others = []
        for number in range(3):
            folder = root / f"proj{number}"
            folder.mkdir()
            account = config_module.add_account(
                self.config, f"layout_proj{number}", str(folder), data_dir=self.data_dir,
                kind=config_module.ACCOUNT_KIND_PROJECT,
            )
            # 같은 백업 계정에 연결한 프로젝트 여럿 (연결이 없으면 대조하지 않는다 - 2026-12-18)
            config_module.set_backup_link(self.config, account.account_id, self.backup.account_id)
            self.complete(account.account_id, 1, {
                f"/p{number}/과제A": 900 * GB,
                f"/p{number}/과제A/LAYOUT": 800 * GB,
                f"/p{number}/과제A/LAYOUT/01_run_0908": 700 * GB,
                f"/p{number}/과제A/LAYOUT/01_run_0908/BACKUP": 700 * GB,
            })
            self.others.append(account)

    def indexed(self, work):
        from unittest.mock import patch

        with patch.object(health, "_index_by_name", wraps=health._index_by_name) as index:
            result = work()
        return result, index.call_count

    def test_the_backup_side_is_indexed_once_for_every_project_that_looks_there(self):
        summary, built = self.indexed(lambda: health.check_all(self.data_dir, self.config))
        self.assertEqual(built, 1, "프로젝트마다 백업 쪽을 다시 묶었다")
        by_account = {item.account_id: item for item in summary.items}
        self.assertEqual(set(by_account), {self.project.account_id} | {item.account_id for item in self.others})
        for account in self.others:
            item = by_account[account.account_id]
            self.assertEqual(item.status, health.BACKED_UP, item.account_name)
            self.assertEqual(item.mirror_account_id, self.backup.account_id)
            self.assertEqual(item.mirror_path, "/bk/과제A/01_run_0908")
        self.assertFalse(any(item.auto_link for item in summary.items))      # 모두 연결해 둔 것

    def test_saving_after_a_scan_also_indexes_it_once(self):
        result, built = self.indexed(lambda: health.save_results(self.data_dir, self.config))
        self.assertEqual((result.total, result.compared), (4, 4))
        self.assertEqual(built, 1)

    def test_the_same_answer_as_comparing_each_project_on_its_own(self):
        from dataclasses import asdict

        together = [asdict(item) for item in health.check_all(self.data_dir, self.config).items]
        alone = []
        for plan in health.link_plan(self.config):
            with self.scan_store.session(self.data_dir) as conn:
                generations = health._generations(conn)
                alone.extend(health._compare(conn, plan, generations, {}))
        self.assertEqual(sorted(together, key=str), sorted((asdict(item) for item in alone), key=str))


class OneCompareAtATimeTests(_ScannedPairCase):
    """2026-12-14 실기 - 창의 홈(`DashboardWorker`)과 상세 스캔 탭(`_HealthWorker`)이 저마다의 기억으로
    같은 대조를 함께 했다. 같은 기억을 나눠 쓰면 뒤에 온 것은 앞의 것이 끝나기를 기다려 그 답을 쓴다."""

    def test_two_threads_with_one_memory_compare_once(self):
        import threading
        from unittest.mock import patch

        cache = {}
        second_started = threading.Event()
        real = health._compare
        compared = []

        def slow_compare(*args, **kwargs):
            compared.append(threading.current_thread().name)
            second_started.wait(5)
            # 둘째가 대조 안으로 들어올 틈 - 잠그지 않으면 여기서 함께 돈다
            threading.Event().wait(0.3)
            return real(*args, **kwargs)

        answers = {}

        def first():
            answers["first"] = health.check_all(self.data_dir, self.config, cache=cache)

        def second():
            second_started.set()
            answers["second"] = health.check_all(self.data_dir, self.config, cache=cache)

        with patch.object(health, "_compare", side_effect=slow_compare):
            one = threading.Thread(target=first, name="home")
            one.start()
            while not compared:
                threading.Event().wait(0.01)
            two = threading.Thread(target=second, name="scan-tab")
            two.start()
            one.join(10)
            two.join(10)
        self.assertEqual(compared, ["home"], "두 스레드가 같은 대조를 함께 했다")
        self.assertIs(answers["second"], answers["first"])

    def test_without_a_memory_nothing_is_held(self):
        cache_free = health.check_all(self.data_dir, self.config)
        self.assertTrue(cache_free.items)


class CompareApartTests(_ScannedPairCase):
    """2026-12-14 실기 V1214.1 - 백업 대조를 한 번으로 줄인 뒤에도 창의 작업 스레드가 `_index_by_name` ·
    `tree_entries` 를 도는 동안 GIL 을 쥐어 화면이 멈췄다. 창(`apart`)에서는 다시 대조할 것이 있으면
    자식 프로세스에서 하고, 창 프로세스는 답만 받는다."""

    def test_the_window_compares_in_a_child_and_gets_the_same_answer(self):
        from unittest.mock import patch

        here = health.check_all(self.data_dir, self.config)
        # 창 프로세스에서 대조하면 터진다 - 자식은 이 바꿔치기를 모른다
        with patch.object(health, "_compare", side_effect=AssertionError("창 프로세스에서 대조")):
            apart = health.check_all(self.data_dir, self.config, cache={}, apart=True)
        self.assertEqual(apart.items, here.items)
        self.assertTrue(apart.items)

    def test_saved_results_are_read_here_without_a_child(self):
        from unittest.mock import patch

        health.save_results(self.data_dir, self.config)
        with patch.object(health, "_compare_apart", side_effect=AssertionError("자식을 띄웠다")):
            summary = health.check_all(self.data_dir, self.config, cache={}, apart=True)
        self.assertTrue(summary.items)

    def test_when_no_child_can_start_it_compares_here(self):
        import multiprocessing
        from unittest.mock import patch

        context = multiprocessing.get_context("spawn")
        with patch.object(type(context), "Process", side_effect=OSError("못 띄움")):
            with patch.object(multiprocessing, "get_context", return_value=context):
                summary = health.check_all(self.data_dir, self.config, apart=True)
        self.assertTrue(summary.items)

    def test_an_error_in_the_child_comes_back_to_the_caller(self):
        not_a_folder = self.data_dir.parent / "not_a_folder"
        not_a_folder.write_text("x", encoding="utf-8")       # 데이터 폴더 자리에 파일 - DB 를 못 연다
        with self.assertRaises(Exception) as caught:
            health._compare_apart(not_a_folder, self.config)
        self.assertNotIsInstance(caught.exception, AssertionError)
