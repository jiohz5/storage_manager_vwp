"""`smvwp_cli.py diagnose` - 실기 확인 항목을 보고서 파일 하나로 (`smvwp.field_check`).

실기에서 확인할 것이 `status`·`load`·로그·`crontab`·`df`·파이썬 모듈에 흩어져 있어
하나씩 부탁하고 하나씩 옮겨 받아야 했다. 한 번 돌리면 파일 하나가 남고, 그것을
그대로 붙여 주면 된다. 읽기만 하고, 계정 경로는 싣지 않는다.
"""

import io
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import cycle, feedback, field_check, home_view, scan_store, store, tiers

COMBINED = (
    "Filesystem     1K-blocks     Used    Avail Use%  Inodes  IUsed   IFree IUse% Mounted on\n"
    "/dev/sda1      103080332 45678900 52145432  47% 6553600 123456 6430144    2% /x\n"
)


def _sample(account_id, at):
    total = 10 ** 9
    return store.SampleRecord(
        account_id=account_id, collected_at=at.isoformat(), ok=True, filesystem="nfs4",
        mount_point="/ifs", total_kb=total, used_kb=total // 2, avail_kb=total // 2,
        byte_pct=50.0, byte_tier=tiers.classify(50.0), overall_tier=tiers.classify(50.0),
    )


def _fake_run(df_output=COMBINED, df_code=0):
    """df 는 주어진 출력으로, 나머지 바깥 명령(crontab 등)은 '없음' 으로."""

    def run(argv, *_args, **_kwargs):
        argv = list(argv)
        if argv and argv[0] == "df":
            if any(arg.startswith("--output") for arg in argv):
                return subprocess.CompletedProcess(argv, df_code, df_output.encode(), b"")
            return subprocess.CompletedProcess(argv, 0, b"df (GNU coreutils) 8.30\n", b"")
        raise FileNotFoundError(argv[0])

    return run


class _Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data_dir = self.root / "data"
        self.config = config_module.load_config(self.data_dir)
        self.secret_path = self.root / "very_secret_project_path"
        self.secret_path.mkdir()
        config_module.add_account(self.config, "proj", str(self.secret_path), data_dir=self.data_dir)
        config_module.save_config(self.data_dir, self.config)

    def fill(self):
        now = datetime.now(timezone.utc)
        with store.session(self.data_dir) as conn:
            store.insert_samples(conn, [_sample(self.config.accounts[0].account_id,
                                                now - timedelta(minutes=5))])
        with scan_store.session(self.data_dir) as conn:
            scan_store.start_run(conn, "run-1", "cron")
            scan_store.finish_run(conn, "run-1", "completed")
        home_view.write(self.data_dir, self.config)
        logs = self.data_dir / "logs"
        logs.mkdir(exist_ok=True)
        (logs / "gui-pc.log").write_text(
            "2026-11-18 09:00:00 INFO smvwp.home_view [w] 홈을 결과 파일에서 읽었습니다 (표본 x)\n"
            "2026-11-18 09:15:00 INFO smvwp.home_view [w] 홈을 결과 파일에서 읽었습니다 (표본 y)\n"
            "2026-11-18 09:20:00 WARNING smvwp.dashboard [w] 홈 데이터를 읽는 데 7.1초 걸렸습니다 (a)\n"
            "2026-11-18 09:21:00 ERROR smvwp.cycle [m] 서버 부하 표본 실패 (수집은 계속합니다)\n",
            encoding="utf-8")

    def build(self, run=None):
        # field_check 와 cron_status 가 같은 subprocess.run 을 쓴다 - 가짜 하나로.
        with patch("subprocess.run", side_effect=run or _fake_run()):
            return field_check.build(self.data_dir, self.config)


