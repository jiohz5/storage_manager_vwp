"""상세 스캔의 표 쪽들이 어느 창 폭에서나 읽히나 (2027-01 화면 점검).

- 이름(경로)의 마지막 조각은 늘 통째로 - 1280 폭 창에서 큰 폴더 표가 `…/` 만 남아 무엇의 크기인지 몰랐다.
- 표가 옆으로 밀리지 않고, 보이는 칸의 글은 잘리지 않는다.
- 보여 줄 것이 없으면 까닭 하나 - 머리글만 남은 표와 쓸 수 없는 단추들이 서 있지 않는다.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import i18n, recent_growth, scan_status
from smvwp.scan_store import changes
from tests.support import round_of, said
from tests.test_gui_smoke import _app

GB = 1024 * 1024
ROOT = "/user/vol1/soc_alpha"
NOW = datetime(2027, 1, 5, 0, 12, tzinfo=timezone.utc)
# 상세 스캔 쪽의 폭 - 가장 좁은 창 · 1280 · 1600 · 기본(1840) 창에서
WIDTHS = (870, 938, 1257, 1497)
RUNS = [f"{ROOT}/{task}/LAYOUT/{run}" for task, run in (
    ("NPU1", "01_run_1008"), ("NPU1", "02_run_1205_eco"), ("IO_RING_TOP", "01_run_0926"), ("PMU", "03_run_1231"))]


def iso(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def entry() -> scan_status.AccountScanSnapshot:
    """한 바퀴를 끝내고 지난 바퀴와 견줄 수 있는 계정 - 쪽마다 줄이 몇 개씩."""

    when = NOW.timestamp()
    folders = [f"{run}/{part}" for run in RUNS for part in ("CROSSCHECK/results_signoff", "input", "BACKUP/final")]
    return scan_status.AccountScanSnapshot(
        account_id="a1", account_name="soc_alpha", last_completed_generation=7, top_paths=[],
        growth=[{"path": path, "current_kb": (90 - at) * 11 * GB, "previous_kb": (90 - at * 7) * 11 * GB}
                for at, path in enumerate([f"{ROOT}/NPU1", f"{ROOT}/IO_RING_TOP", f"{ROOT}/home_backup_2025"])],
        pending_baseline_count=0, current_scan_at=iso(0.3), previous_scan_at=iso(4), last_completed_at=iso(0.3),
        measured_kb=900 * 11 * GB, current_measured_kb=900 * 11 * GB, previous_measured_kb=850 * 11 * GB,
        measured_delta_kb=50 * 11 * GB,
        large_files=[(f"{path}/top_level_signoff.oas", (145 - at * 9) * GB, (150 - at * 11) * GB, True)
                     for at, path in enumerate(folders)],
        large_dirs=[[path, (271 - at * 12) * GB, 79_070 - at * 3000, (260 - at * 15) * GB, True]
                    for at, path in enumerate(folders)],
        verify=[[f"{path}/drc_{at:02d}.{part}", "DRC", role, 11_000 + at, when - at * 7200]
                for at, path in enumerate(folders[::3]) for part, role in (("log", "log"), ("sum", "result"))],
        owners=[{"uid": 1000 + at, "name": name, "size_kb": (900 - at * 200) * GB, "file_count": 120_000 - at,
                 "previous_kb": (850 - at * 220) * GB} for at, name in enumerate(("svc_eda", "user02", "user11"))],
        runs={"rows": [{"path": run, "kb": (1300 - at * 90) * GB, "prev": (1260 - at * 90) * GB, "note": "compared",
                        "files": 2_156_466 - at, "newest": when - at * 9 * 86400, "cold": at * 90 * GB}
                       for at, run in enumerate(RUNS)],
              "count": len(RUNS), "kb": 4500 * GB, "compared": True, "new": 0, "gone": 0, "change_kb": 160 * GB})


ACCOUNT = config_module.Account(name="soc_alpha", path=ROOT, account_id="a1")


def _history() -> recent_growth.History:
    events = [changes.Change("a1", changes.KIND_FOLDER, path, iso(0.3), iso(1.3), (100 + at) * GB, (190 - at) * GB)
              for at, path in enumerate(RUNS)]
    return recent_growth.History(changes=events, totals={"a1": [(iso(9), 800 * GB), (iso(0.3), 1160 * GB)]},
                                 first_at=iso(30), loaded_at=NOW)


def _unread(page, account, found) -> None:
    from smvwp import unread
    from smvwp.gui import unread_page

    with patch.object(unread_page.ListingReader, "start"):
        page.show_account(".", account, found)
        if found is not None and found.last_completed_generation:
            page._on_listing((account.account_id, unread.Listing(places=[
                unread.Place("a1", "soc_alpha", stage, f"{run}/locked_by_owner", "denied", owner="user11", mode=0o700)
                for stage, run in zip((unread.STAGE_INNER, unread.STAGE_TOP), RUNS)], scanned_at=iso(0.3))))


def _pages():
    """`이름 -> (쪽 만들기, 보이기(쪽, 계정, 그 상태), 이름 칸)`."""

    from smvwp.gui import files_page, growth_page, people_page, recent_page, runs_page, verify_page
    from smvwp.gui.unread_page import COL_PATH, UnreadPage

    def snapshot(found):
        done = found is not None and found.last_completed_generation
        return SimpleNamespace(accounts=[found] if found is not None else [],
                               recent=_history() if done else recent_growth.History(loaded_at=NOW))

    return {
        "recent": (recent_page.RecentPage,
                   lambda page, account, found: page.show_history(snapshot(found).recent, account, now=NOW),
                   recent_page.RECENT_PATH),
        "growth": (growth_page.GrowthPage,
                   lambda page, account, found: page.show_account(snapshot(found), account), growth_page.GROWTH_PATH),
        "large": (files_page.LargeFilesPage,
                  lambda page, account, found: page.show_account(snapshot(found), account), files_page.LARGE_PATH),
        "dirs": (files_page.LargeDirsPage,
                 lambda page, account, found: page.show_account(snapshot(found), account), files_page.DIR_PATH),
        "runs": (runs_page.RunsPage,
                 lambda page, account, found: page.show_account(snapshot(found), account, [ACCOUNT]),
                 runs_page.RUN_NAME),
        "people": (people_page.PeoplePage,
                   lambda page, account, found: page.show_account(snapshot(found), account), people_page.PEOPLE_NAME),
        "verify": (verify_page.VerifyPage,
                   lambda page, account, found: page.show_runs(snapshot(found), [ACCOUNT], account), verify_page.V_FOLDER),
        "unread": (lambda: UnreadPage(inspect=lambda path: None), _unread, COL_PATH),
    }


class PageLayoutTests(unittest.TestCase):
    def setUp(self):
        from smvwp import path_check
        from smvwp.gui import path_actions

        _app()
        self.addCleanup(i18n.set_language, "ko")
        # 주인 찾기(작업 스레드)와 디스크 보기는 하지 않는다 - 사람별은 정해 둔 주인으로 채운다.
        facts = {path: ("svc_eda" if at % 2 else "user02", NOW.timestamp() - at * 86400 * 40)
                 for at, path in enumerate(sorted({row[0] for row in entry().large_files + entry().large_dirs}))}
        for target, name, stand_in in (
                (path_actions.OwnerLookup, "request", lambda *_args, **_kwargs: None),
                (path_actions.OwnerLookup, "facts", lambda _self, paths: {path: facts.get(path) for path in paths}),
                (path_check, "is_gone", lambda *_args, **_kwargs: False)):
            patcher = patch.object(target, name, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def opened(self, name, language="ko"):
        i18n.set_language(language)
        make, show, column = _pages()[name]
        page = make()
        self.addCleanup(page.deleteLater)
        if hasattr(page, "retranslate"):
            page.retranslate()
        show(page, ACCOUNT, entry())
        page.resize(WIDTHS[-1], 700)
        page.show()
        self.settle()
        return page, column

    @staticmethod
    def settle():
        for _ in range(3):
            _app().processEvents()

    def drawn(self, table, row, column) -> str:
        """그 칸에 실제로 그려지는 이름 (`widgets._paint_path` 와 같은 셈)."""

        from smvwp import path_fit
        from smvwp.gui.widgets import CellDelegate
        from smvwp.qt.QtGui import QFont, QFontMetrics

        item, room = table.item(row, column), table.columnWidth(column) - 2 * CellDelegate.PAD
        if not item.data(CellDelegate.PATH_ROLE):
            return item.text() if QFontMetrics(table.font()).horizontalAdvance(item.text()) <= room else "…"
        bold = QFont(table.font())
        bold.setBold(True)
        plain, strong = QFontMetrics(table.font()).horizontalAdvance, QFontMetrics(bold).horizontalAdvance
        parts = path_fit.fit(item.text(), room, plain, strong)
        return path_fit.joined(parts) if path_fit.width(parts, plain, strong) <= room else "…"

    def test_the_name_is_always_readable(self):
        for name in _pages():
            for language in ("ko", "en"):
                page, column = self.opened(name, language)
                table = page.table
                self.assertGreater(table.rowCount(), 1, name)
                for width in WIDTHS:
                    page.resize(width, 700)
                    self.settle()
                    for row in range(table.rowCount()):
                        last = table.item(row, column).text().rsplit("/", 1)[-1].strip()
                        with self.subTest(page=name, language=language, width=width, row=row):
                            self.assertTrue(self.drawn(table, row, column).endswith(last),
                                            (self.drawn(table, row, column), table.columnWidth(column)))

    def test_the_table_never_scrolls_sideways_and_the_values_are_whole(self):
        for name in _pages():
            for language in ("ko", "en"):
                page, column = self.opened(name, language)
                table = page.table
                cells, model = table.itemDelegate(), table.model()
                for width in WIDTHS:
                    page.resize(width, 700)
                    self.settle()
                    folded = table.column_fit.folded
                    with self.subTest(page=name, language=language, width=width):
                        self.assertEqual(table.horizontalScrollBar().maximum(), 0)
                        for other in range(table.columnCount()):
                            if other == column or table.isColumnHidden(other) or isinstance(folded.get(other), int):
                                continue
                            need = max(cells.natural_width(model.index(row, other), table.font(), folded.get(other, ""))
                                       for row in range(table.rowCount()))
                            most = table.column_fit._most.get(other, need)
                            # 글이 긴 몇 줄만 재므로 숫자 폭 차이로 한두 점은 다를 수 있다 - 그만큼의 여유(3)가 셈에 있다
                            self.assertGreaterEqual(table.columnWidth(other), min(need, most) - 3,
                                                    table.horizontalHeaderItem(other).text())

    def test_the_accounts_page_keeps_its_names_too(self):
        """계정별 - 재는 중 · 끝남 · 대기가 섞여 칸이 가장 많을 때."""

        from smvwp.gui.accounts_page import SCAN_ACCT_NAME, AccountsPage

        accounts = [config_module.Account(name=f"soc_alpha_project_{at:02d}", path=f"/user/vol{at}", account_id=f"a{at}",
                                          kind="backup" if at == 8 else "project") for at in range(9)]
        found = []
        for at, account in enumerate(accounts):
            one = entry()
            one.account_id = account.account_id
            one.baseline_total, one.baseline_done, one.pending_baseline_count = (4200, 1000, 3200) if at < 3 else (0, 0, 0)
            one.spent_seconds, one.eta_seconds = (3600.0, 40_000.0) if at < 3 else (0.0, None)
            one.failed_count, one.failed_paths = (2, [(f"{account.path}/x", "Permission denied")]) if at == 4 else (0, [])
            found.append(one)
        overview = round_of(*((account.account_id, ("doing", "done", "waiting")[at // 3], 1000, 4200)
                              for at, account in enumerate(accounts)))
        for language in ("ko", "en"):
            i18n.set_language(language)
            page = AccountsPage()
            self.addCleanup(page.deleteLater)
            page.show_accounts(SimpleNamespace(accounts=found), accounts, True, overview)
            page.show()
            for width in WIDTHS:
                page.resize(width, 700)
                self.settle()
                with self.subTest(language=language, width=width):
                    self.assertEqual(page.table.horizontalScrollBar().maximum(), 0)
                    for row, account in enumerate(accounts):
                        self.assertEqual(self.drawn(page.table, row, SCAN_ACCT_NAME), account.name)

    def test_what_is_folded_is_still_in_the_list_to_hand_over(self):
        page, _column = self.opened("dirs")
        page.resize(WIDTHS[0], 700)
        self.settle()
        table = page.table
        hidden = [table.horizontalHeaderItem(column).text() for column in range(table.columnCount())
                  if table.isColumnHidden(column)]
        self.assertTrue(hidden, "가장 좁은 창에서는 접는 칸이 있다")
        text = page.paths.report_text()
        for head in hidden:
            self.assertIn(head, text)

    def test_an_empty_page_says_why_instead_of_an_empty_table(self):
        never = scan_status.AccountScanSnapshot(account_id="a1", account_name="soc_alpha", last_completed_generation=None,
                                                top_paths=[], growth=[], pending_baseline_count=0)
        for name, (make, show, _column) in _pages().items():
            page = make()
            self.addCleanup(page.deleteLater)
            page.resize(1200, 700)
            page.show()
            texts = {}
            for case, account, found in (("none", None, None), ("never", ACCOUNT, never)):
                show(page, account, found)
                self.settle()
                texts[case] = said(page)
                with self.subTest(page=name, case=case):
                    self.assertTrue(texts[case], name + " " + case)
                    self.assertFalse(page.table.isVisible(), "머리글만 남은 표")
                    self.assertFalse(any(button.isVisible() for button in self.buttons(page)), "쓸 수 없는 단추")
                    self.assertRegex(texts[case], "[가-힣]", "글 열쇠가 샜다")
            show(page, ACCOUNT, entry())
            self.settle()
            with self.subTest(page=name, case="filled"):
                self.assertEqual(said(page), "")
                self.assertTrue(page.table.isVisible())

    @staticmethod
    def buttons(page):
        """표 위 줄의 단추들 - 맨 윗줄의 거르기(기간 고르기)는 늘 있다."""

        from smvwp.gui.fold_row import FoldingButton

        return page.findChildren(FoldingButton)

    def test_the_line_above_the_table_stays_one_line(self):
        """같은 줄의 설명 글이 단추에 밀려 여섯 줄로 접혔다 - 한 줄로 줄이고 나머지는 툴팁에."""

        for name in _pages():
            page, _column = self.opened(name, "en")
            page.resize(WIDTHS[0], 700)
            self.settle()
            caption = getattr(page, "caption", None)
            if caption is None or not caption.isVisible():
                continue
            with self.subTest(page=name):
                self.assertLess(caption.height(), 2.6 * caption.fontMetrics().height())
                for button in self.buttons(page):
                    if button.isVisible():
                        self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())


if __name__ == "__main__":
    unittest.main()
