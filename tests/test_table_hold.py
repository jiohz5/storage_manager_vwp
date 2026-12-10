"""표를 다시 채울 때 칸 폭을 줄 수의 제곱만큼 다시 재지 않는다 (2026-12-08 "run 폴더별 로딩이 심했어").

값에 맞추는 칸(`ResizeToContents`)이 있는 표는 한 번 그려진 뒤 칸 **하나**만 바뀌어도 Qt 가
그 자리에서 모든 줄 x 맞춤 칸의 크기를 다시 잰다. 줄 N 개를 고치면 N x N 번이다:

- run 폴더별 - 주인 칸이 채워질 때 80줄에 크기 묻기 4만 6천 번 1.2초, 모든 계정 4800줄이면 몇 분.
- 홈 표 · 스캔 현황 표 - 1분마다(스캔 중에는 몇 초마다), 거르기 한 글자마다 같은 줄 수로 다시
  채운다. 줄 수가 같으면 새 칸으로 바꾸는 것도 '칸이 바뀜' 이라 똑같다 (400줄에 14~23초).

시험은 칸 크기 묻기를 센다 - 줄 수에 비례해야 하고, 줄 수의 제곱이면 안 된다.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from smvwp.qt.QtWidgets import QHeaderView, QStyledItemDelegate, QTableWidget, QTableWidgetItem

from smvwp import i18n
from tests.test_gui_smoke import _app

ROWS = 40


class _Counting(QStyledItemDelegate):
    """기본 그리개와 같되 칸 크기 묻기를 센다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.calls = 0

    def sizeHint(self, option, index):  # noqa: N802 - Qt 규약
        self.calls += 1
        return super().sizeHint(option, index)


def _fitted(table) -> int:
    header = table.horizontalHeader()
    return sum(1 for column in range(header.count())
               if header.sectionResizeMode(column) == QHeaderView.ResizeToContents
               and not table.isColumnHidden(column))


def _plain_table(rows=ROWS, columns=4):
    table = QTableWidget(rows, columns)
    table.resize(900, 700)
    header = table.horizontalHeader()
    for column in range(columns):
        header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
    for row in range(rows):
        for column in range(columns):
            table.setItem(row, column, QTableWidgetItem(f"{row}-{column}"))
    counting = _Counting(table)
    table.setItemDelegate(counting)
    table.show()
    _app().processEvents()
    counting.calls = 0
    return table, counting


class TableHoldTests(unittest.TestCase):
    def setUp(self):
        _app()

    def test_premise_each_change_measures_the_whole_table_without_a_hold(self):
        """Qt 가 실제로 그렇게 한다 - 이 시험이 깨지면 아래 시험들의 숫자도 다시 볼 것."""

        table, counting = _plain_table()
        self.addCleanup(table.deleteLater)
        for row in range(ROWS):
            table.item(row, 1).setText(f"x{row}")
        self.assertGreaterEqual(counting.calls, ROWS * ROWS)

    def test_inside_a_hold_the_table_is_measured_once_and_fits_right_away(self):
        from smvwp.gui import widgets

        table, counting = _plain_table()
        self.addCleanup(table.deleteLater)
        header = table.horizontalHeader()
        before = header.sectionSize(1)
        with widgets.TableHold(table):
            for row in range(ROWS):
                table.item(row, 1).setText(f"x{row}")
            table.setItem(5, 1, QTableWidgetItem("a much longer piece of text than the rest"))
            during = counting.calls
        self.assertEqual(during, 0)
        # 풀자마자 새 글에 맞는다 - 바로 뒤에 칸 폭을 읽는 쪽(홈 표)이 있다.
        self.assertGreater(header.sectionSize(1), before)
        self.assertLessEqual(counting.calls, 2 * ROWS * 4)
        for column in range(4):
            self.assertEqual(header.sectionResizeMode(column), QHeaderView.ResizeToContents)

    def test_sorting_comes_back_only_if_it_was_on(self):
        from smvwp.gui import widgets

        table, _counting = _plain_table()
        self.addCleanup(table.deleteLater)
        table.setSortingEnabled(True)
        with widgets.TableHold(table):
            self.assertFalse(table.isSortingEnabled())
        self.assertTrue(table.isSortingEnabled())

        table.setSortingEnabled(False)
        with widgets.TableHold(table):
            table.setSortingEnabled(True)   # 채우는 쪽이 안에서 켰다 - 그대로 둔다
        self.assertTrue(table.isSortingEnabled())

    def test_holds_nest_and_release_is_safe_twice_and_after_the_table_is_gone(self):
        from smvwp.qt import sip

        from smvwp.gui import widgets

        table, _counting = _plain_table()
        header = table.horizontalHeader()
        outer = widgets.TableHold(table)
        with widgets.TableHold(table):
            pass
        # 안쪽은 이미 멈춘 것을 보고 아무것도 안 바꿨다 - 바깥이 풀 때까지 멈춰 있다.
        self.assertEqual(header.sectionResizeMode(0), QHeaderView.Interactive)
        outer.release()
        outer.release()
        self.assertEqual(header.sectionResizeMode(0), QHeaderView.ResizeToContents)
        late = widgets.TableHold(table)
        sip.delete(table)
        late.release()

    def test_the_decorator_holds_the_table_while_the_method_runs(self):
        from smvwp.gui import widgets

        table, counting = _plain_table()
        self.addCleanup(table.deleteLater)

        class Page:
            def __init__(self):
                self.table = table

            @widgets.holding(lambda self: self.table)
            def fill(self, prefix):
                for row in range(ROWS):
                    for column in range(4):
                        self.table.setItem(row, column, QTableWidgetItem(f"{prefix}{row}"))
                return "done"

        self.assertEqual(Page().fill("z"), "done")
        self.assertLessEqual(counting.calls, 2 * ROWS * 4)


