"""최근 7일 - 밤마다 무엇을 했고 왜 그렇게 끝났나, 지금 도는 스캔 (2026-12-24, 판 .24.2).

사용자 "최근 7일 밤에 한 일이 더 자세히 보여야 돼 - 오류로 끝남 · 사람이 멈춤으로 끝나기도 하고, 막대가 일부만 차 있는데
끝까지 완주라고만 되어 있고, 아침 시간창 끝에 멈춤이 뭐지, 그거에 대한 것도 자세히" · "지금 낮 스캔을 수동 실행해도 뭔지
모르겠음".

- 실행 줄에 왜 끝났는지가 남나 (`scan_runs.end_note`) - 시간창 끝 · 밤에 넘김 · 누가 멈췄나 · 잠금 잃음 · 오류 · 끊김.
- `run_history` 가 밤으로 묶고, 옛 기록도 읽고, 계정마다 한 줄로 합치나.
- 화면 (`gui.run_history`)."""

import importlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import (
    config as config_module, i18n, loadtest, night_story, nightly_scan, read_speed, run_history, scan_lock, scan_order,
    scan_store,
)
from smvwp.scan_store import run_accounts as journal, runs

# 2026-12-24 (목) 아침. 지난 이레: 12-17(목) 밤, 12-18(금) 밤 ~ 12-21(월) 아침 한 구간, 12-21 · 22 · 23 밤.
NOW = datetime(2026, 12, 24, 10, 0)
LOCKED = ("error|E-8M06C-TD5V3-OE [V1221.5 smvwp/scan_store/checkpoints.py:91 get_account_state] "
          "OperationalError: database is locked")


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute)


def iso(moment):
    return moment.astimezone(timezone.utc).isoformat()


class _Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is None else NOW.astimezone(tz)


class _Data(unittest.TestCase):
    """실행 기록을 손으로 적은 자료 폴더. 시계는 `NOW`."""

    def setUp(self):
        i18n.set_language("ko")
        self.addCleanup(i18n.set_language, "ko")
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)     # 창의 작업 스레드가 아직 쓰고 있을 수 있다
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)
        for target in ("smvwp.night_story.datetime", "smvwp.scan_store.runs.datetime", "smvwp.loadguard.datetime"):
            patcher = patch(target, _Clock)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings = config_module.Settings()
        self.settings.detail_scan_weekend_through = True

    def add(self, run_id, started, ended, status, rows=(), note=None, by="cron", mode="night", picked=None, backups=()):
        """`rows` 는 `(이름, 상태, 시작, 끝, 잰 폴더, 남은 폴더, 까닭)` - 시작이 None 이면 차례만."""

        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, run_id, by)
            scan_store.record_parallelism(conn, run_id, 7, mode == "weekend", mode=mode, threads=16)
            conn.execute("UPDATE scan_runs SET started_at = ?, ended_at = ?, status = ?, end_note = ?, picked = ? "
                         "WHERE run_id = ?", (iso(started), iso(ended) if ended else None, status, note, picked, run_id))
            journal.plan(conn, run_id, [
                journal.PlanRow(row[0], row[0], index, 0, journal.LANE_OPEN, "v",
                                journal.SHARE_BACKUP if row[0] in backups else journal.SHARE_PROJECT,
                                scan_order.REASON_AGE, False) for index, row in enumerate(rows)])
            for index, row in enumerate(rows):
                name, state, begin, end, done, left, why = (list(row) + [None] * 7)[:7]
                conn.execute("UPDATE scan_run_accounts SET status = ?, lane = ?, started_at = ?, ended_at = ?, "
                             "done_dirs = ?, left_dirs = ?, note = ? WHERE run_id = ? AND account_id = ?",
                             (state, index if begin else -1, iso(begin) if begin else None, iso(end) if end else None,
                              done, left, why, run_id, name))
            conn.commit()

    def nights(self, live=""):
        return run_history.stretches(night_story.history(self.data_dir, live_run_id=live), self.settings, NOW)

    def told(self, stretch):
        return [(end.code, end.chip, end.text) for _story, end in run_history.endings(stretch)]


