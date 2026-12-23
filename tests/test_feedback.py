"""피드백 코드 - 폐쇄망 터미널의 오류를 짧은 글자로 돌려받는다 (`smvwp.feedback`).

사내 장비에서는 로그를 밖으로 꺼낼 수 없다. 사람이 화면을 보고 손으로 칠 수 있는 것은
몇 글자뿐이라, 경고·오류 줄마다 `[SM W-K3P9Q-3]` 같은 꼬리표를 단다. 다섯 글자는 그 줄을
남긴 자리(파일:줄)의 지문이라 같은 판의 소스에서 되짚을 수 있다.

## 여기서 지키는 것

- 같은 자리는 어느 프로세스·장비에서나 같은 글자다 (파이썬 `hash` 는 프로세스마다 다르다).
- 헷갈리는 글자(O/0, I/L/1)와 소문자로 쳐도 같게 읽는다.
- 예외는 어디서 났는지(우리 코드의 마지막 자리)와 그것을 부른 자리, 종류를 단다.
- 같은 줄이 몇 초마다 되풀이돼도 터미널을 덮지 않는다.
- 끌 수 있고(`SMVWP_FEEDBACK=0`), 켜 두면 창 기록이 터미널에 두 번 찍히지 않는다.
"""

import io
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import __version__, feedback

ROOT = Path(__file__).resolve().parent.parent
HERE = "tests/test_feedback.py"


def _line_of(marker: str) -> int:
    """이 파일에서 `marker` 가 든 줄 번호 (1부터)."""

    for number, text in enumerate(Path(__file__).read_text(encoding="utf-8").splitlines(), 1):
        if marker in text and "_line_of(" not in text:
            return number
    raise AssertionError(marker)


def _inner():
    return 1 / 0  # 피드백-시험-안쪽


def _outer():
    return _inner()  # 피드백-시험-바깥쪽


class SiteCodeTests(unittest.TestCase):
    def test_five_unambiguous_characters(self):
        code = feedback.site_code("smvwp/cycle.py", 120)
        self.assertEqual(len(code), 5)
        self.assertTrue(set(code) <= set(feedback.ALPHABET))
        self.assertFalse(set("ILOU") & set(feedback.ALPHABET))
        self.assertNotEqual(code, feedback.site_code("smvwp/cycle.py", 121))

    def test_the_same_place_gives_the_same_code_in_every_process(self):
        here = feedback.site_code("smvwp/cycle.py", 120)
        other = subprocess.run(
            [sys.executable, "-c",
             "from smvwp import feedback; print(feedback.site_code('smvwp/cycle.py', 120))"],
            cwd=str(ROOT), capture_output=True, text=True, check=True,
        ).stdout.strip()
        self.assertEqual(here, other)

    def test_mistyped_letters_still_read_the_same(self):
        self.assertEqual(feedback.normalize("k3p9q"), "K3P9Q")
        self.assertEqual(feedback.normalize("O1IL"), "0111")

    def test_a_path_is_named_from_the_app_folder(self):
        self.assertEqual(feedback.rel_path(str(ROOT / "smvwp" / "cycle.py")), "smvwp/cycle.py")
        self.assertEqual(feedback.rel_path(str(ROOT / "smvwp_cli.py")), "smvwp_cli.py")


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.stream = io.StringIO()
        self.now = [1000.0]
        self.handler = feedback.FeedbackHandler(self.stream, clock=lambda: self.now[0])
        self.log = logging.getLogger("smvwp.test_feedback")
        self.log.addHandler(self.handler)
        self.log.propagate = False
        self.log.setLevel(logging.DEBUG)
        self.addCleanup(self.log.removeHandler, self.handler)

    def lines(self):
        return [line for line in self.stream.getvalue().splitlines() if line]

    def test_a_warning_becomes_a_short_code_with_its_numbers(self):
        self.log.warning("스캔 DB 잠김 %d벌 대기, %.2f초 %s", 3, 31.24, "daytime")  # 피드백-시험-경고
        site = feedback.site_code(HERE, _line_of("피드백-시험-경고"))
        [line] = self.lines()
        self.assertIn(f"[SM W-{site}-3-31.2]", line)
        self.assertIn("스캔 DB 잠김 3벌 대기", line)

    def test_a_place_handed_over_rides_after_the_logging_line(self):
        """화면 멈춤은 남긴 줄이 늘 같다 - 멈춘 자리를 `extra` 로 받아 다섯 글자로 단다."""

        place = _line_of("피드백-시험-안쪽")
        self.log.warning("화면 멈춤 %.1f초 - %s", 41.8, "x",  # 피드백-시험-멈춤
                         extra={feedback.SITES_KEY: [(str(ROOT / HERE), place)]})
        site = feedback.site_code(HERE, _line_of("피드백-시험-멈춤"))
        inner = feedback.site_code(HERE, place)
        [line] = self.lines()
        self.assertIn(f"[SM W-{site}-{inner}-41.8]", line)
        text = "\n".join(feedback.decode(f"W-{site}-{inner}-41.8",
                                         feedback.working_tree_sources(ROOT)))
        self.assertIn(f"{HERE}:{place}", text)

    def test_an_exception_names_where_it_was_raised_and_who_called(self):
        try:
            _outer()
        except ZeroDivisionError:
            self.log.exception("계산 실패")  # 피드백-시험-예외
        site = feedback.site_code(HERE, _line_of("피드백-시험-예외"))
        inner = feedback.site_code(HERE, _line_of("피드백-시험-안쪽"))
        outer = feedback.site_code(HERE, _line_of("피드백-시험-바깥쪽"))
        [line] = self.lines()
        self.assertIn(f"[SM E-{site}-{inner}-{outer}-ZDE]", line)
        self.assertIn("계산 실패", line)
        self.assertNotIn("Traceback", self.stream.getvalue())

    def test_the_same_line_repeating_is_not_a_flood(self):
        def warn():
            self.log.warning("DB 가 잠시 잠겨 있습니다")   # 같은 자리에서

        for _ in range(5):
            warn()
        self.assertEqual(len(self.lines()), 1)
        self.now[0] += feedback.REPEAT_SECONDS + 1
        warn()
        lines = self.lines()
        self.assertEqual(len(lines), 2)
        self.assertIn("+4", lines[1])

    def test_a_long_message_stays_on_one_line(self):
        self.log.warning("첫 줄\n둘째 줄 " + "가" * 300)
        [line] = self.lines()
        self.assertLess(len(line), 200)

    def test_the_end_counts_warnings_and_errors(self):
        self.log.warning("하나")
        self.log.warning("둘")
        self.log.error("셋")
        self.assertEqual(feedback.summary_line(self.handler), "[SM Z-w2-e1]")