def _runs_snapshot(runs: int):
    rows = [{"path": f"/nfs/acct0/proj/x_run_{index:03d}", "kb": 1000 * (index + 1),
             "prev": 900 * (index + 1), "note": "", "files": 1000 + index,
             "newest": 1.7e9 - index * 86400 * 3, "cold": 500 * index} for index in range(runs)]
    summary = {"rows": rows, "count": runs, "kb": sum(row["kb"] for row in rows),
               "compared": True, "new": 0, "gone": 0, "change_kb": 1000}
    account = SimpleNamespace(account_id="id0", name="acct0", path="/nfs/acct0")
    entry = SimpleNamespace(account_id="id0", account_name="acct0", runs=summary,
                            current_measured_kb=10 ** 9,
                            current_scan_at="2026-12-07T00:00:00+00:00")
    return SimpleNamespace(accounts=[entry]), account


class RunOwnersTests(unittest.TestCase):
    """run 폴더별 - 주인이 다 와서 칸에 쓸 때 (`PathTable.flush_owners`)."""

    def setUp(self):
        _app()
        i18n.set_language("ko")

    def test_filling_the_owners_measures_in_proportion_to_the_rows(self):
        from smvwp.gui import widgets
        from smvwp.gui.scan_pages import RunsPage

        calls = [0]
        original = widgets.CellDelegate.sizeHint

        def counting(delegate, option, index):
            calls[0] += 1
            return original(delegate, option, index)

        page = RunsPage()
        self.addCleanup(page.deleteLater)
        page.resize(1400, 900)
        page.show()
        snapshot, account = _runs_snapshot(ROWS)
        page.show_account(snapshot, account, [account])
        _app().processEvents()
        table = page.table
        self.assertEqual(table.rowCount(), ROWS)
        paths = [page.paths.path_at(row) for row in range(ROWS)]
        page.paths._owner_pending = {path: f"user{index % 5}" for index, path in enumerate(paths)}
        with mock.patch.object(widgets.CellDelegate, "sizeHint", counting):
            page.paths.flush_owners()
        names = {table.item(row, page.paths.owner_column).text() for row in range(ROWS)}
        self.assertEqual(names, {f"user{index}" for index in range(5)})
        self.assertLessEqual(calls[0], 6 * ROWS * max(_fitted(table), 1),
                             f"주인 {ROWS}개를 쓰는 데 칸 크기 묻기 {calls[0]}번")