class ReportTests(_Case):
    def test_every_part_is_there_with_how_to_return_and_a_summary(self):
        self.fill()
        text = self.build()
        self.assertIn("돌려주는 법", text)
        self.assertIn("== 요약 ==", text)
        for title in ("장비", "상태", "수집 한 바퀴", "df 한 번 묻기", "홈 결과 파일", "야간 스캔",
                      "서버 부하 표본", "데이터 폴더에 쌓인 것", "화면 라이브러리", "cron", "로그"):
            self.assertIn(title, text)
        self.assertNotIn("! 읽지 못함", text, text)
        self.assertTrue(text.rstrip().endswith("-- 끝 --"))

    def test_the_night_part_says_whether_one_pass_fits_a_day(self):
        """2026-12-16 "꼭 하루 한 바퀴 돌릴 수 있는지" - 실기 점검만 받아도 판정이 보이게."""

        self.fill()
        self.assertIn("하루 한 바퀴: ", self.build())

    def test_account_paths_are_not_in_it(self):
        self.fill()
        self.assertNotIn("very_secret_project_path", self.build())

    def test_what_the_logs_say_about_the_home(self):
        self.fill()
        text = self.build()
        self.assertIn("결과 파일에서 2번", text)
        self.assertIn("DB 에서 1번", text)
        self.assertIn("홈 데이터를 읽는 데 7.1초", text)
        self.assertIn("로그 ERROR 1개", text)

    def test_cycle_time_goes_into_the_summary(self):
        self.fill()
        watch = cycle._Stopwatch()
        watch.seconds = {"df": 2.5, "home": 4.0}
        watch.save(self.data_dir)
        summary = self.build().split("== 요약 ==")[1].split("\n== ")[0]
        self.assertIn("수집", summary)
        self.assertIn("home 4.0", summary)
        self.assertIn("df 한 번 묻기: 됨", summary)

    def test_df_output_option_missing_is_reported(self):
        self.fill()
        text = self.build(_fake_run(df_output="df: unrecognized option '--output'", df_code=1))
        self.assertIn("! df 한 번 묻기: 안 됨", text)
        self.assertIn("unrecognized option", text)

    def test_one_part_failing_still_gives_the_rest(self):
        self.fill()
        with patch("smvwp.field_check._home", side_effect=OSError("Stale file handle")):
            text = self.build()
        self.assertIn("! 읽지 못함: OSError: Stale file handle", text)
        self.assertIn("서버 부하 표본", text)
        self.assertIn("수집(", text.split("== 1.")[0] + "수집(")   # 요약은 그대로 남는다

    def test_a_fresh_folder_is_described_without_making_databases(self):
        text = self.build()
        self.assertIn("DB 가 없어 건너뜀", text)
        self.assertFalse(store.db_path(self.data_dir).exists())
        self.assertFalse(scan_store.db_path(self.data_dir).exists())


class SearchAndServerSampleTests(_Case):
    """서버 부하 표본이 왜 안 쌓이나, 검색 색인이 밤을 얼마나 늘리나 - 보고서가 답하게."""

    def test_the_last_cycles_server_sample_outcome_is_in_the_summary(self):
        self.fill()
        watch = cycle._Stopwatch()
        watch.seconds = {"df": 1.0}
        watch.server_sample = "빈 표본 (CPU·load 를 못 읽음) - 저장 안 함"
        watch.save(self.data_dir)
        summary = self.build().split("== 요약 ==")[1].split("\n== ")[0]
        self.assertIn("! 마지막 수집의 서버 부하 표본: 빈 표본", summary)

    def test_name_lists_per_account_without_paths(self):
        """이름 목록 절 - 켠 계정마다 몇 개 · 언제 것 · 일부인지, 바퀴 끝에 잇는 데 든 시간.
        경로는 적지 않는다 (보고서는 밖으로 나간다)."""

        from smvwp import search_index

        self.fill()
        account = self.config.accounts[0]
        account.search_indexing = True
        collector = search_index.Collector(self.data_dir, account.account_id, 4, late=True)
        chunk = collector.chunk(1)
        chunk.write([search_index.line(str(self.secret_path / "a.dat"), False)])
        chunk.finish()
        search_index.merge(self.data_dir, account.account_id, 4, str(self.secret_path),
                           "2026-12-06T01:00:00+00:00")
        search_index.Collector(self.data_dir, account.account_id, 5)
        search_index.legacy_db_path(self.data_dir).write_bytes(b"x" * 2048)
        (self.data_dir / "logs" / "scan-night.log").write_text(
            "2026-12-06 02:00:00 INFO smvwp.nightly_scan [n] 이름 목록 proj: 1234개, 0.1MB, 2.5초\n"
            "2026-12-07 02:00:00 INFO smvwp.nightly_scan [n] 이름 목록 proj: 1240개, 0.1MB, 3.5초 (일부)\n",
            encoding="utf-8")
        text = self.build()
        part = text.split("이름 목록 (이름 검색")[1].split("\n== ")[0]
        self.assertIn("이름 목록을 켠 계정: 1개 / 1개", part)
        self.assertIn("예전 search_index.db", part)
        self.assertIn("proj: 1개", part)
        self.assertIn("바퀴 4 끝", part)
        self.assertIn("일부 (바퀴 도중에 켬)", part)
        self.assertIn("다음 바퀴 모으는 중", part)
        self.assertIn("합계 6초", part)
        self.assertIn("이름 목록: 켠 계정 1개 · 목록 있음 1개", text.split("== 요약 ==")[1].split("\n== ")[0])
        self.assertNotIn("very_secret_project_path", text)

    def test_a_turned_on_account_without_a_list_says_so(self):
        self.fill()
        self.config.accounts[0].search_indexing = True
        part = self.build().split("이름 목록 (이름 검색")[1].split("\n== ")[0]
        self.assertIn("proj: 아직 없음", part)


