"""계정을 볼륨 단위로 묶는다.

실측이 이 단위를 정했다. **한 디렉터리를 프로세스로 쪼개도 빨라지지 않는데**,
서로 다른 디렉터리 둘을 동시에 돌리면 처리량이 배가 됐다. 차이는 볼륨이다 -
NetApp 은 볼륨 단위로 처리 능력이 갈리므로 같은 볼륨 안에서는 아무리 나눠도
그 볼륨의 한계를 넘지 못한다.

  같은 볼륨: 동시 4 -> 36.0s / 동시 8 -> 35.7s / 동시 16 -> 37.1s (안 늘어남)
  다른 볼륨: 각각 36s 로 처리량 2배

그래서 "계정 N개 동시"가 아니라 **"볼륨마다 하나씩, 볼륨끼리 동시에"** 가 맞다.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from smvwp import paths

# 사내 실제 모양을 본떴다 - filer 이름이 섞여 있고 일부 계정은 볼륨을 공유한다.
MOUNTS = """\
/dev/sda2 / xfs rw,relatime 0 0
ecfiler:/vol/cae /user/cae nfs4 rw,relatime 0 0
ecfiler:/vol/cae /user/cae_sub nfs4 rw,relatime 0 0
ecfiler2:/vol/proj /user/proj nfs4 rw,relatime 0 0
nas03:/vol/backup /user/backup nfs4 rw,relatime 0 0
/dev/sdb1 /var/lib/smvwp ext4 rw,relatime 0 0
"""


class VolumeKeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mounts = Path(self.tmp.name) / "mounts"
        self.mounts.write_text(MOUNTS, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _key(self, path):
        return paths.volume_key(Path(path), source=self.mounts)

    def test_export_is_the_volume(self):
        self.assertEqual(self._key("/user/cae/projA"), "ecfiler:/vol/cae")
        self.assertEqual(self._key("/user/proj/projB"), "ecfiler2:/vol/proj")

    def test_same_export_mounted_twice_is_one_volume(self):
        """마운트 지점이 달라도 같은 export 면 같은 저장소다.

        여기서 갈라 보면 같은 볼륨을 동시에 두들기면서 빨라졌다고 착각한다."""

        self.assertEqual(
            self._key("/user/cae/x"), self._key("/user/cae_sub/y")
        )

    def test_different_filers_are_different_volumes(self):
        keys = {
            self._key("/user/cae/x"),
            self._key("/user/proj/x"),
            self._key("/user/backup/x"),
        }
        self.assertEqual(len(keys), 3)

    def test_local_path_uses_its_device(self):
        self.assertEqual(self._key("/var/lib/smvwp"), "/dev/sdb1")

    def test_longest_mount_point_wins(self):
        """`/` 와 `/user/cae` 가 둘 다 접두사면 긴 쪽이 실제 마운트다."""

        self.assertEqual(self._key("/user/cae/deep/path"), "ecfiler:/vol/cae")

    def test_unknown_environment_falls_back_to_the_path(self):
        """모를 때는 **서로 다른 볼륨으로** 본다.

        같은 볼륨을 다르게 보면 조금 느려질 뿐이지만, 다른 볼륨을 같다고 보면
        병렬을 통째로 포기하게 된다."""

        first = paths.volume_key(Path("/a/x"), source=Path("/nope"))
        second = paths.volume_key(Path("/b/y"), source=Path("/nope"))
        self.assertNotEqual(first, second)


class GroupingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mounts = Path(self.tmp.name) / "mounts"
        self.mounts.write_text(MOUNTS, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_accounts_group_by_storage_not_by_name(self):
        grouped = paths.group_by_volume(
            [
                ("acct_a", "/user/cae/a"),
                ("acct_b", "/user/cae_sub/b"),     # 같은 export
                ("acct_c", "/user/proj/c"),
                ("acct_d", "/user/backup/d"),
            ],
            source=self.mounts,
        )
        self.assertEqual(len(grouped), 3)
        self.assertEqual(grouped["ecfiler:/vol/cae"], ["acct_a", "acct_b"])
        self.assertEqual(grouped["ecfiler2:/vol/proj"], ["acct_c"])

    def test_order_is_preserved_within_a_group(self):
        """공정성 순환이 정한 순서를 뒤집으면 안 된다."""

        grouped = paths.group_by_volume(
            [("second", "/user/cae/2"), ("first", "/user/cae/1")],
            source=self.mounts,
        )
        self.assertEqual(grouped["ecfiler:/vol/cae"], ["second", "first"])

    def test_empty_input(self):
        self.assertEqual(paths.group_by_volume([], source=self.mounts), {})


class NightLaneTests(unittest.TestCase):
    """밤 · 주말은 한 볼륨에서도 2~3 갈래 (2026-12-16 사용자 "같은 볼륨에 있는 계정 2~3개씩 함께 돌려도
    좋음 - 밤은 명백히 사람이 없을 것, 주말 주간엔 출근해도")."""

    def lanes(self, volumes, per_volume, parallel=8):
        from unittest.mock import patch

        from smvwp import nightly_scan

        with patch.object(nightly_scan, "group_accounts_by_volume", return_value=volumes):
            return nightly_scan.plan_lanes([name for volume in volumes for name in volume], parallel, per_volume)

    def test_lanes_are_what_can_really_run_together(self):
        volumes = [["a", "b", "c"], ["x"]]
        self.assertEqual([self.lanes(volumes, per_volume) for per_volume in (1, 2, 3)], [2, 3, 4])
        self.assertEqual(self.lanes(volumes, 3, parallel=2), 2, "설정한 갈래가 상한")
        self.assertEqual(self.lanes([["a", "b"]], 1), 1)

    def test_only_the_weekday_daytime_takes_a_volume_one_by_one(self):
        from types import SimpleNamespace

        from smvwp import config as config_module, nightly_scan

        settings = SimpleNamespace(night_volume_accounts=3)
        self.assertEqual(nightly_scan.night_per_volume(settings, daytime=False, weekend_night=False), 3)
        self.assertEqual(nightly_scan.night_per_volume(settings, daytime=False, weekend_night=True), 3)
        self.assertEqual(nightly_scan.night_per_volume(settings, daytime=True, weekend_night=False), 1)
        self.assertEqual(config_module.Settings().night_volume_accounts, 3)

    def test_the_old_default_in_a_saved_file_is_raised_once(self):
        """설정 창에서 저장한 적이 있으면 2 가 파일에 적혀 있다 - 판 .24.1 이 3 으로 올린다. 1 은 고른 값."""

        from smvwp import config as config_module

        for saved, revision, expected in ((2, 1, 3), (1, 1, 1), (2, 2, 2)):
            settings = config_module._settings_from_dict(
                {"night_volume_accounts": saved, "settings_revision": revision})
            self.assertEqual(settings.night_volume_accounts, expected, (saved, revision))


class MountsReadOnceTests(unittest.TestCase):
    """2026-12-07 실기 `[SM W-QBPW3-RVHBK-1.6]` · `-2.4` - 화면 멈춤의 자리가 `paths._mount_entries`
    의 read_text 였다. 창이 상세 스캔 현황을 그릴 때 볼륨을 세느라 계정마다 `/proc/mounts` 를
    읽었다. 이제 1분에 한 번만 읽는다 (`MOUNTS_TTL_SECONDS`)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mounts = Path(tmp.name) / "mounts"
        self.mounts.write_text(MOUNTS, encoding="utf-8")
        self.reads = []
        original = Path.read_text
        mounts = self.mounts

        def counted(path, *args, **kwargs):
            if path == mounts:
                self.reads.append(path)
            return original(path, *args, **kwargs)

        # 심링크를 따라가는 길(리눅스)로 - 개발 PC(윈도)에서도 같은 것을 센다
        for patcher in (patch.object(paths, "PROC_MOUNTS", self.mounts),
                        patch.object(paths, "_mounts_cache", None, create=True),
                        patch.object(paths, "FOLLOWS_LINKS", True),
                        patch.object(paths.os.path, "realpath", lambda path, **_options: path),
                        patch.object(Path, "read_text", counted)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def accounts(self, count):
        return [(f"acct_{index}", f"/user/{('cae', 'proj', 'backup')[index % 3]}/a{index}")
                for index in range(count)]

    def test_many_accounts_read_the_mounts_once(self):
        grouped = paths.group_by_volume(self.accounts(30))
        self.assertEqual(len(grouped), 3)
        self.assertEqual(len(self.reads), 1)

    def test_the_next_drawing_within_a_minute_reads_nothing(self):
        paths.group_by_volume(self.accounts(5))
        paths.group_by_volume(self.accounts(5))
        paths.filesystem_type(Path("/user/cae/x"))
        self.assertEqual(len(self.reads), 1)

    def test_after_a_minute_it_reads_again(self):
        self.assertEqual(paths.volume_key(Path("/user/cae/x")), "ecfiler:/vol/cae")
        self.mounts.write_text(MOUNTS.replace("ecfiler:/vol/cae /user/cae ", "newfiler:/vol/cae /user/cae "),
                               encoding="utf-8")
        later = paths.time.monotonic() + paths.MOUNTS_TTL_SECONDS + 1
        with patch.object(paths.time, "monotonic", return_value=later):
            self.assertEqual(paths.volume_key(Path("/user/cae/x")), "newfiler:/vol/cae")
        self.assertEqual(len(self.reads), 2)

    def test_a_given_file_is_always_read(self):
        """시험·진단이 파일을 주면 그것을 그대로 읽는다 (1분 캐시는 `/proc/mounts` 만)."""

        paths.volume_key(Path("/user/cae/x"), source=self.mounts)
        paths.volume_key(Path("/user/cae/x"), source=self.mounts)
        self.assertEqual(len(self.reads), 2)


ACCOUNT_MOUNTS = """\
/dev/sda2 / xfs rw,relatime 0 0
filer1:/vol/proj /proj nfs rw,vers=3 0 0
filer1:/vol/abc /proj/abc nfs rw,vers=3 0 0
filer1:/vol/sub /proj/abc/u1/sub nfs4 rw 0 0
filer2:/vol/home/alice /home/alice nfs rw 0 0
filer2:/vol/home/bob /home/bob nfs rw 0 0
auto.def /proj/def autofs rw 0 0
/dev/sdb1 /local xfs rw 0 0
"""


class AccountMountTests(unittest.TestCase):
    """2026-12-10 "서버 부하 이력에 nfs 전 계정 마운트를 체크할 필요가 있나 - 53초 중 48초가 마운트,
    해당 안 되는 계정까지 읽느라" - 표본도 창도 우리 계정이 올라탄 마운트만."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.mounts = Path(tmp.name) / "mounts"
        self.mounts.write_text(ACCOUNT_MOUNTS, encoding="utf-8")

    def test_the_deepest_mount_holding_each_account_and_mounts_under_it(self):
        chosen = paths.account_mount_points(["/proj/abc/u1"], source=self.mounts)
        self.assertEqual(chosen, {"/proj/abc", "/proj/abc/u1/sub"})   # /proj 는 남의 것

    def test_other_peoples_mounts_local_disks_and_unmounted_autofs_are_left_out(self):
        chosen = paths.account_mount_points(["/proj/def/u2", "/local/u3", "/home/alice"],
                                            source=self.mounts)
        self.assertEqual(chosen, {"/home/alice"})
        self.assertEqual(paths.account_mount_points([], source=self.mounts), set())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
