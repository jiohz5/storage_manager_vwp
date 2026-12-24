"""스캔 중 리소스 계측 - 시계열 기록, 보고서 반영, 계정 병렬 실행."""

import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import i18n, loadstat, nightly_scan, reports, scan_store
from tests import support


def _snapshot(phase, **kwargs):
    values = dict(
        sampled_at=datetime.now(timezone.utc).isoformat(),
        elapsed_seconds=0.0,
        phase=phase,
    )
    values.update(kwargs)
    return loadstat.Snapshot(**values)


class SystemSamplerTests(unittest.TestCase):
    def test_reports_nothing_when_the_interval_is_too_short(self):
        """jiffies가 안 움직인 구간을 0%로 채우면 '한가했다'로 잘못 읽힌다."""

        sampler = loadstat.SystemSampler()
        with patch.object(loadstat, "_cpu_fields", return_value=(100, 50, 10)):
            sampler._prev = (100, 50, 10)
            result = sampler.take()
        self.assertIsNone(result.busy_percent)
        self.assertIsNone(result.iowait_percent)

    def test_separates_iowait_from_busy(self):
        """상세 스캔은 CPU가 아니라 I/O 대기를 만든다 - 둘을 합치면 그게 안 보인다."""

        sampler = loadstat.SystemSampler()
        sampler._prev = (0, 0, 0)
        with patch.object(loadstat, "_cpu_fields", return_value=(100, 40, 50)):
            result = sampler.take()
        # 전체 100 중 idle 40, iowait 50 -> 실제 연산은 10.
        self.assertAlmostEqual(result.busy_percent, 10.0)
        self.assertAlmostEqual(result.iowait_percent, 50.0)


class ChangeTests(unittest.TestCase):
    def test_before_and_during_are_compared(self):
        samples = [
            _snapshot(loadstat.PHASE_BEFORE, load_avg_1m=0.5),
            _snapshot(loadstat.PHASE_DURING, load_avg_1m=2.0),
            _snapshot(loadstat.PHASE_DURING, load_avg_1m=4.0),
        ]
        changes = {change.metric: change for change in loadstat.changes(samples)}
        load = changes["load_avg"]
        self.assertEqual(load.before, 0.5)
        self.assertEqual(load.peak, 4.0)
        self.assertEqual(load.average, 3.0)
        self.assertEqual(load.delta, 3.5)

    def test_missing_baseline_keeps_the_rest(self):
        """기준값이 없어도 스캔 중 절대값만으로 읽을 것이 있다."""

        samples = [_snapshot(loadstat.PHASE_DURING, load_avg_1m=2.0)]
        change = loadstat.changes(samples)[0]
        self.assertIsNone(change.before)
        self.assertIsNone(change.delta)
        self.assertEqual(change.peak, 2.0)

    def test_metric_order_puts_io_before_cpu(self):
        """CPU만 보면 'du는 부하가 없다'는 잘못된 결론에 이른다."""

        samples = [
            _snapshot(loadstat.PHASE_DURING, load_avg_1m=1.0, cpu_iowait_percent=2.0, cpu_busy_percent=3.0)
        ]
        metrics = [change.metric for change in loadstat.changes(samples)]
        self.assertEqual(metrics[:3], ["load_avg", "cpu_iowait", "cpu_busy"])


class AccumulatorThreadSafetyTests(unittest.TestCase):
    def test_concurrent_sampling_does_not_corrupt_the_summary(self):
        """계정 병렬 실행에서는 여러 스레드가 같은 누적기를 부른다."""

        accumulator = loadstat.Accumulator()
        errors = []

        def hammer():
            try:
                for _ in range(200):
                    accumulator.sample()
                    accumulator.summary()
            except Exception as exc:  # pragma: no cover - 실패 시 원인 보고용
                errors.append(exc)

        threads = [threading.Thread(target=hammer) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])


class LoadSampleStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.conn = scan_store.connect(self.data_dir)
        scan_store.start_run(self.conn, "run-1", "terminal")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_round_trip(self):
        saved = scan_store.save_load_samples(
            self.conn,
            "run-1",
            [
                _snapshot(loadstat.PHASE_BEFORE, load_avg_1m=0.4),
                _snapshot(loadstat.PHASE_DURING, load_avg_1m=3.1, active_accounts=3),
            ],
        )
        self.assertEqual(saved, 2)
        rows = scan_store.load_samples(self.conn, "run-1")
        self.assertEqual([row["phase"] for row in rows], ["before", "during"])
        self.assertEqual(rows[1]["active_accounts"], 3)

    def test_warmup_samples_are_not_stored(self):
        """워밍업은 델타 기준점을 잡으려고 버리는 표본이다."""

        saved = scan_store.save_load_samples(
            self.conn, "run-1", [_snapshot("warmup"), _snapshot(loadstat.PHASE_BEFORE)]
        )
        self.assertEqual(saved, 1)

    def test_parallelism_is_recorded_on_the_run(self):
        scan_store.record_parallelism(self.conn, "run-1", 4)
        run = scan_store.latest_run(self.conn)
        self.assertEqual(run["parallel_accounts"], 4)

    def test_pruning_respects_retention(self):
        old = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
        scan_store.save_load_samples(
            self.conn,
            "run-1",
            [
                _snapshot(loadstat.PHASE_DURING, sampled_at=old),
                _snapshot(loadstat.PHASE_DURING),
            ],
        )
        removed = scan_store.prune_load_samples(self.conn, retention_days=30)
        self.assertEqual(removed, 1)
        self.assertEqual(len(scan_store.load_samples(self.conn, "run-1")), 1)


class ResourceReportSectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        account_path = self.root / "acct"
        account_path.mkdir(parents=True)
        self.config = config_module.load_config(self.data_dir)
        config_module.add_account(
            self.config, "project_a", str(account_path), data_dir=self.data_dir
        )
        self._original_language = i18n.get_language()
        i18n.set_language(i18n.KOREAN)

    def tearDown(self):
        i18n.set_language(self._original_language)
        self.tmp.cleanup()

    def _seed(self, samples, parallel=1):
        conn = scan_store.connect(self.data_dir)
        try:
            scan_store.start_run(conn, "run-1", "terminal")
            scan_store.record_parallelism(conn, "run-1", parallel)
            scan_store.save_load_samples(conn, "run-1", samples)
        finally:
            conn.close()

    def test_section_shows_before_and_peak(self):
        self._seed(
            [
                _snapshot(loadstat.PHASE_BEFORE, load_avg_1m=0.20, cpu_iowait_percent=1.0),
                _snapshot(loadstat.PHASE_DURING, load_avg_1m=5.50, cpu_iowait_percent=40.0),
                _snapshot(loadstat.PHASE_DURING, load_avg_1m=3.50, cpu_iowait_percent=20.0),
            ],
            parallel=3,
        )
        text = reports.build_daily_report(self.data_dir, self.config)
        self.assertIn(i18n.t("reports.resource_heading"), text)
        self.assertIn("0.20", text)   # 스캔 전
        self.assertIn("5.50", text)   # 최고
        self.assertIn("+5.30", text)  # 증가폭
        self.assertIn(i18n.t("reports.resource_context", samples=3, parallel=3), text)

    def test_section_states_the_measurement_limit(self):
        """CPU가 낮다고 부하가 없었다고 읽으면 안 된다는 점을 반드시 적는다."""

        self._seed([_snapshot(loadstat.PHASE_DURING, load_avg_1m=1.0)])
        text = reports.build_daily_report(self.data_dir, self.config)
        self.assertIn(i18n.t("reports.resource_caveat"), text)

    def test_section_is_absent_when_nothing_was_measured(self):
        text = reports.build_daily_report(self.data_dir, self.config)
        self.assertNotIn(i18n.t("reports.resource_heading"), text)

    def test_timeline_is_thinned_out(self):
        """표본 수백 개를 그대로 적으면 보고서가 시계열로 뒤덮인다."""

        self._seed(
            [_snapshot(loadstat.PHASE_DURING, load_avg_1m=float(n)) for n in range(60)]
        )
        text = reports.build_daily_report(self.data_dir, self.config)
        timeline = text.split(i18n.t("reports.resource_timeline_heading"))[1]
        rows = [line for line in timeline.splitlines() if line.strip().endswith("0")]
        self.assertLessEqual(len(rows), reports.LOAD_TIMELINE_ROWS + 1)