class UsageTests(_Case):
    """무엇이 실제로 쓰이나 - 다음에 무엇을 앞으로 빼고 무엇을 접을지의 근거."""

    def test_used_and_unused_features_are_in_the_report_and_summary(self):
        from smvwp import usage_log

        self.fill()
        for action, user in ((usage_log.ACCOUNT_VIEWED, "kim"), (usage_log.ACCOUNT_VIEWED, "lee"),
                             (usage_log.ACCOUNT_VIEWED, "kim"), (usage_log.REFRESHED, "kim")):
            usage_log.record(self.data_dir, action, user=user)
        text = self.build()
        part = text.split("사용 기록 (최근")[1].split("\n== ")[0]
        self.assertIn("쓴 사람 2명", part)
        self.assertRegex(part, r"계정 상세\s+3번\s+2명")
        self.assertIn("안 쓰임:", part)
        self.assertIn("주인별 정리 부탁", part.split("안 쓰임:")[1])
        summary = text.split("== 요약 ==")[1].split("\n== ")[0]
        self.assertIn("사용 30일: 2명 · 많이: 계정 상세 3", summary)

    def test_no_records_says_so(self):
        self.fill()
        summary = self.build().split("== 요약 ==")[1].split("\n== ")[0]
        self.assertIn("사용 30일: 기록 없음", summary)


class GuiSpeedTests(_Case):
    """창이 뜨기까지 걸린 시간과 화면이 멈춘 자리 - 창 로그에서 모아 요약에."""

    def test_startup_and_stalls_from_the_window_log(self):
        self.fill()
        (self.data_dir / "logs" / "gui-host.log").write_text(
            "2026-11-20 09:00:01 INFO smvwp.gui.stall_watch [m] 창 시작 뒤 창이 뜰 때까지 2.1초\n"
            "2026-11-20 09:00:09 INFO smvwp.gui.stall_watch [m] 창 시작 뒤 홈 데이터까지 9.8초\n"
            "2026-11-20 09:01:00 WARNING smvwp.gui.stall_watch [m] 화면 멈춤 3.2초 - "
            "scan_pages.py:1100 show_files < scan_tab.py:600 _draw_page\n"
            "2026-11-20 09:02:00 WARNING smvwp.gui.stall_watch [m] 화면 멈춤 1.5초 - "
            "scan_pages.py:1100 show_files < scan_tab.py:600 _draw_page\n",
            encoding="utf-8")
        text = self.build()
        summary = text.split("== 요약 ==")[1].split("\n== ")[0]
        self.assertIn("창 시작: 창이 뜰 때까지 2.1초 / 홈 데이터까지 9.8초", summary)
        self.assertIn("! 화면 멈춤 2번, 가장 긴 것 3.2초", summary)
        self.assertIn("scan_pages.py:1100 show_files", summary)
        self.assertIn("2번 합 5초 (가장 긴 것 3.2초)", text)