class HandOverTests(unittest.TestCase):
    """사람이 '아, 이 줄을 넘겨 줘야겠구나' 하고 바로 알아보게 (2026-12-05 요청).

    - 경고·오류 줄마다 `▶` 표시, 터미널이면 코드에 색 (경고 노랑 · 오류 빨강).
    - 그 실행의 첫 경고·오류 밑에 한 번 '▲ Claude 에게 넘겨 주세요'.
    - 끝날 때 그동안의 코드를 한 줄로 모아 눈에 띄는 띠 안에 - 그 한 줄만 옮기면 된다.
    """

    def setUp(self):
        self.stream = io.StringIO()
        self.log = logging.getLogger("smvwp.test_feedback.hand_over")
        self.log.propagate = False
        self.log.setLevel(logging.DEBUG)

    def attach(self, **options):
        handler = feedback.FeedbackHandler(self.stream, **options)
        self.log.addHandler(handler)
        self.addCleanup(self.log.removeHandler, handler)
        return handler

    def lines(self):
        return [line for line in self.stream.getvalue().splitlines() if line]

    def test_every_code_line_carries_a_marker(self):
        self.attach()
        self.log.warning("하나")
        [line] = self.lines()
        self.assertIn("▶ [SM W-", line)

    def test_the_first_one_in_a_terminal_says_to_hand_it_over(self):
        self.attach(interactive=True, color=False)
        self.log.warning("하나")
        self.log.error("둘")
        lines = self.lines()
        self.assertEqual(len(lines), 3, lines)
        self.assertIn("[SM W-", lines[0])
        self.assertIn("Claude", lines[1])
        self.assertIn("▲", lines[1])
        self.assertIn("[SM E-", lines[2])
        self.assertEqual(self.stream.getvalue().count("Claude"), 1)

    def test_cron_logs_get_no_hint(self):
        self.attach(interactive=False)
        self.log.warning("하나")
        self.assertNotIn("Claude", self.stream.getvalue())

    def test_a_terminal_gets_colour_on_the_code(self):
        self.attach(interactive=True, color=True)
        self.log.warning("경고")
        self.log.error("오류")
        warn, _hint, error = self.lines()
        self.assertIn("\x1b[", warn)
        self.assertNotEqual(warn.split("▶")[0], error.split("▶")[0])   # 경고와 오류는 다른 색
        self.assertIn("\x1b[0m", warn)

    def test_colour_only_where_it_shows(self):
        tty = io.StringIO()
        tty.isatty = lambda: True
        self.assertTrue(feedback.color_wanted(tty, {"TERM": "xterm"}))
        self.assertFalse(feedback.color_wanted(tty, {"TERM": "xterm", "NO_COLOR": "1"}))
        self.assertFalse(feedback.color_wanted(tty, {"TERM": "dumb"}))
        self.assertFalse(feedback.color_wanted(io.StringIO(), {"TERM": "xterm"}))

    def test_the_end_gathers_every_code_into_one_line(self):
        handler = self.attach()
        for _ in range(3):
            self.log.warning("잠김 %d", 3)                    # 피드백-넘김-경고
        try:
            _outer()
        except ZeroDivisionError:
            self.log.exception("계산 실패")                   # 피드백-넘김-예외
        warn = feedback.site_code(HERE, _line_of("피드백-넘김-경고"))
        error = feedback.site_code(HERE, _line_of("피드백-넘김-예외"))
        block = feedback.hand_over_lines(handler)
        text = "\n".join(block)
        self.assertIn("Claude", text)
        [line] = [line for line in block if "SM V" in line]
        self.assertIn(f"SM V{feedback.version_code()} W-{warn} E-{error}-", line)
        self.assertIn("-ZDE Z-w3-e1", line)
        self.assertNotIn("W-" + warn + "-3", line)           # 숫자는 빼고 - 칠 글자를 줄인다
        self.assertTrue(block[0].startswith("━") and block[-1].startswith("━"), block)

    def test_many_kinds_stay_short(self):
        handler = self.attach()
        for number in range(9):                              # 아홉 자리에서 하나씩
            handler.handle(logging.LogRecord("smvwp.cycle", logging.WARNING,
                                             str(ROOT / "smvwp" / "cycle.py"), 100 + number,
                                             "말", (), None))
        [line] = [line for line in feedback.hand_over_lines(handler) if "SM V" in line]
        self.assertIn("+3", line)
        self.assertIn("Z-w9-e0", line)
        self.assertLess(len(line), 120)

    def test_nothing_to_hand_over_is_one_quiet_line(self):
        handler = self.attach()
        self.assertEqual(feedback.hand_over_lines(handler), ["[SM Z-w0-e0]"])

    def test_the_gathered_line_decodes(self):
        handler = self.attach()
        self.log.warning("잠김")                              # 피드백-넘김-되짚기
        [line] = [line for line in feedback.hand_over_lines(handler) if "SM V" in line]
        text = "\n".join(feedback.decode(line, feedback.working_tree_sources(ROOT)))
        self.assertIn(f"{HERE}:{_line_of('피드백-넘김-되짚기')}", text)
        self.assertIn("경고 1", text)

    def test_a_terminal_that_cannot_show_the_marks_still_gets_the_line(self):
        raw = io.BytesIO()
        self.stream = io.TextIOWrapper(raw, encoding="ascii", errors="strict")
        handler = self.attach()
        with patch.object(handler, "handleError") as failed:
            self.log.warning("한글 경고")
        self.stream.flush()
        failed.assert_not_called()
        self.assertIn(b"[SM W-", raw.getvalue())


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.root = logging.getLogger()
        self.before = list(self.root.handlers)
        self.level = self.root.level
        self.addCleanup(self._restore)

    def _restore(self):
        feedback.uninstall()
        for handler in list(self.root.handlers):
            if handler not in self.before:
                self.root.removeHandler(handler)
        self.root.setLevel(self.level)

    def test_off_by_environment(self):
        for value in ("0", "off", "no"):
            self.assertIsNone(feedback.install(env={"SMVWP_FEEDBACK": value}, stream=io.StringIO()))
            self.assertFalse(feedback.active())

    def test_on_by_default_with_the_version_up_front(self):
        stream = io.StringIO()
        handler = feedback.install("gui", env={}, stream=stream, tty=True)
        self.assertIsNotNone(handler)
        self.assertTrue(feedback.active())
        self.assertIn(handler, self.root.handlers)
        year, month, day, *rest = __version__.split(".")
        self.assertIn(f"[SM V{month}{day}.{rest[0] if rest else '0'}]", stream.getvalue())

    def test_leaving_a_terminal_shows_the_line_to_hand_over(self):
        stream = io.StringIO()
        feedback.install("gui", env={}, stream=stream, tty=True)
        logging.getLogger("smvwp.cycle").warning("잠김")
        feedback._goodbye()
        tail = stream.getvalue().splitlines()[-4:]
        self.assertTrue(any("Claude" in line for line in tail), tail)
        self.assertTrue(any("SM V" in line and "Z-w1-e0" in line for line in tail), tail)

    def test_the_banner_is_only_for_a_terminal(self):
        stream = io.StringIO()
        feedback.install("collect", env={}, stream=stream, tty=False)
        self.assertEqual(stream.getvalue(), "")

    def test_installing_twice_adds_one_handler(self):
        feedback.install(env={}, stream=io.StringIO())
        feedback.install(env={}, stream=io.StringIO())
        ours = [h for h in self.root.handlers if isinstance(h, feedback.FeedbackHandler)]
        self.assertEqual(len(ours), 1)

    def test_the_window_log_does_not_print_everything_twice(self):
        from smvwp import applog

        feedback.install(env={}, stream=io.StringIO())
        with tempfile.TemporaryDirectory() as tmp:
            handler = applog.log_to_file(Path(tmp) / "gui-x.log")
            self.addCleanup(lambda: (self.root.removeHandler(handler), handler.close()))
            plain = [h for h in self.root.handlers if type(h) is logging.StreamHandler]
            self.assertEqual(plain, [])

    def test_window_start_times_come_through_by_default(self):
        stream = io.StringIO()
        feedback.install(env={}, stream=stream)
        logging.getLogger("smvwp.gui.stall_watch").info("창 시작 뒤 홈까지 %.1f초", 4.2)
        logging.getLogger("smvwp.cycle").info("평소 줄")
        text = stream.getvalue()
        self.assertIn("[SM I-", text)
        self.assertIn("-4.2]", text)
        self.assertNotIn("평소 줄", text)

    def test_everything_when_asked(self):
        stream = io.StringIO()
        feedback.install(env={"SMVWP_FEEDBACK": "all"}, stream=stream)
        logging.getLogger("smvwp.cycle").info("평소 줄")
        self.assertIn("평소 줄", stream.getvalue())

    def test_parallel_scan_children_tag_their_warnings_too(self):
        """볼륨을 나눠 도는 스캔은 자식 프로세스(spawn)에서 돈다 - 로깅을 새로 차린다."""

        from smvwp import nightly_scan

        saved = list(self.root.handlers)
        for handler in saved:
            self.root.removeHandler(handler)
        self.addCleanup(lambda: [self.root.addHandler(h) for h in saved])
        err = io.StringIO()
        with patch.object(sys, "stderr", err):
            job = nightly_scan._LaneJob(data_dir="x", account=None, settings=None, run_id="r",
                                        deadline_at=None, parent_pid=1, lane=2)
            nightly_scan._child_logging(job)
            logging.getLogger("smvwp.nightly_scan").info("계정 d 시작")
            logging.getLogger("smvwp.nightly_scan").warning("계정 c 를 열 수 없음")
        text = err.getvalue()
        self.assertIn("[갈래 3] 계정 d 시작", text)
        self.assertIn("[SM W-", text)
        self.assertEqual(text.count("계정 c 를 열 수 없음"), 1)

    def test_scan_lines_do_not_repeat_the_warnings(self):
        """스캔은 진행 줄을 터미널에 찍는다 - 경고는 피드백 줄 하나로만."""

        import smvwp_cli

        codes, plain = io.StringIO(), io.StringIO()
        feedback.install(env={}, stream=codes)
        with patch.object(sys, "stderr", plain):
            smvwp_cli.scan_logging()
        log = logging.getLogger("smvwp.nightly_scan")
        log.info("계정 a 시작")
        log.warning("계정 b 를 열 수 없음")
        self.assertIn("계정 a 시작", plain.getvalue())
        self.assertNotIn("계정 b", plain.getvalue())
        self.assertIn("[SM W-", codes.getvalue())
        self.assertIn("계정 b 를 열 수 없음", codes.getvalue())