class PeopleRefillTests(unittest.TestCase):
    """사람별 표 - 주인을 찾을 때마다 같은 줄 수로 다시 그린다 (옛 코드 40줄에 6480번)."""

    def setUp(self):
        _app()
        i18n.set_language("ko")

    def test_redrawing_the_people_measures_in_proportion_to_the_rows(self):
        from smvwp import people
        from smvwp.gui import widgets
        from smvwp.gui.people_page import PeoplePage

        calls = [0]
        original = widgets.CellDelegate.sizeHint

        def counting(delegate, option, index):
            calls[0] += 1
            return original(delegate, option, index)

        page = PeoplePage()
        self.addCleanup(page.deleteLater)
        page.resize(1300, 900)
        page.show()
        page.people = [people.Person(name=f"user{index}", total_kb=1000 * (index + 1),
                                     delta_kb=10 * index - 100,
                                     accounts=[("acct", 1000 * (index + 1))])
                       for index in range(ROWS)]
        page._draw_people(None)
        _app().processEvents()
        with mock.patch.object(widgets.CellDelegate, "sizeHint", counting):
            page._draw_people(None)
        self.assertEqual(page.table.rowCount(), ROWS)
        self.assertLessEqual(calls[0], 6 * ROWS * max(_fitted(page.table), 1),
                             f"{ROWS}명을 다시 그리는 데 칸 크기 묻기 {calls[0]}번")


class ScanProgressRefillTests(unittest.TestCase):
    """스캔 진행 창 - 스캔 중 주기적으로 같은 줄 수로 다시 채운다 (옛 코드 40줄에 19200번)."""

    def setUp(self):
        from tests.test_gui_smoke import _GuiCase

        case = _GuiCase("run")
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        self.case = case
        i18n.set_language("ko")

    def test_reloading_measures_in_proportion_to_the_rows(self):
        from smvwp import scan_store
        from smvwp.gui.scan_progress_dialog import ScanProgressDialog

        case = self.case
        account = case.config.accounts[0]
        dialog = ScanProgressDialog(case.data_dir, case.config, account.account_id)
        self.addCleanup(dialog.close)
        dialog.resize(1200, 900)
        dialog.show()
        counts = {"done": 1, "pending": 1, "split": 0, "error": 0, "total": 2}
        rows = [{"path": f"/p/{index}", "status": scan_store.STATUS_PENDING, "error_message": "",
                 "size_kb": index * 10, "scanned_at": None} for index in range(ROWS)]
        dialog._show((account.account_id, 1, counts, rows, None))
        _app().processEvents()
        table = dialog.table
        counting = _Counting(table)
        table.setItemDelegate(counting)
        _app().processEvents()
        counting.calls = 0
        dialog._show((account.account_id, 1, counts, rows, None))
        self.assertEqual(table.rowCount(), ROWS)
        self.assertLessEqual(counting.calls, 6 * ROWS * max(_fitted(table), 1),
                             f"{ROWS}줄을 다시 채우는 데 칸 크기 묻기 {counting.calls}번")


class GrowthRefillTests(unittest.TestCase):
    """용량 변화 표 - 같은 계정을 다시 그리면 줄 수가 같다.

    옛 코드도 줄 수에 비례했다 - 지키는 시험이다 (아래 현황 · 홈 표처럼)."""

    def setUp(self):
        _app()
        i18n.set_language("ko")

    def test_showing_the_same_account_again_measures_in_proportion_to_the_rows(self):
        from smvwp.gui import widgets
        from smvwp.gui.scan_pages import GrowthPage
        from smvwp.nightly_scan import AccountScanSnapshot, StatusSnapshot

        gb = 1024 * 1024
        account = SimpleNamespace(account_id="a", name="proj", path="/data/proj", kind="project")
        growth = [{"path": f"/data/proj/dir{index:02d}", "current_kb": (index + 2) * gb,
                   "previous_kb": (index + 1) * gb} for index in range(ROWS)]
        entry = AccountScanSnapshot(
            account_id="a", account_name="proj", last_completed_generation=3, top_paths=[],
            growth=growth, pending_baseline_count=0, current_scan_at="2026-10-01T00:00:00+00:00",
            previous_scan_at="2026-09-30T00:00:00+00:00", current_measured_kb=700 * gb,
            previous_measured_kb=500 * gb, measured_delta_kb=200 * gb)
        snapshot = StatusSnapshot(is_running=False, window_description="", latest_run=None,
                                  accounts=[entry])
        page = GrowthPage()
        self.addCleanup(page.deleteLater)
        page.retranslate()
        page.resize(1400, 900)
        page.show()
        page.show_account(snapshot, account)
        _app().processEvents()
        table = page.table
        counting = _Counting(table)
        table.setItemDelegate(counting)
        calls = [0]
        original = widgets.CellDelegate.sizeHint

        def cells(delegate, option, index):
            calls[0] += 1
            return original(delegate, option, index)

        _app().processEvents()
        counting.calls = 0
        with mock.patch.object(widgets.CellDelegate, "sizeHint", cells):
            page.show_account(snapshot, account)
        total = counting.calls + calls[0]
        self.assertEqual(table.rowCount(), ROWS)
        self.assertLessEqual(total, 6 * ROWS * max(_fitted(table), 1),
                             f"{ROWS}줄을 다시 그리는 데 칸 크기 묻기 {total}번")