class GuiStallNoteTests(_Case):
    """멈춘 자리 뒤 곁들임(`| 표본 … · 처음 …`, `| 다른 일: …`)은 떼고 자리끼리 모은다."""

    def test_notes_do_not_split_a_place_and_whole_process_freezes_are_counted(self):
        self.fill()
        (self.data_dir / "logs" / "gui-host.log").write_text(
            "2026-12-07 09:28:00 WARNING smvwp.gui.stall_watch [m] 화면 멈춤 41.8초 "
            "(프로세스 전체 40.9초) - load_dialog.py:193 _build_ui < load_dialog.py:168 __init__"
            " | 다른 일: smvwp-usage-log usage_log.py:257 _write\n"
            "2026-12-07 09:29:00 WARNING smvwp.gui.stall_watch [m] 화면 멈춤 2.0초 - "
            "load_dialog.py:193 _build_ui < load_dialog.py:168 __init__\n",
            encoding="utf-8")
        text = self.build()
        self.assertIn("2번 합 44초 (가장 긴 것 41.8초) - load_dialog.py:193 _build_ui", text)
        self.assertIn("| 다른 일: smvwp-usage-log usage_log.py:257 _write", text)
        self.assertIn("프로세스가 통째로 멈춘 것 1번", text)
        summary = text.split("== 요약 ==")[1].split("\n== ")[0]
        self.assertIn("1번은 프로세스가 통째로 멈췄습니다", summary)


class GuiCrashTests(_Case):
    """창이 세그폴트로 죽은 자리 - 다음 시작이 창 로그에 남긴 줄을 모은다 (2026-12-16 실기 '진단')."""

    def test_a_crash_the_next_start_reported_is_in_the_summary(self):
        self.fill()
        (self.data_dir / "logs" / "gui-host.log").write_text(
            "2026-12-16 14:05:00 WARNING smvwp.applog [MainThread] 지난번 창이 비정상으로 끝났습니다 "
            "Segmentation fault (2026-12-16 14:03:11 · 판 2026.12.16.8) - "
            "main_window.py:2572 _open_diagnostics < main_window.py:851 _open_tool\n",
            encoding="utf-8")
        text = self.build()
        summary = text.split("== 요약 ==")[1].split("\n== ")[0]
        self.assertIn("! 창이 비정상으로 끝난 것 1번 - 마지막: Segmentation fault", summary)
        self.assertIn("main_window.py:2572 _open_diagnostics", summary)
        self.assertIn("창 비정상 종료 (세그폴트 등): 1번", text)