class _ScanHarness:
    """계정 셋을 만들고 야간 스캔을 한 번 돌리는 준비 코드.

    시험은 담지 않는다 - 볼륨이 서로 다를 때와 같을 때는 기대값이 정반대라
    한쪽을 다른 쪽에 상속시키면 뜻 없는 skip 만 늘어난다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        self.config = config_module.load_config(self.data_dir)
        # `du` 출력 흉내로 도는 시험이라 엔진을 못박는다 - 여기서 보는 것은
        # 엔진이 아니라 볼륨 병렬과 리소스 기록이다.
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_DU
        self.accounts = []
        for name in ("a", "b", "c"):
            path = self.root / name
            path.mkdir(parents=True)
            self.accounts.append(
                config_module.add_account(
                    self.config, name, str(path), data_dir=self.data_dir
                )
            )
        config_module.save_config(self.data_dir, self.config)
        self.lister = lambda path: [f"{path}/dir1", f"{path}/dir2"]
        self._separate_volumes()

    def _separate_volumes(self):
        """세 계정이 **서로 다른 볼륨**에 있다고 본다.

        임시 디렉터리는 실제로는 한 장치라, 흉내 내지 않으면 병렬 경로 자체가
        열리지 않는다 (한 볼륨 = 직렬). 같은 볼륨일 때 어떻게 되는지는
        `SameVolumeTests` 가 따로 본다."""

        patcher = patch.object(
            nightly_scan.paths,
            "volume_key",
            side_effect=lambda path, source=None: str(path),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    # 2026-08-24는 월요일. 월요일 밤 -> 화요일 아침에 끝나므로 평일 밤이다.
    WEEKDAY_NIGHT = datetime(2026, 8, 24, 23, 0)
    # 2026-08-21은 금요일. 금요일 밤 -> 토요일 아침에 끝나므로 주말 밤이다.
    FRIDAY_NIGHT = datetime(2026, 8, 21, 23, 0)
    # 2026-08-23은 일요일. 일요일 밤도 주말이고 (2026-12-16 "주말은 밤낮없이 주말로"), 월요일 0~6시가 평일 밤이다.
    SUNDAY_NIGHT = datetime(2026, 8, 23, 23, 0)
    MONDAY_SMALL_HOURS = datetime(2026, 8, 24, 1, 0)

    def _run(self, now=None, **kwargs):
        def runner(command, **_kwargs):
            # `nice`/`ionice` 접두사가 실제로 되는지 보는 탐색 호출
            # (`detail_scan._prefix_works`). 이 파일만 따로 돌리면 캐시가
            # 비어 있어 여기부터 들어온다.
            if command[-1] == "true":
                return support.completed(command)
            if "du" in command:
                return support.completed(command, stdout=f"100\t{command[-1]}\n")
            if "find" in command:
                return support.completed(command)
            raise AssertionError(f"예상치 못한 명령: {command}")

        with patch("smvwp.detail_scan.subprocess.run", side_effect=runner):
            return nightly_scan.run_nightly_scan(
                self.data_dir,
                self.config,
                bypass_window=True,
                clock=lambda: now or self.WEEKDAY_NIGHT,
                top_level_lister=self.lister,
                baseline_warmup_seconds=0.0,
                **kwargs,
            )


class ParallelScanTests(_ScanHarness, unittest.TestCase):
    """계정들이 **서로 다른 볼륨**에 있을 때 (병렬이 실제로 이득인 경우)."""

    def test_parallel_run_completes_every_account(self):
        summary = self._run(parallel_accounts=3)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(summary.parallel_accounts, 3)
        self.assertEqual(
            sorted(outcome.account_name for outcome in summary.accounts), ["a", "b", "c"]
        )

    def test_parallel_run_writes_every_account_baseline(self):
        """스레드마다 연결을 따로 열어도 결과는 한 DB에 모여야 한다."""

        self._run(parallel_accounts=3)
        conn = scan_store.connect(self.data_dir)
        try:
            for account in self.accounts:
                state = scan_store.get_account_state(conn, account.account_id)
                self.assertEqual(
                    state.last_completed_generation,
                    1,
                    f"{account.name}의 기준선이 저장되지 않았습니다",
                )
        finally:
            conn.close()

    def test_both_nights_use_the_same_parallelism_by_default(self):
        """기본값에서는 평일과 주말이 같게 돈다.

        야간에는 결재 같은 예외가 아니면 평일에도 사람이 없다는 것이 운영 쪽
        판단이라, 요일로 세기를 가를 이유가 없다. 두 설정을 따로 두는 것은
        나중에 갈라야 할 일이 생겼을 때를 위한 여지일 뿐이다."""

        settings = self.config.settings
        self.assertEqual(
            settings.nightly_parallel_accounts, settings.weekend_parallel_accounts
        )
        weekday = self._run()
        weekend = self._run(now=self.FRIDAY_NIGHT)
        self.assertEqual(weekday.parallel_accounts, weekend.parallel_accounts)
        # 값은 같아도 밤의 성격은 사실대로 갈려야 한다 (보고서 비교에 쓴다).
        self.assertFalse(weekday.weekend_night)
        self.assertTrue(weekend.weekend_night)

    def test_split_still_works_when_the_two_settings_differ(self):
        """야간 작업이 잡힌 기간에 평일만 낮추는 식으로 쓸 수 있어야 한다."""

        self.config.settings.nightly_parallel_accounts = 1
        self.config.settings.weekend_parallel_accounts = 3
        self.assertEqual(self._run().parallel_accounts, 1)
        self.assertEqual(self._run(now=self.FRIDAY_NIGHT).parallel_accounts, 3)

    def test_friday_night_is_a_weekend_night(self):
        """금요일 밤의 부하는 토요일 아침에 청구된다 - 그날은 한산하다."""

        self.config.settings.nightly_parallel_accounts = 2
        self.config.settings.weekend_parallel_accounts = 3
        summary = self._run(now=self.FRIDAY_NIGHT)
        self.assertTrue(summary.weekend_night)
        self.assertEqual(
            summary.parallel_accounts,
            self.config.settings.weekend_parallel_accounts,
        )

    def test_monday_small_hours_are_not_a_weekend_night(self):
        """일요일 밤(22~24시)은 주말이고, 월요일 0~6시에 새로 뜬 실행은 평일 밤이다 (2026-12-16 사용자
        "주말은 밤낮없이 주말로" - 예전에는 '끝나는 아침' 을 봐 일요일 밤 전체가 평일이었다)."""

        self.config.settings.nightly_parallel_accounts = 2
        self.config.settings.weekend_parallel_accounts = 3
        self.config.settings.detail_scan_weekend_through = False
        self.assertTrue(self._run(now=self.SUNDAY_NIGHT).weekend_night)
        summary = self._run(now=self.MONDAY_SMALL_HOURS)
        self.assertFalse(summary.weekend_night)
        self.assertEqual(
            summary.parallel_accounts,
            self.config.settings.nightly_parallel_accounts,
        )

    def test_explicit_parallel_beats_the_weekend_rule(self):
        """실측하려면 사람이 지정한 값이 이겨야 한다."""

        summary = self._run(now=self.FRIDAY_NIGHT, parallel_accounts=1)
        self.assertEqual(summary.parallel_accounts, 1)
        # 그래도 '어떤 밤이었나'는 사실대로 남아야 나중에 비교가 된다.
        self.assertTrue(summary.weekend_night)

    def test_parallelism_is_recorded_for_later_comparison(self):
        summary = self._run(parallel_accounts=2)
        conn = scan_store.connect(self.data_dir)
        try:
            run = scan_store.latest_run(conn)
        finally:
            conn.close()
        self.assertEqual(run["run_id"], summary.run_id)
        self.assertEqual(run["parallel_accounts"], 2)

    def test_out_of_range_values_are_clamped_not_rejected(self):
        """야간 cron이 설정 오타 하나로 통째로 안 도는 것이 더 나쁘다."""

        summary = self._run(parallel_accounts=999)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        # 999는 16으로 잘리고, 볼륨이 3개뿐이라 실제로는 3갈래로 돈다.
        # 기록에 남는 것은 상한이 아니라 이 실측치다.
        self.assertEqual(summary.parallel_accounts, 3)

    def test_more_volumes_than_the_limit_still_run_every_account(self):
        """갈래보다 계정이 많으면 빈 갈래가 이어 집는다 - 버리지 않는다."""

        summary = self._run(parallel_accounts=2)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(summary.parallel_accounts, 2)
        self.assertEqual(
            sorted(outcome.account_name for outcome in summary.accounts),
            ["a", "b", "c"],
        )

    def test_baseline_sample_is_recorded_before_work_starts(self):
        summary = self._run(parallel_accounts=2)
        conn = scan_store.connect(self.data_dir)
        try:
            rows = scan_store.load_samples(conn, summary.run_id)
        finally:
            conn.close()
        # /proc이 없는 개발 PC에서도 'before' 행 자체는 남아야 한다 - 값이
        # 비어 있는 것과 표본이 아예 없는 것은 다르다.
        self.assertEqual([row["phase"] for row in rows][:1], ["before"])


class ProcessScanTests(unittest.TestCase):
    """볼륨 묶음마다 프로세스 하나 - 한 프로세스의 스레드는 코어 하나에 막힌다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.data_dir = root / "data"
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_PYTHON
        for name in ("a", "b"):
            path = root / name
            (path / "run" / "out").mkdir(parents=True)
            (path / "run" / "out" / "f.bin").write_bytes(b"x" * 9000)
            (path / "top.txt").write_bytes(b"y" * 100)
            config_module.add_account(self.config, name, str(path), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)
        patcher = patch.object(nightly_scan.paths, "volume_key",
                               side_effect=lambda path, source=None: str(path))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_each_volume_group_runs_in_its_own_process(self):
        # 밤 실행이다 - 낮(06~22시)에 손으로 연 실행은 한 프로세스에서 약하게 돈다. 시계에
        # 맡겼더니 이 시험이 낮에만 실패했다.
        with patch.object(nightly_scan, "_is_daytime", return_value=False),                 patch.object(nightly_scan, "_run_accounts_parallel",
                             side_effect=AssertionError("스레드 경로로 돌았다")):
            summary = nightly_scan.run_nightly_scan(
                self.data_dir, self.config, triggered_by="terminal", bypass_window=True,
                parallel_accounts=2,
            )
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(summary.parallel_accounts, 2)
        self.assertEqual(sorted(o.account_name for o in summary.accounts), ["a", "b"])
        with scan_store.session(self.data_dir) as conn:
            for account in self.config.accounts:
                state = scan_store.get_account_state(conn, account.account_id)
                self.assertEqual(state.last_completed_generation, 1, account.name)

    def test_turning_it_off_keeps_the_threads(self):
        self.config.settings.scan_in_processes = False
        with patch.object(nightly_scan, "_run_accounts_in_processes",
                          side_effect=AssertionError("프로세스로 돌았다")):
            summary = nightly_scan.run_nightly_scan(
                self.data_dir, self.config, triggered_by="terminal", bypass_window=True,
                parallel_accounts=2,
            )
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)

    def job(self, **kwargs):
        import os

        values = dict(data_dir=str(self.data_dir), account=self.config.accounts[0],
                      settings=self.config.settings, run_id="r1", deadline_at=None,
                      parent_pid=os.getppid())
        values.update(kwargs)
        return nightly_scan._LaneJob(**values)

    def test_a_child_whose_parent_died_does_nothing(self):
        self.assertIsNone(nightly_scan._run_lane_job(self.job(parent_pid=-12345)))

    def test_a_child_past_its_deadline_does_nothing(self):
        from smvwp import scan_lock

        with patch.object(scan_lock, "read_lock",
                          return_value=type("L", (), {"run_id": "r1"})()):
            done = nightly_scan._run_lane_job(
                self.job(deadline_at=datetime.now() - timedelta(minutes=1)))
        self.assertIsNone(done)

    def test_the_child_deadline_matches_the_window(self):
        settings = self.config.settings
        settings.detail_scan_weekend_through = False
        monday_noon = datetime(2026, 11, 30, 12, 0)
        self.assertEqual(nightly_scan._deadline_at(settings, monday_noon, True),
                         datetime(2026, 11, 30, 22, 0), "낮에 손으로 연 실행은 22시에 물러난다")
        self.assertEqual(nightly_scan._deadline_at(settings, datetime(2026, 11, 30, 23, 0), True),
                         datetime(2026, 12, 1, 6, 0), "밤에 손으로 연 실행도 아침에는 멈춘다 (2026-12-24)")
        self.assertEqual(nightly_scan._deadline_at(settings, datetime(2026, 11, 30, 23, 0), False),
                         datetime(2026, 12, 1, 6, 0))