class DecodeTests(unittest.TestCase):
    def setUp(self):
        self.sources = feedback.working_tree_sources(ROOT)

    def test_a_code_points_back_at_the_line(self):
        line = _line_of("피드백-시험-안쪽")
        code = feedback.site_code(HERE, line)
        text = "\n".join(feedback.decode(f"E-{code}-ZDE", self.sources))
        self.assertIn(f"{HERE}:{line}", text)
        self.assertIn("1 / 0", text)
        self.assertIn("ZDE", text)

    def test_lowercase_and_brackets_are_fine(self):
        line = _line_of("피드백-시험-바깥쪽")
        code = feedback.site_code(HERE, line)
        text = "\n".join(feedback.decode(f"[sm w-{code.lower()}-3]", self.sources))
        self.assertIn(f"{HERE}:{line}", text)

    def test_the_version_and_the_end_are_read(self):
        text = "\n".join(feedback.decode("V1204.2 Z-w3-e1", self.sources))
        self.assertIn("1204.2", text)
        self.assertIn("3", text)

    def test_a_diagnosis_code_and_warning_codes_in_one_message(self):
        line = _line_of("피드백-시험-안쪽")
        code = feedback.site_code(HERE, line)
        text = "\n".join(feedback.decode(
            f"[SM W-{code}-3] SM D1206.6 S1-ch E3 K2-31.5-{code}", self.sources))
        self.assertEqual(text.count(f"{HERE}:{line}"), 2, text)
        self.assertIn("진단 코드 - 판 20xx.12.06.6", text)
        self.assertIn("마지막 수집, 홈 결과 파일", text)
        self.assertIn("로그 ERROR 줄", text)
        self.assertIn("가장 긴 초: 31.5", text)

    def test_the_command_line_decodes(self):
        from contextlib import redirect_stdout

        import smvwp_cli

        line = _line_of("피드백-시험-안쪽")
        out = io.StringIO()
        with redirect_stdout(out):
            code = smvwp_cli.main(["fb", "E-" + feedback.site_code(HERE, line)])
        self.assertEqual(code, 0)
        self.assertIn(f"{HERE}:{line}", out.getvalue())