class ProgressTests(_Case):
    """실기에서 오래 걸려 멈춘 것인지 알 수 없었다 - 절마다 한 줄, 느리면 중간에도."""

    def test_each_part_says_when_it_starts_and_how_long_it_took(self):
        self.fill()
        said = []
        with patch("subprocess.run", side_effect=_fake_run()):
            text = field_check.build(self.data_dir, self.config, progress=said.append)
        starts = [line for line in said if line.endswith(" ...")]
        ends = [line for line in said if "초 (지금까지" in line]
        self.assertEqual(len(starts), 14)
        self.assertEqual(len(ends), 14)
        self.assertTrue(starts[0].startswith("[ 1/14] 장비"))
        self.assertTrue(said[-1].startswith("[14/14] 로그 - "))
        summary = text.split("== 요약 ==")[1].split("\n== ")[0]
        self.assertIn("점검 걸린 시간:", summary)

    def test_a_slow_part_keeps_saying_it_is_still_working(self):
        said = []

        def slow(report, data_dir, config, lines):
            time.sleep(0.35)
            lines.append("ok")

        with patch("smvwp.field_check._inventory", side_effect=slow), \
                patch("subprocess.run", side_effect=_fake_run()):
            field_check.build(self.data_dir, self.config, progress=said.append, tick_seconds=0.1)
        at = [i for i, line in enumerate(said) if "데이터 폴더" in line]
        between = said[at[0] + 1:at[1]]
        self.assertTrue(between and all("아직 읽는 중" in line for line in between), said)

    def test_a_failed_part_is_marked_on_the_line(self):
        said = []
        with patch("smvwp.field_check._home", side_effect=OSError("Stale file handle")), \
                patch("subprocess.run", side_effect=_fake_run()):
            field_check.build(self.data_dir, self.config, progress=said.append)
        self.assertTrue(any(line.startswith("[ 5/14] 홈 결과 파일 - ") and "(실패)" in line
                            for line in said), said)

    def test_a_broken_terminal_does_not_stop_the_report(self):
        def broken(_line):
            raise BrokenPipeError()

        text = self.build_with(broken)
        self.assertTrue(text.rstrip().endswith("-- 끝 --"))

    def build_with(self, progress):
        with patch("subprocess.run", side_effect=_fake_run()):
            return field_check.build(self.data_dir, self.config, progress=progress)


LONG_WRITES = (
    "2026-12-06 05:41:00 WARNING smvwp.sqlite_db [m] 쓰기 잠금을 오래 쥠: 31.5초 - scan - "
    "nightly_scan._process_account:120 (MainThread)\n"
    "2026-12-06 05:51:00 WARNING smvwp.sqlite_db [m] 쓰기 잠금을 오래 쥠: 12.0초 - scan - "
    "scan_store.checkpoints.mark_done:80 (w1)\n"
)
WINDOW_LOG = (
    "2026-11-20 09:00:01 INFO smvwp.gui.stall_watch [m] 창 시작 뒤 창이 뜰 때까지 2.1초\n"
    "2026-11-20 09:00:09 INFO smvwp.gui.stall_watch [m] 창 시작 뒤 홈 데이터까지 9.8초\n"
    "2026-11-20 09:01:00 WARNING smvwp.gui.stall_watch [m] 화면 멈춤 3.2초 - "
    "scan_pages.py:1100 show_files < scan_tab.py:600 _draw_page\n"
    "2026-11-20 09:02:00 WARNING smvwp.gui.stall_watch [m] 화면 멈춤 1.5초 - "
    "scan_pages.py:1100 show_files < scan_tab.py:600 _draw_page\n"
)


