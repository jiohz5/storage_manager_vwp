"""사람별 모아 보기 (`people`) - 모든 계정을 사람으로, 사람마다 정리 대상 상위."""

import time
import unittest
from types import SimpleNamespace

from smvwp import formatting, i18n, people

GB = 1024 * 1024
DAY = 86400
NOW = 1_800_000_000.0


def _account(name, owners=(), dirs=(), files=()):
    return SimpleNamespace(
        account_name=name,
        owners=[{"uid": uid, "name": who, "size_kb": kb, "file_count": 1, "previous_kb": prev}
                for uid, who, kb, prev in owners],
        large_dirs=[[path, kb, 10, None, True] for path, kb in dirs],
        large_files=[(path, kb, None, True) for path, kb in files],
    )


class GatherTests(unittest.TestCase):
    def setUp(self):
        i18n.set_language("ko")
        self.accounts = [
            _account("ws01", owners=[(1, "kim", 300 * GB, 200 * GB), (2, "lee", 100 * GB, None)],
                     dirs=[("/ws01/kim/old", 120 * GB), ("/ws01/lee/run", 50 * GB)],
                     files=[("/ws01/kim/a.bin", 40 * GB), ("/ws01/gone.bin", 90 * GB)]),
            _account("ws03", owners=[(1, "kim", 200 * GB, 250 * GB), (3, "park", 600 * GB, None)],
                     dirs=[("/ws03/kim/new", 80 * GB), ("/ws03/park/x", 400 * GB)],
                     files=[("/ws03/unknown.bin", 70 * GB)]),
        ]
        self.facts = {
            "/ws01/kim/old": ("kim", NOW - 400 * DAY),
            "/ws01/lee/run": ("lee", NOW - 3 * DAY),
            "/ws01/kim/a.bin": ("kim", NOW - 10 * DAY),
            "/ws01/gone.bin": (i18n.t("paths.owner.gone"), None),
            "/ws03/kim/new": ("kim", NOW),
            "/ws03/park/x": ("park", NOW - 200 * DAY),
            "/ws03/unknown.bin": ("…", None),
        }

    def test_one_person_is_summed_across_accounts(self):
        everyone, _ = people.gather(self.accounts, self.facts)
        kim = next(who for who in everyone if who.name == "kim")
        self.assertEqual(kim.total_kb, 500 * GB)
        # 견줄 수 있던 계정끼리만: (300-200) + (200-250)
        self.assertEqual(kim.delta_kb, 50 * GB)
        self.assertEqual(kim.accounts, [("ws01", 300 * GB), ("ws03", 200 * GB)])
        lee = next(who for who in everyone if who.name == "lee")
        self.assertIsNone(lee.delta_kb, "지난 스캔과 견줄 것이 없으면 모른다")

    def test_biggest_total_first(self):
        everyone, _ = people.gather(self.accounts, self.facts)
        self.assertEqual([who.name for who in everyone], ["park", "kim", "lee"])

    def test_targets_are_that_persons_from_every_account_biggest_first(self):
        everyone, pending = people.gather(self.accounts, self.facts)
        kim = next(who for who in everyone if who.name == "kim")
        self.assertEqual([spot.path for spot in kim.spots],
                         ["/ws01/kim/old", "/ws03/kim/new", "/ws01/kim/a.bin"])
        self.assertEqual([spot.account_name for spot in kim.spots], ["ws01", "ws03", "ws01"])
        self.assertEqual([s.path for s in kim.top(people.KIND_DIR)], ["/ws01/kim/old", "/ws03/kim/new"])
        every_path = [spot.path for who in everyone for spot in who.spots]
        self.assertNotIn("/ws01/gone.bin", every_path, "없어진 것은 정리할 것이 없다")
        self.assertNotIn("/ws03/unknown.bin", every_path)
        self.assertEqual(pending, 1, "아직 주인을 모르는 것은 센다")

    def test_old_means_untouched_for_half_a_year(self):
        everyone, _ = people.gather(self.accounts, self.facts)
        kim = next(who for who in everyone if who.name == "kim")
        old = [spot.path for spot in kim.spots if spot.is_old(NOW)]
        self.assertEqual(old, ["/ws01/kim/old"])
        # 폴더만 센다 - 그 안의 큰 파일과 겹칠 수 있다.
        self.assertEqual(kim.old_kb(NOW), 120 * GB)

    def test_a_person_seen_only_in_the_lists_still_shows(self):
        """du 엔진은 주인별 합을 남기지 않는다 - 그래도 큰 목록의 주인은 보인다."""

        accounts = [_account("ws09", files=[("/ws09/f", 5 * GB)])]
        everyone, _ = people.gather(accounts, {"/ws09/f": ("choi", NOW)})
        self.assertEqual([(who.name, who.total_kb) for who in everyone], [("choi", None)])
        self.assertEqual(len(everyone[0].spots), 1)

    def test_candidate_paths_are_every_large_folder_and_file_once(self):
        paths = people.candidate_paths(self.accounts + [self.accounts[0]])
        self.assertEqual(len(paths), 7)
        self.assertEqual(len(set(paths)), 7)


class AgeTextTests(unittest.TestCase):
    def setUp(self):
        i18n.set_language("ko")

    def _age(self, days):
        return people.age_text(people.Spot(people.KIND_FILE, "/x", "", 0, NOW - days * DAY), NOW)

    def test_wording(self):
        self.assertEqual(self._age(0), "오늘")
        self.assertEqual(self._age(12), "12일 전")
        self.assertEqual(self._age(240), "8개월 전")
        self.assertEqual(self._age(800), "2년 전")
        self.assertEqual(people.age_text(people.Spot(people.KIND_FILE, "/x", "", 0, None)), "-")


class ReportTests(GatherTests):
    def test_report_has_totals_shares_and_top_targets_with_age(self):
        everyone, pending = people.gather(self.accounts, self.facts)
        text = people.report_text(everyone, pending, now=NOW)
        self.assertIn("1개는 빠졌습니다", text)
        kim = text.split("■ kim")[1].split("■ ")[0]
        self.assertIn(formatting.format_kb(500 * GB), kim)
        self.assertIn("지난 스캔 대비 " + formatting.format_kb_delta(50 * GB), kim)
        self.assertIn(f"ws01 {formatting.format_kb(300 * GB)} · ws03 {formatting.format_kb(200 * GB)}", kim)
        self.assertIn("큰 폴더 상위 2", kim)
        self.assertIn("큰 파일 상위 1", kim)
        old_line = next(line for line in kim.splitlines() if line.endswith("/ws01/kim/old"))
        self.assertIn("오래됨", old_line)
        self.assertIn("13개월 전", old_line)
        new_line = next(line for line in kim.splitlines() if line.endswith("/ws03/kim/new"))
        self.assertNotIn("오래됨", new_line)
        self.assertIn("오래 안 건드린 것 " + formatting.format_kb(120 * GB), kim)
        self.assertLess(text.index("■ park"), text.index("■ kim"))

    def test_only_the_top_few_are_listed(self):
        files = [(f"/ws/f{i}", (i + 1) * GB) for i in range(12)]
        accounts = [_account("ws", owners=[(1, "kim", 100 * GB, None)], files=files)]
        facts = {path: ("kim", time.time()) for path, _ in files}
        everyone, _ = people.gather(accounts, facts)
        text = people.report_text(everyone)
        self.assertIn("/ws/f11", text)
        self.assertNotIn("/ws/f6\n", text)
        self.assertEqual(sum(1 for line in text.splitlines() if "/ws/f" in line), people.TOP_SHOWN)


if __name__ == "__main__":
    unittest.main()
