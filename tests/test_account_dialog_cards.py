"""계정관리 설정 창 - 시안 v2 5단계 (점검 4 · 5 · 6 · 13).

- 점검 4: 표 아래 전체 폭 빨간 '선택한 계정 삭제' 띠가 파일을 지우는 말로 읽혔다 -> 행 메뉴(⋯)
  안의 '목록에서 빼기', 폴더와 파일은 그대로라는 말과 함께. 이 도구는 사용자 파일을 지우지 않는다.
- 점검 5: 상세 설정 18줄이 한 줄 폼으로 이어지고 숫자 칸이 창 폭만큼 늘어졌다 -> 묶음 카드
  다섯(스캔 일정 · 동시 작업 · 수집·보관·표시 · 측정 방법 · 알림·연동), 켜고 끄는 것은 스위치,
  숫자 칸은 짧게.
- 점검 6: 상세 설정을 펼치면 창이 1000px 을 넘어 1080 화면에서 '저장' 이 화면 밖으로 -> 내용은
  스크롤 안, 저장 줄은 창 아래에 붙여 두고 바뀐 설정 수를 보인다.
- 점검 13: 표 칸마다 흰 콤보 상자 · 경로가 두 줄 -> 성격 · 연결 백업은 누르면 고르는 알약,
  경로는 한 줄(가운데 줄임) + 툴팁.
"""

from __future__ import annotations

from unittest.mock import patch

from smvwp.qt.QtCore import Qt
from smvwp.qt.QtWidgets import QComboBox, QPushButton, QSpinBox

from smvwp import config as config_module
from smvwp import i18n
from tests.test_gui_smoke import _GuiCase, _app


class _DialogCase(_GuiCase):
    def setUp(self):
        super().setUp()
        i18n.set_language("ko")
        from smvwp.gui.account_dialog import AccountDialog

        self.dialog = AccountDialog(self.data_dir, self.config)
        self.dialog.show()
        for _ in range(3):
            _app().processEvents()

    def tearDown(self):
        self.dialog.close()
        super().tearDown()

    def row_of(self, name):
        from smvwp.gui.account_dialog import ACCOUNT_COL_NAME

        table = self.dialog.account_table
        return next(row for row in range(table.rowCount()) if table.item(row, ACCOUNT_COL_NAME).text() == name)


class RemoveFromListTests(_DialogCase):
    def test_no_full_width_red_delete_button(self):
        old = i18n.t("accounts.btn.remove")
        for button in self.dialog.findChildren(QPushButton):
            with self.subTest(text=button.text()):
                self.assertNotEqual(button.text(), old)
                if button.objectName() == "danger":
                    self.assertFalse(button.isVisible(), button.text())

    def test_the_row_menu_says_files_stay(self):
        menu = self.dialog.row_menu(self.config.accounts[0].account_id)
        texts = [action.text() for action in menu.actions()]
        remove = next(action for action in menu.actions() if action.data() == "remove")
        self.assertIn(i18n.t("accounts.menu.remove"), texts)
        self.assertIn(i18n.t("accounts.menu.remove_keeps"), remove.toolTip() + remove.text())

    def test_removing_asks_then_takes_it_off_the_list_only(self):
        from smvwp.qt.QtWidgets import QMessageBox

        account = self.config.accounts[0]
        menu = self.dialog.row_menu(account.account_id)
        remove = next(action for action in menu.actions() if action.data() == "remove")
        with patch("smvwp.gui.account_dialog.QMessageBox.question", return_value=QMessageBox.Yes) as asked:
            remove.trigger()
        body = asked.call_args[0][2]
        self.assertIn(account.name, body)
        self.assertIn(i18n.t("accounts.menu.remove_keeps"), body)
        self.assertIsNone(config_module.find_account(self.config, account.account_id))
        self.assertTrue(__import__("pathlib").Path(account.path).exists(), "폴더를 건드렸다")

    def test_every_row_has_a_menu_button(self):
        from smvwp.gui.account_dialog import ACCOUNT_COL_MENU

        table = self.dialog.account_table
        for row in range(table.rowCount()):
            with self.subTest(row=row):
                self.assertIsNotNone(table.cellWidget(row, ACCOUNT_COL_MENU))