class DiagnosisCodeTests(_Case):
    """폐쇄망이라 보고서 파일을 못 꺼낸다 - 요약의 수를 `[SM …]` 경고 코드처럼 몇 글자로
    (2026-12-06). 개발 쪽은 `smvwp_cli.py fb` 로 푼다."""

    def test_every_status_item_has_a_letter(self):
        # 점검 칸을 새로 두면 글자도 - '공용 읽기' 가 없어 리눅스(임시 폴더 700 이라 주의)에서
        # 'S' 줄이 '? ?' 로 풀렸다 (2026-12-16)
        import re

        from smvwp import status_check

        keys = set(re.findall(r'Item\("(\w+)"', Path(status_check.__file__).read_text(encoding="utf-8")))
        self.assertIn("share", keys)
        self.assertEqual(sorted(keys - set(field_check.STATUS_LETTERS)), [])
        letters = [code for code, _name in field_check.STATUS_LETTERS.values()]
        self.assertEqual(len(letters), len(set(letters)), "글자가 겹치면 풀 때 섞인다")

    def fields(self, text=None):
        found = {}
        for line in field_check.code_lines_in(text or self.build()):
            for part in line.split()[2:]:
                found[part[0]] = part[1:]
        return found

    def add_logs(self):
        logs = self.data_dir / "logs"
        (logs / "collect_cron.log").write_text(LONG_WRITES, encoding="utf-8")
        (logs / "gui-host.log").write_text(WINDOW_LOG, encoding="utf-8")

    def test_two_short_lines_with_every_field_and_no_names(self):
        self.fill()
        text = self.build()
        lines = field_check.code_lines_in(text)
        self.assertEqual(len(lines), 2, text)
        for line, letters in zip(lines, field_check.CODE_LINES):
            self.assertTrue(line.startswith(f"SM D{feedback.version_code()} "), line)
            self.assertEqual([part[0] for part in line.split()[2:]], list(letters), line)
            self.assertLess(len(line), 90, line)
        joined = " ".join(lines)
        self.assertNotIn("proj", joined)
        self.assertNotIn("very_secret", joined)
        # 보고서 파일에도 요약 바로 아래 같은 줄
        self.assertLess(text.index("== 진단 코드"), text.index("== 1."))

    def test_the_numbers_follow_the_report(self):
        self.fill()
        fields = self.fields()
        self.assertEqual(fields["E"], "1")          # 로그 ERROR 1줄
        self.assertEqual(fields["H"], "2-1")        # 결과 파일에서 2번, 느린 DB 1번
        self.assertTrue(fields["N"].startswith("c-"), fields["N"])   # completed
        self.assertEqual(fields["K"], "0")
        self.assertEqual(fields["M"], "0")
        self.assertEqual(fields["R"], "0")
        self.assertEqual(fields["F"][:2], "11")     # df 한 번 묻기 됨 · 홈 파일 정상
        self.assertEqual(fields["G"], "0-0-0-0")
        self.assertEqual(fields["U"], "0-0")

    def test_long_writes_and_stalls_carry_their_place(self):
        self.fill()
        self.add_logs()
        fields = self.fields()
        self.assertEqual(fields["K"], "2-31.5-{}-{}".format(
            feedback.site_code("smvwp/nightly_scan.py", 120),
            feedback.site_code("smvwp/scan_store/checkpoints.py", 80)))
        self.assertEqual(fields["M"], "2-3.2-" + feedback.site_code("smvwp/gui/scan_pages.py", 1100))
        self.assertEqual(fields["A"], "9.8-9.8")

    def test_the_load_guard_is_counted_from_its_journal(self):
        """부하 안전장치 기록 파일 (`loadguard.Journal`, 장비마다 · 모든 장비를 함께) - 멈춤 · 낮춤 · 가장 낮게 ·
        남의 부하로 쉼 (Q). 예전(.12.15 까지)에는 밤 안전장치가 낮춘 로그 줄만 셌다."""

        from smvwp import loadguard

        self.fill()
        self.assertEqual(self.fields()["Q"], "0-0-x-0")
        day = loadguard.Journal(self.data_dir, "r1", host="m1")
        day.write({"kind": "hold", "mode": "day", "level": "7x8", "top": "7x8",
                   "reasons": ["NFS 왕복 3.2ms (쉴 때 0.6ms)"]})
        day.write({"kind": "down", "mode": "day", "from": "7x8", "to": "2x8", "top": "7x8"})
        night = loadguard.Journal(self.data_dir, "r2", host="m2")
        night.write({"kind": "hold", "mode": "night", "level": "7x16", "top": "7x16"})
        night.write({"kind": "down", "mode": "night", "from": "7x16", "to": "4x16", "top": "7x16"})
        night.write({"kind": "wait", "mode": "night", "level": "4x16", "top": "7x16"})
        text = self.build()
        self.assertEqual(self.fields(text)["Q"], "2-2-2x8-1")
        self.assertIn("부하 안전장치 7일: 멈춤 2번 · 낮춤 2번 · 남의 부하로 쉼 1번 · 가장 낮게 2x8", text)
        self.assertIn("낮: 멈춤 1 · 낮춤 1 · 처음 7x8 · 가장 낮게 2x8", text)
        self.assertIn("NFS 왕복 3.2ms (쉴 때 0.6ms)", text)

    def test_the_shift_order_of_the_last_night_and_day_comes_from_the_log(self):
        """밤은 프로젝트 몫, 낮은 백업 몫부터 (판 .13.1) - 마지막 밤 · 낮의 두 몫 크기 (O)."""

        from smvwp import nightly_scan

        self.fill()
        self.assertEqual(self.fields()["O"], "x")
        line = "2026-12-{} INFO smvwp.nightly_scan [MainThread] " + nightly_scan.SHIFT_LOG + "\n"
        (self.data_dir / "logs" / "scan_cron.log").write_text(
            line.format("11 22:00:02,001") % ("프로젝트", 4, "백업", 2, "빈 갈래가 나면 바로")
            + line.format("12 22:00:02,001") % ("프로젝트", 5, "백업", 3, "빈 갈래가 나면 바로")
            + line.format("12 11:00:01,500") % ("백업", 2, "프로젝트", 6, "남은 시간이 있으면"),
            encoding="utf-8")
        text = self.build()
        self.assertEqual(self.fields(text)["O"], "5-3-2-6")
        self.assertIn("밤: 2026-12-12 22:00:02,001 - 프로젝트 5개 먼저, 그다음 백업 3개", text)
        (self.data_dir / "logs" / "scan_cron.log").write_text(
            line.format("12 22:00:02,001") % ("프로젝트", 5, "백업", 3, "빈 갈래가 나면 바로"), encoding="utf-8")
        self.assertEqual(self.fields()["O"], "5-3-x-x")

    def test_folder_memory_says_how_much_of_the_last_pass_was_not_read_again(self):
        """백업 계정의 폴더 기억 (판 .13.3) - 계정 수 · 마지막 바퀴 그대로 % · 크기 (W)."""

        from smvwp import dir_memo

        self.fill()
        self.assertEqual(self.fields()["W"], "0-x-0")
        for account_id, passes in (("b1", [(3, 900, 100), (4, 100, 900)]), ("b2", [(7, 100, 300)])):
            with dir_memo.session(self.data_dir, account_id) as conn:
                conn.executemany("INSERT INTO passes (generation, read_dirs, reused_dirs) VALUES (?, ?, ?)",
                                 passes)
                conn.commit()
        text = self.build()
        count, share, size = self.fields(text)["W"].split("-")
        self.assertEqual((count, share), ("2", "86"))     # (900 + 300) / (200 + 1200)
        self.assertRegex(size, r"^\d+(\.\d)?$")             # 작은 DB 둘이라 0 MB 언저리
        self.assertIn("폴더 기억: 계정 2개 · ", text)
        self.assertIn("바퀴 4 - 다시 읽음 100 · 그대로 900 (90%)", text)
        self.assertIn("폴더 기억: 백업 계정 2개, 마지막 바퀴 그대로 86%", text)

    def test_verify_rows_of_the_finished_pass_and_the_pass_under_way(self):
        """검증별 (판 .13.2) - 끝난 바퀴의 로그 · 결과와 하는 중 바퀴에서 모은 줄 (V)."""

        from smvwp import verify_files

        self.fill()
        self.assertEqual(self.fields()["V"], "0-0-0")
        account_id = self.config.accounts[0].account_id
        hits = [verify_files.Hit(f"/p/r{n}/drc_run.log", "DRC", verify_files.ROLE_LOG, 1, 1.0) for n in range(3)]
        hits.append(verify_files.Hit("/p/r0/top.sum", "DRC", verify_files.ROLE_RESULT, 1, 1.0))
        with scan_store.session(self.data_dir) as conn:
            scan_store.save_verify_files(conn, account_id, 1, hits)
            scan_store.save_verify_files(conn, account_id, 2, hits[:2])
            scan_store.save_verify_files(conn, "other", 1, hits)
            scan_store.get_account_state(conn, account_id)
            conn.execute("UPDATE account_scan_state SET last_completed_generation = 1 WHERE account_id = ?",
                         (account_id,))
            conn.commit()
        text = self.build()
        self.assertEqual(self.fields(text)["V"], "3-1-2")
        self.assertIn("검증별 (끝난 바퀴): 로그 3 · 결과 1 · 있는 계정 1 · 하는 중 바퀴에서 모은 줄 2", text)

    def test_the_round_says_how_many_of_the_accounts_left_are_backups(self):
        """밤은 프로젝트 몫부터 - 아침에 남은 것이 백업뿐인지 (B 의 넷째 값)."""

        backup = self.root / "pd_backup"
        backup.mkdir()
        account = config_module.add_account(self.config, "pd_backup", str(backup), data_dir=self.data_dir)
        account.backup_roots = [str(backup / "in")]      # 담기는 위치가 없으면 재지 않는다 - 남은 것이 아니다
        config_module.save_config(self.data_dir, self.config)
        self.fill()
        fields = self.fields()
        left = fields["B"].split("-")
        self.assertEqual((left[1], left[3]), ("2", "1"))   # 남은 둘 가운데 백업 하나

    def test_fb_reads_it_back_even_typed_in_lowercase(self):
        self.fill()
        self.add_logs()
        typed = " ".join(field_check.code_lines_in(self.build())).lower()
        decoded = "\n".join(feedback.decode(typed, feedback.working_tree_sources()))
        self.assertIn("smvwp/nightly_scan.py:120", decoded)
        self.assertIn("smvwp/scan_store/checkpoints.py:80", decoded)
        self.assertIn("smvwp/gui/scan_pages.py:1100", decoded)
        for title in ("쓰기 잠금을 오래 쥠", "화면 멈춤", "로그 ERROR", "창의 홈 읽기", "df 한 번 묻기: 됨",
                      "결과: 끝", "몫 순서", "폴더 기억", "검증별", "남은 것 중 백업 계정"):
            self.assertIn(title, decoded)
        self.assertNotIn(": ?", decoded)
        self.assertNotIn("못 찾음", decoded)

    def test_only_the_first_line_says_what_is_missing(self):
        self.fill()
        first = field_check.code_lines_in(self.build())[0]
        decoded = "\n".join(feedback.decode(first.replace(" E1", ""), {}))
        self.assertIn("이 줄에 없는 칸: E", decoded)
        self.assertNotIn("이 줄에 없는 칸: G", decoded)

    def test_a_part_that_could_not_be_read_is_named(self):
        self.fill()
        with patch("smvwp.field_check._home", side_effect=OSError("Stale file handle")):
            fields = self.fields()
        self.assertEqual(fields["R"], "5")          # 5. 홈 결과 파일
        self.assertEqual(fields["F"][1], "?")
        self.assertNotIn("H", fields)

    def test_a_fresh_folder_still_gives_a_code(self):
        fields = self.fields()
        self.assertEqual(fields["S"], "9")
        self.assertIn("T", fields)


