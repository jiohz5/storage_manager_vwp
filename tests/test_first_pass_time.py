"""첫 바퀴의 남은 시간 (`first_pass`, 판 .30.1).

2026-12-30 사용자 "새로 등록한 계정 중에 하나는 13시간 정도 소요 예상처럼 나왔지만 막상 새벽에 01:24 종료함, 왜 06시까지
안 돌았는지?" - 다 재고 끝난 것이고 어림이 틀렸다.

끝낸 바퀴가 없으면 `지금까지 폴더 하나의 평균 x 남은 폴더 수` 였다. 큰 폴더는 15분을 쓰고 수백 개로 쪼개진다 - 그 15분이
평균에 들고 수백 개가 남은 수에 든다. 파일 수는 df 가 안다 (inode) - 지금까지 센 파일과 견주면 얼마나 왔는지 나온다."""

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from smvwp import config as config_module, daily_pass, first_pass, night_story, scan_status, scan_store, store
from smvwp.scan_store import run_accounts as journal
from tests.test_pass_time import START
from tests.test_scan_overview import entry, overview

HOUR = 3600.0


class LeftTests(unittest.TestCase):
    """큰 폴더 하나(400만 파일)를 15분 재다 200개로 쪼갰다. 다음 15분에 조각 하나와 작은 폴더 아홉."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.data_dir = root / "data"
        (root / "acct").mkdir()
        self.config = config_module.load_config(self.data_dir)
        self.account = config_module.add_account(self.config, "new", str(root / "acct"), data_dir=self.data_dir)
        self.path = "/u/new"
        self.account.path = self.path
        self.key = self.account.account_id
        with scan_store.session(self.data_dir) as conn:
            tops = [f"{self.path}/big"] + [f"{self.path}/s{n}" for n in range(9)]
            scan_store.seed_checkpoints(conn, self.key, scan_store.BASELINE, 1, tops)
            big = scan_store.next_pending(conn, self.key, scan_store.BASELINE, 1)
            scan_store.mark_split(conn, big["id"], commit=False)
            scan_store.insert_children(conn, big, [f"{self.path}/big/p{n:03d}" for n in range(200)])
            at = START + timedelta(minutes=15)
            conn.execute("UPDATE scan_checkpoints SET scanned_at = ? WHERE id = ?", (at.isoformat(), big["id"]))
            for path, files in [(f"{self.path}/big/p000", 1_000_000)] + [(f"{self.path}/s{n}", 10) for n in range(9)]:
                at += timedelta(seconds=99 if files > 10 else 89)
                self.finish(conn, path, files, at)
            conn.commit()

    def finish(self, conn, path, files, at):
        conn.execute("UPDATE scan_checkpoints SET status = 'done', size_kb = 5, scanned_at = ? "
                     "WHERE account_id = ? AND path = ?", (at.isoformat(), self.key, path))
        scan_store.save_tree_entries(conn, self.key, 1, [(path, 5)], path, details={path: {"files": files}})

    def sample(self, inodes, mount=None):
        with store.session(self.data_dir) as conn:
            store.insert_sample(conn, store.SampleRecord(
                account_id=self.key, collected_at=datetime.now().astimezone().isoformat(), ok=True,
                mount_point=mount or self.path, used_kb=10, inode_used=inodes))

    def row(self):
        return scan_status.get_status_snapshot(self.data_dir, self.config).accounts[0]

    def test_the_mean_times_the_folders_is_hours_too_long(self):
        """df 를 못 읽은 계정은 예전 셈 그대로 - 199조각 x 평균 90초 = 다섯 시간."""

        self.assertGreater(self.row().eta_seconds, 4.5 * HOUR)

    def test_the_files_df_knows_say_how_much_is_left(self):
        """400만 가운데 100만을 센 동안 든 시간의 세 배가 남았다."""

        self.sample(4_000_000)
        row = self.row()
        self.assertAlmostEqual(row.eta_seconds, 3 * row.spent_seconds, delta=row.spent_seconds * 0.02)
        self.assertLess(row.eta_seconds, 1.5 * HOUR)

    def test_the_live_card_says_the_same(self):
        self.sample(4_000_000)
        with scan_store.session(self.data_dir) as conn:
            run = "run-first"
            scan_store.start_run(conn, run, "cron")
            journal.plan(conn, run, [journal.PlanRow(account_id=self.key, account_name="new", position=1, phase=0,
                                                     lane=0, volume="v", share=journal.SHARE_PROJECT,
                                                     reason="never", deferred=False)])
            journal.started(conn, run, self.key, START.isoformat())
            conn.commit()
        block = night_story.live(self.data_dir, run).blocks[0]
        self.assertAlmostEqual(block.pass_left, self.row().eta_seconds, delta=5)
        self.assertTrue(block.pass_first, "첫 바퀴의 어림이라고 말할 수 있게")

    def test_on_a_shared_volume_the_count_is_only_a_ceiling(self):
        """df 의 파일 수는 볼륨 전체의 것 - 남의 파일이 섞여 남은 시간을 길게 하지는 않는다."""

        plain = self.row().eta_seconds
        self.sample(900_000_000, mount="/u")
        self.assertAlmostEqual(self.row().eta_seconds, plain, delta=1)
        self.sample(2_000_000, mount="/u")
        self.assertLess(self.row().eta_seconds, HOUR)

    def test_more_files_than_df_says_falls_back(self):
        """아래에 따로 걸린 볼륨까지 걷는 계정 - 센 파일이 df 보다 많으면 df 로는 알 수 없다."""

        plain = self.row().eta_seconds
        self.sample(900_000)
        self.assertAlmostEqual(self.row().eta_seconds, plain, delta=1)

    def test_a_finished_pass_is_still_the_better_witness(self):
        self.assertIsNone(first_pass.by_files(0.0, 100, 1000))
        self.assertIsNone(first_pass.by_files(100.0, None, 1000))
        self.assertIsNone(first_pass.by_files(100.0, 1000, None))
        self.assertAlmostEqual(first_pass.by_files(100.0, 250, 1000), 300.0)


class BeforeTheFirstFolderTests(unittest.TestCase):
    """아직 하나도 안 잰 계정 - 다른 계정의 한 바퀴를 통째로 빌리지 않고 파일 하나에 든 시간을 빌린다."""

    NOW = datetime(2026, 12, 30, 14, 0)

    def full(self, inodes, mount="/u/new"):
        sample = SimpleNamespace(ok=True, used_kb=10, mount_point=mount, quota_used_kb=None, inode_used=inodes)
        rows = [entry("a", last="2026-12-30T03:00:00", pass_seconds=10 * HOUR, current_files=20_000_000),
                entry("b", last="2026-12-30T03:00:00", pass_seconds=12 * HOUR, current_files=24_000_000), entry("new")]
        accounts = overview(rows, self.NOW, samples={"new": sample}).accounts
        return next(item for item in accounts if item.account_id == "new")

    def test_a_small_new_account_is_not_given_a_big_ones_hours(self):
        item = self.full(1_000_000)
        self.assertAlmostEqual(item.full_seconds, 0.5 * HOUR, delta=60)
        self.assertTrue(item.borrowed and item.guessed, "여전히 어림이라고 말한다")

    def test_without_its_own_count_the_middle_of_the_others(self):
        self.assertAlmostEqual(self.full(1_000_000, mount="/u").full_seconds, 11 * HOUR)
        self.assertAlmostEqual(self.full(None).full_seconds, 11 * HOUR)

    def test_the_tip_says_whose_pace_it_is(self):
        row = daily_pass.Row(account_id="new", name="new", volume="v", full_seconds=HOUR, guessed=True, borrowed=True)
        self.assertIn("다른 계정들의 빠르기", daily_pass._need_line(row))


if __name__ == "__main__":
    unittest.main()