class VersionLookupTests(unittest.TestCase):
    """실기의 zip 은 옛 판일 수 있다 - 보낸 판 코드로 그 판의 소스를 찾아 줄을 맞춘다."""

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
            cwd=self.repo, capture_output=True, text=True, check=True,
        ).stdout.strip()

    def setUp(self):
        import shutil

        if shutil.which("git") is None:
            self.skipTest("git 없음")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q")
        (self.repo / "smvwp").mkdir()
        self.commits = {}
        for version in ("2026.12.04.2", "2026.12.05.1", "2026.12.06.1"):
            (self.repo / "smvwp" / "__init__.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
            (self.repo / "smvwp" / "cycle.py").write_text(f"# {version}\n", encoding="utf-8")
            self.git("add", "smvwp")
            self.git("commit", "-q", "-m", version)
            self.commits[version] = self.git("rev-parse", "HEAD")

    def test_the_version_code_is_found_in_what_was_sent(self):
        self.assertEqual(feedback.version_in("[SM V1205.1] storage manager gui"), "1205.1")
        self.assertEqual(feedback.version_in("v1204.2 W-K3P9Q-3"), "1204.2")
        self.assertIsNone(feedback.version_in("W-K3P9Q-3-31.2"))
        self.assertEqual(feedback.version_in("SM D1206.6 S0 C3.2-15-1"), "1206.6")   # 진단 코드

    def test_the_commit_that_brought_that_version(self):
        self.assertEqual(feedback.commit_for_version("1205.1", self.repo), self.commits["2026.12.05.1"])
        self.assertEqual(feedback.commit_for_version("1204.2", self.repo), self.commits["2026.12.04.2"])
        self.assertIsNone(feedback.commit_for_version("1299.9", self.repo))
        sources = feedback.git_sources(self.commits["2026.12.05.1"], self.repo)
        self.assertEqual(sources["smvwp/cycle.py"], ["# 2026.12.05.1"])


class StartTests(unittest.TestCase):
    def test_every_run_turns_on_the_codes_and_hands_back_lost_bits(self):
        """cron 의 collect 도 이 길로 돈다 - 압축을 다시 풀어 실행 권한이 빠져도 15분 안에
        돌아온다."""

        import smvwp_cli

        with patch.object(smvwp_cli, "main", return_value=0) as main, \
                patch("smvwp.feedback.install") as install, \
                patch("smvwp.paths.restore_exec_bits", return_value=[]) as restore:
            self.assertEqual(smvwp_cli.run(["collect"]), 0)
        install.assert_called_once()
        restore.assert_called_once()
        main.assert_called_once_with(["collect"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
