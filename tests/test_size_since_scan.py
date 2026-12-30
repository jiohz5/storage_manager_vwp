"""현황의 '잰 합계' 칸 (판 .30.1) - 줄어들지 않은 것을 줄었다고 하지 않는다.

2026-12-30 사용자 "잰 합계 22.0 TB · 지금 16.1 TB (-5.8 TB) 이렇게 되어 있는데 왜 줄어든 거지? 못 읽은 것은 포기해서
그런 건가, 왜 저렇게 큰 차이가 나는지 모르겠음".

칸은 **서로 다른 두 자** 를 뺐다 - 파일 크기를 더한 값과 df (또는 quota) 가 말하는 값. 두 값은 스캔을 끝낸 그 순간에도
다르다 (계정 아래에 따로 걸린 볼륨 · 중복 제거 · 스냅샷). 바뀐 양은 df 끼리, 그때와 지금을 견줘야 나온다."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from smvwp import paths, scan_overview
from smvwp.locales import en, ko
from tests.test_scan_overview import entry, overview

GB = 1024 * 1024
TB = 1024 * GB
NOW = datetime(2026, 12, 30, 14, 0)
MOUNTS = """filer:/vol/a /u/a nfs rw 0 0
filer:/vol/a_sim /u/a/sim nfs rw 0 0
filer:/vol/a_lib /u/a/lib nfs rw 0 0
filer:/vol/a /u/a/.snapshot nfs rw 0 0
filer:/vol/ab /u/ab nfs rw 0 0
"""


def item(measured, then, now, mount="/u/a", quota=None, account=None, **extra):
    sample = SimpleNamespace(ok=True, used_kb=now, mount_point=mount, quota_used_kb=quota)
    row = entry("a", last="2026-12-30T01:24:00", current_measured_kb=measured, used_kb_at_scan=then, **extra)
    return overview([row], NOW, samples={"a": sample}).accounts[0]


class ChangeTests(unittest.TestCase):
    def test_what_the_user_saw_is_not_a_decrease(self):
        """잰 합계 22.0 TB, 스캔을 끝낸 때도 지금도 df 는 16.1 TB - 바뀐 것이 없다."""

        seen = item(22 * TB, int(16.1 * TB), int(16.1 * TB))
        self.assertEqual(seen.changed_kb, 0)
        text = scan_overview.size_text(seen)
        self.assertNotIn("5.9", text)
        self.assertNotIn("-", text)
        self.assertIn("22.0 TB", text)
        self.assertIn("df 16.1 TB", text, "df 의 값은 따로 말한다")

    def test_the_change_is_between_two_readings_of_the_same_ruler(self):
        seen = item(22 * TB, int(16.0 * TB), int(16.0 * TB) + 300 * GB)
        self.assertEqual(seen.changed_kb, 300 * GB)
        self.assertIn("+300.0 GB", scan_overview.size_text(seen))

    def test_when_the_rulers_agree_df_is_not_repeated(self):
        text = scan_overview.size_text(item(10 * TB, 10 * TB + 50 * GB, 10 * TB + 90 * GB))
        self.assertNotIn("df", text)
        self.assertIn("+40.0 GB", text)

    def test_a_scan_that_left_no_reading_claims_no_change(self):
        seen = item(22 * TB, None, 16 * TB)
        self.assertIsNone(seen.changed_kb)
        self.assertEqual(scan_overview.size_text(seen), "22.0 TB · df 16.0 TB")

    def test_quota_is_named_as_quota(self):
        self.assertIn("quota 16.0 TB", scan_overview.size_text(item(22 * TB, 16 * TB, 90 * TB, "/u", 16 * TB)))

    def test_a_shared_filesystem_says_only_the_sum(self):
        self.assertEqual(scan_overview.size_text(item(22 * TB, 90 * TB, 91 * TB, "/u")), "22.0 TB")


class WhyTests(unittest.TestCase):
    """까닭은 툴팁에 - 못 읽은 곳은 잰 합계를 **작게** 만들 뿐이다."""

    def test_more_files_than_df_says_so_and_clears_the_unread(self):
        lines = "\n".join(scan_overview.size_gap(item(22 * TB, 16 * TB, 16 * TB)))
        self.assertIn("6.0 TB", lines)
        self.assertIn("줄어든 것이 아니", lines)
        self.assertIn("못 읽은 곳", lines)

    def test_less_files_than_df_points_at_what_was_not_read(self):
        lines = "\n".join(scan_overview.size_gap(item(10 * TB, 16 * TB, 16 * TB)))
        self.assertIn("못 읽은 곳", lines)
        self.assertIn("스냅샷", lines)
        self.assertNotIn("줄어든 것이 아니", lines)

    def test_no_gap_no_line(self):
        self.assertEqual(scan_overview.size_gap(item(16 * TB, 16 * TB, 16 * TB)), [])

    def test_volumes_mounted_under_the_account_are_named(self):
        """df 는 계정이 올라탄 볼륨만 센다. 스캔은 그 아래에 따로 걸린 볼륨도 걷는다."""

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "mounts"
            source.write_text(MOUNTS, encoding="utf-8")
            self.assertEqual(paths.mounts_under("/u/a", source), ["/u/a/lib", "/u/a/sim"], "스냅샷 · 옆 계정은 빼고")
            self.assertEqual(paths.mounts_under("/u/a/", source), ["/u/a/lib", "/u/a/sim"])
            self.assertEqual(paths.mounts_under("", source), [])
        with patch.object(paths, "mounts_under", return_value=["/u/a/lib", "/u/a/sim"]):
            lines = "\n".join(scan_overview.size_gap(item(22 * TB, 16 * TB, 16 * TB)))
        self.assertIn("sim", lines)
        self.assertIn("2곳", lines)

    def test_a_backup_measured_only_under_its_places_is_not_a_gap(self):
        """담기는 위치 아래만 재는 백업 계정 - df 보다 작은 것이 당연하다."""

        from smvwp import config as config_module

        account = config_module.Account(account_id="a", name="a", path="/u/a",
                                        kind=config_module.ACCOUNT_KIND_BACKUP, backup_roots=["/u/a/in"])
        sample = SimpleNamespace(ok=True, used_kb=90 * TB, mount_point="/u/a", quota_used_kb=None)
        row = entry("a", last="2026-12-30T01:24:00", current_measured_kb=2 * TB, used_kb_at_scan=90 * TB)
        seen = scan_overview._coverage(row, account, None, sample, False)
        self.assertEqual(scan_overview.size_text(seen), "2.0 TB")
        self.assertEqual(scan_overview.size_gap(seen), [])

    def test_the_words_exist_in_both_languages(self):
        for key in ("overview.size.since", "overview.size.with_df", "overview.size.gap_more", "overview.size.gap_less",
                    "overview.size.why_more", "overview.size.why_less", "overview.size.why_mounts"):
            self.assertIn(key, ko.STRINGS)
            self.assertIn(key, en.STRINGS)
        self.assertNotIn("overview.size.with_now", ko.STRINGS)


if __name__ == "__main__":
    unittest.main()