class EndingTests(_Data):
    """한 실행이 왜 끝났나 - 알약과 문장."""

    def one(self, *args, **kwargs):
        self.add(*args, **kwargs)
        night = next(item for item in self.nights() if item.runs)
        return self.told(night)[0]

    def test_a_partly_filled_bar_says_the_rest_was_idle(self):
        """'막대가 일부만 차 있는데 끝까지 완주라고만' - 다 끝내고 쉰 것이면 그렇다고."""

        code, chip, text = self.one("r", at(23, 22), at(24, 1), "completed", [
            ("a", journal.DONE, at(23, 22), at(24, 1), 9, 0), ("b", journal.DONE, at(23, 22), at(23, 23), 4, 0)])
        self.assertEqual((code, chip), (run_history.ALL_DONE, "모두 끝냄"))
        self.assertIn("맡은 계정 2개를 01:00 에 모두 끝냈습니다", text)
        self.assertIn("스캔 시간은 06:00 까지지만 계정마다 한 번씩만 재므로, 남은 5시간은 쉬었습니다", text)

    def test_went_through_everything_is_not_the_same_as_finished_everything(self):
        """오류로 못 끝낸 계정이 있어도 '끝까지 완주' 였다."""

        code, chip, text = self.one("r", at(23, 22), at(24, 1), "completed", [
            ("a", journal.FAILED, at(23, 22), at(23, 23), 1, 8, LOCKED), ("b", journal.DONE, at(23, 22), at(24, 1), 4, 0),
            ("c", journal.UNAVAILABLE, at(23, 22), at(23, 22, 1))])
        self.assertEqual((code, chip), (run_history.PARTLY, "2개 못 끝냄"))
        self.assertIn("a, c", text)
        self.assertNotIn("b", text)

    def test_the_morning_stop_is_explained_as_normal(self):
        """'아침 시간창 끝에 멈춤이 뭐지'."""

        rows = [("a", journal.INTERRUPTED, at(23, 22), at(24, 6), 9, 30), ("b", journal.PLANNED, None)]
        code, chip, text = self.one("r", at(23, 22), at(24, 6), "paused", rows)
        self.assertEqual((code, chip), (runs.END_WINDOW, "밤 시간 끝"))
        for part in ("오류가 아닙니다", "재던 1개는 다음에 그 자리부터 잇습니다: a", "1개는 차례가 오지 않았습니다: b"):
            self.assertIn(part, text)

    def test_who_stopped_it_is_named(self):
        """'사람이 멈춤' 은 여섯 가지가 다 그 이름이었다."""

        rows = [("a", journal.INTERRUPTED, at(23, 22), at(23, 23), 9, 30)]
        for index, (note, chip, part) in enumerate((
                ("stop|gui kim@eda01", "안전 중지", "23:00 에 창에서 '안전 중지' 를 눌러 멈췄습니다 (kim@eda01)"),
                ("stop|terminal kim@eda01", "안전 중지", "`scan --stop`"),
                ("stop|closed kim@eda01", "창을 닫음", "스캔을 돌리던 창을 닫아 멈췄습니다 (kim@eda01)"),
                ("stop|setup_cron kim@eda01", "새 판으로 다시 걺", "`setup_cron` 을 돌려"),
                ("stop|loadtest kim@eda01", "부하 시험에 비킴", "부하 시험을 걸어"),
                ("stop|pick kim@eda01", "고른 계정에 비킴", "고른 계정을 먼저"),
                ("lock_lost", "잠금을 잃음", "잠금을 가져가"),
                (None, "도중에 멈춤", "누가 멈췄는지 남기지 않았습니다"),
                ("stop|", "도중에 멈춤", "`scan --stop` · 부하 시험 · 창 닫기"))):
            with self.subTest(note=note):
                self.setUp()
                _code, seen, text = self.one("r", at(23, 22), at(23, 23), "stopped", rows, note=note)
                self.assertEqual(seen, chip)
                self.assertIn(part, text)

    def test_an_error_carries_its_code_and_text(self):
        _code, chip, text = self.one("r", at(23, 22), at(23, 23), "error", [("a", journal.PLANNED, None)], note=LOCKED)
        self.assertEqual(chip, "오류로 끝남")
        self.assertIn("E-8M06C-TD5V3-OE", text)
        self.assertIn("database is locked", text)
        self.setUp()
        _code, chip, text = self.one("r", at(23, 22), at(23, 23), "error", [("a", journal.PLANNED, None)])
        self.assertEqual(chip, "오류로 끝남")
        self.assertIn("오류 보고", text)

    def test_a_run_that_never_wrote_its_end_is_cut_off_not_running(self):
        """몇 밤 전 것이 '도는 중' 으로 남아 있었다."""

        self.add("dead", at(22, 22), None, "running", [("a", journal.DONE, at(22, 22), at(22, 23, 30), 5, 0),
                                                        ("b", journal.RUNNING, at(22, 22), None)])
        night = next(item for item in self.nights() if item.runs)
        code, chip, text = self.told(night)[0]
        self.assertEqual((code, chip), (runs.END_KILLED, "갑자기 끊김"))
        self.assertIn("마지막 흔적 23:30", text)
        self.assertEqual({row.name: row.result for row in night.rows()}, {"a": "done", "b": "cut"})
        live = next(item for item in self.nights(live="dead") if item.runs)
        self.assertEqual(self.told(live)[0][0], run_history.RUNNING)

    def test_a_dead_run_is_not_counted_as_running_ever_since(self):
        """끝이 빈 실행을 도는 중으로 쳐, 죽은 뒤의 시간까지 '건 세기 그대로' 로 셌다."""

        self.add("dead", at(22, 22), None, "running", [("a", journal.RUNNING, at(22, 22), None)])
        self.assertIsNone(night_story.week_usage(self.data_dir, []))
        self.assertIsNone(night_story.load(self.data_dir, [], live_run_id="").week)
        self.assertEqual(round(night_story.load(self.data_dir, [], live_run_id="dead").week.total / 3600), 36)

    def test_a_restart_right_after_is_mentioned(self):
        self.add("one", at(23, 22), at(23, 23), "stopped", [("a", journal.INTERRUPTED, at(23, 22), at(23, 23), 1, 9)],
                 note="stop|setup_cron kim@eda01")
        self.add("two", at(23, 23, 2), at(24, 6), "paused", [("a", journal.INTERRUPTED, at(23, 23, 2), at(24, 6), 3, 6)])
        night = next(item for item in self.nights() if item.runs)
        self.assertIn("23:02 에 다시 시작했습니다", self.told(night)[0][2])
        self.assertEqual(len(night.runs), 2, "한 밤의 두 실행은 한 칸에")

    def test_picked_accounts_after_it_are_not_a_restart(self):
        """낮 스캔이 고른 계정에 비켰다 - 바로 뒤에 돈 것은 다른 스캔이다."""

        self.add("day", at(23, 14), at(23, 14, 20), "stopped", [("a", journal.INTERRUPTED, at(23, 14), at(23, 14, 20), 1, 9)],
                 by="daytime", mode="day", note="stop|pick kim@eda01")
        self.add("pick", at(23, 14, 21), at(23, 15), "completed", [("b", journal.DONE, at(23, 14, 21), at(23, 15), 3, 0)],
                 by="gui", mode="day", picked=1)
        day, = run_history.days_of(night_story.history(self.data_dir), self.settings, NOW)
        text = self.told(day)[0][2]
        self.assertIn("고른 계정을 먼저 재려고 멈췄습니다 (kim@eda01)", text)
        self.assertNotIn("다시 시작했습니다", text)


