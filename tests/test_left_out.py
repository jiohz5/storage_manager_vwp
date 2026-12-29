"""다 잰 뒤에도 어디를 못 읽었고 무엇을 뺐는지 남는다 (2026-12-29).

사용자: "어디를 못 읽었는지도 좀 잘 보여 줘. 다 돌았는데 제외한 dir 이 뭔지 좀". 그때까지는

- 폴더마다 보기 다섯 곳만 남기고 나머지는 수만 셌다,
- 15분 안에 못 끝나 나눠 잰 큰 폴더는, 먼저 끝난 아래 폴더에서 못 읽은 곳을 통째로 버렸다,
- 통째로 못 잰 폴더는 **재는 중인 바퀴**에서만 찾아, 바퀴가 끝나는 순간 화면과 보고서에서 사라졌다,
- 스냅샷 · 링크 · 담기는 위치 밖 · 낱개 파일은 뺐다는 말이 아무 데도 없었다.
"""

from __future__ import annotations

import errno
import os
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import answers, dir_memo, i18n, left_out, nightly_scan, partial_read, reports, scan_status, scan_store, unread
from smvwp import config as config_module
from smvwp import walker
from smvwp.scan_store import left_rows

NIGHT = datetime(2026, 12, 29, 22, 5)
MB = 1024 * 1024


def closed(*names, slow=None, error=None):
    """이름이 `names` 로 끝나는 폴더는 열리지 않는다. `slow` = `{이름: 첫 걷기에서 쉴 초}`."""

    real, left = os.scandir, dict(slow or {})

    def scandir(path="."):
        text = str(path)
        if any(text.endswith(name) for name in names):
            raise error or PermissionError(errno.EACCES, "Permission denied", text)
        for name in list(left):
            if text.endswith(name):
                time.sleep(left.pop(name))
        return real(path)

    return patch.object(os, "scandir", scandir)


class _Case(unittest.TestCase):
    ACCOUNT = "a1"

    def setUp(self):
        i18n.set_language("ko")
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "acct"
        self.root.mkdir()
        self.data = self.tmp / "data"
        self.config = config_module.load_config(self.data)
        self.account = config_module.Account(name="cae", path=str(self.root), account_id=self.ACCOUNT, kind="project")
        self.config.accounts = [self.account]
        config_module.save_config(self.data, self.config)

    def folders(self, *names):
        for name in names:
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def file(self, name, size):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    def night(self, status="done", clock=NIGHT):
        result = nightly_scan.run_nightly_scan(self.data, self.config, clock=lambda: clock)
        self.assertEqual([outcome.baseline_status for outcome in result.accounts], [status])
        return result

    def listing(self):
        return unread.load(self.data, self.account)

    def places(self, *stages):
        """`{계정 안 경로: 자리}` - 단계를 주면 그 단계만."""

        return {os.path.relpath(place.path, self.root).replace("\\", "/"): place
                for place in self.listing().places if not stages or place.stage in stages}


