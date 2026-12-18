"""백업 대조 - 연결한 백업 계정에서 찾는다 (2026-12-18 부터 연결이 없으면 대조하지 않는다).

아래 '왜' 는 2026-12-04 의 것 - 연결이 없어도 찾던 때. 2026-12-18 사용자 "백업 계정과 매칭 안 된 계정은
별도의 백업 계정을 쓰는 것이 아니니 관련 표현도 제거" 로 저절로 찾기는 없앴다 (`LinkOnlyTests`).

## 왜

대조는 '프로젝트' 역할에 백업 계정이 **연결된** 계정만 봤다. 실기는 역할을 정해 두지
않았고(기본값 '미정'), 그래서 `*run*/BACKUP` 아래가 백업 계정에 있어도 어디에도
나오지 않았다. 사람이 설정 창에서 계정마다 역할·연결을 맞춰야 비로소 보이는 기능은
실기에서 없는 기능이다.

- 연결이 없으면 백업 쪽으로 보이는 계정들(역할 '백업', 또는 이름에 backup·bak 이 든
  계정) 전체에서 찾는다. 찾은 곳이 어느 계정인지, 저절로 찾은 것인지 남긴다.
- 역할이 '미정' 인 계정도 run 이 있으면 대조한다 (백업 쪽 계정은 빼고).
- 백업 계정의 층 구조는 프로젝트와 다를 수 있다 - `연도/팀/과제/<항목>` 처럼 run 없이
  깊이 4 에 항목이 있으면 순회가 남기지 않아 '안 보임' 이 됐다. 프로젝트 쪽 BACKUP
  아래 이름을 지난 대조가 남겨 두고(`backup_watch`), 다음 스캔이 백업 쪽 계정에서 그
  이름의 폴더를 깊이와 무관하게 남긴다.

## run 안의 큰 폴더

run 폴더 화면에서 run 을 누르면 그 아래 1GB 넘는 폴더를 보여 준다. 순회는 깊이 제한
아래를 버리므로, run 안에서는 이 크기를 넘는 폴더를 남긴다 (`run_min_kb`).
"""

import os
import tempfile
import unittest
from pathlib import Path

from smvwp import config as config_module
from smvwp import health, scan_store, walker

GB = 1024 * 1024


def project_sizes(root="/proj"):
    return {
        root: 900 * GB,
        f"{root}/과제A": 900 * GB,
        f"{root}/과제A/LAYOUT": 800 * GB,
        f"{root}/과제A/LAYOUT/01_run_0908": 700 * GB,
        f"{root}/과제A/LAYOUT/01_run_0908/BACKUP": 600 * GB,
        f"{root}/과제A/LAYOUT/01_run_0908/BACKUP/gds_v1": 400 * GB,
        f"{root}/과제A/LAYOUT/01_run_0908/BACKUP/lvs": 200 * GB,
    }


def mirror_sizes(root="/bk"):
    # 층 구조가 다르다 - run 없이 `연도/과제/항목`.
    return {
        root: 700 * GB,
        f"{root}/2026": 700 * GB,
        f"{root}/2026/과제A": 650 * GB,
        f"{root}/2026/과제A/gds_v1": 400 * GB,
        f"{root}/2026/과제A/lvs": 200 * GB,
    }