class OldRunTests(_Data):
    """판 .24.2 전의 실행 - 까닭은 다른 기록에서 (`old_ends`). 판을 올린 날 묻는 것은 지난 이레의 밤들이다."""

    ROWS = [("a", journal.INTERRUPTED, at(23, 22), at(23, 23), 9, 30)]

    def log(self, name, *lines):
        path = self.data_dir / "logs"
        path.mkdir(exist_ok=True)
        with open(path / name, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")

    def one(self, status, rows=None):
        self.add("r1", at(23, 22), at(23, 23), status, self.ROWS if rows is None else rows)
        return self.told(next(item for item in self.nights() if item.runs))[0]

    def test_an_errors_code_is_taken_from_the_cron_log(self):
        self.log("nightly_scan_cron.log", "03:10 ✖ [SM E-AAAAA-BBBBB-VE] 다른 밤의 오류",
                 "상세 스캔 종료 (run_id=r0, 상태=error, 평일 밤 · 동시 볼륨=7 · 엔진=python)",
                 "12-23 22:59:00 [밤] 도는 묶음 3", "22:59 \x1b[31m✖ [SM E-8M06C-9WJDM-OE]\x1b[0m 야간 상세 스캔 중 예외 발생",
                 "상세 스캔 종료 (run_id=r1, 상태=error, 평일 밤 · 동시 볼륨=7 · 엔진=python)")
        code, chip, text = self.one("error")
        self.assertEqual((code, chip), (runs.END_ERROR, "오류로 끝남"))
        self.assertIn("E-8M06C-9WJDM-OE", text)
        self.assertIn("OperationalError", text)
        self.assertIn("logs/nightly_scan_cron.log", text)

    def test_the_stop_button_left_its_user(self):
        with scan_store.session(self.data_dir) as conn:
            conn.executemany("INSERT INTO usage_events (happened_at, user_name, host_name, action) VALUES (?, ?, ?, ?)", [
                (iso(at(23, 22, 58)), "kim", "eda01", "scan.stop"), (iso(at(23, 20)), "lee", "eda02", "scan.stop")])
            conn.commit()
        self.assertIn("'안전 중지' 를 눌러 멈췄습니다 (kim@eda01)", self.one("stopped")[2])

    def test_setup_cron_left_its_time(self):
        self.log("setup_cron.log", "== setup_cron 뒤에서 이어 하기 - 2026-12-22 14:00:00 · 판 2026.12.22.1 · PID 1 ==",
                 "== setup_cron 뒤에서 이어 하기 - 2026-12-23 22:59:30 · 판 2026.12.23.1 · PID 2 ==")
        _code, chip, text = self.one("stopped")
        self.assertEqual(chip, "새 판으로 다시 걺")
        self.assertIn("멈췄습니다.", text)

    def test_nothing_is_guessed(self):
        self.log("setup_cron.log", "== setup_cron 뒤에서 이어 하기 - 2026-12-23 09:00:00 · 판 2026.12.22.1 · PID 1 ==")
        self.assertEqual(self.one("stopped")[0], run_history.STOP_UNKNOWN)
        self.setUp()
        self.assertEqual(self.one("error")[0], run_history.ERROR_UNKNOWN)

    def test_a_lost_lock_is_in_the_cron_log(self):
        self.log("nightly_scan_cron.log", "22:59 ▲ [SM W-AAAAA] 스캔 잠금을 잃었습니다 (run_id=r1) - 다른 실행과")
        self.assertEqual(self.one("stopped")[0], runs.END_LOCK_LOST)


class NightTests(_Data):
    def test_the_last_seven_days_are_nights_not_the_last_seven_runs(self):
        """마지막 일곱 실행이라, 낮 스캔이 섞이면 사나흘 치였다."""

        for day in range(17, 24):
            for hour in (7, 11, 15):
                self.add(f"d{day}-{hour}", at(day, hour), at(day, hour + 1), "completed", mode="day", by="daytime")
        for day in (17, 21, 22, 23):
            self.add(f"n{day}", at(day, 22), at(day + 1, 6), "paused")
        self.add("w", at(18, 22), at(21, 6), "paused", mode="weekend")
        nights = self.nights()
        self.assertEqual([(item.kind, item.opens.day, item.closes.day) for item in nights],
                         [("night", 23, 24), ("night", 22, 23), ("night", 21, 22), ("holiday", 18, 21),
                          ("night", 17, 18)])
        self.assertEqual([len(item.runs) for item in nights], [1] * 5)
        self.assertEqual(run_history.title(nights[3], NOW), "12/18(금) 밤 ~ 12/21(월) 아침 · 휴일 구간")
        days = run_history.days_of(night_story.history(self.data_dir), self.settings, NOW)
        self.assertEqual([(item.opens.day, len(item.runs)) for item in days], [(23, 3), (22, 3), (21, 3), (20, 3),
                                                                               (19, 3), (18, 3), (17, 2)])

    def test_a_long_holiday_block_says_which_day(self):
        """사나흘 이어지는 구간에서 `05:10 → 09:00` 은 어느 날인지 모른다. 하룻밤은 시각만."""

        self.add("w", at(18, 22), at(19, 13, 12), "completed", [
            ("a", journal.DONE, at(18, 22), at(19, 5), 3, 0), ("b", journal.DONE, at(19, 5), at(19, 13, 12), 3, 0)],
            mode="weekend")
        self.add("n", at(22, 22), at(23, 6), "paused", [("a", journal.INTERRUPTED, at(22, 22), at(23, 6), 3, 1)])
        night, holiday = [item for item in self.nights() if item.runs]
        self.assertEqual(run_history.run_when(holiday.runs[0], holiday.dated), "22:00 → 12/19 13:12 · 15시간 12분")
        self.assertEqual([run_history.row_when(row, holiday.dated) for row in holiday.rows()],
                         ["22:00 → 12/19 05:00", "12/19 05:00 → 13:12"])
        self.assertIn("맡은 계정 2개를 12/19 13:12 에 모두 끝냈습니다. 스캔 시간은 12/21 06:00 까지지만", self.told(holiday)[0][2])
        self.assertEqual(run_history.run_when(night.runs[0], night.dated), "22:00 → 06:00 · 8시간")
        self.assertEqual(run_history.row_when(night.rows()[0], night.dated), "22:00 → 06:00")

    def test_a_full_strength_run_by_day_is_not_lost(self):
        """`scan --now --full` 로 낮에 연 실행 - 밤 방식이지만 어느 밤에도 들지 않는다."""

        self.add("full", at(22, 14), at(22, 15), "completed", [("a", journal.DONE, at(22, 14), at(22, 15), 3, 0)],
                 by="terminal")
        self.add("early", at(22, 21, 55), at(23, 6), "paused")      # cron 이 조금 먼저 뜬 것 - 그 밤이다
        stories = night_story.history(self.data_dir)
        self.assertEqual([[story.run_id for story in item.runs]
                          for item in run_history.days_of(stories, self.settings, NOW)], [["full"]])
        self.assertEqual([story.run_id for item in self.nights() for story in item.runs], ["early"])

    def test_a_night_without_a_run_is_shown(self):
        """돌지 않은 밤은 줄이 없어 아무도 몰랐다. 기록이 시작되기 전의 밤은 탓하지 않는다."""

        self.add("n21", at(21, 22), at(22, 6), "paused")
        self.add("n23", at(23, 22), at(24, 6), "paused")
        self.assertEqual([(item.opens.day, item.missing) for item in self.nights()],
                         [(23, False), (22, True), (21, False)])
        missing = run_history.empty_text(self.nights()[1])
        self.assertEqual((missing.chip, missing.tone), ("안 돎", "tier_emergency"))
        self.assertEqual(run_history.rests(self.nights()[1], NOW), [(at(22, 22), at(23, 6), "안 돎")])

    def test_a_holiday_that_never_started_is_told_before_it_ends(self):
        """연휴 구간은 사나흘 뒤에야 닫힌다 - 막 열렸을 때는 기다리고, 30분이 지나도 없으면 '안 돎'."""

        self.add("n", at(23, 22), at(24, 6), "paused")
        stories = night_story.history(self.data_dir)
        for now, code, chip in ((at(24, 22, 3), run_history.NOT_YET, "시작 전"), (at(25, 9), run_history.MISSING, "안 돎")):
            holiday = run_history.stretches(stories, self.settings, now)[0]
            self.assertEqual((holiday.kind, run_history.title(holiday, now)),
                             ("holiday", "지금 · 12/24(목) 밤 ~ 12/28(월) 아침 · 휴일 구간"))
            end = run_history.empty_text(holiday)
            self.assertEqual((end.code, end.chip), (code, chip))

    def test_the_night_in_progress_leads(self):
        now = at(23, 23, 40)
        self.add("n", at(23, 22), None, "running", [("a", journal.RUNNING, at(23, 22), None), ("b", journal.PLANNED, None)])
        stories = night_story.history(self.data_dir, live_run_id="n")
        nights = run_history.stretches(stories, self.settings, now)
        self.assertTrue(nights[0].running)
        self.assertEqual(run_history.title(nights[0], now), "지금 · 12/23(수) 밤")
        self.assertEqual({row.name: row.result for row in nights[0].rows()}, {"a": "running", "b": "queued"})

    def test_two_runs_of_one_night_merge_per_account(self):
        self.add("one", at(23, 22), at(23, 23), "stopped", [
            ("a", journal.INTERRUPTED, at(23, 22), at(23, 23), 10, 20), ("b", journal.DONE, at(23, 22), at(23, 22, 30), 4, 0),
            ("c", journal.PLANNED, None)])
        self.add("two", at(23, 23, 2), at(24, 6), "paused", [
            ("a", journal.DONE, at(23, 23, 2), at(24, 2), 20, 0), ("c", journal.INTERRUPTED, at(24, 2), at(24, 6), 5, 7),
            ("b", journal.SKIPPED, None)])
        rows = {row.name: row for row in self.nights()[0].rows()}
        self.assertEqual({name: row.result for name, row in rows.items()}, {"a": "done", "b": "done", "c": "carry"})
        self.assertEqual((run_history.row_when(rows["a"]), run_history.row_dirs(rows["a"])),
                         ("22:00 → 23:00, 23:02 → 02:00", "30"))
        self.assertEqual(run_history.row_dirs(rows["c"]), "5 · 남은 7")
        self.assertEqual([row.name for row in self.nights()[0].rows()], ["c", "a", "b"], "못 끝낸 것부터, 그다음 시작한 차례")

    def test_backups_the_old_rule_did_not_open_are_not_called_unreached(self):
        self.add("n", at(23, 22), at(24, 6), "paused", [
            ("a", journal.INTERRUPTED, at(23, 22), at(24, 6), 1, 5), ("bk", journal.PLANNED, None, None, None, None,
                                                                       journal.NOTE_BACKUP_DAY)], backups=("bk",))
        night = self.nights()[0]
        chips = [text for text, _tip, _kind in run_history.result_chips(night.rows())]
        self.assertEqual(chips, ["끝냄 0", "이어서 1", "백업 1 · 열지 않음"])
        self.assertNotIn("bk", self.told(night)[0][2])

    def test_a_backup_without_a_location_is_not_called_done(self):
        self.add("n", at(23, 22), at(24, 1), "completed", [
            ("a", journal.DONE, at(23, 22), at(24, 1), 4, 0), ("bk", journal.SKIPPED, None, None, None, None,
                                                               journal.NOTE_NO_ROOTS)], backups=("bk",))
        chips = [text for text, _tip, _kind in run_history.result_chips(self.nights()[0].rows())]
        self.assertEqual(chips, ["끝냄 1", "재지 않음 1"])

    def test_ending_early_with_accounts_left_is_not_called_the_end_of_the_night(self):
        """갈래가 거듭 죽어 새벽 한 시에 끝난 실행이 '밤 시간이 끝나 멈췄다' 였다."""

        self.add("n", at(23, 22), at(24, 1), "paused", [("a", journal.INTERRUPTED, at(23, 22), at(24, 1), 9, 30)],
                 note=runs.END_LEFT)
        code, chip, text = self.told(self.nights()[0])[0]
        self.assertEqual((code, chip), (runs.END_LEFT, "남기고 끝남"))
        self.assertNotIn("밤 시간이 끝나", text)

    def test_accounts_that_never_started_share_a_line(self):
        self.add("n", at(23, 22), at(24, 6), "paused", [("a", journal.INTERRUPTED, at(23, 22), at(24, 6), 1, 5)]
                 + [(name, journal.PLANNED, None) for name in "bcd"])
        lines = run_history.lines(self.nights()[0].rows())
        self.assertEqual([[row.name for row in line.rows] for line in lines], [["a"], ["b", "c", "d"]])
        self.assertIn("06:00", lines[1].why)

    def test_an_error_is_told_in_plain_words_with_its_code(self):
        self.add("n", at(23, 22), at(24, 1), "completed", [("a", journal.FAILED, at(23, 22), at(23, 23), 1, 8, LOCKED)])
        text, tip = run_history.row_why(self.nights()[0].rows()[0])
        self.assertEqual(text, "DB 가 잠겨 있어 읽거나 쓰지 못함 (E-8M06C-TD5V3-OE)")
        self.assertIn("checkpoints.py:91", tip)

    def test_the_strength_of_that_night(self):
        self.add("n", at(23, 22), at(24, 6), "paused", [("a", journal.INTERRUPTED, at(23, 22), at(24, 6), 1, 5)])
        self.assertEqual(run_history.strength_chip(self.nights()[0])[::2], ("건 세기 7x16 그대로 100%", "tier_normal"))
        path = self.data_dir / "logs"
        path.mkdir()
        with open(path / "loadguard-m1.jsonl", "w", encoding="utf-8") as handle:
            for minute, kind, extra in ((0, "hold", {"level": "7x16"}), (2, "down", {"from": "7x16", "to": "1x16"})):
                handle.write(json.dumps({"at": iso(at(23, 22) + timedelta(minutes=minute)), "run_id": "n", "mode": "night",
                                         "top": "7x16", "kind": kind, **extra}) + "\n")
        self.assertEqual(run_history.strength_chip(self.nights()[0])[::2],
                         ("건 세기 7x16 그대로 0% · 주로 1x16", "tier_alert"))

    def test_every_text_exists_in_both_languages(self):
        codes = (run_history.ALL_DONE, run_history.PARTLY, run_history.NOTHING, run_history.RUNNING, runs.END_WINDOW,
                 runs.END_LEFT, runs.END_NIGHT_OPENS, runs.END_LOCK_LOST, runs.END_ERROR, runs.END_KILLED, run_history.STOP_UNKNOWN,
                 run_history.ERROR_UNKNOWN, run_history.MISSING, run_history.NOT_YET) + tuple(f"stop_{name}" for name in run_history._STOPS)
        for language in ("ko", "en"):
            i18n.set_language(language)
            for key in ([f"history.end.{code}.{part}" for code in codes for part in ("chip", "text")]
                        + [f"history.{part}.{name}" for name, _kind in run_history.RESULTS for part in ("result", "row")]):
                self.assertNotEqual(i18n.t(key), key, language)


class RecordingTests(unittest.TestCase):
    """실제 실행이 왜 끝났는지를 남기나."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data_dir = root / "data"
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = "python"
        for name in ("a", "b"):
            (root / name / "x").mkdir(parents=True)
            (root / name / "x" / "f").write_bytes(b"0" * 5000)
            config_module.add_account(self.config, name, str(root / name), data_dir=self.data_dir)

    def scan(self, now=datetime(2026, 12, 22, 23, 0), later=None, **kwargs):
        """`later` 를 주면 계정을 시작한 뒤의 시각."""

        times = iter([now])
        clock = lambda: next(times, later or now)  # noqa: E731
        values = dict(clock=clock, triggered_by="cron", baseline_warmup_seconds=0.0)
        values.update(kwargs)
        return nightly_scan.run_nightly_scan(self.data_dir, self.config, **values)

    def last(self):
        with scan_store.session(self.data_dir) as conn:
            row = scan_store.latest_run(conn)
        return row["status"], row["end_note"], row["picked"]

    def test_finished(self):
        self.scan()
        self.assertEqual(self.last(), ("completed", None, None))

    def test_the_window_end(self):
        self.scan(later=datetime(2026, 12, 23, 6, 0))
        self.assertEqual(self.last()[:2], ("paused", "window"))

    def test_leaving_an_account_behind_with_hours_to_go(self):
        """갈래가 거듭 죽어 못 끝낸 계정이 남았다 - '밤 시간 끝' 이라고 했다. 새벽 두 시에."""

        with patch.object(nightly_scan, "_run_accounts_parallel", return_value=nightly_scan.STATUS_PAUSED), \
                patch.object(nightly_scan, "_run_accounts_serial", return_value=nightly_scan.STATUS_PAUSED):
            self.scan()
            self.assertEqual(self.last()[:2], ("paused", "left"))
            self.scan(later=datetime(2026, 12, 23, 6, 0))
            self.assertEqual(self.last()[:2], ("paused", "window"))

    def test_a_daytime_run_making_way_for_the_night(self):
        self.scan(now=datetime(2026, 12, 22, 21, 0), later=datetime(2026, 12, 22, 22, 0), triggered_by="gui",
                  bypass_window=True)
        self.assertEqual(self.last()[:2], ("paused", "night_opens"))

    def test_a_full_strength_run_by_day_makes_way_too(self):
        """밤 방식이라 '밤 시간이 끝나 멈춤' 이라고 했을 것이다 - 22시에."""

        self.scan(now=datetime(2026, 12, 22, 21, 0), later=datetime(2026, 12, 22, 22, 0), triggered_by="terminal",
                  bypass_window=True, full_power=True)
        self.assertEqual(self.last()[:2], ("paused", "night_opens"))

    def test_a_run_opened_by_hand_at_night_ends_with_the_night(self):
        """예전에는 끝까지 돌아, 밤 세기 그대로 평일 낮에 들어섰다."""

        self.scan(later=datetime(2026, 12, 23, 6, 0), triggered_by="gui", bypass_window=True)
        self.assertEqual(self.last()[:2], ("paused", "window"))
        ends = nightly_scan._deadline_at(self.config.settings, datetime(2026, 12, 22, 23, 0), True)
        self.assertEqual(ends, datetime(2026, 12, 23, 6, 0), "갈래 프로세스에도 같은 때")

    def test_who_asked_to_stop(self):
        def stop(by):
            def lister(path):
                nightly_scan.request_stop(self.data_dir, by=by)
                return [str(item) for item in Path(path).iterdir()]
            return lister

        for by in (runs.STOP_GUI, runs.STOP_TERMINAL, ""):
            with self.subTest(by=by), patch("smvwp.scan_lock._user", return_value="kim"), \
                    patch("smvwp.scan_lock.this_host", return_value="eda01"):
                self.scan(top_level_lister=stop(by), now=datetime(2026, 12, 22, 23, 0))
                self.assertEqual(self.last()[:2], ("stopped", f"stop|{by or '?'} kim@eda01"))

    def test_losing_the_lock(self):
        def lister(path):
            scan_lock.lock_file(self.data_dir).unlink()
            return [str(item) for item in Path(path).iterdir()]

        with patch.object(nightly_scan._LockKeeper, "lost", lambda _self: not scan_lock.lock_file(self.data_dir).exists()):
            self.scan(top_level_lister=lister)
        self.assertEqual(self.last()[:2], ("stopped", "lock_lost"))

    def test_an_exception_keeps_its_code_and_place(self):
        with patch.object(nightly_scan, "_run_accounts_parallel", side_effect=ValueError("무언가 틀림")), \
                self.assertLogs("smvwp.nightly_scan", "ERROR"):
            self.scan()
        status, note, _picked = self.last()
        self.assertEqual(status, "error")
        self.assertRegex(note, r"^error\|E-.*ValueError: 무언가 틀림$")
        # 오류 보고에도 한 건 - 실행째 난 것은 터미널 로그에만 있었다
        from smvwp import error_report

        item, = error_report.scan_items(self.data_dir)
        self.assertEqual((item.error, item.accounts), ("ValueError: 무언가 틀림", ["실행 전체"]))
        self.assertIn("nightly_scan.py", item.place_text())

    def test_closing_the_window_says_so(self):
        run_id = scan_lock.acquire_lock(self.data_dir, "gui")
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, run_id, "gui")
            journal.plan(conn, run_id, [journal.PlanRow("a", "a", 0, 0, 0, "v", journal.SHARE_PROJECT, "age", False)])
            journal.started(conn, run_id, "a")
        with patch("smvwp.scan_lock._user", return_value="kim"), patch("smvwp.scan_lock.this_host", return_value="eda01"):
            # 장비 이름을 바꾸면 '내 잠금인가' 가 달라진다 - 그것만 그대로 둔다
            with patch.object(scan_lock, "is_mine", return_value=True):
                self.assertEqual(nightly_scan.stop_own_run(self.data_dir), run_id)
            self.assertTrue(nightly_scan.mark_interrupted_run(self.data_dir, run_id))
        self.assertEqual(self.last()[:2], ("stopped", "stop|closed kim@eda01"))
        with scan_store.session(self.data_dir) as conn:
            row, = journal.rows(conn, run_id)
        self.assertEqual(row["status"], journal.INTERRUPTED, "재던 계정은 끊긴 것이 아니라 다음에 이어서")
        self.assertTrue(row["ended_at"])

    def test_the_next_run_closes_one_that_died(self):
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "dead", "cron")
            journal.plan(conn, "dead", [journal.PlanRow("a", "a", 0, 0, 0, "v", journal.SHARE_PROJECT, "age", False)])
            journal.started(conn, "dead", "a", at="2026-12-21T14:30:00+00:00")
        self.scan()
        with scan_store.session(self.data_dir) as conn:
            row = scan_store.run_by_id(conn, "dead")
        self.assertEqual((row["status"], row["end_note"], row["ended_at"]),
                         ("error", "killed", "2026-12-21T14:30:00+00:00"))
        from smvwp import error_report

        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        self.assertEqual([(item.kind, item.accounts) for item in error_report.scan_items(self.data_dir, now=now)],
                         [(error_report.LANE_DIED, ["실행 전체"])])


try:
    importlib.import_module("smvwp.qt.QtCore")
    HAVE_QT = True
except Exception:  # pragma: no cover - Qt 없는 곳에서는 화면 시험만 건너뛴다
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class HistoryWidgetTests(_Data):
    def setUp(self):
        super().setUp()
        from tests.test_gui_smoke import _app
        from smvwp.gui.run_history import HistoryList

        _app()
        self.view = HistoryList()
        self.addCleanup(self.view.deleteLater)
        self.add("n21", at(21, 22), at(22, 1), "completed", [
            ("a", journal.FAILED, at(21, 22), at(21, 23), 1, 8, LOCKED), ("b", journal.DONE, at(21, 22), at(22, 1), 4, 0)])
        self.add("n23", at(23, 22), at(24, 6), "paused", [("a", journal.INTERRUPTED, at(23, 22), at(24, 6), 3, 5),
                                                          ("b", journal.PLANNED, None)])
        self.add("d23", at(23, 9), at(23, 10), "completed", [("b", journal.DONE, at(23, 9), at(23, 10), 4, 0)],
                 by="gui", mode="day", picked=1)

    def show(self):
        self.view.show_history(night_story.history(self.data_dir), self.settings, {"a": "#112233", "b": "#445566"}, NOW)

    def test_the_latest_night_is_open_with_every_account(self):
        self.show()
        boxes = self.view.boxes
        self.assertEqual([box.title.text() for box in boxes[:3]], ["12/23(수) 밤", "12/22(화) 밤", "12/21(월) 밤"])
        self.assertEqual([box.expanded for box in boxes[:3]], [True, False, False])
        self.assertEqual([chip.text() for chip in boxes[0].result_chips], ["끝냄 0", "이어서 1", "차례 못 옴 1"])
        texts = [(line[0].label.text(), line[1].text(), line[2].text()) for line in boxes[0].line_widgets]
        self.assertEqual(texts, [("a", "이어서", "22:00 → 06:00"), ("b", "차례 못 옴", "-")])
        self.assertEqual(boxes[1].endings[0][2].text(), "안 돎")
        self.assertTrue(boxes[1].toggle.isHidden(), "펼칠 것이 없다")

    def cell(self, widget):
        from smvwp.qt.QtWidgets import QLabel

        return [label.text() for label in ([widget] if isinstance(widget, QLabel) else []) + widget.findChildren(QLabel)]

    def test_files_and_files_per_minute_of_every_account(self):
        """2026-12-31 사용자 "결과 쪽에서도 파일이 몇 개고 분당 몇 개 · 기대되는 속도로 읽었는지"."""

        loadtest.save(self.data_dir, loadtest.TestResult(started_at="2026-12-18T13:00:00+00:00", host="m1", steps=[
            loadtest.StepResult(key="1x16", lanes=1, workers=16, rate=23_800.0, files=900, items=1000, seconds=30.0)]))
        with scan_store.session(self.data_dir) as conn:
            conn.execute("UPDATE scan_run_accounts SET items = 560000000, files = 500000000, kept_files = 0, "
                         "measured_files = 500000000, walk_seconds = 28000, save_seconds = 10, wait_seconds = 0, "
                         "held_seconds = 0 WHERE run_id = 'n23' AND account_id = 'a'")
            conn.commit()
        self.show()
        [line, waiting] = self.view.boxes[0].line_widgets
        self.assertEqual(self.cell(line[4]), ["5.0억 · 남은 폴더 5"])
        self.assertEqual(self.cell(line[5]), ["분당 107만개", "84%"])
        self.assertIn("기대한 것은 분당 128만개", line[5].toolTip())
        self.assertIn("잰 폴더 3", line[4].toolTip())
        self.assertEqual((self.cell(waiting[4]), self.cell(waiting[5])), (["-"], ["-"]))
        # 파일 수를 모르는 옛 실행은 잰 폴더로
        self.view.boxes[2].toggle.click()
        self.assertEqual(self.cell(self.view.boxes[2].line_widgets[0][4]), ["폴더 1 · 남은 8"])

    def test_a_new_load_test_redraws_the_verdicts(self):
        self.show()
        before = self.view.boxes[0]
        self.show()
        self.assertIs(self.view.boxes[0], before)
        loadtest.save(self.data_dir, loadtest.TestResult(started_at="2026-12-18T13:00:00+00:00", host="m1", steps=[
            loadtest.StepResult(key="1x16", lanes=1, workers=16, rate=23_800.0, files=900, items=1000, seconds=30.0)]))
        with scan_store.session(self.data_dir) as conn:
            conn.execute("UPDATE scan_run_accounts SET items = 5600000, files = 5000000, walk_seconds = 2800, "
                         "held_seconds = 0 WHERE run_id = 'n23' AND account_id = 'a'")
            conn.commit()
        self.show()
        self.assertIsNot(self.view.boxes[0], before)

    def test_the_drawing_names_the_empty_part_and_marks_the_error(self):
        self.show()
        chart = self.view.boxes[2].chart
        self.assertEqual([(start.hour, end.hour, text) for start, end, text in chart.rests()], [(1, 6, "다 돌고 쉼")])
        self.assertEqual({span.name: (str(span.color), span.bad) for span in chart.spans()},
                         {"a": ("#112233", True), "b": ("#445566", False)})
        self.assertFalse(chart.grab().isNull())

    def test_opening_a_night_is_kept_when_the_page_refreshes(self):
        self.show()
        self.view.boxes[2].toggle.click()
        first = self.view.boxes[2]
        self.show()
        self.assertIs(self.view.boxes[2], first, "바뀐 것이 없으면 다시 만들지 않는다")
        self.add("n22", at(22, 22), at(23, 6), "paused")
        self.show()
        self.assertTrue(self.view.boxes[2].expanded)

    def test_daytime_runs_are_one_click_away(self):
        self.show()
        self.assertEqual([button.text() for button in self.view.filter.buttons.values()], ["밤 · 휴일 3", "낮 1"])
        self.view.filter.buttons["days"].click()
        self.assertEqual([box.title.text() for box in self.view.boxes], ["12/23(수) 낮"])
        self.assertIn("창에서 연 스캔 · 고른 계정 1개", self.view.boxes[0].endings[0][1].text())
        self.assertEqual([text for _start, _end, text in self.view.boxes[0].chart.rests()], ["", ""], "낮은 비어 있어도 된다")

    def test_clicking_an_account_picks_it(self):
        self.show()
        picked = []
        self.view.chosen.connect(picked.append)
        self.view.boxes[0].chart.chosen.emit("a")
        self.assertEqual(picked, ["a"])

    def test_without_any_run_it_says_so(self):
        self.view.show_history([], self.settings, {}, NOW)
        self.assertFalse(self.view.empty.isHidden())
        self.assertEqual(self.view.boxes, [])


@unittest.skipUnless(HAVE_QT, "Qt 없음")
class LiveTests(_Data):
    """지금 도는 스캔 - "낮 스캔을 수동 실행해도 뭔지 모르겠음"."""

    def setUp(self):
        super().setUp()
        self.add("r", at(24, 9), None, "running", [
            ("a", journal.DONE, at(24, 9), at(24, 9, 20), 8, 0), ("b", journal.RUNNING, at(24, 9, 20), None),
            ("c", journal.PLANNED, None)], by="gui", mode="day", picked=3)
        # b 의 지난 바퀴 - 폴더 50개에 4분씩 (200분). 이번 바퀴는 어젯밤 20개, 이 실행에서 10개, 남은 것 20개.
        last = [(f"/b/{i}", iso(at(20, 22) + timedelta(minutes=4 * (i + 1)))) for i in range(50)]
        this = [(f"/b/{i}", iso(at(23, 22) + timedelta(minutes=4 * (i + 1)))) for i in range(20)] \
            + [(f"/b/{i}", iso(at(24, 9, 20) + timedelta(minutes=4 * (i - 19)))) for i in range(20, 30)]
        with scan_store.session(self.data_dir) as conn:
            conn.executemany(
                "INSERT INTO scan_checkpoints (account_id, kind, generation, path, depth, status, size_kb, scanned_at) "
                "VALUES ('b', 'baseline', ?, ?, 1, ?, 5, ?)",
                [(1, path, "done", moment) for path, moment in last] + [(2, path, "done", moment) for path, moment in this]
                + [(2, f"/b/{i}", "pending", None) for i in range(30, 50)])
            scan_store.mark_generation_completed(conn, "b", 1)
            conn.commit()
        night_story._PASSES.clear()
        self.story = night_story.live(self.data_dir, "r")
        items = [SimpleNamespace(account_id=name, done_dirs=done, total_dirs=total, fraction=done / total, state=state)
                 for name, done, total, state in (("a", 8, 8, "done"), ("b", 30, 50, "doing"), ("c", 20, 20, "done"))]
        self.overview = SimpleNamespace(accounts=items)

    def test_rows_say_how_far_and_how_long(self):
        rows = run_history.live_rows(self.story, self.overview)
        self.assertEqual([(row.name, row.result, round(row.fraction, 2)) for row in rows],
                         [("b", "running", 0.6), ("c", "queued", 0.0), ("a", "done", 1.0)])
        # 남은 20개는 지난 바퀴에 80분 - 한 바퀴 200분 가운데 이 실행이 40분
        self.assertEqual((rows[0].run_dirs, round(rows[0].left_seconds / 60)), (10, 80))
        self.assertAlmostEqual(rows[0].run_fraction, 0.2)
        # 낮 세기가 두 배 느리면 남은 시간도 두 배
        self.assertEqual(round(run_history.live_rows(self.story, self.overview, 2.0)[0].left_seconds / 60), 160)
        self.assertEqual(run_history.live_summary(self.story, rows),
                         "고른 계정 3개 가운데 1개 끝냄 · 1개 재는 중 · 1개 기다림")

    def test_the_headline_says_why_the_last_run_ended(self):
        """머리의 '대기 중 · 지난 실행: 중지됨' - 왜 끝났는지로."""

        from smvwp.gui.scan_tab import ScanTab
        from tests.test_gui_smoke import _app

        _app()
        config = config_module.load_config(self.data_dir)
        tab = ScanTab(self.data_dir, lambda: config)
        self.addCleanup(tab.deleteLater)
        self.add("n", at(24, 9, 50), at(24, 9, 55), "paused", [("a", journal.INTERRUPTED, at(24, 9, 50), at(24, 9, 55))])
        latest = {"run_id": "n", "status": "paused", "started_at": iso(at(24, 9, 50)), "ended_at": iso(at(24, 9, 55)),
                  "triggered_by": "cron", "current_path": None, "current_account_id": None}
        snapshot = SimpleNamespace(is_running=False, accounts=[], window_description="", pass_started_at=None, night=None,
                                   recent=None, live=None, latest_run=latest, history=night_story.history(self.data_dir))
        tab._on_scan_status_ready(snapshot)
        self.assertEqual(tab.status_card.headline.text(), "대기 중 · 지난 실행: 밤 시간 끝")

    def test_the_progress_bar_counts_only_this_runs_accounts(self):
        entries = [SimpleNamespace(account_id="a", current_dirs=8, baseline_done=0, baseline_total=0),
                   SimpleNamespace(account_id="b", current_dirs=48, baseline_done=30, baseline_total=50),
                   SimpleNamespace(account_id="c", current_dirs=20, baseline_done=0, baseline_total=0),
                   SimpleNamespace(account_id="z", current_dirs=900, baseline_done=100, baseline_total=900)]
        self.assertEqual(run_history.live_totals(self.story, entries), (38, 78))
        entries[2].current_dirs = 0
        self.assertEqual(run_history.live_totals(self.story, entries), (0, 0), "모르는 계정이 끼면 % 를 지어내지 않는다")

    def test_progress_is_read_now_not_from_the_half_minute_file(self):
        """결과 파일은 30초마다라, 막 시작한 계정은 0% 로 서 있었다."""

        row = run_history.live_rows(self.story, None)[0]
        self.assertEqual((row.name, row.done_dirs, row.total_dirs, row.run_dirs, round(row.fraction, 2)),
                         ("b", 30, 50, 10, 0.6))

    def test_a_backup_shows_the_changed_folders_it_read(self):
        """'최근 7일' · '지금 도는 스캔' - 읽지 않은 파일을 분당에 넣지 않는다 (2026-12-31)."""

        from smvwp import read_speed
        from smvwp.gui.run_history import SpeedCell
        from smvwp.qt.QtWidgets import QLabel
        from tests.test_gui_smoke import _app

        _app()
        kept = read_speed.Speed(files=189_000_000, folders=10_500_000, kept=187_360_000, measured=189_000_000, seconds=2220.0,
                                level="7x16", level_share=1.0, top="7x16", note=read_speed.KEPT)
        row = run_history.Row("b", "b", True, journal.DONE, spans=[(at(24, 1), at(24, 2))], seconds=3600.0, done_dirs=12,
                              speeds=[kept])
        text, tip = run_history.row_files(row)
        self.assertEqual(text, "164만 (전체 1.9억)")
        self.assertIn("1,640,000", tip)
        self.assertIn("189,000,000", tip)
        self.assertEqual(read_speed.brief(kept), "파일 1.9억개 가운데 164만개 읽음 · 분당 폴더 28만개")
        cell = SpeedCell(read_speed.rate_text(kept), kept)
        self.addCleanup(cell.deleteLater)
        self.assertEqual([label.text() for label in cell.findChildren(QLabel)], ["분당 폴더 28만개", "바뀐 폴더만"])
        self.assertIn("바뀌었는지 확인", cell.toolTip())
        # 옛 판의 기록 - 몇 개를 읽었는지 모른다
        kept.kept, kept.folders, kept.rough = None, None, True
        self.assertEqual(run_history.row_files(row)[0], "전체 1.9억")
        self.assertEqual(read_speed.brief(kept), "파일 1.9억개")
        cell = SpeedCell(read_speed.rate_text(kept), kept)
        self.addCleanup(cell.deleteLater)
        self.assertEqual([label.text() for label in cell.findChildren(QLabel)], ["-", "바뀐 폴더만"])
        self.assertIn("모릅니다", cell.toolTip())

    def test_the_percentage_in_the_header_is_by_time(self):
        def snap(name, whole, spent=0.0, left=None):
            return SimpleNamespace(account_id=name, pass_seconds=whole, spent_seconds=spent, eta_seconds=left,
                                   baseline_total=10 if left is not None else 0)

        entries = [snap("a", 1200.0), snap("b", 12000.0, 1.0, 1.0), snap("c", 6000.0), snap("z", 90000.0, 5.0, 5.0)]
        # a 끝냄 20분 + b 는 방금 읽은 것 (120분 왔고 80분 남음) + c 는 아직 (100분), 맡지 않은 z 는 빼고
        self.assertAlmostEqual(run_history.time_share(entries, self.story), (20 + 120) / (20 + 200 + 100))
        self.assertAlmostEqual(run_history.time_share(entries[3:]), 0.5)
        entries[2].pass_seconds = None
        self.assertIsNone(run_history.time_share(entries, self.story), "한 번도 못 잰 계정 - 얼마나 남았는지 모른다")
        self.assertIsNone(run_history.time_share([]))

    def test_the_card(self):
        from smvwp.qt.QtWidgets import QLabel
        from tests.test_gui_smoke import _app
        from smvwp.gui.overview_page import OverviewPage

        _app()
        page = OverviewPage()
        self.addCleanup(page.deleteLater)
        page.resize(1200, 800)
        self.assertTrue(page.live_card.isHidden())
        page._overview = SimpleNamespace(accounts=self.overview.accounts, now=NOW)
        page.show_live(self.story, mine=True)
        card = page.live_card
        self.assertFalse(card.isHidden())
        self.assertEqual([chip.text() for chip in card.chips],
                         ["창에서 연 스캔 · 고른 계정 3개", "09:00 부터 1시간째 도는 중", "낮 세기 · 갈래 7"])
        self.assertEqual([(line[0].label.text(), line[1].text()) for line in card.lines], [("b", "재는 중"), ("a", "끝냄")])
        self.assertEqual(card.lines[0][2].text, "60% · 폴더 30/50")
        self.assertEqual(card.lines[0][3].text(), "1시간 20분 남음 · 11:20쯤 끝")
        self.assertTrue(card.lines[0][4].isHidden(), "아직 하나도 못 끝냈다 - 빠르기를 모른다")
        self.assertEqual(card.waiting.text(), "차례를 기다림: c")
        self.assertIn("창을 닫으면 멈춥니다", card.note.text())
        # 여기까지 읽은 파일과 분당 몇 개 (2026-12-31)
        self.story.blocks[1].speed = read_speed.Speed(
            files=24_000_000, folders=2_000_000, measured=24_000_000, seconds=1200.0, level="1x16", level_share=1.0,
            top="1x16", strengths={"1x16": 1200.0}, together=1.0, expected=23_800.0, ratio=0.91, so_far=True)
        page.show_live(self.story, mine=True)
        speed = card.lines[0][4]
        self.assertFalse(speed.isHidden())
        self.assertEqual([label.text() for label in speed.findChildren(QLabel)],
                         ["파일 2,400만개 · 분당 120만개", "기대만큼 91%"])
        self.assertIn("1x16", speed.toolTip())
        page.show_live(None)
        self.assertTrue(card.isHidden())


class FileTests(_Data):
    """`night_view` - 스캔 DB 를 열 수 없는 창(보기 전용)도 같은 것을 본다."""

    def setUp(self):
        super().setUp()
        self.add("n22", at(22, 22), at(23, 1), "completed", [
            ("a", journal.FAILED, at(22, 22), at(22, 23), 1, 8, LOCKED), ("b", journal.DONE, at(22, 22), at(23, 1), 4, 0)])
        self.add("n23", at(23, 22), at(24, 6), "paused", [("a", journal.INTERRUPTED, at(23, 22), at(24, 6), 3, 5),
                                                          ("b", journal.PLANNED, None)], note="window")

    def told_all(self, stories):
        return [(run_history.title(item, NOW), self.told(item), [
            (row.name, row.result, run_history.row_when(row), run_history.row_why(row)) for row in item.rows()],
            run_history.strength_chip(item)) for item in run_history.stretches(stories, self.settings, NOW)]

    def test_the_file_tells_the_same_story_as_the_database(self):
        from smvwp import night_view

        self.assertEqual(night_view.read(self.data_dir), (None, None, None), "아직 없으면 모른다")
        path = night_view.write(self.data_dir)
        night, history, live = night_view.read(self.data_dir)
        self.assertIsNone(live)
        self.assertEqual(night, night_story.load(self.data_dir, [], live_run_id=""))
        self.assertEqual(self.told_all(history), self.told_all(night_story.history(self.data_dir)))
        path.write_text("{", encoding="utf-8")
        with self.assertLogs("smvwp.night_view", "WARNING"):
            self.assertEqual(night_view.read(self.data_dir), (None, None, None))

    def test_the_running_scan_is_in_it_only_while_it_runs(self):
        from smvwp import night_view

        run_id = scan_lock.acquire_lock(self.data_dir, "gui")
        self.add(run_id, at(24, 9), None, "running", [("a", journal.RUNNING, at(24, 9), None)], by="gui", mode="day",
                 picked=1)
        night_view.write(self.data_dir)
        self.assertEqual(night_view.read(self.data_dir)[2].run_id, run_id)
        scan_lock.release_lock(self.data_dir, run_id)
        self.assertIsNone(night_view.read(self.data_dir)[2])

    def test_which_running_scan_gets_the_card_on_top(self):
        """cron 의 밤 실행은 '이 밤 계정마다' 가 이미 그것 - 사람이 연 것은 밤 · 휴일에도 맨 위에."""

        from smvwp import night_view

        def shown(**values):
            return night_view.other_run(night_story.Story("run", **{"mode": "night", "status": "running", "started": NOW,
                                                                    "ended": None, "parallel": 7, **values}), "run")

        self.assertFalse(shown(triggered_by="cron"))
        self.assertTrue(shown(triggered_by="gui"))
        self.assertTrue(shown(triggered_by="terminal", mode="weekend"))
        self.assertTrue(shown(triggered_by="daytime", mode="day"))
        self.assertFalse(night_view.other_run(None, ""))

    @unittest.skipUnless(HAVE_QT, "Qt 없음")
    def test_a_window_that_cannot_open_the_database_reads_the_file(self):
        import sqlite3

        from smvwp import night_view
        from smvwp.scheduler import ScanStatusWorker

        night_view.write(self.data_dir)
        worker = ScanStatusWorker(self.data_dir, lambda: None)
        snapshot = SimpleNamespace(is_running=False, latest_run={"run_id": "n23"}, accounts=[])
        with patch.object(night_story, "load", side_effect=sqlite3.OperationalError("attempt to write a readonly database")):
            worker._attach_night(snapshot)
        self.assertEqual([story.run_id for story in snapshot.history], ["n23", "n22"])
        self.assertEqual(snapshot.night.run_id, "n23")
        self.assertIsNone(snapshot.live)

    def test_a_scan_and_a_collection_write_it(self):
        from smvwp import cycle, night_view

        with patch("smvwp.scan_view.write"), patch.object(night_view, "write") as write:
            cycle._write_scan_view(self.data_dir, None, cycle._Stopwatch())
        write.assert_called_once_with(self.data_dir)
        with patch.object(night_view, "write", side_effect=OSError("디스크 가득")), \
                self.assertLogs("smvwp.night_view", "WARNING"):
            night_view.write_quietly(self.data_dir)      # 못 써도 스캔 · 수집은 계속한다

    def test_finished_runs_are_read_once(self):
        """도는 동안 1분마다 다시 읽는다 - 끝난 실행까지 다시 읽어 스캔 DB 를 붙잡지 않게."""

        night_story._TOLD.clear()
        night_story.history(self.data_dir)
        with patch.object(night_story, "_tell", wraps=night_story._tell) as tell:
            night_story.history(self.data_dir)
            self.assertEqual(tell.call_count, 0)
            self.add("live", at(24, 9), None, "running", [("a", journal.RUNNING, at(24, 9), None)], mode="day")
            stories = night_story.history(self.data_dir, live_run_id="live")
            self.assertEqual(tell.call_count, 1)
        self.assertEqual([story.run_id for story in stories], ["live", "n23", "n22"])


if __name__ == "__main__":
    unittest.main()
