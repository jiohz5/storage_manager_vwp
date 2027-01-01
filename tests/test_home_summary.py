"""홈의 셈 (`home_summary`) - 창을 띄우지 않고 본다."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from smvwp import freshness, home_summary, tiers


def account(name):
    return SimpleNamespace(account_id=name, name=name, path=f"/data/{name}")


def sample(name, pct, tier=tiers.NORMAL, ok=True, storage=None):
    """`storage` 가 같으면 한 스토리지다 (마운트 · 크기가 같다)."""

    mount = storage or name
    return SimpleNamespace(account_id=name, byte_pct=pct, overall_tier=tier, ok=ok, filesystem=f"fs:{mount}",
                           mount_point=f"/mnt/{mount}", total_kb=1000, used_kb=int((pct or 0) * 10))


class SummaryTests(unittest.TestCase):
    def test_the_fullest_the_urgent_and_the_counts(self):
        accounts = [account(name) for name in ("a", "b", "c", "d", "unread")]
        made = home_summary.summarize(accounts, {
            "a": sample("a", 40.0), "b": sample("b", 96.5, tiers.EMERGENCY), "c": sample("c", 83.0, tiers.WARN),
            "d": sample("d", 12.0, ok=False)})
        self.assertEqual((made.fullest_id, made.fullest_pct, made.fullest_tier), ("b", 96.5, tiers.EMERGENCY))
        self.assertEqual((made.attention, made.most_urgent), (2, tiers.EMERGENCY))
        self.assertEqual((made.ok, made.failed), (3, 1))
        self.assertEqual([made.count(tier) for tier in (tiers.EMERGENCY, tiers.ALERT, tiers.WARN, tiers.NORMAL)],
                         [1, 0, 1, 1])

    def test_nothing_read_yet_is_not_all_normal(self):
        made = home_summary.summarize([account("a")], {})
        self.assertIsNone(made.fullest_pct)
        self.assertEqual((made.ok, made.failed, made.attention), (0, 0, 0))

    def test_a_failed_reading_does_not_ask_for_attention(self):
        self.assertFalse(home_summary.needs_attention(sample("a", 99.9, tiers.FULL, ok=False)))
        self.assertTrue(home_summary.needs_attention(sample("a", 99.9, tiers.FULL)))
        self.assertFalse(home_summary.needs_attention(None))


class StorageRowTests(unittest.TestCase):
    def test_accounts_on_one_storage_go_under_one_row_biggest_first(self):
        accounts = [account(name) for name in ("small", "alone", "big")]
        samples = {"small": sample("small", 90.0, storage="vol"), "alone": sample("alone", 80.0),
                   "big": sample("big", 90.0, storage="vol")}
        rows = home_summary.storage_rows(accounts, samples, {"small": 10, "big": 900})
        self.assertEqual([item.name if item else None for item, _members in rows], [None, "big", "small", "alone"])
        self.assertEqual([member.name for member in rows[0][1]], ["big", "small"])
        self.assertIsNone(rows[-1][1], "혼자 쓰는 스토리지는 묶지 않는다")
        self.assertEqual(home_summary.storage_count(samples), 2)

    def test_without_measured_sizes_the_sorted_order_stays(self):
        accounts = [account(name) for name in ("second", "first")]
        samples = {name: sample(name, 90.0, storage="vol") for name in ("first", "second")}
        rows = home_summary.storage_rows(accounts, samples, {"first": None})
        self.assertEqual([item.name for item, _members in rows[1:]], ["second", "first"])

    def test_a_storage_that_could_not_be_read_is_not_counted(self):
        self.assertEqual(home_summary.storage_count({"a": sample("a", 50.0, ok=False), "b": sample("b", 50.0)}), 1)

    def test_measured_sizes_come_from_the_overview(self):
        home = home_summary.Home(None, {}, {}, {}, {})
        self.assertEqual(home.measured, {})
        overview = SimpleNamespace(accounts=[SimpleNamespace(account_id="a", measured_kb=7)])
        self.assertEqual(home._replace(overview=overview).measured, {"a": 7})


class CollectWarningTests(unittest.TestCase):
    """화면 머리의 수집 경고 (`freshness.warning_text`)."""

    def status(self, kind, age=None, coverage=None):
        return SimpleNamespace(needs_attention=kind != freshness.STATUS_OK, status=kind, age_seconds=age,
                               coverage_pct=coverage)

    def test_all_well_says_nothing(self):
        self.assertIsNone(freshness.warning_text([self.status(freshness.STATUS_OK)], 24))
        self.assertIsNone(freshness.warning_text([], 24))

    def test_a_stopped_collector_comes_before_gaps(self):
        gappy = self.status(freshness.STATUS_GAPPY, 60, 26.4)
        stopped = self.status(freshness.STATUS_STALE, 7200)
        older = self.status(freshness.STATUS_STALE, 9000)
        text = freshness.warning_text([gappy, stopped, older], 24)
        self.assertIn(freshness.format_age(9000), text)
        self.assertIn("2", text)
        self.assertIn("26", freshness.warning_text([gappy], 24))

    def test_never_collected(self):
        from smvwp import i18n

        text = freshness.warning_text([self.status(freshness.STATUS_NEVER)], 24)
        self.assertIn(i18n.t("freshness.never"), text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