class _Accounts(unittest.TestCase):
    """계정 몇 개와 완료된 스캔 한 세대씩."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.config = config_module.load_config(self.data_dir)

    def tearDown(self):
        self._tmp.cleanup()

    def add(self, name, kind=config_module.ACCOUNT_KIND_UNSET):
        path = self.root / name
        path.mkdir()
        # 실기(리눅스)처럼 / 로 - 이름표가 계정 경로 기준의 상대 경로라서.
        return config_module.add_account(self.config, name, path.as_posix(), data_dir=self.data_dir,
                                         kind=kind)

    def complete(self, account, sizes, generation=1):
        with scan_store.session(self.data_dir) as conn:
            root = min(sizes, key=len)
            scan_store.save_tree_entries(conn, account.account_id, generation, list(sizes.items()), root)
            scan_store.mark_generation_completed(conn, account.account_id, generation)

    def summary(self):
        return health.check_all(self.data_dir, self.config)

    def verdicts(self):
        # 이름표(`과제A / 01_run_0908`)는 계정 경로 기준이라 윈도우에서는 구분자가 달라
        # 어긋난다 - run 폴더 이름으로 찾는다.
        return {(item.account_name, item.run_path.rsplit("/", 1)[-1]): item
                for item in self.summary().items}


class LooksLikeBackupTests(unittest.TestCase):
    def account(self, name, path="/x/y", kind=config_module.ACCOUNT_KIND_UNSET):
        return config_module.Account(account_id="id", name=name, path=path, kind=kind)

    def test_names_that_say_backup(self):
        for name in ("layout_backup", "BACKUP01", "pd_bak", "bak", "cae_bkup", "eda-archive"):
            with self.subTest(name=name):
                self.assertTrue(health.looks_like_backup(self.account(name)))

    def test_the_folder_name_counts_too(self):
        self.assertTrue(health.looks_like_backup(self.account("acct7", path="/vol/pd/pd_backup")))

    def test_ordinary_names_do_not(self):
        for name in ("layout_proj", "baker", "kbak", "feedback", "pd_blk", "archer"):
            with self.subTest(name=name):
                self.assertFalse(health.looks_like_backup(self.account(name)))

    def test_the_role_wins_over_the_name(self):
        self.assertTrue(health.looks_like_backup(
            self.account("store7", kind=config_module.ACCOUNT_KIND_BACKUP)))
        self.assertFalse(health.looks_like_backup(
            self.account("old_backup", kind=config_module.ACCOUNT_KIND_PROJECT)))


class LinkOnlyTests(_Accounts):
    """2026-12-18 사용자 "백업 계정과 매칭 안 된 계정은 별도의 백업 계정을 쓰는 것이 아니니 관련 표현도
    제거" - 대조는 백업 계정을 연결해 둔 계정만. 예전(2026-12-04 ~ 12-17)에는 연결이 없으면 백업처럼
    보이는 계정 전부에서 저절로 찾았다."""

    def link(self, project, backup):
        config_module.set_backup_link(self.config, project.account_id, backup.account_id)

    def test_an_unlinked_project_is_not_compared(self):
        proj = self.add("layout_proj", config_module.ACCOUNT_KIND_PROJECT)
        bak = self.add("layout_store", config_module.ACCOUNT_KIND_BACKUP)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        self.complete(bak, mirror_sizes(bak.path.replace("\\", "/")))
        self.assertEqual(self.summary().items, [], "연결이 없는데 백업 쪽에서 찾았다")
        self.assertEqual(health.link_plan(self.config), [])

    def test_a_linked_project_says_where_and_that_it_was_not_guessed(self):
        proj = self.add("layout_proj", config_module.ACCOUNT_KIND_PROJECT)
        bak = self.add("layout_store", config_module.ACCOUNT_KIND_BACKUP)
        self.link(proj, bak)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        self.complete(bak, mirror_sizes(bak.path.replace("\\", "/")))
        item = self.verdicts()[("layout_proj", "01_run_0908")]
        self.assertEqual(item.status, health.BACKED_UP)
        self.assertEqual(item.mirror_account_id, bak.account_id)
        self.assertFalse(item.auto_link)

    def test_a_linked_account_without_a_role_is_checked(self):
        """프로젝트 쪽은 역할을 정하지 않았다 (연결 대상은 늘 역할 '백업' - `config.set_backup_link`)."""

        proj = self.add("pd_top")
        bak = self.add("pd_backup", config_module.ACCOUNT_KIND_BACKUP)
        self.link(proj, bak)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        self.complete(bak, mirror_sizes(bak.path.replace("\\", "/")))
        verdicts = self.verdicts()
        item = verdicts[("pd_top", "01_run_0908")]
        self.assertEqual(item.status, health.BACKED_UP)
        self.assertEqual(item.mirror_account_id, bak.account_id)
        # 백업 쪽 계정은 대조하지 않는다 - 거기 run 사본이 같은 과제로 두 번 나온다.
        self.assertFalse([key for key in verdicts if key[0] == "pd_backup"])

    def test_the_item_that_did_not_go_is_named(self):
        proj = self.add("pd_top")
        bak = self.add("pd_backup", config_module.ACCOUNT_KIND_BACKUP)
        self.link(proj, bak)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        mirror = mirror_sizes(bak.path.replace("\\", "/"))
        del mirror[next(path for path in mirror if path.endswith("/lvs"))]
        self.complete(bak, mirror)
        item = self.verdicts()[("pd_top", "01_run_0908")]
        self.assertEqual(item.status, health.PARTIAL)
        self.assertEqual(item.missing_items, ["lvs"])

    def test_only_the_linked_backup_is_looked_in(self):
        """다른 백업 계정에 사본이 있어도 연결한 곳만 본다 - 찾아 맞추지 않는다."""

        proj = self.add("pd_top")
        first = self.add("pd_backup", config_module.ACCOUNT_KIND_BACKUP)
        second = self.add("cae_backup", config_module.ACCOUNT_KIND_BACKUP)
        self.link(proj, first)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        self.complete(first, {first.path.replace("\\", "/"): 1})
        self.complete(second, mirror_sizes(second.path.replace("\\", "/")))
        item = self.verdicts()[("pd_top", "01_run_0908")]
        self.assertNotEqual(item.status, health.BACKED_UP)
        self.assertNotEqual(item.mirror_account_id, second.account_id)

    def test_a_project_without_a_link_says_nothing_about_backup(self):
        """예전에는 백업 쪽 계정이 없으면 프로젝트를 '연결 없음' 으로 남겼다 - 그것도 백업 말이다."""

        proj = self.add("layout_proj", config_module.ACCOUNT_KIND_PROJECT)
        other = self.add("pd_top")
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        self.complete(other, project_sizes(other.path.replace("\\", "/")))
        self.assertEqual(self.summary().items, [])

    def test_a_newer_scan_of_the_linked_backup_is_compared_again(self):
        proj = self.add("pd_top")
        bak = self.add("pd_backup", config_module.ACCOUNT_KIND_BACKUP)
        self.link(proj, bak)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        mirror = mirror_sizes(bak.path.replace("\\", "/"))
        partial = {path: kb for path, kb in mirror.items() if not path.endswith("/lvs")}
        self.complete(bak, partial)
        health.save_results(self.data_dir, self.config)
        self.complete(bak, mirror, generation=2)
        item = self.verdicts()[("pd_top", "01_run_0908")]
        self.assertEqual(item.status, health.BACKED_UP)


class WatchListTests(_Accounts):
    """대조가 끝나면 백업 쪽 계정마다 '깊어도 남길 이름' 을 남긴다."""

    def test_backup_item_names_are_left_for_the_backup_side(self):
        proj = self.add("pd_top")
        bak = self.add("pd_backup", config_module.ACCOUNT_KIND_BACKUP)
        config_module.set_backup_link(self.config, proj.account_id, bak.account_id)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        self.complete(bak, {bak.path.replace("\\", "/"): 1})
        health.save_results(self.data_dir, self.config)
        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(health.watch_names(conn, bak.account_id), {"gds_v1", "lvs"})
            self.assertEqual(health.watch_names(conn, proj.account_id), set())

    def test_a_linked_backup_gets_only_its_projects_names(self):
        proj = self.add("layout_proj", config_module.ACCOUNT_KIND_PROJECT)
        other = self.add("cae_proj", config_module.ACCOUNT_KIND_PROJECT)
        bak = self.add("layout_store", config_module.ACCOUNT_KIND_BACKUP)
        spare = self.add("cae_store", config_module.ACCOUNT_KIND_BACKUP)
        config_module.set_backup_link(self.config, proj.account_id, bak.account_id)
        config_module.set_backup_link(self.config, other.account_id, spare.account_id)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        cae = {path.replace("gds_v1", "mesh").replace("lvs", "solver"): kb
               for path, kb in project_sizes(other.path.replace("\\", "/")).items()}
        self.complete(other, cae)
        health.save_results(self.data_dir, self.config)
        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(health.watch_names(conn, bak.account_id), {"gds_v1", "lvs"})
            self.assertEqual(health.watch_names(conn, spare.account_id), {"mesh", "solver"})

    def test_the_names_stay_when_nothing_is_compared_again(self):
        """두 번째 저장은 디렉터리를 안 읽는다 - 남길 이름은 프로젝트마다 남겨 둔 것으로 (2026-12-11)."""

        from unittest.mock import patch

        proj = self.add("pd_top")
        bak = self.add("pd_backup", config_module.ACCOUNT_KIND_BACKUP)
        config_module.set_backup_link(self.config, proj.account_id, bak.account_id)
        self.complete(proj, project_sizes(proj.path.replace("\\", "/")))
        self.complete(bak, {bak.path.replace("\\", "/"): 1})
        health.save_results(self.data_dir, self.config)
        with patch("smvwp.scan_store.tree_entries", wraps=scan_store.tree_entries) as read:
            health.save_results(self.data_dir, self.config)
        self.assertEqual(read.call_count, 0)
        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(health.watch_names(conn, bak.account_id), {"gds_v1", "lvs"})

    def test_reading_before_any_check_is_empty(self):
        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(health.watch_names(conn, "nobody"), set())


def _write(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def _entries(root: Path, **options):
    outcome = walker.walk_tree(str(root), max_depth=3, **options)
    base = str(root).replace("\\", "/")
    return {path.replace("\\", "/")[len(base):]: kb for path, kb in outcome.entries}


class WatchedNamesWalkTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "bak"
        _write(self.root / "2026" / "team" / "과제A" / "gds_v1" / "cell" / "f.bin", 50_000)
        _write(self.root / "2026" / "team" / "과제A" / "notes" / "f.txt", 10)

    def tearDown(self):
        self._tmp.cleanup()

    def test_deep_folders_are_dropped_as_before(self):
        self.assertNotIn("/2026/team/과제A/gds_v1", _entries(self.root))

    def test_a_watched_name_is_kept_at_any_depth_with_its_parents(self):
        entries = _entries(self.root, watch_names={"gds_v1"})
        self.assertIn("/2026/team/과제A/gds_v1", entries)
        self.assertIn("/2026/team/과제A", entries)
        self.assertGreaterEqual(entries["/2026/team/과제A/gds_v1"], 40)
        # 그 아래까지 남기지는 않는다 - 대조는 그 이름의 폴더 크기만 본다.
        self.assertNotIn("/2026/team/과제A/gds_v1/cell", entries)
        self.assertNotIn("/2026/team/과제A/notes", entries)


class RunInsideWalkTests(unittest.TestCase):
    """run 안에서는 큰 폴더를 깊이와 무관하게 남긴다 - run 을 눌러 펼쳐 볼 수 있게."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"
        run = self.root / "과제A" / "LAYOUT" / "01_run_0908"
        _write(run / "work" / "pnr" / "big" / "f.bin", 300_000)
        _write(run / "work" / "pnr" / "small" / "f.bin", 1_000)
        _write(self.root / "과제A" / "misc" / "deep" / "er" / "big" / "f.bin", 300_000)

    def tearDown(self):
        self._tmp.cleanup()

    def test_without_a_threshold_only_the_run_children_stay(self):
        entries = _entries(self.root)
        self.assertIn("/과제A/LAYOUT/01_run_0908/work", entries)
        self.assertNotIn("/과제A/LAYOUT/01_run_0908/work/pnr", entries)

    def test_big_folders_inside_a_run_are_kept(self):
        entries = _entries(self.root, run_min_kb=200)
        self.assertIn("/과제A/LAYOUT/01_run_0908/work/pnr", entries)
        self.assertIn("/과제A/LAYOUT/01_run_0908/work/pnr/big", entries)
        self.assertNotIn("/과제A/LAYOUT/01_run_0908/work/pnr/small", entries)

    def test_outside_a_run_the_threshold_does_not_apply(self):
        entries = _entries(self.root, run_min_kb=200)
        self.assertNotIn("/과제A/misc/deep/er", entries)


