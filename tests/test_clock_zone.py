"""스캔 시계(시간대 없는 이 장비의 시각)가 보고서 · 알림으로 나갈 때 - 9시간 밀리지 않는가 (2027-01-02).

야간 스캔의 시계는 `datetime.now()` - 시간대가 없다. 실행 기록은 `_utc_iso` 로 바꿔 적었지만 **끝나고 만드는 보고서와
급증 알림에는 그대로 넘겼다.** 글로 적힌 시각은 어디서나 UTC 로 읽으므로 (`formatting.to_local`) 한국에서는 아홉
시간이 더 밀렸다:

- 아침 06:10 에 만든 보고서가 `15:10` 으로 보였다.
- 밤 11시에 다 끝나면 보고서가 **다음 날 파일**로 들어갔고, 그 파일이 이미 있으니 다음 날 아침 보고서는 안 나왔다.

시간대를 바꿀 수 있는 곳(리눅스)은 한국으로 바꿔서, 못 바꾸는 윈도우는 그 PC 의 시간대로 본다 (UTC 면 건너뛴다).
"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from smvwp import config as config_module
from smvwp import formatting, i18n, nightly_scan, notifications, reports

KST = timezone(timedelta(hours=9))


class _KoreaCase(unittest.TestCase):
    """이 장비가 한국 시간대인 것처럼."""

    def setUp(self):
        i18n.set_language(i18n.KOREAN)
        if hasattr(time, "tzset"):
            saved = os.environ.get("TZ")
            os.environ["TZ"] = "Asia/Seoul"
            time.tzset()

            def restore():
                if saved is None:
                    os.environ.pop("TZ", None)
                else:
                    os.environ["TZ"] = saved
                time.tzset()

            self.addCleanup(restore)
        elif datetime.now().astimezone().utcoffset() != timedelta(hours=9):
            self.skipTest("시간대를 바꿀 수 없고 이 PC 는 한국 시각이 아니다")
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name) / "data"
        home = Path(self.tmp.name) / "acct"
        (home / "top").mkdir(parents=True)
        (home / "top" / "f.bin").write_bytes(b"x" * 5000)
        self.config = config_module.load_config(self.data_dir)
        self.account = config_module.add_account(self.config, "soc", str(home), data_dir=self.data_dir)
        self.config.settings.weekly_report_weekday = 0      # 월요일
        config_module.save_config(self.data_dir, self.config)

    def scan_at(self, moment: datetime):
        """그 시각에 시작해 그 시각에 끝난 야간 스캔."""

        summary = nightly_scan.run_nightly_scan(
            self.data_dir, self.config, clock=lambda: moment, baseline_warmup_seconds=0.0)
        self.assertTrue(summary.started)

    def report(self, kind: str, day: date) -> Path:
        return reports.report_path(self.data_dir, kind, day, i18n.KOREAN)


class NightReportTests(_KoreaCase):
    def test_a_scan_that_ends_late_in_the_evening_writes_that_days_report(self):
        self.scan_at(datetime(2027, 1, 4, 23, 10))
        self.assertTrue(self.report(reports.DAILY, date(2027, 1, 4)).exists())
        self.assertFalse(self.report(reports.DAILY, date(2027, 1, 5)).exists(), "다음 날 보고서를 미리 만들었다")
        # 그래서 다음 날 아침 수집이 그날 것을 새로 만든다.
        morning = datetime(2027, 1, 5, 6, 30, tzinfo=KST)
        self.assertIn(reports.DAILY, reports.due_kinds(self.data_dir, self.config, morning))

    def test_the_report_shows_the_time_it_was_made(self):
        self.scan_at(datetime(2027, 1, 5, 5, 40))
        stamp = self.report(reports.DAILY, date(2027, 1, 5)).read_text(encoding="utf-8").splitlines()[1]
        self.assertEqual(formatting.local_day_minute_text(stamp), "01/05(화) 05:40")

    def test_the_weekly_report_comes_with_the_monday_scan(self):
        self.scan_at(datetime(2027, 1, 4, 5, 40))
        self.assertTrue(self.report(reports.WEEKLY, date(2027, 1, 4)).exists())


class GrowthAlertTests(_KoreaCase):
    def notify(self, now, state):
        with patch("smvwp.notifications.deliver") as deliver:
            deliver.side_effect = lambda _dir, event, **_kw: event
            return notifications.maybe_notify_growth(
                self.data_dir, self.account, "/a/big", 9000, 0, state, min_increase_kb=100,
                cooldown_minutes=60, now=now)

    def test_a_stamp_without_a_zone_from_an_older_release_is_this_machines_time(self):
        """예전 판의 야간 스캔이 남긴 `last_notified_at` 에는 시간대가 없다 - 섞어 빼면 예외가 나고, 그 밤의 알림이
        모두 끊긴다 (상태도 그대로라 밤마다)."""

        key = notifications.growth_state_key(self.account.account_id, "/a/big")
        now = datetime(2027, 1, 5, 5, 40, tzinfo=KST)
        recent = {key: {"last_notified_at": "2027-01-05T05:10:00"}}
        self.assertIsNone(self.notify(now, recent), "30분 전에 알렸는데 또 알렸다")
        old = {key: {"last_notified_at": "2027-01-04T05:10:00"}}
        self.assertIsNotNone(self.notify(now, old))

    def test_the_stamp_it_leaves_can_be_read_by_the_older_release(self):
        """되돌리기 - `.31.2` 는 시간대 없는 시각에서 그대로 뺀다. 시간대가 붙어 있으면 예외로 그 밤의 알림이 끊긴다."""

        state = {}
        self.notify(datetime(2027, 1, 5, 5, 40, tzinfo=KST), state)
        stamp = datetime.fromisoformat(next(iter(state.values()))["last_notified_at"])
        self.assertEqual(datetime(2027, 1, 5, 6, 0) - stamp, timedelta(minutes=20))

    def test_the_scan_hands_over_a_time_with_a_zone(self):
        seen = []
        with patch.object(nightly_scan, "_notify_growth",
                          side_effect=lambda _dir, _config, _outcomes, now: seen.append(now)):
            self.scan_at(datetime(2027, 1, 5, 5, 40))
        self.assertEqual([moment.utcoffset() for moment in seen], [timedelta(hours=9)])
        self.assertEqual(seen[0].hour, 5)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
