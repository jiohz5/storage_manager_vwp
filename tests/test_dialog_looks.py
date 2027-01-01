"""대화상자의 모양 - 겹친 단추, 까닭 없는 빈 표, 첫 화면의 글벽, 못 알아볼 시각 (2027-01-02)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import i18n
from tests.test_gui_smoke import _app, _GuiCase


class DialogLookTests(_GuiCase):
    def setUp(self):
        super().setUp()
        i18n.set_language("ko")
        self.addCleanup(i18n.set_language, "ko")

    def shown(self, dialog):
        self.addCleanup(dialog.close)
        dialog.show()
        _app().processEvents()
        return dialog

    def test_the_speed_window_has_room_for_everything(self):
        """최소 폭을 640 으로 못박아 프리셋 단추와 알약이 겹치고 영어 이름이 잘렸다."""

        from smvwp.gui.speed_dialog import SpeedDialog

        for language in ("ko", "en"):
            i18n.set_language(language)
            dialog = self.shown(SpeedDialog(self.data_dir))
            dialog.resize(300, 300)
            _app().processEvents()
            last = max(button.mapTo(dialog, button.rect().topRight()).x() for button in dialog.preset_buttons.values())
            for chip in dialog.reach_chips.values():
                self.assertGreater(chip.mapTo(dialog, chip.rect().topLeft()).x(), last, language)
                self.assertGreaterEqual(chip.width(), chip.sizeHint().width(), language)

    def test_progress_says_why_its_table_is_empty(self):
        from smvwp.gui.scan_progress_dialog import ScanProgressDialog

        dialog = self.shown(ScanProgressDialog(self.data_dir, self.config))
        counts = {"done": 0, "pending": 0, "split": 0, "error": 0, "total": 0}
        dialog._show((dialog.account_combo.currentData(), 5, counts, [], None))
        self.assertTrue(dialog.table_note.isVisible())
        self.assertEqual(dialog.summary_label.text(), "5번째 스캔을 기다립니다")
        dialog._show((dialog.account_combo.currentData(), 5, dict(counts, total=3, pending=3), [], None))
        self.assertEqual(dialog.summary_label.text().count("스캔"), 1)

    def test_search_talks_in_the_empty_table(self):
        from smvwp.gui.search_dialog import SearchDialog

        dialog = self.shown(SearchDialog(self.data_dir, self.config))
        dialog._say("찾을 글자를 넣으세요")
        self.assertTrue(dialog.paths.note.isVisible())
        self.assertFalse(dialog.status_label.isVisible(), "같은 말을 두 번 하지 않는다")
        dialog.results.setRowCount(1)
        dialog._say("1개 찾음")
        self.assertFalse(dialog.paths.note.isVisible())
        self.assertTrue(dialog.status_label.isVisible())

    def test_the_first_window_is_not_a_wall_of_text(self):
        from smvwp.gui import first_run

        good = {"ok": True}
        with patch.object(first_run.diagnostics, "run_diagnostics", return_value=good), \
                patch.object(first_run.diagnostics, "format_report", return_value="Python: OK\n모듈 a: FAIL (없음)"):
            dialog = self.shown(first_run.FirstRunDialog(self.data_dir, self.config))
        self.assertEqual(dialog.problems, ["모듈 a: FAIL (없음)"], "손볼 줄은 펼치지 않아도 보인다")
        self.assertFalse(dialog.detail.isVisible())
        dialog.detail_btn.click()
        self.assertTrue(dialog.detail.isVisible())
        self.assertIn("Python: OK", dialog.detail.toPlainText())

    def test_diagnostics_says_it_is_working(self):
        from smvwp.gui.diagnostics_dialog import DiagnosticsDialog

        dialog = DiagnosticsDialog(self.data_dir)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.body.placeholderText(), i18n.t("diagnostics.wait"))

    def test_the_trend_has_dates_between_the_ends(self):
        from smvwp.gui import trend_view

        start = datetime(2026, 12, 1, tzinfo=timezone.utc)
        series = SimpleNamespace(started_at=start, ended_at=start + timedelta(days=28))
        written = []

        class Painter:
            def __getattr__(self, name):
                return (lambda *args: written.append(args[-1])) if name == "drawText" else (lambda *args: None)

        chart = trend_view.TrendChart()
        self.addCleanup(chart.close)
        chart._draw_dates(Painter(), trend_view.QRectF(0, 0, 800, 200), series)
        self.assertEqual(len(written), 5)
        written.clear()
        chart._draw_dates(Painter(), trend_view.QRectF(0, 0, 200, 200), series)
        self.assertEqual(len(written), 2, "좁으면 양 끝만")


class ReportStampTests(_GuiCase):
    def test_the_report_is_stamped_in_local_time_people_can_read(self):
        """원문 둘째 줄이 `2027-01-04T21:30:00+00:00` 이라 아침 6시 반 보고서가 전날 밤으로 읽혔다."""

        from smvwp import report_view, reports

        now = datetime(2027, 1, 4, 21, 30, tzinfo=timezone.utc)
        text = reports.build_daily_report(self.data_dir, self.config, now=now)
        line = text.splitlines()[1]
        self.assertTrue(line.startswith(f"{now.astimezone():%Y-%m-%d %H:%M}"), line)
        self.assertEqual(datetime.fromisoformat(report_view.parse(text).stamp), now)
