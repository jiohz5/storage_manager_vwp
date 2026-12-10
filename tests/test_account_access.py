"""계정관리 창의 '관리자 · 계정 세트' (2026-12-08) - 관리자 목록과 `--userset` 세트를 창에서.

예전에는 세트(`usersets.conf`)를 손으로 만들어야 했고 관리자는 설정 파일에만 있었다.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import admin_user, config as config_module, i18n, scope
from tests.test_account_dialog_cards import _DialogCase


class SetFileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)

    def test_sets_round_trip_through_the_shared_file_in_order(self):
        sets = [("cae", ["cae_*", "proj_b"]), ("backup", ["bak_01"])]
        path = scope.write_usersets(self.data_dir, sets)
        self.assertEqual(path, self.data_dir / scope.USERSETS_FILE)
        self.assertEqual(scope.read_shared(self.data_dir), sets)
        text = path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#"))
        self.assertIn("cae: cae_*, proj_b\n", text)
        # `--userset` 이 읽는 그 파일이다.
        found = scope.read_usersets(self.data_dir, home=self.data_dir / "home")
        self.assertEqual(found["cae"][0], ["cae_*", "proj_b"])

    def test_no_file_is_no_sets(self):
        self.assertEqual(scope.read_shared(self.data_dir / "nowhere"), [])

    def test_names_that_the_file_or_the_shell_cannot_carry(self):
        for name in ("cae", "team-a", "백업"):
            self.assertTrue(scope.valid_set_name(name), name)
        for name in ("", "my set", "a:b", "a=b", "#x", "a,b"):
            self.assertFalse(scope.valid_set_name(name), name)


class AccessCardTests(_DialogCase):
    def test_the_card_shows_the_admins_and_who_you_are(self):
        self.assertIn("access", self.dialog.setting_cards)
        self.assertEqual(self.dialog.admin_edit.text(), "jioh")
        self.assertIn("jioh", self.dialog.admin_note.text())
        self.assertEqual(self.dialog.admin_note.objectName(), "caption")

    def test_leaving_yourself_out_warns_on_the_card(self):
        self.dialog.admin_edit.setText("kim")
        self.assertEqual(self.dialog.admin_note.objectName(), "captionWarn")
        self.assertIn("accounts.admin_users", self.dialog.changed_settings())

    def test_saving_keeps_the_admins_tidy(self):
        self.dialog.admin_edit.setText("jioh,kim  kim")
        with patch("smvwp.gui.account_dialog.QMessageBox"):
            self.dialog._save_and_close()
        saved = config_module.load_config(self.data_dir).settings.admin_users
        self.assertEqual(saved, "jioh, kim")
        self.assertEqual(admin_user.admins_in(self.data_dir), ["jioh", "kim"])

    def test_leaving_yourself_out_asks_and_no_keeps_everything(self):
        from smvwp.qt.QtWidgets import QMessageBox

        self.dialog.admin_edit.setText("kim")
        with patch("smvwp.gui.account_dialog.QMessageBox.question", return_value=QMessageBox.No) as ask:
            self.dialog._save_and_close()
        ask.assert_called_once()
        self.assertEqual(config_module.load_config(self.data_dir).settings.admin_users, "jioh")

    def test_sets_are_edited_counted_and_saved_to_the_shared_file(self):
        names = [account.name for account in self.config.accounts]
        editor = self.dialog.userset_editor
        self.assertEqual(editor.sets(), [])
        editor.add_row()
        row = editor.table.rowCount() - 1
        editor.table.item(row, 0).setText("mine")
        editor.table.item(row, 1).setText(names[0])
        self.assertEqual(editor.sets(), [("mine", [names[0]])])
        self.assertEqual(editor.table.item(row, 2).text(), i18n.t("usersets.match", count=1))
        self.assertIn("accounts.usersets", self.dialog.changed_settings())
        with patch("smvwp.gui.account_dialog.QMessageBox"):
            self.dialog._save_and_close()
        self.assertEqual(scope.read_shared(self.data_dir), [("mine", [names[0]])])

    def test_a_word_that_matches_nothing_says_so(self):
        editor = self.dialog.userset_editor
        editor.set_sets([("none", ["zzz_*"])])
        self.assertEqual(editor.table.item(0, 2).text(), i18n.t("usersets.no_match"))
        from smvwp import tiers
        from smvwp.gui import theme

        self.assertEqual(editor.table.item(0, 2).foreground().color().name().lower(),
                         theme.tier_text(tiers.WARN).lower())

    def test_where_the_sets_go_is_a_chip_and_the_path_is_in_its_tooltip(self):
        where = self.dialog.userset_editor.where
        self.assertEqual(where.text(), i18n.t("accounts.usersets_where"))
        self.assertIn(str(scope.shared_file(self.data_dir)), where.toolTip())
        self.assertLess(len(where.text()), 40)

    def test_bad_or_repeated_names_stop_the_save(self):
        editor = self.dialog.userset_editor
        editor.set_sets([("my set", ["a"]), ("x", ["a"]), ("X", ["b"])])
        problems = editor.problems()
        self.assertEqual(len(problems), 2)
        with patch("smvwp.gui.account_dialog.QMessageBox") as box:
            self.dialog._save_and_close()
        box.critical.assert_called_once()
        self.assertFalse(scope.shared_file(self.data_dir).exists())

    def test_untouched_sets_do_not_rewrite_a_hand_made_file(self):
        path = scope.shared_file(self.data_dir)
        path.write_text("# 손으로 쓴 주석\ncae: x\n", encoding="utf-8")
        from smvwp.gui.account_dialog import AccountDialog

        dialog = AccountDialog(self.data_dir, self.config)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.userset_editor.sets(), [("cae", ["x"])])
        dialog.retention_spin.setValue(dialog.retention_spin.value() + 1)
        with patch("smvwp.gui.account_dialog.QMessageBox"):
            dialog._save_and_close()
        self.assertIn("손으로 쓴 주석", path.read_text(encoding="utf-8"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
