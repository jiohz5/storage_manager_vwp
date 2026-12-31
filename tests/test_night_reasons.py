"""현황 - 계정마다 이 밤 몇 % · 몇 밤에 한 바퀴 · 시간대별 · 결과의 까닭 (2026-12-18).

사용자: "현황에서 계정별로 색상 구분해서 몇 % 돌았는지 · 하루 만에 몇 % 돌았는지 · 이 정도면 한 번 돌 때
야간 몇 타임으로 가능한지 · 왜 끝 기록이 없는지 · 차례 전에 끝난 이유는" · "밤엔 백업 계정 안 돌고 프로젝트
계정만 돌 거란 기대 - 색인이나 다른 기능 때문인지도 확인" · "22시부터 07시까지 시간대별로 무슨 계정을 얼마나
했는지" · "상세 스캔 결과에 오류도 있었음".

- 계정 하나의 예외가 갈래(볼륨 묶음)를 끝내지 않는다 - 뒤 계정은 돈다 (예전: 모두 '차례 전에 끝남').
- 갈래 프로세스가 죽으면 그 갈래만 멈추고 남은 계정은 새 프로세스로 잇는다 (예전: 풀 하나라 모든 갈래가 같이).
- 밤은 프로젝트를 다 돈 뒤 백업 - 못 끝낸 프로젝트가 있으면 그것부터 다시 (2026-12-29 부터 평일 밤에도).
- 밤 기록이 까닭(`note`)과 시간을 어디에 썼나(걷기 · DB 넣기 · 잠김 쉼 · 이름 목록)를 남긴다.
- 현황에 계정 색 · '이 밤 +%' · '한 바퀴 N밤' · '걷기 %' · 까닭 · 시간대별 칸.
"""

from __future__ import annotations

import concurrent.futures
import errno
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from smvwp import config as config_module
from smvwp import detail_scan, feedback, lane_queue, night_story, nightly_scan, read_speed, scan_order, scan_store
from smvwp.scan_store import run_accounts as journal
from tests.test_nightly_scan import FakeCommandRunner

try:
    from smvwp.qt.QtWidgets import QApplication as _probe   # PyQt5 또는 PySide6
    HAVE_QT = _probe is not None
except ImportError:  # pragma: no cover - Qt 없는 환경
    HAVE_QT = False


def _iso(local: datetime) -> str:
    return local.astimezone(timezone.utc).isoformat()