class OverviewRefillTests(unittest.TestCase):
    """상세 스캔 › 현황의 계정 표 - 스캔 중 몇 초마다 같은 줄 수로 다시 채운다.

    이 표와 홈 표는 줄마다 칸 위젯(막대 · 알약)을 다시 얹어서 Qt 가 재는 것을 미룬다 - 그래서
    옛 코드도 줄 수에 비례했다 (40줄에 120번, 홈 840번). 칸 위젯을 걷어내면 제곱이 되므로
    그때 이 시험이 잡는다."""

    def setUp(self):
        _app()
        i18n.set_language("ko")

    def test_refilling_the_same_accounts_measures_in_proportion_to_the_rows(self):
        from smvwp.gui.overview_page import OverviewPage
        from tests.test_overview_cards import _overview, _Settings

        page = OverviewPage()
        self.addCleanup(page.deleteLater)
        page.resize(1200, 900)
        page.show()
        overview = _overview(unseen=ROWS - 8)
        page.show_overview(overview, _Settings())
        _app().processEvents()
        table = page.table
        self.assertEqual(table.rowCount(), ROWS)
        counting = _Counting(table)
        table.setItemDelegate(counting)
        _app().processEvents()
        counting.calls = 0
        page.show_overview(overview, _Settings())
        self.assertLessEqual(counting.calls, 6 * ROWS * max(_fitted(table), 1),
                             f"계정 {ROWS}줄을 다시 채우는 데 칸 크기 묻기 {counting.calls}번")


class HomeRefillTests(unittest.TestCase):
    """홈 표 - 1분마다, 거르기 한 글자마다 같은 줄 수로 다시 채운다."""

    def setUp(self):
        from tests.test_gui_smoke import _GuiCase

        case = _GuiCase("run")
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        self.case = case

    def test_redrawing_the_table_measures_in_proportion_to_the_rows(self):
        from pathlib import Path

        from smvwp import config as config_module
        from smvwp.gui import widgets
        from smvwp.gui.main_window import MainWindow
        from tests.test_home_gauge_change import sample

        case = self.case
        root = Path(case.tmp.name)
        for index in range(ROWS - 2):
            path = root / f"extra{index}"
            path.mkdir()
            config_module.add_account(case.config, f"extra{index}", str(path),
                                      data_dir=case.data_dir)
        config_module.save_config(case.data_dir, case.config)

        calls = [0]

        def counting(delegate, option, index):
            calls[0] += 1
            return QStyledItemDelegate.sizeHint(delegate, option, index)

        # 창을 만들기 전에 건다 - 그리개가 Python 쪽 sizeHint 를 거치게.
        patcher = mock.patch.object(widgets.TierRowDelegate, "sizeHint", counting, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        window = MainWindow(case.data_dir, case.config)
        self.addCleanup(window.close)
        window.resize(1400, 900)
        window.show()
        samples = {account.account_id: sample(account, 50.0 + index % 40)
                   for index, account in enumerate(case.config.accounts)}
        window._render_table(samples)
        _app().processEvents()
        table = window.table
        self.assertGreaterEqual(table.rowCount(), ROWS)
        calls[0] = 0
        window._render_table(samples)
        self.assertLessEqual(calls[0], 6 * table.rowCount() * max(_fitted(table), 1),
                             f"{table.rowCount()}줄을 다시 그리는 데 칸 크기 묻기 {calls[0]}번")


if __name__ == "__main__":
    unittest.main()