class KindChipTests(_DialogCase):
    def test_kind_is_a_chip_not_a_combo(self):
        from smvwp.gui.account_dialog import ACCOUNT_COL_KIND, ChipButton

        table = self.dialog.account_table
        for row in range(table.rowCount()):
            widget = table.cellWidget(row, ACCOUNT_COL_KIND)
            with self.subTest(row=row):
                self.assertNotIsInstance(widget, QComboBox)
                self.assertIsInstance(widget, ChipButton)

    def test_picking_from_the_chip_changes_the_kind(self):
        from smvwp.gui.account_dialog import ACCOUNT_COL_KIND

        row = self.row_of("bak")
        chip = self.dialog.account_table.cellWidget(row, ACCOUNT_COL_KIND)
        self.assertEqual(chip.text(), i18n.t("account.kind.backup"))
        account_id = next(a.account_id for a in self.config.accounts if a.name == "bak")
        unset = next(action for action in chip.menu().actions()
                     if action.data() == config_module.ACCOUNT_KIND_UNSET)
        unset.trigger()
        _app().processEvents()
        self.assertEqual(config_module.find_account(self.config, account_id).kind,
                         config_module.ACCOUNT_KIND_UNSET)

    def test_the_backup_link_is_a_chip_too(self):
        from smvwp.gui.account_dialog import ACCOUNT_COL_BACKUP, ChipButton

        row = self.row_of("proj")
        chip = self.dialog.account_table.cellWidget(row, ACCOUNT_COL_BACKUP)
        self.assertIsInstance(chip, ChipButton)
        choices = [action.text() for action in chip.menu().actions()]
        self.assertIn("bak", choices)
        bak = next(action for action in chip.menu().actions() if action.text() == "bak")
        bak.trigger()
        proj = next(a for a in self.config.accounts if a.name == "proj")
        bak_id = next(a.account_id for a in self.config.accounts if a.name == "bak")
        self.assertEqual(proj.backup_account_id, bak_id)

    def test_chips_get_the_room_they_need(self):
        from smvwp.gui.account_dialog import WIDGET_COLUMNS

        table = self.dialog.account_table
        for column in WIDGET_COLUMNS:
            for row in range(table.rowCount()):
                widget = table.cellWidget(row, column)
                with self.subTest(row=row, column=column):
                    self.assertGreaterEqual(widget.width(), widget.sizeHint().width())
                    self.assertGreaterEqual(widget.height(), widget.sizeHint().height())

    def test_the_path_stays_on_one_line(self):
        from smvwp.gui.account_dialog import ACCOUNT_COL_PATH

        table = self.dialog.account_table
        self.assertFalse(table.wordWrap())
        self.assertEqual(table.textElideMode(), Qt.ElideMiddle)
        item = table.item(0, ACCOUNT_COL_PATH)
        self.assertEqual(item.toolTip(), self.config.accounts[0].path)


class SettingCardTests(_DialogCase):
    def test_six_cards(self):
        cards = self.dialog.setting_cards
        self.assertEqual(list(cards), ["schedule", "parallel", "collect", "engine", "notify", "access"])
        for name, card in cards.items():
            with self.subTest(card=name):
                self.assertEqual(card.objectName(), "card")
                self.assertFalse(card.isHidden())

    def test_on_off_settings_are_switches(self):
        from smvwp.gui.shell import Switch

        for name in ("auto_scan_check", "weekend_through_check", "daytime_check",
                     "night_guard_check"):
            with self.subTest(name=name):
                self.assertIsInstance(getattr(self.dialog, name), Switch)

    def test_number_boxes_stay_short(self):
        for spin in self.dialog.findChildren(QSpinBox):
            with self.subTest(spin=spin.objectName() or spin.suffix()):
                self.assertLessEqual(spin.width(), 160)

    def test_the_save_row_stays_on_a_1080_screen(self):
        """창 높이가 1080 화면에 들어가고, 저장 단추는 스크롤 밖에 있다."""

        self.assertLessEqual(self.dialog.height(), 900)
        self.assertLessEqual(self.dialog.minimumSizeHint().height(), 900)
        scroll = self.dialog.scroll
        self.assertFalse(scroll.isAncestorOf(self.dialog.save_button))
        self.assertTrue(self.dialog.save_button.isVisible())


class ChangedCountTests(_DialogCase):
    def test_nothing_changed_at_first(self):
        self.assertEqual(self.dialog.changed_settings(), [])
        self.assertEqual(self.dialog.changes_label.text(), i18n.t("accounts.changes.none"))

    def test_changing_a_setting_counts_it(self):
        self.dialog.interval_spin.setValue(self.dialog.interval_spin.value() + 5)
        self.dialog.daytime_check.setChecked(not self.dialog.daytime_check.isChecked())
        self.assertEqual(len(self.dialog.changed_settings()), 2)
        self.assertIn("2", self.dialog.changes_label.text())

    def test_putting_it_back_uncounts_it(self):
        start = self.dialog.interval_spin.value()
        self.dialog.interval_spin.setValue(start + 5)
        self.dialog.interval_spin.setValue(start)
        self.assertEqual(self.dialog.changed_settings(), [])

    def test_revert_puts_every_setting_back(self):
        start = self.dialog.retention_spin.value()
        self.dialog.retention_spin.setValue(start + 3)
        self.dialog.revert_button.click()
        self.assertEqual(self.dialog.retention_spin.value(), start)
        self.assertEqual(self.dialog.changed_settings(), [])

    def test_saving_still_writes_the_settings(self):
        self.dialog.retention_spin.setValue(45)
        with patch("smvwp.gui.account_dialog.QMessageBox"):
            self.dialog._save_and_close()
        self.assertEqual(config_module.load_config(self.data_dir).settings.sample_retention_days, 45)


class EnglishTests(_DialogCase):
    def test_no_key_leaks_in_english(self):
        from smvwp.qt.QtWidgets import QLabel

        i18n.set_language("en")
        try:
            from smvwp.gui.account_dialog import AccountDialog

            dialog = AccountDialog(self.data_dir, self.config)
            self.addCleanup(dialog.close)
            texts = [w.text() for w in dialog.findChildren(QLabel)] + [w.text() for w in dialog.findChildren(QPushButton)]
            for text in texts:
                with self.subTest(text=text):
                    self.assertNotRegex(text, r"\baccounts?\.[a-z_.]+\b")
        finally:
            i18n.set_language("ko")