class JournalColumnsTests(unittest.TestCase):
    """밤 기록이 까닭 · 시간 · 시간대별 양을 남긴다."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.conn.close)
        scan_store.start_run(self.conn, "r1", "cron")
        journal.plan(self.conn, "r1", [
            journal.PlanRow(name, name, position, 0, 0, "v", journal.SHARE_PROJECT, scan_order.REASON_AGE, False)
            for position, name in enumerate(("a", "b", "c"))])

    def test_end_keeps_the_reason_and_where_the_time_went(self):
        since = journal.started(self.conn, "r1", "a")
        clock = journal.Clock(items=1234, walk_seconds=60.04, save_seconds=12.0, wait_seconds=5.0)
        journal.ended(self.conn, "r1", "a", journal.FAILED, None, since,
                      note=journal.note_text(journal.NOTE_ERROR, "E-AAAAA-BBBBB-OE OperationalError: locked"),
                      clock=clock)
        journal.index_done(self.conn, "r1", "a", 7.25)
        row = {row["account_id"]: row for row in journal.rows(self.conn, "r1")}["a"]
        self.assertEqual(journal.split_note(row["note"]),
                         ("error", "E-AAAAA-BBBBB-OE OperationalError: locked"))
        self.assertEqual((row["items"], row["walk_seconds"], row["save_seconds"], row["wait_seconds"],
                          row["index_seconds"]), (1234, 60.0, 12.0, 5.0, 7.2))

    def test_a_note_goes_only_on_rows_in_that_state(self):
        journal.started(self.conn, "r1", "a")
        count = journal.set_note(self.conn, "r1", ["a", "b"], journal.NOTE_LANE_DIED,
                                 only_status=journal.RUNNING, ended_at="2026-12-18T01:00:00+00:00")
        self.assertEqual(count, 1)
        rows = {row["account_id"]: row for row in journal.rows(self.conn, "r1")}
        self.assertEqual(rows["a"]["note"], journal.NOTE_LANE_DIED)
        self.assertEqual(rows["a"]["ended_at"], "2026-12-18T01:00:00+00:00")
        self.assertIsNone(rows["b"]["note"])
        self.assertEqual(journal.statuses(self.conn, "r1"), {"a": journal.RUNNING, "b": journal.PLANNED,
                                                             "c": journal.PLANNED})

    def test_hourly_counts_finished_folders_per_hour(self):
        scan_store.seed_checkpoints(self.conn, "a", "baseline", 1, [f"/a/{n}" for n in range(5)])
        ids = [row["id"] for row in self.conn.execute(
            "SELECT id FROM scan_checkpoints WHERE account_id = 'a' ORDER BY path")]
        stamps = ["2026-12-17T13:10:00+00:00", "2026-12-17T13:50:00+00:00", "2026-12-17T14:05:00+00:00",
                  "2026-12-17T16:00:00+00:00"]
        for checkpoint_id, stamp in zip(ids, stamps):
            scan_store.mark_done(self.conn, checkpoint_id, size_kb=100)
            self.conn.execute("UPDATE scan_checkpoints SET scanned_at = ? WHERE id = ?", (stamp, checkpoint_id))
        self.conn.commit()
        self.assertEqual(journal.hourly(self.conn, "a", "2026-12-17T13:00:00+00:00", "2026-12-17T15:00:00+00:00"),
                         [("2026-12-17T13", 2, 200), ("2026-12-17T14", 1, 100)])


class _Night(unittest.TestCase):
    """한 볼륨에 계정 몇 - 밤 실행을 du 흉내로."""

    names = ("project_a", "project_b", "pd_backup")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.data_dir = root / "data"
        detail_scan.reset_priority_prefix()
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_DU
        self.config.settings.detail_scan_weekend_through = False
        self.config.settings.parallel_accounts = 1
        self.accounts = {}
        for name in self.names:
            path = root / name
            path.mkdir()
            self.accounts[name] = config_module.add_account(self.config, name, str(path), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)
        self.lister = lambda path: [f"{path}/d1", f"{path}/d2"]

    def run_night(self, at=None, **patches):
        when = at or datetime(2026, 12, 15, 23, 0)   # 화요일 밤
        with patch("smvwp.detail_scan.subprocess.run", side_effect=FakeCommandRunner()):
            return nightly_scan.run_nightly_scan(
                self.data_dir, self.config, triggered_by="cron", clock=lambda: when,
                top_level_lister=self.lister)

    def rows(self):
        with scan_store.session(self.data_dir) as conn:
            run = scan_store.latest_run(conn)
            return {row["account_name"]: row for row in journal.rows(conn, run["run_id"])}


class NightErrorTests(_Night):
    def failing(self, bad: str):
        real = nightly_scan._process_baseline

        def baseline(conn, data_dir, account, *args):
            if account.name == bad:
                raise RuntimeError("디스크가 사라짐")
            return real(conn, data_dir, account, *args)

        return patch.object(nightly_scan, "_process_baseline", side_effect=baseline)

    def test_one_accounts_error_does_not_end_its_lane(self):
        """예전에는 예외가 갈래 밖으로 나가 같은 갈래 뒤 계정이 모두 '차례 전에 끝남' 이 됐다."""

        with self.failing("project_a"):
            self.run_night()
        rows = self.rows()
        self.assertEqual(rows["project_a"]["status"], journal.FAILED)
        self.assertEqual(rows["project_b"]["status"], journal.DONE, "같은 갈래 뒤 계정도 돈다")
        code, detail = journal.split_note(rows["project_a"]["note"])
        self.assertEqual(code, journal.NOTE_ERROR)
        self.assertRegex(detail, r"^E-[0-9A-Z]{5}-")
        self.assertIn("RuntimeError: 디스크가 사라짐", detail)

        story = night_story.load(self.data_dir, guard_events=[])
        failed = {block.name: block for block in story.blocks}["project_a"]
        self.assertEqual(failed.outcome, night_story.OUT_FAILED)
        key, values = failed.why
        self.assertEqual(key, night_story.WHY_ERROR)
        self.assertTrue(values["code"].startswith("E-"))
        self.assertEqual(feedback.normalize(values["code"]), values["code"], "fb 로 바로 풀 수 있는 코드")

    def give_backup_a_location(self) -> str:
        """pd_backup 을 '데이터 백업' 으로, 담기는 위치 하나를 적는다 (2026-12-18)."""

        backup = self.accounts["pd_backup"]
        config_module.set_account_kind(self.config, backup.account_id, config_module.ACCOUNT_KIND_BACKUP)
        landing = Path(backup.path) / "landing"
        landing.mkdir(exist_ok=True)
        config_module.set_backup_roots(self.config, backup.account_id, [str(landing).replace("\\", "/")])
        config_module.save_config(self.data_dir, self.config)
        return str(landing).replace("\\", "/")

    def test_on_a_weeknight_the_backup_follows_the_projects(self):
        """2026-12-29 사용자 "평일 밤도 장비를 놀게 할 필요 없으니, 이미 프로젝트 계정 스캐닝이 끝났다면 백업 계정도
        훑어야 함". 판 .18.3 ~ .26.2 는 평일 밤에 백업을 열지 않아, 프로젝트가 새벽 한 시에 끝나도 아침까지 쉬었다."""

        # 갈래가 받은 차례로 본다 - 시작 시각은 갈래마다 제 스레드에서 적어, 함께 뜬 갈래끼리는 0.2 ms 로 뒤바뀐다
        # (CI, 2026-12-30).
        real, taken = lane_queue.LaneQueue.take, []

        def take(queue, *args, **kwargs):
            account = real(queue, *args, **kwargs)
            if account is not None:
                taken.append(account.name)
            return account

        self.give_backup_a_location()
        with patch.object(lane_queue.LaneQueue, "take", take):
            self.run_night()
        rows = self.rows()
        self.assertEqual({name: row["status"] for name, row in rows.items()},
                         {name: journal.DONE for name in self.names})
        self.assertEqual(rows["pd_backup"]["phase"], 1)
        self.assertEqual(taken, list(self.names), "갈래는 프로젝트부터")
        self.assertIsNone(rows["pd_backup"]["note"])

    def test_a_second_run_that_night_goes_on_with_the_backup(self):
        """평일 밤 두 번째 실행 (setup_cron 이 다시 띄운 것 · 끊긴 밤을 되살린 것) - 프로젝트는 이 밤에 이미 끝냈다."""

        self.give_backup_a_location()
        done = datetime(2026, 12, 15, 22, 30).astimezone(timezone.utc).isoformat()
        with scan_store.session(self.data_dir) as conn:
            for name in ("project_a", "project_b"):
                scan_store.mark_generation_completed(conn, self.accounts[name].account_id, 1, completed_at=done)
        self.run_night()
        rows = self.rows()
        self.assertEqual({name: row["status"] for name, row in rows.items()},
                         {"project_a": journal.SKIPPED, "project_b": journal.SKIPPED, "pd_backup": journal.DONE})

    def once_failing(self, bad: str, times: int):
        """`bad` 를 재다 처음 `times` 번 오류. 잰 차례를 `self.order` 에."""

        real, self.order = nightly_scan._process_baseline, []

        def baseline(conn, data_dir, account, *args):
            self.order.append(account.name)
            if account.name == bad and self.order.count(bad) <= times:
                raise RuntimeError("디스크가 사라짐")
            return real(conn, data_dir, account, *args)

        return patch.object(nightly_scan, "_process_baseline", side_effect=baseline)

    def test_a_project_that_failed_goes_first_again_and_the_backup_is_not_held(self):
        """못 끝낸 프로젝트 하나가 남은 밤을 통째로 놀리지 않는다 - 그 프로젝트를 다시 재고, 백업도 돈다. 한 번 더 잰 것도
        안 되면 프로젝트가 다 끝난 뒤 또 한 번 (`_run_lanes` 의 `last_chance`)."""

        for at in (None, self.SATURDAY_NIGHT):
            with self.subTest(at=at):
                self.tearDown()
                self.doCleanups()
                self.setUp()
                self.weekend()
                with self.once_failing("project_a", 2):
                    summary = self.run_night(at=at)
                self.assertEqual(sorted(self.order), ["pd_backup"] + ["project_a"] * 3 + ["project_b"])
                self.assertEqual({name: row["status"] for name, row in self.rows().items()},
                                 {name: journal.DONE for name in self.names})
                self.assertEqual(sorted((o.account_name, o.baseline_status) for o in summary.accounts),
                                 sorted((name, "done") for name in self.names), "한 계정에 결과 하나")
                self.assertEqual(summary.status, nightly_scan.STATUS_COMPLETED)

    def test_a_project_that_never_works_is_told_and_the_backup_still_runs(self):
        self.give_backup_a_location()
        with self.once_failing("project_a", 99):
            summary = self.run_night()
        rows = self.rows()
        self.assertEqual({name: row["status"] for name, row in rows.items()},
                         {"project_a": journal.FAILED, "project_b": journal.DONE, "pd_backup": journal.DONE})
        self.assertEqual(sorted((o.account_name, o.baseline_status) for o in summary.accounts),
                         [("pd_backup", "done"), ("project_a", "error"), ("project_b", "done")])

    # 주말 · 공휴일 한 구간 (금 22시 ~ 월 아침) - 토요일 밤에 돈다.
    SATURDAY_NIGHT = datetime(2026, 12, 19, 23, 0)

    def weekend(self):
        self.config.settings.detail_scan_weekend_through = True
        self.give_backup_a_location()

    def test_on_a_weekend_the_backup_runs_once_every_project_finished(self):
        """2026-12-20 사용자 "금 22시부터 월 06시를 한 구간으로 잡고 프로젝트 계정이 스캐닝이 끝나면 백업 계정을
        확인". 판 .18.3 ~ .19.1 은 주말에도 백업을 열지 않았다."""

        self.weekend()
        self.run_night(at=self.SATURDAY_NIGHT)
        rows = self.rows()
        self.assertEqual({name: row["status"] for name, row in rows.items()},
                         {name: journal.DONE for name in self.names})
        self.assertEqual(rows["pd_backup"]["phase"], 1, "프로젝트 뒤에")

    def test_on_a_weekend_a_later_run_opens_the_backup_once_the_projects_are_done(self):
        """같은 구간 뒤 실행 (토요일 22시 cron · setup_cron 이 다시 띄움) - 프로젝트는 이 구간에 이미 끝냈다."""

        self.weekend()
        friday = datetime(2026, 12, 18, 23, 30).astimezone(timezone.utc).isoformat()
        with scan_store.session(self.data_dir) as conn:
            for name in ("project_a", "project_b"):
                scan_store.mark_generation_completed(conn, self.accounts[name].account_id, 1, completed_at=friday)
        self.run_night(at=self.SATURDAY_NIGHT)
        rows = self.rows()
        self.assertEqual(rows["project_a"]["status"], journal.SKIPPED)
        self.assertEqual(rows["pd_backup"]["status"], journal.DONE)

    def test_with_the_daytime_scan_off_backups_run_after_the_projects(self):
        """낮 스캔을 꺼도 같다 - 프로젝트 뒤에."""

        self.give_backup_a_location()
        self.config.settings.daytime_scan = False
        self.run_night()
        rows = self.rows()
        self.assertEqual({name: row["status"] for name, row in rows.items()},
                         {name: journal.DONE for name in self.names})

    def test_a_backup_without_a_location_is_not_scanned_and_says_why(self):
        """사용자 "계정 전체가 아니라 계정 설정에 담기는 위치를 줄 거야" - 없으면 재지 않고 까닭을 남긴다."""

        self.config.settings.daytime_scan = False   # 밤에 백업이 돌 수 있을 때도
        self.run_night()
        rows = self.rows()
        self.assertEqual(rows["pd_backup"]["status"], journal.SKIPPED)
        self.assertEqual(journal.split_note(rows["pd_backup"]["note"])[0], journal.NOTE_NO_ROOTS)
        story = night_story.load(self.data_dir, guard_events=[])
        backup = {block.name: block for block in story.blocks}["pd_backup"]
        self.assertEqual(backup.why, (night_story.WHY_NO_ROOTS, {}))
        with scan_store.session(self.data_dir) as conn:
            state = scan_store.get_account_state(conn, self.accounts["pd_backup"].account_id)
        self.assertIsNone(state.last_completed_generation, "한 번도 재지 않았다")

    def test_each_account_says_where_its_time_went(self):
        """걷기 · DB 넣기 · 잠김 쉼 · 이름 목록 - 부하 시험보다 느리면 어디서 잃는지."""

        self.run_night()
        row = self.rows()["project_a"]
        for column in ("walk_seconds", "save_seconds", "wait_seconds", "items"):
            self.assertIsNotNone(row[column], column)
        self.assertGreaterEqual(row["walk_seconds"], 0.0)
        self.assertIsNone(detail_scan.take_clock(self.accounts["project_a"].account_id), "끝에 꺼내 비운다")

    def test_a_checkpoint_that_cannot_be_saved_leaves_its_reason(self):
        real = detail_scan.process_one_checkpoint

        def save(conn, checkpoint, *args, **kwargs):
            if "project_b" in checkpoint["path"]:
                raise detail_scan.sqlite_db.sqlite3.OperationalError("database is locked")
            return real(conn, checkpoint, *args, **kwargs)

        with patch.object(nightly_scan.detail_scan, "process_one_checkpoint", side_effect=save):
            self.run_night()
        row = self.rows()["project_b"]
        self.assertEqual(row["status"], journal.FAILED)
        code, detail = journal.split_note(row["note"])
        self.assertEqual(code, journal.NOTE_CHECKPOINT)
        self.assertIn("database is locked", detail)
        self.assertIn("project_b", detail, "어느 폴더에서")


