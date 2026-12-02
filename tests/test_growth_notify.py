"""야간 상세 스캔의 급증 알림과 검색 인덱스 통합."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import admin_auth
from smvwp import config as config_module
from smvwp import detail_scan, nightly_scan, notifications, scan_store, search_index, tiers
from smvwp.config import Account
from tests import support

GB_KB = 1024 * 1024  # 1GB를 KB로


class GrowthEventTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.account = Account(name="project_a", path="/user/project_a", account_id="acct-1")
        self.now = datetime.now(timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def test_event_records_path_and_delta(self):
        event = notifications.build_growth_event(
            self.account, "/user/project_a/results", 300 * GB_KB, 100 * GB_KB, self.now
        )
        self.assertEqual(event.kind, notifications.KIND_GROWTH)
        self.assertEqual(event.details["path"], "/user/project_a/results")
        self.assertEqual(event.details["delta_kb"], 200 * GB_KB)
        self.assertIn("results", event.message)

    def test_new_path_counts_full_size_as_growth(self):
        event = notifications.build_growth_event(
            self.account, "/user/project_a/new", 150 * GB_KB, None, self.now
        )
        self.assertEqual(event.details["delta_kb"], 150 * GB_KB)
        self.assertIsNone(event.details["previous_kb"])

    def test_capacity_event_keeps_default_kind(self):
        """기존 용량 알림은 종류가 capacity로 남아야 한다 (하위 호환)."""

        from smvwp.store import SampleRecord

        sample = SampleRecord(
            account_id="acct-1", collected_at="t", ok=True, byte_pct=97.0, overall_tier=tiers.ALERT
        )
        event = notifications.build_event(self.account, sample, self.now)
        self.assertEqual(event.kind, notifications.KIND_CAPACITY)


class MaybeNotifyGrowthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.account = Account(name="project_a", path="/user/project_a", account_id="acct-1")
        self.now = datetime.now(timezone.utc)
        self.threshold = 100 * GB_KB

    def tearDown(self):
        self.tmp.cleanup()

    def _notify(self, current_kb, previous_kb, state, now=None):
        return notifications.maybe_notify_growth(
            self.data_dir,
            self.account,
            "/user/project_a/results",
            current_kb,
            previous_kb,
            state,
            min_increase_kb=self.threshold,
            cooldown_minutes=60,
            now=now or self.now,
        )

    def test_growth_above_threshold_notifies(self):
        state = {}
        result = self._notify(250 * GB_KB, 100 * GB_KB, state)
        self.assertIsNotNone(result)
        self.assertTrue(result.ok)

    def test_growth_below_threshold_is_silent(self):
        state = {}
        self.assertIsNone(self._notify(150 * GB_KB, 100 * GB_KB, state))
        self.assertEqual(state, {})

    def test_shrinking_path_is_silent(self):
        state = {}
        self.assertIsNone(self._notify(50 * GB_KB, 300 * GB_KB, state))

    def test_cooldown_suppresses_repeat_for_same_path(self):
        state = {}
        self._notify(250 * GB_KB, 100 * GB_KB, state)
        second = self._notify(
            400 * GB_KB, 100 * GB_KB, state, now=self.now + timedelta(minutes=5)
        )
        self.assertIsNone(second)

    def test_cooldown_expiry_allows_new_alert(self):
        state = {}
        self._notify(250 * GB_KB, 100 * GB_KB, state)
        later = self._notify(
            400 * GB_KB, 100 * GB_KB, state, now=self.now + timedelta(hours=2)
        )
        self.assertIsNotNone(later)

    def test_growth_state_does_not_collide_with_capacity_state(self):
        """용량 알림이 정상 복귀로 리셋될 때 급증 기록까지 지워지면 안 된다."""

        state = {}
        self._notify(250 * GB_KB, 100 * GB_KB, state)
        growth_key = notifications.growth_state_key("acct-1", "/user/project_a/results")
        self.assertIn(growth_key, state)
        self.assertNotIn("acct-1", state)

    def test_separate_paths_have_separate_cooldowns(self):
        state = {}
        self._notify(250 * GB_KB, 100 * GB_KB, state)
        other = notifications.maybe_notify_growth(
            self.data_dir,
            self.account,
            "/user/project_a/other",
            250 * GB_KB,
            100 * GB_KB,
            state,
            min_increase_kb=self.threshold,
            cooldown_minutes=60,
            now=self.now,
        )
        self.assertIsNotNone(other)


class NightlyGrowthIntegrationTests(unittest.TestCase):
    """야간 스캔 -> 급증 알림 -> 검색 인덱스 갱신까지 한 흐름."""

    def setUp(self):
        # 우선순위 접두사(nice) 탐색은 `nice -n 19 true` 를 실제로 띄우고 그
        # 결과를 모듈 전역에 캐시한다. 아래 가짜 실행기는 du/find 만 받으므로,
        # 앞선 시험이 캐시를 채워 두지 않으면(이 파일만 돌릴 때) 탐색에서 터져
        # 스캔이 통째로 실패했다. 전체를 돌리면 이름순으로 앞서는 시험이 캐시를
        # 채워 가려져 있었다. 탐색을 끄고, 캐시도 비우고 시작해 비우고 끝낸다.
        detail_scan.reset_priority_prefix()
        self.addCleanup(detail_scan.reset_priority_prefix)
        no_nice = patch.dict(os.environ, {detail_scan.DISABLE_PRIORITY_ENV: "1"})
        no_nice.start()
        self.addCleanup(no_nice.stop)

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        self.account_path = self.root / "acct"
        (self.account_path / "dir1").mkdir(parents=True)
        (self.account_path / "dir2").mkdir(parents=True)
        (self.account_path / "dir1" / "file.dat").write_text("x", encoding="utf-8")

        self.config = config_module.load_config(self.data_dir)
        # 이 시험은 `du` 출력 흉내로 오케스트레이션을 본다 - 엔진을 못박지
        # 않으면 기본값(파이썬 순회)이 실제 디렉터리를 걸어 흉내가 무의미해진다.
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_DU
        self.account = config_module.add_account(
            self.config, "project_a", str(self.account_path), data_dir=self.data_dir
        )
        self.config.settings.growth_alert_min_kb = 100 * GB_KB
        config_module.save_config(self.data_dir, self.config)

        self.top_dirs = [f"{self.account_path}/dir1", f"{self.account_path}/dir2"]

    def tearDown(self):
        self.tmp.cleanup()

    def _run_scan(self, dir1_kb):
        def runner(command, **kwargs):
            if "du" in command:
                size = dir1_kb if command[-1].endswith("dir1") else 10
                return support.completed(command, stdout=f"{size}\t{command[-1]}\n")
            if "find" in command:
                return support.completed(command)
            raise AssertionError(f"예상치 못한 명령: {command}")

        with patch("smvwp.detail_scan.subprocess.run", side_effect=runner):
            summary = nightly_scan.run_nightly_scan(
                self.data_dir,
                self.config,
                bypass_window=True,
                top_level_lister=lambda p: list(self.top_dirs),
            )
        # 스캔이 실제로 재고 끝났는지부터 본다. 실패한 스캔은 "알림이 없어야
        # 한다" 시험들을 거저 통과시킨다 - 위의 nice 문제가 그렇게 가려져 있었다.
        # 계정 상태는 체크포인트가 전부 실패해도 'done' 이라 그것만으로는 모른다.
        outcome = summary.accounts[0]
        with scan_store.session(self.data_dir) as conn:
            failed = scan_store.failed_count(conn, outcome.account_id, outcome.baseline_generation)
            measured = scan_store.measured_total_kb(
                conn, outcome.account_id, outcome.baseline_generation
            )
        self.assertEqual((outcome.baseline_status, failed), ("done", 0))
        self.assertIsNotNone(measured)
        return summary

    def _growth_events(self):
        outbox = notifications.outbox_dir(self.data_dir)
        if not outbox.exists():
            return []
        events = [json.loads(p.read_text(encoding="utf-8")) for p in outbox.glob("*.json")]
        return [e for e in events if e.get("kind") == notifications.KIND_GROWTH]

    def test_first_baseline_does_not_alert(self):
        """비교할 이전 세대가 없으면 전부 '신규'라 알림 폭탄이 된다."""

        self._run_scan(dir1_kb=500 * GB_KB)
        self.assertEqual(self._growth_events(), [])

    def test_large_growth_between_generations_alerts(self):
        self._run_scan(dir1_kb=10)
        self._run_scan(dir1_kb=500 * GB_KB)

        events = self._growth_events()
        self.assertEqual(len(events), 1)
        self.assertIn("dir1", events[0]["details"]["path"])
        self.assertGreaterEqual(events[0]["details"]["delta_kb"], 100 * GB_KB)

    def test_the_scan_leaves_the_status_file_for_the_window(self):
        """창은 스캔 DB 대신 이 파일을 읽는다 (`scan_view`) - 스캔이 끝나면 새로 써 둔다."""

        from smvwp import scan_view

        self._run_scan(dir1_kb=10)
        self.assertIsNone(scan_view.problem(self.data_dir, self.config))
        snapshot = scan_view.read(self.data_dir, self.config)
        self.assertEqual(snapshot.accounts[0].account_id, self.account.account_id)

    def test_a_daytime_scan_leaves_a_file_the_window_will_use(self):
        """낮에 손으로 연 스캔은 낮 설정(약하게)으로 돌지만 파일의 지문은 사람의 설정이어야 한다.

        예전에는 낮 설정으로 바꾼 것으로 지문을 내, 창이 '다른 계정 설정' 으로 그 파일을 버리고
        낮 스캔 내내 5초마다 NFS 위 DB 를 열었다. 시험도 06~22시에 돌리면 실패했다."""

        from smvwp import scan_view

        with patch.object(nightly_scan, "_is_daytime", return_value=True):
            self._run_scan(dir1_kb=10)
        self.assertIsNone(scan_view.problem(self.data_dir, self.config))

    def test_small_growth_does_not_alert(self):
        self._run_scan(dir1_kb=10)
        self._run_scan(dir1_kb=20)
        self.assertEqual(self._growth_events(), [])

    def test_growth_alerts_can_be_disabled(self):
        self.config.settings.growth_alert_enabled = False
        self._run_scan(dir1_kb=10)
        self._run_scan(dir1_kb=500 * GB_KB)
        self.assertEqual(self._growth_events(), [])

    def test_shelved_search_index_is_neither_built_nor_opened(self):
        """검색 색인은 보류다 - 켠 계정이어도 밤에 훑지 않고 그 DB 를 만들지도 열지도 않는다."""

        self.account.search_indexing = True
        config_module.save_config(self.data_dir, self.config)
        with patch("smvwp.search_index.session", side_effect=AssertionError("열면 안 된다")):
            summary = self._run_scan(dir1_kb=10)
        self.assertEqual(summary.accounts[0].search_status, "skipped")
        self.assertFalse(search_index.db_path(self.data_dir).exists())

    @patch.object(search_index, "SHELVED", False)
    def test_search_index_updates_only_when_enabled(self):
        summary = self._run_scan(dir1_kb=10)
        self.assertEqual(summary.accounts[0].search_status, "skipped")
        self.assertFalse(search_index.db_path(self.data_dir).exists())

        self.account.search_indexing = True
        config_module.save_config(self.data_dir, self.config)
        summary = self._run_scan(dir1_kb=10)

        self.assertEqual(summary.accounts[0].search_status, "done")
        self.assertGreater(summary.accounts[0].search_entries, 0)

        conn = search_index.connect(self.data_dir)
        try:
            hits = search_index.search(conn, self.account.account_id, "file.dat")
            self.assertEqual([h.relative_path for h in hits], ["dir1/file.dat"])
        finally:
            conn.close()

    @patch.object(search_index, "SHELVED", False)
    def test_orphan_search_index_is_pruned_on_next_scan(self):
        self.account.search_indexing = True
        config_module.save_config(self.data_dir, self.config)
        self._run_scan(dir1_kb=10)

        # 설정에 없는 계정의 인덱스를 심어 두고 다음 실행에서 정리되는지 본다.
        conn = search_index.connect(self.data_dir)
        try:
            search_index.index_account(conn, "removed-account", self.account_path)
            self.assertGreater(search_index.entry_count(conn, "removed-account"), 0)
        finally:
            conn.close()

        self._run_scan(dir1_kb=10)

        conn = search_index.connect(self.data_dir)
        try:
            self.assertEqual(search_index.entry_count(conn, "removed-account"), 0)
            self.assertGreater(search_index.entry_count(conn, self.account.account_id), 0)
        finally:
            conn.close()

    @patch.object(search_index, "SHELVED", False)
    def test_scan_still_succeeds_when_search_indexing_fails(self):
        """부가 기능 실패가 이미 저장된 기준선을 무효로 만들면 안 된다."""

        self.account.search_indexing = True
        config_module.save_config(self.data_dir, self.config)

        with patch("smvwp.search_index.index_account", side_effect=OSError("디스크 오류")):
            summary = self._run_scan(dir1_kb=10)

        self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual(summary.accounts[0].baseline_status, "done")
        self.assertEqual(summary.accounts[0].search_status, "error")


class GrowthAgainstHowLastNightWasMeasuredTests(unittest.TestCase):
    """지난밤에 그 경로의 줄이 없었다고 다 새로 생긴 것이 아니다.

    예전에는 지난밤 시간 초과로 나눠 잰 폴더, 또는 권한 오류로 못 잰 폴더가 오늘
    통째로 '새 경로'가 되어, 크기 전체(수 TB)가 증가로 잡혀 경로 급증 알림이 갔다.
    실제로는 아무것도 안 늘었다."""

    BIG = 500 * GB_KB

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.growth_alert_min_kb = 100 * GB_KB
        # 경로는 결과 표의 것과 맞으면 된다 - 디스크에 없어도 된다 (`add_account` 는
        # 경로가 있어야 받는다).
        self.account = Account(name="project_a", path="/acct", account_id="acct-1")
        self.config.accounts = [self.account]

    def tearDown(self):
        self.tmp.cleanup()

    def _notify(self):
        outcome = nightly_scan.AccountOutcome(
            account_id=self.account.account_id, account_name="project_a",
            baseline_status="done", baseline_generation=2,
        )
        return nightly_scan._notify_growth(
            self.data_dir, self.config, [outcome], datetime.now(timezone.utc)
        )

    def _whole_tonight(self, conn):
        support.scan_pass(conn, self.account.account_id, 2, ["/acct/a"], {
            "/acct/a": support.whole({
                "/acct/a/x": self.BIG, "/acct/a/y": self.BIG, "/acct/a": 2 * self.BIG + 10,
            }),
        })

    def test_a_folder_measured_in_pieces_last_night_does_not_alert(self):
        with scan_store.session(self.data_dir) as conn:
            support.scan_pass(conn, self.account.account_id, 1, ["/acct/a"], {
                "/acct/a": support.cut({"/acct/a/x": self.BIG}),
                "/acct/a/y": support.whole({"/acct/a/y": self.BIG}),
            }, subdirs={"/acct/a": ["/acct/a/x", "/acct/a/y"]})
            self._whole_tonight(conn)
        self.assertEqual(self._notify(), 0)

    def test_a_folder_that_could_not_be_measured_last_night_does_not_alert(self):
        with scan_store.session(self.data_dir) as conn:
            support.scan_pass(conn, self.account.account_id, 1, ["/acct/a"],
                              {"/acct/a": support.failed()})
            self._whole_tonight(conn)
        self.assertEqual(self._notify(), 0)

    def test_a_really_new_big_folder_alerts_once(self):
        """부모와 그 안의 자식을 따로 알리면 같은 증가가 세 번 간다 - 화면의 증가 경로
        목록과 같은 깊이(측정 단위)로 알린다."""

        with scan_store.session(self.data_dir) as conn:
            support.scan_pass(conn, self.account.account_id, 1, ["/acct/b"],
                              {"/acct/b": support.whole({"/acct/b": 10})})
            self._whole_tonight(conn)
        self.assertEqual(self._notify(), 1)


class AdminPinChangeTests(unittest.TestCase):
    def test_default_detection(self):
        self.assertTrue(admin_auth.is_using_default(""))
        self.assertFalse(admin_auth.is_using_default(admin_auth.hash_pin("1234")))

    def test_changed_pin_replaces_default(self):
        stored = admin_auth.hash_pin("9182")
        self.assertTrue(admin_auth.verify_pin("9182", stored))
        # 기본 PIN은 더 이상 통하지 않아야 한다.
        self.assertFalse(admin_auth.verify_pin(admin_auth.DEFAULT_PIN, stored))

    def test_pin_hash_persists_through_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            config = config_module.load_config(data_dir)
            config.settings.admin_pin_hash = admin_auth.hash_pin("5555")
            config_module.save_config(data_dir, config)

            reloaded = config_module.load_config(data_dir)
            self.assertTrue(admin_auth.verify_pin("5555", reloaded.settings.admin_pin_hash))
            # 평문이 설정 파일에 남지 않아야 한다.
            raw = config_module.config_file(data_dir).read_text(encoding="utf-8")
            self.assertNotIn("5555", raw)


if __name__ == "__main__":
    unittest.main()