class WalkTests(unittest.TestCase):
    """순회가 못 읽은 곳과 뺀 폴더를 이름으로 넘긴다."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "acct"
        (self.root / "open").mkdir(parents=True)

    def walk(self, **options):
        from smvwp import snapshots

        options.setdefault("exclude", snapshots.is_snapshot_dir)
        return walker.walk_tree(str(self.root), max_depth=2, workers=2, **options)

    def rows(self, outcome, kind):
        return sorted(row for row in outcome.left_out if row.kind == kind)

    def test_every_folder_it_could_not_open_is_named(self):
        for index in range(12):
            (self.root / "open" / f"secret{index:02d}").mkdir()
        real = os.scandir

        def scandir(path="."):
            if "secret" in str(path):
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real(path)

        with patch.object(os, "scandir", scandir):
            outcome = self.walk()
        rows = self.rows(outcome, left_out.DIR)
        self.assertEqual([os.path.basename(row.path) for row in rows], [f"secret{n:02d}" for n in range(12)])
        self.assertEqual({row.reason for row in rows}, {partial_read.DENIED})
        self.assertEqual({row.uid for row in rows}, {os.stat(self.root).st_uid}, "주인은 이미 한 stat 에서")

    def test_past_the_limit_it_only_counts(self):
        for index in range(6):
            (self.root / "open" / f"secret{index}").mkdir()
        with closed(*(f"secret{n}" for n in range(6))), patch.dict(left_out.KEPT_PER_WALK, {left_out.DIR: 4}):
            outcome = self.walk()
        self.assertEqual(len(self.rows(outcome, left_out.DIR)), 4)
        self.assertEqual([(row.path, row.count) for row in self.rows(outcome, left_out.MORE)], [(str(self.root), 2)])

    def test_files_it_could_not_ask_about_are_one_line_per_folder(self):
        """실행 권한(x)이 없는 폴더는 이름만 보이고 파일 정보는 하나도 안 나온다 - 파일 만 개면 만 줄이었다."""

        for index in range(30):
            (self.root / "open" / f"f{index}.dat").write_bytes(b"x")
        real = os.scandir

        class Entry:
            def __init__(self, entry):
                self._entry, self.name, self.path = entry, entry.name, entry.path

            def is_dir(self, follow_symlinks=True):
                return self._entry.is_dir(follow_symlinks=follow_symlinks)

            def is_symlink(self):
                return self._entry.is_symlink()

            def stat(self, follow_symlinks=True):
                raise PermissionError(errno.EACCES, "Permission denied", self.path)

        class Listing:
            def __init__(self, path):
                self._inner = real(path)

            def __enter__(self):
                return iter([Entry(entry) for entry in self._inner])

            def __exit__(self, *_exc):
                self._inner.close()

        with patch.object(walker.os, "scandir", Listing):
            outcome = self.walk()
        rows = self.rows(outcome, left_out.FILE)
        self.assertEqual([(os.path.basename(row.path), row.count, row.reason) for row in rows],
                         [("open", 30, partial_read.DENIED)])
        self.assertTrue(rows[0].note.endswith(".dat"))
        self.assertEqual(outcome.unreadable, 30)

    def test_folders_left_out_by_rule_are_named(self):
        (self.root / "open" / ".snapshot_daily" / "x").mkdir(parents=True)
        outcome = self.walk()
        self.assertEqual([os.path.basename(row.path) for row in self.rows(outcome, left_out.SNAPSHOT)],
                         [".snapshot_daily"])
        self.assertFalse(outcome.partial, "규칙으로 뺀 것은 못 읽은 것이 아니다")

    def test_a_remembered_folder_still_names_what_the_rule_left_out(self):
        """백업 계정은 바뀌지 않은 폴더를 다시 읽지 않는다 - 그래도 뺀 것은 말한다."""

        (self.root / "open" / ".snapshot").mkdir()
        old = time.time() - 3 * 86400
        for folder, _dirs, _files in os.walk(self.root):
            os.utime(folder, (old, old))
        store = dir_memo.Store(self.root.parent / "data", "a1", 30)
        for turn in range(2):
            memo = store.load(str(self.root))
            outcome = self.walk(memo=memo)
            store.save(memo)
            with self.subTest(turn=turn):
                self.assertEqual(len(self.rows(outcome, left_out.SNAPSHOT)), 1)
        self.assertGreater(memo.reused, 0)

    def test_loose_files_of_a_folder_it_had_to_cut(self):
        (self.root / "slow" / "x").mkdir(parents=True)
        (self.root / "loose.tar").write_bytes(b"x" * 4 * MB)
        with closed(slow={"slow": 1.2}):
            outcome = self.walk(timeout_seconds=0.4)
        self.assertFalse(outcome.completed)
        count, size_kb = outcome.loose
        self.assertEqual(count, 1)
        self.assertGreaterEqual(size_kb, 4 * 1024)


class LapTests(_Case):
    """바퀴를 끝낸 뒤 목록에 무엇이 있나 - 진짜 밤 실행으로."""

    def test_a_finished_lap_lists_every_folder_it_could_not_open(self):
        self.folders(*(f"open/secret{n}" for n in range(8)), "closed_top")
        self.file("open/f.dat", 1000)
        with closed(*(f"secret{n}" for n in range(8)), "closed_top"):
            self.night()
        places = self.places(unread.STAGE_TOP, unread.STAGE_INNER)
        self.assertEqual(sorted(places), sorted([f"open/secret{n}" for n in range(8)] + ["closed_top"]))
        self.assertEqual(places["closed_top"].stage, unread.STAGE_TOP)
        self.assertFalse(places["closed_top"].minor, "통째로 못 연 맨 위 폴더 - 크기를 모르는데 '참고' 로 흐려졌다")
        self.assertEqual(sum(place.more for place in places.values()), 0, "수만 센 것이 없다")
        self.assertTrue(self.listing().whole)

    def test_a_folder_that_had_to_be_cut_keeps_what_its_finished_parts_could_not_read(self):
        """실기의 큰 폴더는 15분을 넘겨 나뉜다. 나눌 때 먼저 끝난 아래 폴더에서 못 읽은 곳이 통째로 사라졌다."""

        self.folders("big/a_done/secret", "big/z_slow/x")
        self.file("big/a_done/f.dat", 3 * MB)
        self.file("big/loose.tar", 5 * MB)
        self.config.settings.detail_task_timeout_seconds = 1
        with closed("secret", slow={"z_slow": 1.6}):
            self.night()
        with scan_store.session(self.data) as conn:
            split = [row["path"] for row in conn.execute("SELECT path FROM scan_checkpoints WHERE status = 'split'")]
        self.assertEqual([os.path.basename(path) for path in split], ["big"], "이 시험은 나뉘어야 뜻이 있다")
        places = self.places()
        self.assertEqual(places["big/a_done/secret"].stage, unread.STAGE_INNER)
        loose = places["big"]
        self.assertEqual((loose.stage, loose.files), (unread.STAGE_LOOSE, 1))
        self.assertGreaterEqual(loose.size_kb, 5 * 1024)

    def test_the_entrance_names_what_it_did_not_go_into(self):
        self.folders("run", ".snapshot_daily/x")
        self.file("run/f.dat", 1000)
        self.file("tape.tar", 7 * MB)
        self.file("note.txt", 10)
        self.night()
        places = self.places()
        self.assertEqual(places[".snapshot_daily"].stage, unread.STAGE_SNAPSHOT)
        loose = places["."]
        self.assertEqual((loose.stage, loose.files), (unread.STAGE_LOOSE, 2))
        self.assertGreaterEqual(loose.size_kb, 7 * 1024)
        self.assertEqual(sorted(places), [".", ".snapshot_daily"])
        self.assertTrue(all(place.skipped for place in places.values()), "못 읽은 곳이 아니라 뺀 곳이다")

    def test_a_backup_account_names_what_is_outside_its_places(self):
        self.folders("2026/teamA/f", "2026/teamB", "2025/old", ".snapshot")
        self.account.kind = "backup"
        self.account.backup_roots = [str(self.root / "2026" / "teamA")]
        config_module.save_config(self.data, self.config)
        self.night()
        places = self.places()
        self.assertEqual({name for name, place in places.items() if place.stage == unread.STAGE_OUTSIDE},
                         {"2025", "2026/teamB"})
        self.assertEqual(places[".snapshot"].stage, unread.STAGE_SNAPSHOT)

    def test_a_backup_place_that_is_not_there_is_named(self):
        """담기는 위치 하나가 없으면 있는 것만 잰다 - 로그에만 남고 화면은 말이 없었다."""

        self.folders("2026")
        self.account.kind = "backup"
        self.account.backup_roots = [str(self.root / "2026"), str(self.root / "2027")]
        config_module.save_config(self.data, self.config)
        self.night()
        place = self.places()["2027"]
        self.assertEqual((place.reason, place.skipped, place.minor), (partial_read.GONE, False, False))

    def test_a_backup_account_measured_whole_keeps_its_own_lines(self):
        """담기는 위치가 계정 경로 자체면 재는 폴더가 계정이다 - 재고 나서 옛 줄을 걷을 때 입구의 줄까지 지웠다."""

        self.folders("a/secret", ".snapshot")
        self.account.kind = "backup"
        self.account.backup_roots = [str(self.root)]
        config_module.save_config(self.data, self.config)
        with closed("secret"):
            self.night()
        self.assertTrue(self.listing().whole)
        self.assertEqual(sorted(self.places()), [".snapshot", "a/secret"])

    def test_two_laps_do_not_mix(self):
        self.folders("open/secret", "open/.snapshot")
        with closed("secret"):
            self.night()
        self.assertEqual(sorted(self.places()), ["open/.snapshot", "open/secret"])
        self.night(clock=datetime(2026, 12, 30, 22, 5))      # 권한을 열어 준 다음 밤
        self.assertEqual(sorted(self.places()), ["open/.snapshot"])

    def test_a_lap_measured_by_an_older_version_says_its_list_is_short(self):
        """이 판 전에 잰 바퀴는 폴더마다 다섯 곳까지만 이름이 있다 - 그만큼만 보이고, 그렇다고 말한다."""

        self.folders(*(f"open/secret{n}" for n in range(8)))
        with closed(*(f"secret{n}" for n in range(8))):
            self.night()
        with scan_store.session(self.data) as conn:
            conn.execute(f"DELETE FROM {left_rows.TABLE}")
            conn.commit()
        listing = self.listing()
        self.assertFalse(listing.whole)
        self.assertEqual(len(listing.places), partial_read.SAMPLES)
        self.assertEqual(sum(place.more for place in listing.places), 3)

    def test_the_scan_goes_on_when_the_entrance_cannot_be_surveyed(self):
        self.folders("run")
        self.file("run/f.dat", 1000)
        for problem in (OSError(errno.EIO, "io"), answers.NoAnswer(1.0, "x"), sqlite3.OperationalError("database is locked")):
            with self.subTest(problem=type(problem).__name__):
                self.setUp()
                self.folders("run", "open/secret")
                with patch.object(left_out, "survey", side_effect=problem), closed("secret"):
                    self.night()
                listing = self.listing()
                self.assertTrue(listing.whole)
                self.assertFalse(listing.entrance, "계정 바로 아래는 못 살폈다고 말한다")
                self.assertEqual([os.path.basename(place.path) for place in listing.places], ["secret"])

    def test_an_account_keeps_only_so_many_names(self):
        """권한 없는 폴더가 수십만이어도 DB 가 부풀지 않는다 - 넘친 것은 폴더마다 수만."""

        for top in ("a", "b", "c"):
            self.folders(*(f"{top}/secret{n}" for n in range(4)))
        with closed(*(f"secret{n}" for n in range(4))), patch.object(left_out, "KEPT_PER_ACCOUNT", 5):
            self.night()
        listing = self.listing()
        self.assertEqual(len([place for place in listing.places if place.stage == unread.STAGE_INNER]), 5)
        counts = listing.counts()
        self.assertEqual(counts["unread"] + counts["minor"], 12, "이름이 없어도 수는 맞는다")


class LinkTests(_Case):
    """계정 바로 아래에 링크로 건 폴더 - 따라가지 않으니 크기에 없다."""

    def setUp(self):
        super().setUp()
        self.elsewhere = self.tmp / "other_volume" / "work"
        self.elsewhere.mkdir(parents=True)
        self.folders("run")

    def link(self, name, target):
        try:
            os.symlink(target, self.root / name, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("이 장비에서는 링크를 만들 수 없습니다")

    def test_a_linked_folder_is_named_with_where_it_points(self):
        self.link("work", self.elsewhere)
        self.link("inside", self.root / "run")       # 같은 계정 안 - 이미 재는 곳이다
        self.link("broken", self.tmp / "nowhere")
        rows = {os.path.basename(row.path): row for row in left_out.survey(str(self.root)) if row.kind == left_out.LINK}
        self.assertEqual(list(rows), ["work"])
        self.assertEqual(os.path.normpath(rows["work"].note), os.path.normpath(str(self.elsewhere)))

    def test_a_dead_mount_behind_a_link_does_not_hold_the_scan(self):
        self.link("work", self.elsewhere)
        self.link("work2", self.elsewhere)
        real = os.path.isdir

        def isdir(path):
            if os.path.basename(str(path)).startswith("work"):
                time.sleep(3)
            return real(path)

        began = time.monotonic()
        with patch.object(left_out.os.path, "isdir", isdir), patch.object(left_out, "LINK_SECONDS", 0.2):
            rows = [row for row in left_out.survey(str(self.root)) if row.kind == left_out.LINK]
        self.assertLess(time.monotonic() - began, 1.5)
        self.assertEqual(len(rows), 2, "어디를 가리키는지는 안다 - 모르면 말한다")


class LinkWithoutMakingOneTests(unittest.TestCase):
    """링크를 못 만드는 개발 PC 에서도 규칙은 본다."""

    def test_only_folders_outside_the_account_count(self):
        targets = {"work": "/vol2/work", "inside": "run", "up": "../acct/run", "file": "/vol2/x.tar"}
        with patch.object(left_out.os, "readlink", side_effect=lambda path: targets[os.path.basename(path)]), \
                patch.object(left_out.os.path, "isdir", side_effect=lambda path: not str(path).endswith("file")):
            rows = left_out.linked_folders("/vol1/acct", [f"/vol1/acct/{name}" for name in targets])
        self.assertEqual([(row.path, row.note) for row in rows], [("/vol1/acct/work", "/vol2/work")])


class FailedFolderTests(_Case):
    """통째로 못 잰 폴더 - 바퀴가 끝나도 남는다."""

    def setUp(self):
        super().setUp()
        self.folders("good", "bad")
        self.file("good/f.dat", 1000)
        real = nightly_scan.detail_scan.measure_tree

        def measure(path, *args, **kwargs):
            if os.path.basename(path) == "bad":
                return nightly_scan.detail_scan.DuTreeOutcome(error_message="입출력 오류: Input/output error")
            return real(path, *args, **kwargs)

        with patch.object(nightly_scan.detail_scan, "measure_tree", measure):
            self.night()

    def entry(self):
        return scan_status.get_status_snapshot(self.data, self.config).accounts[0]

    def test_the_screen_still_knows_it_when_the_lap_is_over(self):
        entry = self.entry()
        self.assertEqual(entry.last_completed_generation, 1)
        self.assertEqual((entry.failed_count, [os.path.basename(path) for path, _ in entry.failed_paths]), (1, ["bad"]))
        self.assertIn("bad", self.places())

    def test_the_report_still_says_it_when_the_lap_is_over(self):
        text = reports.build_weekly_report(self.data, self.config, datetime(2026, 12, 30, 7, 0, tzinfo=timezone.utc))
        self.assertIn(str(self.root / "bad"), text)

    def test_the_same_folder_failing_in_the_next_lap_is_one_folder(self):
        with scan_store.session(self.data) as conn:
            scan_store.seed_checkpoints(conn, self.ACCOUNT, scan_store.BASELINE, 2,
                                        [str(self.root / "bad"), str(self.root / "good")])
            row = scan_store.next_pending(conn, self.ACCOUNT, scan_store.BASELINE, 2)
            scan_store.mark_error(conn, row["id"], "두 번째 바퀴의 까닭")
        entry = self.entry()
        self.assertEqual(entry.failed_count, 1)
        self.assertEqual(entry.failed_paths[0][1], "두 번째 바퀴의 까닭", "새 소식이 이긴다")

    def test_once_the_next_lap_ends_well_it_is_gone(self):
        self.night(clock=datetime(2026, 12, 30, 22, 5))
        self.assertEqual(self.entry().failed_count, 0)
        self.assertNotIn("bad", self.places())


class ReportTests(_Case):
    """주간 보고서에도 어디를 못 읽었고 무엇을 뺐는지 - 예전에는 '일부만 읽음' 의 이름이 어디에도 없었다."""

    def report(self):
        return reports.build_weekly_report(self.data, self.config, datetime(2026, 12, 30, 7, 0, tzinfo=timezone.utc))

    def test_it_names_what_could_not_be_read_and_what_was_left_out(self):
        self.folders("run", ".snapshot", "home/.cache", *(f"secret{n:02d}" for n in range(reports.UNREAD_IN_REPORT + 3)))
        self.file("run/f.dat", 1000)
        with closed(*(f"secret{n:02d}" for n in range(reports.UNREAD_IN_REPORT + 3)), ".cache"):
            self.night()
        lines = self.report().splitlines()
        at = lines.index(f"      {self.root / 'secret00'}")
        self.assertIn("23곳", lines[at - 1])
        self.assertIn("맨 위 폴더 · 권한 없음", lines[at + 1])
        self.assertNotIn(f"      {self.root / 'secret20'}", lines, "이름은 앞의 스무 곳까지")
        self.assertIn("      ... 3", lines)
        snapshot = lines.index(f"      {self.root / '.snapshot'}")
        self.assertIn("일부러 재지 않은 곳 1곳", lines[snapshot - 1])
        self.assertIn("스냅샷", lines[snapshot + 1])
        self.assertTrue(any("작은 자리 1곳은 참고" in line for line in lines))
        self.assertFalse(any(str(self.root / "home" / ".cache") in line for line in lines), "참고는 수만")
        self.assertNotIn(i18n.t("reports.unread_samples"), "\n".join(lines))

    def test_a_lap_measured_by_an_older_version_says_the_names_are_only_some(self):
        self.folders("secret")
        with closed("secret"):
            self.night()
        with scan_store.session(self.data) as conn:
            left_rows.clear(conn, self.ACCOUNT, 1)      # 그 판은 이름을 따로 남기지 않았다
        text = self.report()
        self.assertIn(str(self.root / "secret"), text)
        self.assertIn(i18n.t("reports.unread_samples"), text)

    def test_nothing_missing_adds_no_line(self):
        self.file("run/f.dat", 1000)
        self.night()
        text = self.report()
        for key in ("reports.unread_header", "reports.skipped_header", "reports.unread_minor", "reports.unread_samples"):
            self.assertNotIn(i18n.t(key, count=0).split("0")[0].strip(), text)


class CountTests(_Case):
    """화면이 5초마다 읽는 상태에는 수만 - 목록은 볼 때 따로 읽는다."""

    def test_the_status_carries_counts_not_paths(self):
        self.folders(*(f"open/secret{n}" for n in range(8)), ".snapshot", "home/.cache")
        self.file("home/x", 10)
        with closed(*(f"secret{n}" for n in range(8)), ".cache"):
            self.night()
        entry = scan_status.get_status_snapshot(self.data, self.config).accounts[0]
        counts = entry.left_out
        self.assertEqual((counts["unread"], counts["minor"], counts["skipped"]), (0, 9, 1),
                         "읽은 양이 1GB 도 안 되는 폴더 안이라 모두 참고다")
        self.assertTrue(counts["whole"])

    def test_a_summary_left_by_the_last_version_is_filled_not_guessed(self):
        self.folders("open/secret")
        with closed("secret"):
            self.night()
        with scan_store.session(self.data) as conn:
            import json

            row = conn.execute("SELECT payload FROM scan_summaries").fetchone()
            parts = json.loads(row["payload"])
            self.assertIn("left_out", parts)
            del parts["left_out"]
            conn.execute("UPDATE scan_summaries SET payload = ?", (json.dumps(parts),))
            conn.commit()
        entry = scan_status.get_status_snapshot(self.data, self.config).accounts[0]
        self.assertEqual(entry.left_out["minor"], 1)


class HousekeepingTests(_Case):
    """우리 DB 의 줄만 - 옛 바퀴와 함께 지워지고, 처음부터 다시 잴 때도 남지 않는다."""

    def rows(self, generation):
        with scan_store.session(self.data) as conn:
            return left_rows.rows(conn, self.ACCOUNT, generation)

    def leave(self, generation, *paths):
        with scan_store.session(self.data) as conn:
            left_rows.save(conn, self.ACCOUNT, generation,
                           [left_out.Row(left_out.DIR, path, partial_read.DENIED) for path in paths])
            scan_store.save_tree_entries(conn, self.ACCOUNT, generation, [("/acct/a", 10)], "/acct/a")
            scan_store.mark_generation_completed(conn, self.ACCOUNT, generation)

    def test_old_laps_are_pruned_with_the_rest(self):
        for generation in (1, 2, 3):
            self.leave(generation, "/acct/a/x")
        with scan_store.session(self.data) as conn:
            scan_store.prune_old_generations(conn, self.ACCOUNT, keep_last=2)
        self.assertEqual([len(self.rows(generation)) for generation in (1, 2, 3)], [0, 1, 1])

    def test_measuring_a_folder_again_replaces_its_lines(self):
        self.leave(1, "/acct/a/x", "/acct/a", "/acct/ab/y", "/acct/b")
        with scan_store.session(self.data) as conn:
            scan_store.drop_rows_under(conn, self.ACCOUNT, 1, "/acct/a")
            conn.commit()
        self.assertEqual([row.path for row in self.rows(1)], ["/acct/ab/y", "/acct/b"])

    def test_starting_a_lap_over_starts_the_list_over(self):
        self.leave(1, "/acct/a/x")
        with scan_store.session(self.data) as conn:
            scan_store.reset_generation(conn, self.ACCOUNT, scan_store.BASELINE, 1)
        self.assertEqual(self.rows(1), [])


if __name__ == "__main__":
    unittest.main()