class _Pool:
    """프로세스 풀 흉내 - 계정마다 따로 만들어지는지 세고, `bad` 계정은 `deaths` 번 죽인다."""

    made = []
    bad = ""
    deaths = 1
    data_dir = None

    def __init__(self, max_workers=None, mp_context=None, initializer=None, initargs=()):
        _Pool.made.append(self)
        self.max_workers = max_workers

    def submit(self, fn, job):
        future = concurrent.futures.Future()
        if _Pool.bad == job.account.name and _Pool.deaths > 0:
            _Pool.deaths -= 1
            # 자식이 그 계정을 시작하고 죽었다
            with scan_store.session(_Pool.data_dir) as conn:
                journal.started(conn, job.run_id, job.account.account_id, lane=job.lane)
            future.set_exception(concurrent.futures.process.BrokenProcessPool("자식이 갑자기 끝남"))
            return future
        future.set_result(fn(job))
        return future

    def shutdown(self, wait=True, cancel_futures=False):
        pass


class LaneDiedTests(unittest.TestCase):
    """갈래 하나의 프로세스가 죽어도 - 다른 갈래는 그대로, 죽은 계정은 새 프로세스로 한 번 더."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.data_dir = root / "data"
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_PYTHON
        for name in ("a1", "a2", "b1"):
            path = root / name
            (path / "d").mkdir(parents=True)
            (path / "d" / "f.bin").write_bytes(b"x" * 9000)
            config_module.add_account(self.config, name, str(path), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)
        self.by_name = {account.name: account for account in self.config.accounts}
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "r1", "cron")
            journal.plan(conn, "r1", [
                journal.PlanRow(account.account_id, account.name, position, 0, journal.LANE_OPEN, "v",
                                journal.SHARE_PROJECT, scan_order.REASON_AGE, False)
                for position, account in enumerate(self.by_name[name] for name in ("a1", "a2", "b1"))])
        _Pool.made, _Pool.data_dir = [], self.data_dir

    def run_lanes(self, bad: str, deaths: int = 1, pool=_Pool):
        _Pool.bad, _Pool.deaths = bad, deaths
        outcomes = []
        with patch.object(concurrent.futures, "ProcessPoolExecutor", pool), \
                patch.object(nightly_scan, "_child_logging"), \
                patch.object(nightly_scan.os, "getppid", side_effect=nightly_scan.os.getpid), \
                patch.object(nightly_scan.scan_lock, "read_lock",
                             return_value=type("L", (), {"run_id": "r1"})()):
            status = nightly_scan._run_accounts_in_processes(
                self.data_dir, list(self.config.accounts), self.config.settings, "r1", None, lambda: False,
                outcomes, nightly_scan._ActiveCounter(), 2, 3)
        with scan_store.session(self.data_dir) as conn:
            rows = {row["account_name"]: row for row in journal.rows(conn, "r1")}
        return status, outcomes, rows

    def test_each_account_has_its_own_pool_and_says_which_lane_took_it(self):
        """예전에는 풀 하나 - 자식 하나가 죽으면 풀이 깨져 다른 갈래의 자식까지 거뒀다."""

        status, outcomes, rows = self.run_lanes(bad="")
        self.assertEqual(status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual([pool.max_workers for pool in _Pool.made], [1, 1, 1])
        self.assertEqual(sorted(outcome.account_name for outcome in outcomes), ["a1", "a2", "b1"])
        self.assertLessEqual({row["lane"] for row in rows.values()}, {0, 1}, "집어 간 갈래를 적는다")

    def test_an_account_whose_lane_died_is_measured_once_more_at_the_end(self):
        """2026-12-23 사용자 "멈추고 냅두면 그대로 전체 누락이잖아" - 한 번 죽은 것으로 그 밤을 버리지 않는다."""

        status, outcomes, rows = self.run_lanes(bad="a1")
        self.assertEqual(status, nightly_scan.STATUS_COMPLETED)
        self.assertEqual([outcome.account_name for outcome in outcomes], ["a2", "b1", "a1"])
        self.assertEqual((rows["a1"]["status"], rows["a1"]["note"]), (journal.DONE, None))

    def test_a_lane_that_keeps_dying_notes_why_and_the_others_carry_on(self):
        status, outcomes, rows = self.run_lanes(bad="a1", deaths=9)
        self.assertEqual(sorted(outcome.account_name for outcome in outcomes), ["a2", "b1"])
        self.assertEqual(status, nightly_scan.STATUS_PAUSED, "a1 은 끝을 못 냈다")
        code, detail = journal.split_note(rows["a1"]["note"])
        self.assertEqual(code, journal.NOTE_LANE_DIED)
        self.assertIn("BrokenProcessPool", detail)
        self.assertIsNotNone(rows["a1"]["ended_at"])
        self.assertEqual(rows["a2"]["status"], journal.DONE)

        story = night_story.load(self.data_dir, guard_events=[])
        dead = {block.name: block for block in story.blocks}["a1"]
        self.assertEqual(dead.why[0], night_story.WHY_DIED_HERE)

    def test_an_account_whose_process_could_not_even_start_says_why(self):
        """메모리가 모자라 띄우지도 못했다 - 줄이 '아직' 인 채라 화면이 '시간이 끝나 못 왔다' 고 했다."""

        class Refusing(_Pool):
            def submit(self, fn, job):
                if job.account.name == "a1":
                    raise OSError(errno.ENOMEM, "Cannot allocate memory")
                return super().submit(fn, job)

        _status, outcomes, rows = self.run_lanes(bad="", pool=Refusing)
        self.assertEqual(sorted(outcome.account_name for outcome in outcomes), ["a2", "b1"])
        code, detail = journal.split_note(rows["a1"]["note"])
        self.assertEqual((rows["a1"]["status"], code), (journal.PLANNED, journal.NOTE_LANE_DIED))
        self.assertIn("Cannot allocate memory", detail)


class StoryReasonTests(unittest.TestCase):
    """까닭 · 시간대별 · 빠르기 · 한 바퀴 어림 (화면 없이)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        self.at = datetime(2026, 12, 15, 22, 0)

    def add_run(self, status="completed", hours=9, rows=()):
        hour = timedelta(hours=1)
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "r1", "cron")
            conn.execute("UPDATE scan_runs SET started_at = ?, ended_at = ?, status = ?, mode = 'night', "
                         "parallel_accounts = 1 WHERE run_id = 'r1'",
                         (_iso(self.at), _iso(self.at + hours * hour), status))
            plan = [journal.PlanRow(name, name, position, phase, 0, "v",
                                    journal.SHARE_BACKUP if phase else journal.SHARE_PROJECT,
                                    scan_order.REASON_AGE, bool(phase))
                    for position, (name, phase, *_rest) in enumerate(rows)]
            journal.plan(conn, "r1", plan)
            for name, _phase, start, end, state, note in rows:
                conn.execute("UPDATE scan_run_accounts SET started_at = ?, ended_at = ?, status = ?, note = ? "
                             "WHERE run_id = 'r1' AND account_id = ?",
                             (_iso(self.at + start * hour) if start is not None else None,
                              _iso(self.at + end * hour) if end is not None else None, state, note, name))
            conn.commit()

    def blocks(self):
        return {block.name: block for block in night_story.load(self.data_dir, guard_events=[]).blocks}

    def test_a_backup_that_waited_behind_other_backups_is_not_blamed_on_the_projects(self):
        """백업 차례가 열렸는데 갈래를 못 받은 것 - 프로젝트가 밤을 다 쓴 것이 아니다."""

        def told(first_backup_started):
            story = night_story.Story(run_id="r", mode="night", status="paused", started=datetime(2026, 12, 29, 22, 0),
                                      ended=datetime(2026, 12, 30, 6, 0), parallel=1)
            for name, phase, start, end, status in (
                    ("p", 0, datetime(2026, 12, 29, 22, 0), datetime(2026, 12, 29, 23, 0), night_story.OUT_DONE),
                    ("b1", 1, first_backup_started, datetime(2026, 12, 30, 6, 0), night_story.OUT_CARRY),
                    ("b2", 1, None, None, night_story.OUT_NOT_REACHED)):
                story.blocks.append(night_story.Block(
                    account_id=name, name=name, share="project" if phase == 0 else "backup", reason=scan_order.REASON_AGE,
                    deferred=phase == 1, phase=phase, lane=journal.LANE_OPEN, volume="v", status="", started=start,
                    ended=end if start else None, outcome=status if start or name == "b2" else night_story.OUT_NOT_REACHED))
            night_story.explain(story)
            return story.blocks[-1].why

        self.assertEqual(told(datetime(2026, 12, 29, 23, 0)),
                         (night_story.WHY_WINDOW, {"end": "06:00", "ahead": "b1 7h00m"}))
        self.assertEqual(told(None), (night_story.WHY_AFTER_PROJECTS, {"end": "06:00"}))

    def test_not_reached_says_who_used_the_window(self):
        self.add_run(rows=[("p1", 0, 0, 5, journal.DONE, None), ("p2", 0, 5, 9, journal.INTERRUPTED, None),
                           ("p3", 0, None, None, journal.PLANNED, None)])
        key, values = self.blocks()["p3"].why
        self.assertEqual(key, night_story.WHY_WINDOW)
        self.assertEqual(values["ahead"], "p1 5h00m · p2 4h00m")

    def test_cut_without_an_end_says_so(self):
        self.add_run(rows=[("p1", 0, 0, 3, journal.RUNNING, journal.NOTE_NO_END),
                           ("p2", 0, 0, None, journal.RUNNING, None)])
        blocks = self.blocks()
        self.assertEqual(blocks["p1"].why[0], night_story.WHY_NO_END)
        self.assertEqual(blocks["p2"].why[0], night_story.WHY_KILLED)

    def test_not_reached_after_a_lane_died_names_the_account(self):
        self.add_run(rows=[("p1", 0, 0, 2, journal.RUNNING, journal.note_text(journal.NOTE_LANE_DIED, "exit -9")),
                           ("p2", 0, None, None, journal.PLANNED, None)])
        self.assertEqual(self.blocks()["p2"].why, (night_story.WHY_LANE_DIED, {"name": "p1", "at": "00:00"}))

    def test_hours_come_from_the_folders_measured_even_without_an_end(self):
        self.add_run(rows=[("p1", 0, 0, None, journal.RUNNING, None)])
        with scan_store.session(self.data_dir) as conn:
            scan_store.seed_checkpoints(conn, "p1", "baseline", 1, [f"/p1/{n}" for n in range(3)])
            for n, row in enumerate(conn.execute("SELECT id FROM scan_checkpoints ORDER BY path").fetchall()):
                scan_store.mark_done(conn, row["id"], size_kb=1024)
                stamp = self.at + timedelta(minutes=30 + 60 * (n // 2))
                conn.execute("UPDATE scan_checkpoints SET scanned_at = ? WHERE id = ?", (_iso(stamp), row["id"]))
            conn.commit()
        block = self.blocks()["p1"]
        self.assertEqual(block.hours, [(self.at, 2, 2048), (self.at + timedelta(hours=1), 1, 1024)])
        self.assertEqual(block.done_dirs, 3, "끝 기록이 없어도 잰 폴더를 센다")
        self.assertEqual((block.tonight_dirs, block.tonight_kb), (3, 3072))

    def test_nights_per_pass_come_from_the_time_the_last_pass_took(self):
        """예전에는 이 밤에 잰 폴더 수의 빠르기로 냈다 - 작은 폴더만 잰 밤이면 하룻밤, 큰 폴더 몇 개면 일흔 밤."""

        block = night_story.Block("p", "p", "project", "age", False, 0, 0, "v", journal.DONE,
                                  self.at, self.at + timedelta(hours=2), outcome=night_story.OUT_CARRY)
        block.hours = [(self.at, 3, 0), (self.at + timedelta(hours=1), 2, 0)]
        hour = 3600.0
        pace = night_story.pace(block, total=400, done=380, night_hours=8, full_seconds=20 * hour,
                                left_seconds=9 * hour, share=0.55)
        self.assertEqual((pace.nights_per_pass, pace.nights_left, pace.tonight), (3, 2, 5))
        self.assertAlmostEqual(pace.tonight_fraction, 0.1)
        self.assertAlmostEqual(pace.share, 0.55)
        # 끝낸 바퀴가 없으면 밤 수는 모르고, 진행은 폴더 수로
        unknown = night_story.pace(block, total=400, done=100, night_hours=8)
        self.assertEqual((unknown.nights_per_pass, unknown.nights_left, unknown.share), (None, None, 0.25))

    def test_time_split_shows_walk_db_wait_index_other(self):
        block = night_story.Block("p", "p", "project", "age", False, 0, 0, "v", journal.DONE,
                                  self.at, self.at + timedelta(seconds=100), outcome=night_story.OUT_DONE)
        block.items, block.walk_seconds, block.save_seconds, block.wait_seconds = 6000, 60.0, 30.0, 10.0
        block.index_seconds = 5.0
        self.assertEqual(dict(block.time_split()), {"walk": 60.0, "held": 0.0, "save": 20.0, "wait": 10.0, "index": 5.0,
                                                    "other": 10.0})
        block.held_seconds = 7.0           # 안전장치로 선 동안은 읽은 시간이 아니다 (2026-12-31)
        self.assertEqual((dict(block.time_split())["held"], dict(block.time_split())["other"]), (7.0, 3.0))

    def test_colors_follow_the_account_in_start_order(self):
        self.add_run(rows=[("p1", 0, 1, 2, journal.DONE, None), ("p2", 0, 0, 1, journal.DONE, None),
                           ("p3", 0, None, None, journal.PLANNED, None)])
        story = night_story.load(self.data_dir, guard_events=[])
        self.assertEqual(night_story.colors(story, ("#1", "#2"), "#0"), {"p2": "#1", "p1": "#2", "p3": "#0"})

    def test_the_hour_axis_runs_from_the_start_to_the_morning(self):
        self.add_run(status="running", rows=[("p1", 0, 0, None, journal.RUNNING, None)])
        story = night_story.load(self.data_dir, guard_events=[])
        story.now = self.at + timedelta(hours=2, minutes=30)
        axis = story.hour_axis(end_hour=7)
        self.assertEqual((axis[0], axis[-1], len(axis)),
                         (self.at, self.at + timedelta(hours=8), 9), "22시부터 06시 칸까지 (07시에 끝)")


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class OverviewHoursTests(unittest.TestCase):
    """현황 - 계정 색 · 이 밤 +% · 한 바퀴 N밤 · 걷기 % · 까닭 · 시간대별 칸."""

    def setUp(self):
        from tests.test_gui_smoke import _app
        from tests.test_overview_cards import _overview, _Settings
        from smvwp import i18n
        from smvwp.gui.overview_page import OverviewPage

        _app()
        i18n.set_language("ko")
        self.page = OverviewPage()
        self.page.resize(1400, 1000)
        self.page.show_overview(_overview(), _Settings())

    def tearDown(self):
        self.page.deleteLater()

    def story(self):
        start = datetime(2026, 12, 2, 22, 0)
        hour = timedelta(hours=1)

        def block(account_id, outcome, started, ended, hours, why=("", {}), note=""):
            made = night_story.Block(account_id=account_id, name=f"acct{account_id[1:]}", share="project",
                                     reason="age", deferred=False, phase=0, lane=0, volume="v", status="",
                                     started=started, ended=ended, outcome=outcome, why=why, note=note)
            made.hours = hours
            made.done_dirs = made.tonight_dirs if hours else None
            return made

        a4 = block("a4", night_story.OUT_RUNNING, start, None,
                   [(start, 10, 1024 ** 2), (start + hour, 20, 2 * 1024 ** 2)])
        a5 = block("a5", night_story.OUT_FAILED, start + hour, start + 2 * hour, [(start + hour, 5, 1024)],
                   why=(night_story.WHY_ERROR, {"code": "E-ABCDE-FGHJK-OE", "text": "OperationalError: locked"}))
        # 한 시간 가운데 읽기 20분 · DB 넣기 15분 (그 가운데 잠김 쉼 10분) · 이름 목록 0 · 그 밖 25분
        a5.items, a5.walk_seconds, a5.save_seconds, a5.wait_seconds, a5.index_seconds = 3600, 1200.0, 900.0, 600.0, 0
        a4.hour_files = [(start, 1_200_000, 1024 ** 2), (start + hour, 62_400_000, 2 * 1024 ** 2)]
        a5.hour_files = [(start + hour, 3000, 1024)]
        a4.speed = read_speed.Speed(
            files=63_600_000, folders=2_000_000, kept=0, measured=63_600_000, seconds=3600.0, level="7x16",
            level_share=1.0, top="7x16", strengths={"3x16": 3600.0}, together=3.0, expected=20_000.0, ratio=0.93,
            tested="2026-12-01T13:00:00+00:00", test_host="vwp01", so_far=True)
        a5.speed = read_speed.Speed(
            files=3000, folders=600, kept=0, measured=3000, seconds=1200.0, level="4x16", level_share=1.0, top="7x16",
            strengths={"2x16": 1200.0}, together=2.0, expected=22_000.0, ratio=0.34,
            tested="2026-12-01T13:00:00+00:00", test_host="vwp01")
        a7 = block("a7", night_story.OUT_NOT_REACHED, None, None, [],
                   note=journal.NOTE_PROJECTS_FIRST, why=(night_story.WHY_PROJECTS_FIRST, {"names": "acct5"}))
        return night_story.Story(run_id="r1", mode=night_story.MODE_NIGHT, status="running", started=start,
                                 ended=None, parallel=1, now=start + 2 * hour + timedelta(minutes=30),
                                 blocks=[a4, a5, a7])

    def texts(self, row, column):
        from smvwp.gui.overview_page import Chip, QLabel

        widget = self.page.night_table.cellWidget(row, column)
        if widget is None:
            item = self.page.night_table.item(row, column)
            return [item.text()] if item is not None else []
        return [label.text() for label in widget.findChildren(QLabel) if not isinstance(label, Chip)] + \
            [chip.text() for chip in widget.findChildren(Chip)]

    def chip(self, row, column):
        from smvwp.gui.overview_page import Chip

        return self.page.night_table.cellWidget(row, column).findChildren(Chip)[0]

    def test_the_night_table_shows_tonights_share_nights_and_why(self):
        from smvwp.gui import overview_page as module, theme
        from smvwp.gui.overview_widgets import PassBar

        self.page.show_night(self.story())
        table = self.page.night_table
        names = [table.item(row, module.N_ACCOUNT).text() for row in range(3)]
        self.assertEqual(names, ["acct4", "acct5", "acct7"])
        color = table.item(0, module.N_ACCOUNT).data(module.Qt.DecorationRole)
        self.assertEqual(color.name(), theme.ACCOUNT_COLORS[0], "계정 색 - 시작한 차례로")
        self.assertEqual(table.item(1, module.N_ACCOUNT).data(module.Qt.DecorationRole).name(),
                         theme.ACCOUNT_COLORS[1])
        bar = table.cellWidget(0, module.N_PASS)
        self.assertIsInstance(bar, PassBar)
        self.assertEqual(bar.text, "40% · 지금까지 +20%", "한 바퀴 12시간 30분 가운데 2시간 30분 - 폴더 수(30%)가 아니라 시간으로")
        # 한 바퀴 12시간 30분은 밤 8시간으로 2밤, 남은 7시간 30분은 1밤
        self.assertEqual(self.texts(0, module.N_NIGHTS), ["남은 1밤", "2밤"])
        self.assertIn("실제로 든 시간 12시간 30분", table.cellWidget(0, module.N_NIGHTS).toolTip())
        # 한 시간 돌았는데 읽은 것은 20분 - 나머지가 무엇이었나는 툴팁에
        self.assertEqual(self.texts(1, module.N_SPAN), ["23:00 → 00:00", "1시간 0분", "읽기 33%"])
        tip = table.cellWidget(1, module.N_SPAN).toolTip()
        for word in ("읽기 20분 (33%)", "DB 넣기 5분 (8%)", "DB 잠김 쉼 10분 (17%)", "그 밖 25분 (42%)"):
            self.assertIn(word, tip)
        self.assertNotIn("이름 목록", tip, "쓰지 않은 것은 빼고")
        self.assertEqual(self.texts(1, module.N_RESULT), ["E-ABCDE-FGHJK-OE", "오류"])
        self.assertIn("OperationalError: locked", table.cellWidget(1, module.N_RESULT).toolTip())
        # 옛 판의 밤 - 규칙이 열지 않은 백업은 시간이 모자란 것이 아니다 (2026-12-29 사용자 "차례 전에 끝났다고 하는데
        # 막상 프로젝트 계정들은 이미 다 돌고 난 뒤였음")
        self.assertEqual(self.texts(2, module.N_RESULT), ["옛 규칙 · 프로젝트 먼저", "그 밤엔 열지 않음"])
        self.assertIn("acct5", table.cellWidget(2, module.N_RESULT).toolTip())
        self.assertEqual(self.texts(2, module.N_NIGHTS), ["-"])

    def test_the_night_table_shows_files_per_minute_at_which_strength_and_against_what_was_expected(self):
        """2026-12-31 사용자 "파일이 몇 개고 분당 몇 개의 파일을 현재 어느 세기로 그 정도 속도가 나오는지, 기대되는 속도로
        읽었는지도 볼 수 있겠네"."""

        from smvwp.gui import overview_page as module, theme
        from smvwp.gui.overview_widgets import FitBar

        self.page.show_night(self.story())
        table = self.page.night_table
        self.assertEqual(self.texts(0, module.N_FILES), ["6,360만", "잰 폴더 30"])
        self.assertIn("63,600,000", table.cellWidget(0, module.N_FILES).toolTip())
        self.assertEqual(self.texts(0, module.N_SPEED), ["분당 106만개", "기대만큼 93%"])
        self.assertEqual(self.texts(0, module.N_LEVEL), ["3개 함께", "7x16"])
        self.assertIn("분당 114만개", table.cellWidget(0, module.N_SPEED).toolTip(), "기대한 것")
        self.assertIn("아직 재는 중", table.cellWidget(0, module.N_SPEED).toolTip())
        # 안전장치가 낮춘 세기로 돌았고, 그 세기에서 기대한 것보다도 한참 느렸다
        self.assertEqual(self.texts(1, module.N_SPEED), ["분당 150개", "많이 느림 34%"])
        self.assertEqual(self.texts(1, module.N_LEVEL), ["7x16 에서 낮춤", "4x16"])
        self.assertEqual(self.chip(1, module.N_LEVEL).kind, "tier_warn")
        self.assertEqual(self.chip(1, module.N_SPEED).kind, "tier_alert")
        # 기대한 빠르기가 금, 읽은 빠르기가 막대
        [bar] = table.cellWidget(1, module.N_SPEED).findChildren(FitBar)
        self.assertEqual([round(part, 2) for part, _color in bar.parts], [0.34])
        self.assertNotEqual(bar.parts[0][1], table.cellWidget(0, module.N_SPEED).findChildren(FitBar)[0].parts[0][1])
        self.assertLess(theme.CELL_WIDGET_PAD, bar.marker_x())
        # 시작하지 않은 계정
        for column in (module.N_FILES, module.N_SPEED, module.N_LEVEL):
            self.assertEqual(self.texts(2, column), ["-"])

    def test_no_test_to_compare_with_is_said_and_no_bar_is_drawn(self):
        from smvwp.gui import overview_page as module
        from smvwp.gui.overview_widgets import FitBar

        story = self.story()
        speed = story.blocks[0].speed
        speed.ratio, speed.expected, speed.note = None, None, read_speed.NO_TEST
        self.page.show_night(story)
        self.assertEqual(self.texts(0, module.N_SPEED), ["분당 106만개", "견줄 시험 없음"])
        cell = self.page.night_table.cellWidget(0, module.N_SPEED)
        self.assertEqual(cell.findChildren(FitBar), [])
        self.assertIn("부하 시험", cell.toolTip())

    def backup_story(self, kept=183_360_000, hour_kept=(181_360_000, 2_000_000, 0)):
        """프로젝트 하나와 백업 하나 - 백업은 1.9억 가운데 바뀐 폴더의 파일만 읽었다."""

        story = self.story()
        a4, a5 = story.blocks[:2]
        hour = timedelta(hours=1)
        a5.share, a5.outcome, a5.why, a5.done_dirs = "backup", night_story.OUT_DONE, ("", {}), 12
        a5.started, a5.ended = a4.started, a4.started + timedelta(hours=2, minutes=20)
        a5.hours = [(a4.started + n * hour, 4, 1024 ** 3) for n in range(3)]
        a5.hour_files = [(a4.started, 183_000_000, 1024 ** 3), (a4.started + hour, 2_000_000, 1024 ** 3),
                         (a4.started + 2 * hour, 0, 1024 ** 3)]
        a5.hour_kept = [(a4.started + n * hour, count) for n, count in enumerate(hour_kept)]
        a5.speed = read_speed.Speed(
            files=185_000_000, folders=None if kept is None else 10_500_000, kept=kept, measured=185_000_000,
            seconds=2220.0, level="7x16", level_share=1.0, top="7x16", strengths={"2x16": 2220.0}, together=2.0,
            note=read_speed.KEPT, rough=kept is None)
        return story

    def test_a_backup_row_tells_what_was_read_not_what_was_counted(self):
        """2026-12-31 사용자 "백업 계정은 바뀐 폴더만 잰 건데 분당 파일 기대 대비는 이게 맞나 싶음, 지나치게 높음" -
        읽지도 않은 1.8억 개까지 시간으로 나눠 '분당 1,260만개' 라 했다."""

        from smvwp.gui import overview_page as module

        self.page.show_night(self.backup_story())
        table = self.page.night_table
        self.assertEqual(self.texts(1, module.N_FILES), ["164만", "전체 1.9억"])
        self.assertIn("1,640,000", table.cellWidget(1, module.N_FILES).toolTip())
        self.assertIn("185,000,000", table.cellWidget(1, module.N_FILES).toolTip())
        self.assertIn("폴더 12", table.cellWidget(1, module.N_FILES).toolTip())
        self.assertEqual(self.texts(1, module.N_SPEED), ["분당 폴더 28만개", "바뀐 폴더만"])
        self.assertIn("바뀌었는지 확인", table.cellWidget(1, module.N_SPEED).toolTip())
        self.assertEqual(self.texts(0, module.N_SPEED), ["분당 106만개", "기대만큼 93%"], "프로젝트는 그대로")

    def test_a_backup_of_an_older_version_does_not_make_up_a_speed(self):
        from smvwp.gui import overview_page as module

        self.page.show_night(self.backup_story(kept=None, hour_kept=(None, None, None)))
        table = self.page.night_table
        self.assertEqual(self.texts(1, module.N_FILES), ["1.9억", "전체 · 읽은 수 모름"])
        self.assertEqual(self.texts(1, module.N_SPEED), ["-", "바뀐 폴더만"])
        self.assertIn("모릅니다", table.cellWidget(1, module.N_SPEED).toolTip())
        grid = self.page.hours_grid
        self.assertEqual(grid.rows[1].cells[0], (None, 1024 ** 3))
        self.assertEqual(grid.cell_texts(1, 0), ("", "1.0TB"), "크기만")
        self.assertEqual(grid.rows[1].total, "읽은 수 모름")
        self.assertIn("모릅니다", grid.tips[(1, 0)])
        self.assertEqual(grid.sums[0], (1_200_000, 1024 ** 2 + 1024 ** 3), "모르는 것은 세지 않는다")
        self.assertFalse(grid.grab().isNull())

    def test_a_backup_in_the_hour_card(self):
        """칸은 그 시간에 읽은 것 - 센 것이 아니다. 하나도 안 바뀌었으면 '그대로'."""

        self.page.show_night(self.backup_story(hour_kept=(181_360_000, 2_000_000, 0)))
        grid = self.page.hours_grid
        self.assertEqual(grid.rows[1].cells, {0: (1_640_000, 1024 ** 3), 1: (0, 1024 ** 3), 2: (0, 1024 ** 3)})
        self.assertEqual([grid.cell_texts(1, column) for column in range(4)],
                         [("164만", "1.0TB"), ("그대로", "1.0TB"), ("그대로", "1.0TB"), ("", "")])
        self.assertEqual(grid.rows[1].total, "파일 164만")
        self.assertEqual(grid.sums[0], (1_200_000 + 1_640_000, 1024 ** 2 + 1024 ** 3))
        self.assertIn("파일 164만개 읽음 · 전체 1.8억개", grid.tips[(1, 0)])
        self.assertNotIn("분당", grid.tips[(1, 0)])
        self.assertIn("다시 읽은 파일 없음", grid.tips[(1, 1)])
        self.assertIn("재지 않음", grid.tips[(1, 4)])
        self.assertFalse(grid.grab().isNull())
        self.page.show_night(self.backup_story(kept=185_000_000, hour_kept=(183_000_000, 2_000_000, 0)))
        self.assertEqual(self.page.hours_grid.rows[1].total, "그대로", "하나도 안 바뀐 밤 - '파일 0' 은 못 잰 것으로 읽힌다")
        self.assertIn("이 실행에서 그대로 (전체 1.9억)", self.page.hours_grid.rows[1].tip)
        self.assertNotIn("전체", self.page.hours_grid.rows[0].tip, "프로젝트는 다 읽는다")

    def test_a_narrow_window_moves_the_table_sideways_and_clips_nothing(self):
        """좁은 창에서 결과 알약이 잘렸다 - 마지막 열이 남는 폭이 모자라도 거기까지 줄었다."""

        from smvwp.gui import overview_page as module

        table = self.page.night_table
        for width in (1700, 960):
            self.page.resize(width, 900)
            self.page.show_night(self.story())
            self.page.show()
            for _ in range(5):
                _probe.processEvents()
            bar = table.horizontalScrollBar()
            with self.subTest(width=width):
                for row in range(table.rowCount()):
                    chip = self.chip(row, module.N_RESULT)
                    self.assertGreaterEqual(chip.width(), chip.sizeHint().width())
                self.assertEqual(bar.maximum() > 0, width == 960)
                last = table.visualRect(table.model().index(table.rowCount() - 1, 0))
                self.assertLessEqual(last.bottom(), table.viewport().height(), "가로 막대가 마지막 줄을 가리지 않는다")

    def test_the_hour_card_has_a_row_per_account_and_a_cell_per_hour(self):
        from smvwp.gui import theme

        self.page.show_night(self.story())
        grid = self.page.hours_grid
        self.assertFalse(self.page.hours_scroll.isHidden())
        self.assertEqual([row.name for row in grid.rows], ["acct4", "acct5"], "이 밤에 잰 계정만")
        self.assertEqual(grid.rows[0].color, theme.ACCOUNT_COLORS[0])
        self.assertEqual(grid.hours[0].hour, 22)
        self.assertEqual(grid.hours[-1].hour, 5, "06시 끝 시간창 - 05시 칸까지")
        self.assertEqual(grid.rows[0].cells, {0: (1_200_000, 1024 ** 2), 1: (62_400_000, 2 * 1024 ** 2)})
        self.assertEqual(grid.rows[0].total, "파일 6,360만")
        self.assertIn("3.0 GB", grid.rows[0].total_sub)
        self.assertIn("바퀴의 30%", grid.rows[0].total_sub)
        self.assertEqual(grid.sums[1], (62_403_000, 2 * 1024 ** 2 + 1024))
        self.assertEqual(grid.now_index, 2, "00시 칸이 지금")
        self.assertIn("파일 6,240만개 · 2.0 GB", grid.tips[(0, 1)])
        self.assertIn("분당 104만개", grid.tips[(0, 1)], "그 시간에 이 계정이 돈 60분으로")
        self.assertIn("폴더 20개", grid.tips[(0, 1)])
        self.assertIn("재지 않음", grid.tips[(1, 0)])
        self.assertFalse(grid.grab().isNull())
        picked = []
        self.page.account_selected.connect(picked.append)
        grid.account_clicked.emit("a5")
        self.assertEqual(picked, ["a5"])

    def test_the_hour_card_counts_folders_when_the_files_are_not_known(self):
        """`du` 로 잰 실행 · 결과가 지워진 옛 실행 - 파일과 폴더를 한 표에 섞지 않는다."""

        story = self.story()
        story.blocks[1].hour_files = []
        self.page.show_night(story)
        grid = self.page.hours_grid
        self.assertEqual(grid.rows[0].cells, {0: (10, 1024 ** 2), 1: (20, 2 * 1024 ** 2)})
        self.assertEqual(grid.rows[0].total, "폴더 30")
        self.assertIn("폴더 20개", grid.tips[(0, 1)])

    def test_chips_in_the_table_are_not_clipped(self):
        """'내용에 맞춤' 은 칸 위젯을 보지 않고, 칸 위젯은 안쪽 여백만큼 덜 받아 '프로젝트' 알약이 잘렸다."""

        from smvwp.gui import overview_page as module
        from smvwp.gui.overview_page import Chip

        self.page.show_night(self.story())
        self.page.show()
        _probe.processEvents()
        table = self.page.night_table
        for column in (module.N_SHARE, module.N_SPAN, module.N_NIGHTS, module.N_SPEED, module.N_LEVEL, module.N_RESULT):
            for row in range(table.rowCount()):
                widget = table.cellWidget(row, column)
                for chip in (widget.findChildren(Chip) if widget is not None else []):
                    with self.subTest(column=column, row=row, text=chip.text()):
                        self.assertGreaterEqual(chip.width(), chip.sizeHint().width())

    def test_without_a_run_the_hour_card_says_so(self):
        self.page.show_night(None)
        self.assertTrue(self.page.hours_scroll.isHidden())
        self.assertIn("아직 실행 기록이 없습니다", self.page.hours_empty.text())


if __name__ == "__main__":
    unittest.main()