class SameVolumeTests(_ScanHarness, unittest.TestCase):
    """계정이 전부 **한 볼륨**에 있을 때 - 밤 · 주말 · 공휴일은 `night_volume_accounts` 까지, 평일 낮은 하나씩.

    판 .23.3 까지는 주말 · 공휴일도 하나씩이었다 (2026-12-24 사용자 "동일 파일서버라고 동시에 안 돌린 건가 ·
    평일 밤 7x16 인데 너무 안 돌아", 2026-12-20 "금 22시 ~ 월 06시는 평일 밤처럼")."""

    MONDAY_NOON = datetime(2026, 8, 24, 12, 0)

    def _separate_volumes(self):
        patcher = patch.object(
            nightly_scan.paths,
            "volume_key",
            side_effect=lambda path, source=None: "ecfiler:/vol/cae",
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_weekday_daytime_takes_one_volume_serially_however_high_the_limit(self):
        summary = self._run(now=self.MONDAY_NOON, parallel_accounts=999)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(summary.parallel_accounts, 1)

    def test_nights_and_weekends_run_up_to_the_setting_on_one_volume(self):
        """2026-12-16 사용자 "같은 볼륨 계정 2~3개씩 함께 돌려도 좋음, 밤은 명백히 사람이 없을 것"."""

        for now in (self.WEEKDAY_NIGHT, self.FRIDAY_NIGHT):
            for setting in (3, 2, 1):
                self.config.settings.night_volume_accounts = setting
                with self.subTest(now=now, setting=setting):
                    self.assertEqual(self._run(now=now, parallel_accounts=999).parallel_accounts, setting)

    def test_every_account_still_runs(self):
        summary = self._run(parallel_accounts=3)
        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(
            sorted(outcome.account_name for outcome in summary.accounts),
            ["a", "b", "c"],
        )

    def test_recorded_value_is_what_actually_ran(self):
        """설정값을 남기면 '동시 3일 때 부하가 이랬다'고 잘못 읽는다."""

        self.config.settings.night_volume_accounts = 1
        summary = self._run(now=self.FRIDAY_NIGHT, parallel_accounts=3)
        conn = scan_store.connect(self.data_dir)
        try:
            run = scan_store.latest_run(conn)
        finally:
            conn.close()
        self.assertEqual(run["run_id"], summary.run_id)
        self.assertEqual(run["parallel_accounts"], 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