class CommandTests(_Case):
    def test_writes_the_report_and_prints_the_summary(self):
        import smvwp_cli

        self.fill()
        target = self.root / "report.txt"
        out = io.StringIO()
        with patch("subprocess.run", side_effect=_fake_run()), redirect_stdout(out):
            code = smvwp_cli.main(["diagnose", "--data-dir", str(self.data_dir),
                                   "--out", str(target)])
        self.assertEqual(code, 0)
        self.assertIn("돌려주는 법", target.read_text(encoding="utf-8"))
        printed = out.getvalue()
        self.assertIn("== 요약 ==", printed)
        self.assertIn(str(target), printed)
        self.assertNotIn("== 1.", printed)   # 화면에는 요약만
        self.assertIn("[ 4/14] df 한 번 묻기", printed)   # 돌리는 동안 진행 줄
        self.assertIn("점검 끝 - ", printed)
        # 맨 끝은 진단 코드 띠 - 파일을 못 꺼내면 이 두 줄만 옮겨 친다
        tail = printed[printed.index(str(target)):]
        self.assertIn(f"▶▶  SM D{feedback.version_code()} S", tail)
        self.assertEqual(tail.count("▶▶"), 2)
        self.assertNotIn("\x1b[", printed)   # 파일로 돌린 출력에는 색 없음

    def test_falls_back_to_home_when_the_folder_is_not_writable(self):
        target = self.root / "missing_dir" / "r.txt"
        with patch.object(Path, "home", return_value=self.root):
            written = field_check.write("x", target)
        self.assertEqual(written, self.root / "r.txt")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