class ScanSettingTests(unittest.TestCase):
    def test_the_run_threshold_is_a_setting_of_one_gigabyte(self):
        self.assertEqual(config_module.Settings().detail_scan_run_min_kb, GB)

    def test_zero_turns_it_off(self):
        ranges = {row[0]: row[1:3] for row in config_module._NUMBER_RANGES}
        self.assertEqual(ranges.get("detail_scan_run_min_kb"), (0, None))


@unittest.skipUnless(os.sep == "/", "대조는 / 경로를 본다 - 실기·CI(리눅스)에서만")
class NightlyWatchTests(unittest.TestCase):
    """두 밤 - 첫 밤의 대조가 남긴 이름을 둘째 밤의 백업 쪽 스캔이 쓴다."""

    NIGHT = None

    def setUp(self):
        from datetime import datetime

        self.NIGHT = datetime(2026, 8, 24, 23, 0)
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.data_dir = root / "data"
        proj, bak = root / "pd_top", root / "pd_backup"
        for item in ("gds_v1", "lvs"):
            _write(proj / "과제A" / "LAYOUT" / "01_run_0908" / "BACKUP" / item / "f.bin", 200_000)
            _write(bak / "2026" / "team" / "과제A" / item / "f.bin", 200_000)
        self.config = config_module.load_config(self.data_dir)
        self.config.settings.scan_engine = config_module.SCAN_ENGINE_PYTHON
        self.proj = config_module.add_account(self.config, "pd_top", str(proj), data_dir=self.data_dir)
        self.bak = config_module.add_account(self.config, "pd_backup", str(bak), data_dir=self.data_dir)
        # 대조는 연결한 계정만 (2026-12-18, 판 .18.2) · 백업 계정은 담기는 위치 아래만 (판 .18.3) ·
        # 낮 스캔을 끄면 백업이 밤에 프로젝트 뒤에 돈다 - 두 밤을 그대로 보려고.
        config_module.set_account_kind(self.config, self.bak.account_id, config_module.ACCOUNT_KIND_BACKUP)
        config_module.set_backup_link(self.config, self.proj.account_id, self.bak.account_id)
        config_module.set_backup_roots(self.config, self.bak.account_id, [str(bak / "2026")])
        self.config.settings.daytime_scan = False
        config_module.save_config(self.data_dir, self.config)

    def tearDown(self):
        self._tmp.cleanup()

    def night(self):
        from smvwp import nightly_scan

        return nightly_scan.run_nightly_scan(
            self.data_dir, self.config, bypass_window=True, clock=lambda: self.NIGHT,
            baseline_warmup_seconds=0.0)

    def test_the_second_night_finds_the_deep_copy(self):
        from smvwp import nightly_scan

        self.night()
        with scan_store.session(self.data_dir) as conn:
            self.assertEqual(health.watch_names(conn, self.bak.account_id), {"gds_v1", "lvs"})
        nightly_scan.advance_pass(self.data_dir, self.config)
        self.night()
        items = health.check_all(self.data_dir, self.config).items
        run = next(item for item in items if item.run_path.endswith("01_run_0908"))
        self.assertEqual(run.status, health.BACKED_UP)
        self.assertEqual(run.mirror_account_id, self.bak.account_id)


if __name__ == "__main__":
    unittest.main()
