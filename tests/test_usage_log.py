"""누가 이 도구를 어떻게 쓰는지.

## 왜 이것을 남기나

이 도구를 어떻게 안착시킬지가 아직 미지수다 - 몇 명이 쓸지, 무엇을 보러
들어오는지, 스캔을 직접 돌리는 사람이 있는지. 물어봐서 알 수 있는 것이
아니다. 사람은 자기가 무엇을 얼마나 쓰는지 잘 기억하지 못하고, 특히
"안 쓰는 것"은 화제에 오르지도 않는다.

## 여기서 지키는 것

- **기록이 사람이 하려던 일을 막지 않는다.** 어떤 예외도 밖으로 내지 않는다.
- 내용은 남기지 않는다. 검색을 했다는 사실은 남기되 무엇을 찾았는지는 아니다.
- 날짜는 지역시간으로 센다 - UTC 로 세면 아침 일찍 쓰는 사람의 '연속으로 쓴
  날'이 실제보다 적게 나온다.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import scan_store, usage_log


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.addCleanup(self.tmp.cleanup)

    def events(self):
        conn = scan_store.connect(self.data_dir)
        try:
            return scan_store.usage_events(conn)
        finally:
            conn.close()

    def test_an_action_is_stored_with_who_and_when(self):
        self.assertTrue(usage_log.record(self.data_dir, usage_log.GUI_OPENED))
        rows = self.events()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], usage_log.GUI_OPENED)
        self.assertTrue(rows[0]["user_name"])
        self.assertTrue(rows[0]["happened_at"])

    def test_a_detail_can_ride_along(self):
        usage_log.record(self.data_dir, usage_log.SCAN_STARTED, detail="layout_proj")
        self.assertEqual(self.events()[0]["detail"], "layout_proj")

    def test_a_broken_database_does_not_stop_the_person(self):
        """기록은 부가 정보다. 이것 때문에 하려던 일이 막히면 본말이 뒤집힌다."""

        with patch.object(scan_store.db, "connect", side_effect=OSError("잠김")):
            self.assertFalse(usage_log.record(self.data_dir, usage_log.GUI_OPENED))

    def test_a_write_failure_does_not_raise(self):
        """디스크가 가득 찼거나 권한이 없을 때.

        실제로 없는 경로를 넘겨 시험하지 않는다 - `connect` 는 디렉터리를
        만들어 버려서, 시험이 개발 PC 에 엉뚱한 폴더를 남긴다 (실제로 그랬다)."""

        class Exploding:
            def execute(self, *args):
                raise OSError("디스크 가득 참")

            def close(self):
                pass

        with patch.object(scan_store.db, "connect", return_value=Exploding()):
            self.assertFalse(usage_log.record(self.data_dir, usage_log.GUI_OPENED))

    def test_the_user_can_be_given(self):
        usage_log.record(self.data_dir, usage_log.GUI_OPENED, user="bob")
        self.assertEqual(self.events()[0]["user_name"], "bob")


class IdentityTests(unittest.TestCase):
    def test_there_is_always_a_name(self):
        """cron 처럼 환경이 빈 곳에서도 빈칸보다는 무언가가 낫다."""

        with patch.object(usage_log.getpass, "getuser", side_effect=OSError):
            self.assertTrue(usage_log.current_user())

    def test_there_is_always_a_host(self):
        with patch.object(usage_log.socket, "gethostname", side_effect=OSError):
            self.assertEqual(usage_log.current_host(), "unknown")


class SummaryBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.conn = scan_store.connect(self.data_dir)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.conn.close)

    def add(self, stamp, user="alice", action=usage_log.GUI_OPENED):
        self.conn.execute(
            "INSERT INTO usage_events (happened_at, user_name, host_name, action) "
            "VALUES (?, ?, ?, ?)",
            (stamp, user, "host", action),
        )
        self.conn.commit()


class ByUserTests(SummaryBase):
    def test_days_are_counted_apart_from_events(self):
        """하루에 열 번 연 사람과 열흘 동안 매일 한 번 연 사람은 다른 이야기다."""

        for hour in (1, 2, 3):
            self.add(f"2026-09-0{hour}T02:00:00+00:00")
        row = scan_store.usage_by_user(self.conn)[0]
        self.assertEqual(row["events"], 3)
        self.assertEqual(row["days"], 3)

    def test_the_same_day_is_one_day(self):
        self.add("2026-09-01T02:00:00+00:00")
        self.add("2026-09-01T03:00:00+00:00")
        self.assertEqual(scan_store.usage_by_user(self.conn)[0]["days"], 1)

    def test_days_follow_the_local_calendar(self):
        """한국시간 같은 날 아침과 낮인데 UTC 로는 날짜가 갈린다.

        UTC 로 세면 하루를 이틀로 세어, 아침 일찍 쓰는 사람이 실제보다 더
        꾸준히 쓴 것처럼 보인다."""

        # 2026-09-10 03:00 KST 와 11:00 KST - 지역시간으로는 같은 날.
        self.add("2026-09-09T18:00:00+00:00")
        self.add("2026-09-10T02:00:00+00:00")
        with patch.object(scan_store.server, "_local_offset_modifier", return_value="+540 minutes"):
            row = scan_store.usage_by_user(self.conn)[0]
        self.assertEqual(row["events"], 2)
        self.assertEqual(row["days"], 1)

    def test_people_are_separated(self):
        self.add("2026-09-01T02:00:00+00:00", user="alice")
        self.add("2026-09-01T02:00:00+00:00", user="bob")
        rows = scan_store.usage_by_user(self.conn)
        self.assertEqual(sorted(row["user_name"] for row in rows), ["alice", "bob"])

    def test_a_window_narrows_it(self):
        self.add("2026-01-01T02:00:00+00:00")
        self.add("2026-09-01T02:00:00+00:00")
        rows = scan_store.usage_by_user(self.conn, since="2026-06-01T00:00:00+00:00")
        self.assertEqual(rows[0]["events"], 1)


class ByActionTests(SummaryBase):
    def test_how_many_people_use_each_thing(self):
        """한 사람이 백 번 쓴 기능과 열 사람이 열 번씩 쓴 기능은 뜻이 다르다."""

        self.add("2026-09-01T02:00:00+00:00", user="alice", action="report.open")
        self.add("2026-09-01T03:00:00+00:00", user="alice", action="report.open")
        self.add("2026-09-01T02:00:00+00:00", user="bob", action="search.open")
        rows = {row["action"]: row for row in scan_store.usage_by_action(self.conn)}
        self.assertEqual(rows["report.open"]["events"], 2)
        self.assertEqual(rows["report.open"]["users"], 1)
        self.assertEqual(rows["search.open"]["users"], 1)

    def test_busiest_action_first(self):
        for _ in range(3):
            self.add("2026-09-01T02:00:00+00:00", action="gui.open")
        self.add("2026-09-01T02:00:00+00:00", action="search.open")
        rows = scan_store.usage_by_action(self.conn)
        self.assertEqual(rows[0]["action"], "gui.open")

    def test_nothing_recorded_gives_nothing(self):
        self.assertEqual(scan_store.usage_by_action(self.conn), [])


class PruneTests(SummaryBase):
    def test_old_records_go(self):
        self.add("2020-01-01T02:00:00+00:00")
        self.add("2026-09-01T02:00:00+00:00")
        scan_store.prune_usage_events(self.conn, retention_days=365)
        rows = scan_store.usage_events(self.conn)
        self.assertEqual(len(rows), 1)


class ActionNameTests(unittest.TestCase):
    def test_the_names_are_constants_not_loose_strings(self):
        """문자열을 직접 쓰면 오타로 갈라진 항목이 생기고 집계가 무너진다."""

        names = [
            usage_log.GUI_OPENED, usage_log.SCAN_STARTED, usage_log.SCAN_STOPPED,
            usage_log.REPORT_VIEWED, usage_log.SEARCH_USED,
            usage_log.ACCOUNTS_OPENED, usage_log.TREE_VIEWED, usage_log.LOAD_VIEWED,
        ]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertRegex(name, r"^[a-z]+\.[a-z]+$")

class NoteTests(unittest.TestCase):
    """데이터 폴더를 모르는 부품(경로 표)이 남기는 길 - 창이 폴더를 정해 둔다."""

    def tearDown(self):
        usage_log.use_dir(None)

    def test_without_a_folder_nothing_happens(self):
        usage_log.use_dir(None)
        with patch("smvwp.usage_log.record_soon") as soon:
            usage_log.note(usage_log.LIST_VIEWED)
        soon.assert_not_called()

    def test_with_a_folder_it_is_kept(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            usage_log.use_dir(Path(tmp))
            usage_log.note(usage_log.TERMINAL_OPENED, "large")
            self.assertTrue(usage_log.flush(timeout=5.0))
            with scan_store.session(Path(tmp)) as conn:
                rows = [(r["action"], r["detail"]) for r in conn.execute(
                    "SELECT action, detail FROM usage_events")]
        self.assertEqual(rows, [(usage_log.TERMINAL_OPENED, "large")])

    def test_a_vanished_folder_is_not_made_again(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            gone = Path(tmp) / "gone"
            usage_log.use_dir(gone)
            with patch("smvwp.usage_log.record_soon") as soon:
                usage_log.note(usage_log.LIST_SAVED)
            soon.assert_not_called()
            self.assertFalse(gone.exists())

    def test_every_new_action_has_a_name_for_the_report(self):
        for action in (usage_log.REFRESHED, usage_log.TERMINAL_OPENED, usage_log.LIST_VIEWED,
                       usage_log.LIST_SAVED, usage_log.OWNERS_ASKED, usage_log.ACCOUNT_VIEWED):
            self.assertIn(action, usage_log.LABELS)
            self.assertRegex(action, r"^[a-z]+\.[a-z]+$")


class RecordSoonTests(unittest.TestCase):
    """화면은 기록을 맡기기만 하고 기다리지 않는다 - 쓰는 것은 뒤의 스레드다."""

    def test_it_is_written_off_the_calling_thread(self):
        import threading

        from smvwp import sqlite_db

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            data_dir = Path(tmp)
            writers = []
            real = sqlite_db.connect

            def recording(path, data_dir_arg, initialize):
                writers.append(threading.current_thread() is threading.main_thread())
                return real(path, data_dir_arg, initialize)

            with patch("smvwp.sqlite_db.connect", side_effect=recording):
                usage_log.record_soon(data_dir, usage_log.ACCOUNT_VIEWED)
                usage_log.record_soon(data_dir, usage_log.GUIDE_OPENED, detail="full")
                self.assertTrue(usage_log.flush(timeout=5.0))
            with scan_store.session(data_dir) as conn:
                actions = [row["action"] for row in conn.execute(
                    "SELECT action FROM usage_events ORDER BY id"
                )]
        self.assertNotIn(True, writers)
        self.assertEqual(actions, [usage_log.ACCOUNT_VIEWED, usage_log.GUIDE_OPENED])


class BusyTests(unittest.TestCase):
    """사용 기록 한 줄이 남의 읽기를 막지 않는다 (2026-12-07 실기 - 쓰기 잠금 16.3초)."""

    def test_a_busy_database_is_let_go_and_tried_again(self):
        import sqlite3
        import threading
        import time

        from smvwp import paths

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, \
                patch.object(paths, "journal_mode_for", return_value="DELETE"), \
                patch.object(usage_log, "BUSY_MS", 200), \
                patch.object(usage_log, "RETRY_SECONDS", 1.0):
            data_dir = Path(tmp)
            with scan_store.session(data_dir) as conn:
                conn.execute("SELECT 1 FROM usage_events").fetchall()
            db = scan_store.db_path(data_dir)
            # 다른 PC 의 긴 읽기 - 1.5초 동안 읽기 잠금을 쥔다.
            reader = sqlite3.connect(str(db), check_same_thread=False)
            reader.execute("BEGIN")
            reader.execute("SELECT COUNT(*) FROM usage_events").fetchall()
            threading.Timer(1.5, reader.rollback).start()

            row = (data_dir, "2026-12-07T00:28:00+00:00", "me", "host", usage_log.LOAD_VIEWED, None)
            writer = threading.Thread(target=usage_log._write, args=([row],))
            writer.start()
            time.sleep(0.6)
            # 쓰는 쪽이 놓았으면 새 읽기는 바로 들어온다 (예전에는 30초까지 막혔다).
            third = sqlite3.connect(str(db), timeout=0.1)
            try:
                third.execute("SELECT COUNT(*) FROM usage_events").fetchall()
            finally:
                third.close()
            writer.join(timeout=15)
            reader.close()
            with scan_store.session(data_dir) as conn:
                actions = [r["action"] for r in conn.execute("SELECT action FROM usage_events")]
        self.assertEqual(actions, [usage_log.LOAD_VIEWED])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
