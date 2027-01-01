"""일간/주간 보고서와 정리(cleanup) 후보 보고서.

DESIGN.md 1부 2-1의 가장 중요한 원칙: **자동 삭제 없음**. 이 모듈은 어떤 경우에도
파일을 지우거나 지우는 명령을 만들지 않는다. "지워도 될 것 같은 후보"를 사람이
검토할 수 있게 텍스트로 나열할 뿐이다. 그래서 함수 이름도 `delete_*`가 아니라
`build_cleanup_candidates`다.

정리 후보 3조건 (모두 만족해야 후보, `build_cleanup_candidates`):
1. 충분히 크다 (`cleanup_min_size_kb` 이상)
2. 두 세대(스캔 두 바퀴) 이상 관찰했다
3. 관찰한 모든 세대에서 크기가 같다

3번이 특히 중요하다 - 크기만 보고 후보로 올리면 "지금 한창 쓰는 큰 데이터"가
후보에 오른다. 관찰 이력이 짧으면 아예 후보로 올리지 않는다(2번). 확신이 없으면
후보로 올리지 않는 쪽을 택한다. 날(日)로 재는 '오래 안 바뀐 폴더' 는 따로
(`_cold_section`, `detail_scan_cold_days`) - 순회가 파일 수정 시각을 보고 낸다.

(예전 머리말은 2·3번을 `cleanup_min_age_days`·`cleanup_idle_days` 일수로 적었지만
그 두 설정은 어디서도 읽히지 않았다 - 바꿔도 아무 일도 없었다. 2026-11 에 지웠다.)

보고서는 텍스트 파일이다. 폐쇄망에서 별도 뷰어 없이 `cat`으로 볼 수 있어야
하고, 사내 반출 절차에도 텍스트가 가장 무난하기 때문이다. 언어별로 따로 저장해
나중에 다른 언어로도 볼 수 있게 한다.
"""

from __future__ import annotations

import logging
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import atomic, config as config_module
from . import formatting, i18n, large_files, loadreport, loadstat, scan_store, store, tiers, unread, workflow
from .scan_store import laps

logger = logging.getLogger(__name__)

DAILY = "daily"
WEEKLY = "weekly"
CLEANUP = "cleanup"


def reports_dir(data_dir: Path) -> Path:
    return data_dir / "reports"


def report_path(data_dir: Path, kind: str, day: date, language: str) -> Path:
    return reports_dir(data_dir) / kind / f"{day.isoformat()}_{language}.txt"


def latest_path(data_dir: Path, kind: str, language: str) -> Path:
    return reports_dir(data_dir) / f"latest_{kind}_{language}.txt"


def report_days(data_dir: Path, kind: str, language: str) -> List[Tuple[date, Path]]:
    """그 종류의 날짜별 보고서 `[(날짜, 경로), ...]` - 최근 것부터 (보고서 창의 날짜 목록)."""

    directory = reports_dir(data_dir) / kind
    if not directory.exists():
        return []
    found = []
    for path in directory.glob(f"*_{language}.txt"):
        try:
            found.append((date.fromisoformat(path.stem.split("_")[0]), path))
        except ValueError:
            continue
    return sorted(found, key=lambda pair: pair[0], reverse=True)


def _with_zone(now: Optional[datetime]) -> datetime:
    """보고서가 쓰는 '지금' - 시간대가 늘 붙는다. 없으면 지금, 시간대 없이 오면 이 장비의 시각.

    보고서 글에 적는 시각은 읽을 때 UTC 로 본다 (`formatting.to_local`). 야간 스캔의 시계는 시간대가 없어서
    그대로 적으면 한국에서 아홉 시간이 더 밀렸다 - 아침 06:10 보고서가 15:10 으로 보였고, 밤 11시에 끝난
    스캔의 보고서가 다음 날 파일로 들어갔다 (2027-01-02)."""

    if now is None:
        return datetime.now(timezone.utc)
    return now if now.tzinfo is not None else now.astimezone()


def local_day(now: datetime) -> date:
    """보고서 파일의 날짜 - **이 장비의 날짜**.

    UTC 날짜를 쓰면 한국 아침 6시(UTC 전날 21시)에 만든 보고서가 전날 파일로 들어가, 아침에
    오늘 날짜를 여는 사람이 못 본다 (`formatting.to_local` 의 까닭과 같다)."""

    now = _with_zone(now)
    moment = formatting.to_local(now.isoformat())
    return moment.date() if moment is not None else now.date()


def _write_text(path: Path, text: str) -> Path:
    atomic.write_text(path, text)
    return path


def _fmt_kb(size_kb: Optional[int]) -> str:
    if size_kb is None:
        return "-"
    value = float(size_kb)
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        if abs(value) < 1024 or unit == "PB":
            return f"{int(value):,} KB" if unit == "KB" else f"{value:,.1f} {unit}"
        value /= 1024
    return f"{value:,.1f} PB"  # pragma: no cover


def _fmt_pct(pct: Optional[float]) -> str:
    return f"{pct:.1f}%" if pct is not None else i18n.t("common.unknown_value")


def display_width(text: str) -> int:
    """터미널에서 이 문자열이 차지하는 칸 수.

    한글·한자·일본어 글자는 고정폭 터미널에서 **두 칸**을 차지한다. 파이썬의
    `str` 패딩(`f"{x:<18}"`)은 글자 수로 세므로, 한글이 섞인 표는 헤더와 값이
    어긋난다. 이 보고서는 폐쇄망에서 `cat`으로 읽는 것이 전제라(모듈 docstring
    참고) 표가 어긋나면 읽는 사람이 열을 눈으로 따라가야 한다.

    `east_asian_width`가 'W'(Wide)나 'F'(Fullwidth)면 두 칸으로 센다. 결합
    문자(한글 자모 조합 등)는 폭이 0이지만, 사내 경로·계정명에 나올 일이 없어
    단순함을 택했다."""

    width = 0
    for char in text:
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def pad(text: str, width: int, align: str = "<") -> str:
    """표시 폭 기준으로 채운다 (`<` 왼쪽 정렬, `>` 오른쪽 정렬).

    폭을 이미 넘긴 문자열은 자르지 않는다 - 계정 이름이 잘려 보이는 것보다
    그 줄만 조금 밀리는 편이 낫다 (이름을 못 읽으면 표 자체가 쓸모없다)."""

    padding = " " * max(0, width - display_width(text))
    return (text + padding) if align == "<" else (padding + text)


# -- 일간 / 주간 -----------------------------------------------------------

def build_daily_report(
    data_dir: Path, config: config_module.AppConfig, now: Optional[datetime] = None
) -> str:
    now = _with_zone(now)
    with store.session(data_dir) as conn:
        latest = store.latest_samples(conn, [account.account_id for account in config.accounts])

    lines: List[str] = []
    lines.append(f"Storage Manager VWP - {i18n.t('reports.daily')}")
    lines.append(f"{now.isoformat(timespec='seconds')}")
    lines.append("=" * 72)
    lines.append("")
    lines.append(i18n.t("dashboard.df_caveat"))
    lines.append("")

    if not config.accounts:
        lines.append(i18n.t("dashboard.no_accounts"))
        return "\n".join(lines) + "\n"

    # 심각한 계정을 위로 - 보고서를 위에서부터 읽으면 급한 것부터 보이게.
    def sort_key(account):
        sample = latest.get(account.account_id)
        return -tiers.severity(sample.overall_tier) if sample else 1

    if i18n.get_language() == i18n.KOREAN:
        titles = ("계정", "등급", "용량", "inode", "quota", "파일시스템")
    else:
        titles = ("Account", "Tier", "Cap.", "inode", "quota", "Filesystem")
    header = (
        f"{pad(titles[0], 18)} {pad(titles[1], 10)} {pad(titles[2], 8, '>')} "
        f"{pad(titles[3], 8, '>')} {pad(titles[4], 8, '>')}  {titles[5]}"
    )
    lines.append(header)
    lines.append("-" * 72)

    warn_or_worse = 0
    # 가장 급한 계정 - 무거운 순으로 도므로 처음 만나는 주의 이상 계정이다.
    worst = ""
    for account in sorted(config.accounts, key=sort_key):
        sample = latest.get(account.account_id)
        if sample is None:
            lines.append(f"{pad(account.name, 18)} {i18n.t('dashboard.not_collected')}")
            continue
        if not sample.ok:
            lines.append(
                f"{pad(account.name, 18)} "
                f"{i18n.t('dashboard.collect_failed', message=sample.error_message)}"
            )
            continue
        if tiers.is_at_least(sample.overall_tier, tiers.WARN):
            warn_or_worse += 1
            if not worst:
                worst = f"{account.name} ({tiers.label(sample.overall_tier)})"
        quota_text = _fmt_pct(sample.quota_pct) if sample.quota_pct is not None else "-"
        lines.append(
            f"{pad(account.name, 18)} {pad(tiers.label(sample.overall_tier), 10)} "
            f"{pad(_fmt_pct(sample.byte_pct), 8, '>')} "
            f"{pad(_fmt_pct(sample.inode_pct), 8, '>')} {pad(quota_text, 8, '>')}  "
            f"{sample.filesystem or '-'}"
        )

    lines.append("-" * 72)
    if warn_or_worse:
        # 예전에는 worst="" 를 넘겨 '가장 급함: ' 뒤가 비었다.
        lines.append(i18n.t("dashboard.warn_summary", count=warn_or_worse, worst=worst))
    else:
        lines.append(i18n.t("dashboard.all_normal", count=len(config.accounts)))

    # 상세 스캔이 밤새 어디까지 갔는지를 여기에 붙인다.
    #
    # 주간이 아니라 **일간**에 넣는 이유: 아침에 보고서를 여는 목적이 대개
    # "밤새 얼마나 갔나"인데, 주간에만 있으면 그걸 주 1회만 볼 수 있다.
    # 주간 보고서는 일간을 통째로 포함하므로 여기 한 번만 넣으면 양쪽에서
    # 다 보인다.
    _append_scan_section(lines, data_dir, config)
    # 과제 생성과 리소스 변화도 "밤새 무슨 일이 있었나"에 답하는 항목이라
    # 스캔 진행 상황 바로 뒤에 둔다. 둘 다 스캔이 남긴 것을 읽기만 하므로
    # 여기서 실패해도 위쪽 내용은 이미 만들어져 있다.
    _append_new_tasks_section(lines, data_dir, config)
    _append_large_files_section(lines, data_dir, config)
    _append_resource_section(lines, data_dir)
    _append_company_section(lines, data_dir)
    return "\n".join(lines) + "\n"


# 보고서에 적을 실패 경로 최대 개수. 전부 적으면 계정 하나가 보고서를 뒤덮는다
# (수천 개가 나올 수 있다). 개수는 정확히 적고 목록만 자른다.
FAILED_PATHS_IN_REPORT = 50
# 재다가 못 읽은 곳 · 일부러 뺀 곳도 같다 - 전부는 화면 '못 읽은 곳 · 뺀 곳' 에 있다.
UNREAD_IN_REPORT = 20


def _append_failures(lines: List[str], failed: List[tuple], total: int) -> None:
    """재지 못한 경로를 사유와 함께 적는다.

    사유를 같이 적어야 사용자가 다음 행동(권한 요청 / 대상 제외 / 진짜 오류
    신고)을 고를 수 있다. 개수만 적으면 아무것도 못 한다."""

    if not total:
        return
    lines.append(f"    {i18n.t('reports.scan_failed_header', count=total)}")
    for path, message in failed:
        first_line = (message or "").strip().splitlines()[0] if message else "-"
        lines.append(f"      {path}")
        lines.append(f"        {first_line}")
    if total > len(failed):
        lines.append(f"      ... {total - len(failed)}")


def _append_left_out(lines: List[str], listing: unread.Listing, failed: List[tuple]) -> None:
    """재다가 못 읽은 곳과 일부러 뺀 곳 (`unread`) - 통째로 못 잰 폴더 `failed` 는 앞 절에 이미 있다."""

    told = {path for path, _message in failed}
    groups: Dict[str, List[unread.Place]] = {group: [] for group in unread.GROUPS}
    for place in listing.places:
        if place.stage != unread.STAGE_ACCOUNT and place.path not in told:
            groups[unread.group_of(place)].append(place)
    for group in (unread.UNREAD, unread.SKIPPED):
        places = groups[group]
        if not places:
            continue
        lines.append(f"    {i18n.t(f'reports.{group}_header', count=unread.number(places))}")
        for place in places[:UNREAD_IN_REPORT]:
            words = [unread.stage_name(place.stage), unread.about(place)]
            if place.owner:
                words.append(i18n.t("reports.unread_owner", owner=place.owner))
            lines.append(f"      {place.path}")
            lines.append(f"        {' · '.join(words)}")
        left = unread.number(places[UNREAD_IN_REPORT:])
        if left:
            lines.append(f"      ... {left:,}")
    if groups[unread.MINOR]:
        lines.append(f"    {i18n.t('reports.unread_minor', count=unread.number(groups[unread.MINOR]))}")
    if not listing.whole and (groups[unread.UNREAD] or groups[unread.MINOR]):
        lines.append(f"    {i18n.t('reports.unread_samples')}")


def _scan_label(completed_at, fallback_generation=None) -> str:
    """보고서에서 스캔을 가리키는 이름 - 화면과 같은 `formatting.scan_label` (이 장비 날짜).

    예전에는 여기서 ISO 글의 앞 열 자를 잘라 썼다 - UTC 날짜라 한국 새벽에 끝난 스캔이 전날
    스캔으로 불렸다 (화면은 이미 지역시간이라 같은 스캔이 화면과 보고서에서 이름이 달랐다)."""

    return formatting.scan_label(completed_at, fallback_generation)



@contextmanager
def _scan_db(data_dir: Path):
    """보고서의 절 하나가 스캔 DB 를 연다. 못 열면 None 을 준다.

    스캔 DB 를 못 여는 것이 보고서 전체를 막으면 안 된다 - 그 절만 빠지고
    나머지는 나온다. 예전에는 여섯 절이 같은 try 를 저마다 들고 있었고, 못 열었을
    때 아무것도 남기지 않아 "왜 이 절이 비었나"를 알 길이 없었다."""

    try:
        conn = scan_store.connect(data_dir)
    except Exception:  # pragma: no cover - 방어적 처리
        logger.exception("스캔 DB 를 열지 못해 보고서의 이 절을 건너뜁니다")
        yield None
        return
    try:
        yield conn
    finally:
        conn.close()

def _append_scan_section(lines: List[str], data_dir: Path, config: config_module.AppConfig) -> None:
    """계정별 `du` 진행 상황과 마지막으로 처리한 경로.

    개수만 적으면 얼마나 남았는지는 알아도 **어느 대목에서 멈췄는지**는 모른다.
    밤새 돌다 끊긴 스캔을 아침에 볼 때 필요한 것은 후자다 - 경로를 보면 다음
    밤에 어디부터 이어질지 짐작할 수 있다.
    """

    if not config.accounts:
        return

    with _scan_db(data_dir) as conn:
        if conn is None:
            return
        body: List[str] = []
        for account in config.accounts:
            state = scan_store.get_account_state(conn, account.account_id)
            entry: List[str] = []
            if state.unavailable_reason:
                # 계정 경로를 못 봐 그 밤을 건너뛰었다 - 아침에 "왜 이 계정만 어제
                # 그대로지" 를 묻지 않게 맨 앞에 적는다.
                entry.append("    " + formatting.unavailable_text(
                    state.unavailable_reason, state.unavailable_detail,
                    state.unavailable_at, account.name,
                ))
            _append_progress(entry, conn, account.account_id, state.working_generation)
            if not entry:
                continue
            body.append(f"- {account.name}")
            body.extend(entry)

        if body:
            lines.append("")
            lines.append(i18n.t("reports.scan_progress_heading"))
            lines.append("-" * 72)
            lines.extend(body)


def _append_progress(lines: List[str], conn, account_id: str, generation: int) -> None:
    """`du` 진행 개수와 마지막으로 처리한 경로를 적는다.

    보고서를 아침에 여는 이유는 대개 "밤새 얼마나 갔나"이다. 개수만 적으면
    얼마나 남았는지는 알아도 **어느 대목에서 멈췄는지**는 모른다. 경로를 같이
    적어야 다음 밤에 어디부터 이어질지 짐작할 수 있다.
    """

    counts = scan_store.checkpoint_progress(conn, account_id, scan_store.BASELINE, generation)
    if not counts["total"]:
        return

    done = counts["done"] + counts["error"]
    percent = int(done * 100 / counts["total"]) if counts["total"] else 0
    lines.append(
        f"    {i18n.t('reports.scan_progress', done=done, total=counts['total'], percent=percent, pending=counts['pending'])}"
    )

    last = scan_store.last_processed(conn, account_id, scan_store.BASELINE, generation)
    if last is not None:
        when = formatting.local_datetime_text(last["scanned_at"])
        size = _fmt_kb(last["size_kb"]) if last["size_kb"] is not None else "-"
        lines.append(
            f"    {i18n.t('reports.scan_last_path', when=when, size=size)}"
        )
        lines.append(f"      {last['path']}")


def build_weekly_report(
    data_dir: Path, config: config_module.AppConfig, now: Optional[datetime] = None
) -> str:
    """주간 보고서 - 일간 현황에 더해 완료된 기준선 세대 간 증가 경로를 붙인다."""

    now = _with_zone(now)
    lines = [build_daily_report(data_dir, config, now).rstrip("\n"), "", "=" * 72, ""]
    # 밤 성격별 부하 비교를 증가 경로보다 **먼저** 둔다. 주간 보고서를 여는
    # 이유가 "이번 주에 스캔이 서버를 얼마나 흔들었나"인 경우가 많고, 경로
    # 목록은 계정 수만큼 길어져 뒤에 붙이면 아무도 스크롤해서 안 본다.
    _append_night_comparison(lines, data_dir)
    lines.append("")
    lines.append(f"[{i18n.t('reports.weekly')}] {i18n.t('scan.section_title')}")
    lines.append("")

    with scan_store.session(data_dir) as conn:
        for account in config.accounts:
            state = scan_store.get_account_state(conn, account.account_id)
            current = state.last_completed_generation

            # 재지 못한 경로를 먼저 적는다. 이걸 빼면 "기준선 없음"만 남아서,
            # 스캔이 돌긴 했는데 전부 실패했다는 사실이 보고서에서 사라진다. 끝낸 바퀴와 재는 중인 바퀴를 함께 본다 -
            # 재는 중인 것만 보면 바퀴가 끝나는 순간 사라진다 (2026-12-29).
            failed = scan_store.failed_paths(
                conn, account.account_id, current, state.working_generation, limit=FAILED_PATHS_IN_REPORT
            )
            failed_total = scan_store.failed_count(
                conn, account.account_id, current, state.working_generation
            )
            left_out = unread.read(conn, account)

            if not current:
                # scan.no_baseline 문구가 이미 계정명으로 시작한다 - 앞에 또 붙이면
                # "project_a: project_a: ..."가 된다.
                lines.append(f"- {i18n.t('scan.no_baseline', account=account.name)}")
                _append_failures(lines, failed, failed_total)
                _append_left_out(lines, left_out, failed)
                continue
            previous = current - 1 if current > 1 else None
            rows = (
                scan_store.growth_delta(
                    conn, account.account_id, current, previous,
                    config.settings.detail_scan_top_n,
                    max_depth=config.settings.growth_list_max_depth,
                )
                if previous
                else scan_store.top_paths(
                    conn, account.account_id, current, config.settings.detail_scan_top_n,
                    max_depth=config.settings.growth_list_max_depth,
                )
            )
            scan_at = scan_store.generation_completed_at(conn, account.account_id, current)
            lines.append(
                f"- {i18n.t('reports.scan_heading', account=account.name, run=_scan_label(scan_at, current))}"
            )
            _append_failures(lines, failed, failed_total)
            _append_left_out(lines, left_out, failed)
            if not rows:
                lines.append("    -")
                continue
            if previous:
                previous_at = scan_store.generation_completed_at(
                    conn, account.account_id, previous
                )
                lines.append(
                    f"    {i18n.t('reports.scan_compared_with', previous=_scan_label(previous_at, previous))}"
                )
            for row in rows:
                keys = row.keys()
                if "current_kb" in keys:
                    current_kb = row["current_kb"]
                    previous_kb = row["previous_kb"]
                    if row.get("previous_note") == scan_store.PREVIOUS_UNMEASURED:
                        # 지난번에 못 잰 곳 - 크기 전체를 '신규'로 쓰면 없던 급증이 된다.
                        delta_text = i18n.t("growth.unmeasured")
                    elif previous_kb is None:
                        delta_text = i18n.t("scan.new_path")
                    else:
                        diff = current_kb - previous_kb
                        delta_text = (
                            i18n.t("scan.no_change") if diff == 0
                            else f"{'+' if diff > 0 else '-'}{_fmt_kb(abs(diff))}"
                        )
                    lines.append(f"    {_fmt_kb(current_kb):>12}  {delta_text:<24} {row['path']}")
                else:
                    lines.append(f"    {_fmt_kb(row['size_kb']):>12}  {'':<24} {row['path']}")

    return "\n".join(lines) + "\n"


# -- 정리 후보 -------------------------------------------------------------

@dataclass
class CleanupCandidate:
    account_name: str
    path: str
    size_kb: int
    first_seen_generation: int
    generations_observed: int
    unchanged: bool


def build_cleanup_candidates(
    data_dir: Path, config: config_module.AppConfig
) -> List[CleanupCandidate]:
    """정리 후보를 고른다. **아무 것도 지우지 않는다** - 목록만 만든다.

    세대별 기준선(baseline_results)을 경로 기준으로 대조해, 충분히 크고 여러
    세대에 걸쳐 크기가 그대로인 경로만 후보로 올린다. 관찰 세대가 하나뿐이면
    "변하지 않았다"고 말할 근거가 없으므로 후보에서 제외한다.
    """

    settings = config.settings
    candidates: List[CleanupCandidate] = []

    with scan_store.session(data_dir) as conn:
        for account in config.accounts:
            state = scan_store.get_account_state(conn, account.account_id)
            current = state.last_completed_generation
            if not current:
                continue

            # 최신 세대의 큰 폴더만 본다 - 거기 없으면 이미 사라졌거나 이름이 바뀐 경로고, 크기가 그대로여야
            # 후보라 다른 세대에서도 크다.
            sizes = {row["path"]: row["size_kb"] for row in laps.big(
                conn, account.account_id, current, settings.cleanup_min_size_kb, "path, size_kb")}
            seen = {path: [current] for path in sizes}
            for generation in laps.generations(conn, account.account_id):
                if generation == current:
                    continue
                for path, row in laps.at(conn, account.account_id, generation, seen, "path, size_kb").items():
                    if row["size_kb"] == sizes[path]:
                        seen[path].append(generation)
                    else:
                        del seen[path]      # 한 번이라도 크기가 변했으면 후보 아님
            candidates += [
                CleanupCandidate(account_name=account.name, path=path, size_kb=sizes[path],
                                 first_seen_generation=min(found), generations_observed=len(found), unchanged=True)
                for path, found in seen.items()
                if len(found) > 1       # 한 세대뿐이면 "변화 없음"을 주장할 수 없다
            ]

    candidates.sort(key=lambda item: (-item.size_kb, item.account_name, item.path))
    return candidates


def build_cleanup_report(data_dir: Path, config: config_module.AppConfig) -> str:
    candidates = build_cleanup_candidates(data_dir, config)
    settings = config.settings

    lines: List[str] = []
    lines.append(f"Storage Manager VWP - {i18n.t('reports.cleanup')}")
    lines.append("=" * 72)
    lines.append("")
    if i18n.get_language() == i18n.KOREAN:
        lines.append("※ 이 보고서는 검토용 목록일 뿐이며 어떤 파일도 삭제하지 않습니다.")
        lines.append(
            f"   조건: {_fmt_kb(settings.cleanup_min_size_kb)} 이상 · 2세대 이상 관찰 · 크기 변화 없음"
        )
    else:
        lines.append("* This report is a review list only. Nothing is ever deleted automatically.")
        lines.append(
            f"   Criteria: >= {_fmt_kb(settings.cleanup_min_size_kb)}, observed 2+ generations, size unchanged"
        )
    lines.append("")

    if not candidates:
        lines.append(
            "조건을 만족하는 정리 후보가 없습니다."
            if i18n.get_language() == i18n.KOREAN
            else "No cleanup candidates met the criteria."
        )
    for item in candidates:
        lines.append(
            f"{_fmt_kb(item.size_kb):>12}  {item.account_name:<16} "
            f"(gen {item.first_seen_generation}~, {item.generations_observed})  {item.path}"
        )
    lines.extend(_cold_section(data_dir, config))
    return "\n".join(lines) + "\n"


def _cold_section(data_dir: Path, config: config_module.AppConfig) -> List[str]:
    """크고 거의 통째로 오래 안 바뀐 폴더 - 파일의 수정 시각이 근거다.

    위의 '크기 변화 없음' 은 두 바퀴 사이만 본다 - 어제 만든 폴더도 걸리고, 3년 묵은
    폴더도 로그 한 줄이 붙으면 빠진다. 순회가 남긴 '오래 안 바뀐 양' 이 더 곧은 근거다.
    그래도 검토용이다 - 오래됐어도 남겨야 하는 보관본이 있다."""

    settings = config.settings
    found = []
    with scan_store.session(data_dir) as conn:
        states = scan_store.account_states(conn)
        for account in config.accounts:
            state = states.get(account.account_id)
            if state is None or not state.last_completed_generation:
                continue
            for row in scan_store.cold_folders(
                conn, account.account_id, state.last_completed_generation,
                settings.cleanup_min_size_kb, limit=20,
            ):
                found.append((account.name, row))
    if not found:
        return []
    korean = i18n.get_language() == i18n.KOREAN
    days = settings.detail_scan_cold_days
    lines = ["", (
        f"[{days}일 넘게 바뀌지 않은 큰 폴더]  (오래된 양 · 계정 · 마지막 변경 · 경로)" if korean
        else f"[Big folders unchanged for over {days} days]  (old size, account, last change, path)"
    )]
    found.sort(key=lambda pair: -pair[1]["cold_kb"])
    for name, row in found:
        newest = formatting.epoch_date_text(row["newest_mtime"])
        lines.append(f"{_fmt_kb(row['cold_kb']):>12}  {name:<16} {newest}  {row['path']}")
    return lines


# -- 생성 진입점 -----------------------------------------------------------

def generate(
    data_dir: Path,
    config: config_module.AppConfig,
    kinds: Optional[List[str]] = None,
    now: Optional[datetime] = None,
    languages: Optional[List[str]] = None,
) -> Dict[str, Path]:
    """보고서를 만들어 파일로 저장하고 {종류: 경로}를 반환한다.

    언어를 지정하지 않으면 지원하는 모든 언어로 만든다 - 나중에 다른 언어로
    보고 싶을 때 다시 계산하지 않아도 되고, 사내 공유 시에도 편하다. 반환하는
    경로는 현재 언어 기준이다."""

    now = _with_zone(now)
    kinds = kinds or [DAILY, CLEANUP]
    languages = languages or i18n.available_languages()
    original_language = i18n.get_language()
    day = local_day(now)
    result: Dict[str, Path] = {}

    builders = {
        DAILY: lambda: build_daily_report(data_dir, config, now),
        WEEKLY: lambda: build_weekly_report(data_dir, config, now),
        CLEANUP: lambda: build_cleanup_report(data_dir, config),
    }

    try:
        for language in languages:
            i18n.set_language(language)
            for kind in kinds:
                builder = builders.get(kind)
                if builder is None:
                    continue
                text = builder()
                path = _write_text(report_path(data_dir, kind, day, language), text)
                _write_text(latest_path(data_dir, kind, language), text)
                if language == original_language:
                    result[kind] = path
    finally:
        i18n.set_language(original_language)

    prune_old_reports(data_dir, config.settings.report_retention_days, now)
    return result


def last_weekly_due_date(config: config_module.AppConfig, now: datetime) -> date:
    """오늘로부터 거슬러 올라가 가장 최근의 '주간 보고서 요일' 날짜.

    '오늘' 은 일간과 같은 `local_day` - UTC 날짜를 보던 때에는 월요일 주간이 한국 월요일 아침 9시가 지나야
    나왔다 (2027-01-02)."""

    target = config.settings.weekly_report_weekday
    day = local_day(now)
    return day - timedelta(days=(day.weekday() - target) % 7)


def _has_report_on_or_after(data_dir: Path, kind: str, since: date, language: str) -> bool:
    directory = reports_dir(data_dir) / kind
    if not directory.exists():
        return False
    for path in directory.glob(f"*_{language}.txt"):
        try:
            made = date.fromisoformat(path.stem.split("_")[0])
        except ValueError:
            continue
        if made >= since:
            return True
    return False


def due_kinds(
    data_dir: Path, config: config_module.AppConfig, now: Optional[datetime] = None
) -> List[str]:
    """지금 만들어야 할 보고서 종류.

    **이미 만든 것은 다시 만들지 않는다** - 15분마다 불려도 파일 존재 확인만
    하고 끝난다.

    주간은 "오늘이 그 요일인가"가 아니라 **"가장 최근 그 요일 이후로 만든 적이
    있는가"**로 판단한다. 당일에만 만들면 그날 스캔이 못 돌거나 장비가 꺼져
    있었을 때 그 주 보고서가 영영 생기지 않는다 - 밀렸으면 따라잡아야 한다.
    """

    now = _with_zone(now)
    language = i18n.get_language()
    kinds: List[str] = []

    if not report_path(data_dir, DAILY, local_day(now), language).exists():
        kinds.append(DAILY)
        kinds.append(CLEANUP)

    if not _has_report_on_or_after(
        data_dir, WEEKLY, last_weekly_due_date(config, now), language
    ):
        kinds.append(WEEKLY)
    return kinds


def ensure_scheduled(
    data_dir: Path, config: config_module.AppConfig, now: Optional[datetime] = None
) -> Dict[str, Path]:
    """밀린 보고서가 있으면 만든다. 없으면 아무 일도 하지 않는다.

    **수집 경로(15분 주기)에서 부르는 것이 핵심이다.** 예전에는 야간 상세
    스캔이 끝날 때만 만들었는데, 스캔은 시간창 밖이거나 잠금이 잡혀 있으면
    아예 시작하지 않고 그대로 돌아간다. 그러면 일간 보고서까지 함께 사라졌다 -
    정작 일간 보고서 내용은 df 표본 요약이라 스캔과 아무 상관이 없는데도.
    """

    kinds = due_kinds(data_dir, config, now)
    if not kinds:
        return {}
    return generate(data_dir, config, kinds=kinds, now=now)


def should_build_weekly(config: config_module.AppConfig, now: datetime) -> bool:
    return local_day(now).weekday() == config.settings.weekly_report_weekday


def prune_old_reports(
    data_dir: Path, retention_days: int, now: Optional[datetime] = None
) -> int:
    """보존 기간이 지난 날짜별 보고서를 지운다 (`latest_*`는 남긴다).

    지우는 대상은 이 앱이 만든 파생 산출물뿐이다 - 모니터링 대상 계정에는
    손대지 않는다."""

    cutoff = local_day(_with_zone(now)) - timedelta(days=retention_days)
    removed = 0
    for kind in (DAILY, WEEKLY, CLEANUP):
        directory = reports_dir(data_dir) / kind
        if not directory.exists():
            continue
        for path in directory.glob("*.txt"):
            day_part = path.stem.split("_")[0]
            try:
                day = date.fromisoformat(day_part)
            except ValueError:
                continue
            if day < cutoff:
                path.unlink()
                removed += 1
    return removed


# -- 과제 생성 -------------------------------------------------------------
#
# 의뢰서 하나가 곧 job 하나이고, 디스크에서는 `*_run_*` 디렉터리가 새로 생기는
# 것으로 나타난다 (`workflow` 참고). 이것을 보고서에 싣는 이유는 용량 숫자만
# 봐서는 "왜 늘었는지"를 알 수 없기 때문이다 - 어젯밤 300GB가 늘었다는 사실과
# 어제 과제 두 개가 시작됐다는 사실이 나란히 있어야 판단이 된다.

# 보고서 한 섹션에 실을 최대 과제 수. 하루에 이보다 많이 생기는 것은 이례적
# 이므로, 그 경우 개수는 정확히 적고 목록만 자른다 (실패 경로와 같은 규칙).
NEW_TASKS_IN_REPORT = 30


def _append_new_tasks_section(
    lines: List[str], data_dir: Path, config: config_module.AppConfig
) -> None:
    """"과제 생성" 섹션. 프로젝트 계정에서만 본다.

    백업 계정에는 프로젝트 계정의 사본이 들어오므로 같은 run 디렉터리가 한 번
    더 잡힌다. 그것까지 "과제 생성"이라고 부르면 하나 생긴 과제가 두 줄로
    보고되어 개수를 믿을 수 없게 된다.
    """

    projects = config_module.project_accounts(config)
    if not projects:
        # 성격을 아직 아무 계정에도 지정하지 않은 상태와, 지정했는데 과제가
        # 없는 상태는 다르다. 섹션을 통째로 빼면 사용자는 기능이 고장 난 줄
        # 안다 - 무엇을 해야 보이는지 한 줄로 알려 준다.
        lines.append("")
        lines.append(i18n.t("reports.new_tasks_heading"))
        lines.append("-" * 72)
        lines.append(i18n.t("reports.new_tasks_no_project_accounts"))
        return

    with _scan_db(data_dir) as conn:
        if conn is None:
            return
        body: List[str] = []
        total = 0
        unverified = 0
        for account in projects:
            generation = scan_store.get_account_state(conn, account.account_id).last_completed_generation
            found, unknown = scan_store.new_runs(conn, account.account_id, generation, (generation or 0) - 1,
                                                 account.path)
            unverified += unknown
            if not found:
                continue
            total += len(found)
            body.append(f"- {account.name}")
            for row in found[:NEW_TASKS_IN_REPORT]:
                path = row["path"]
                body.append(f"    {workflow.display_label(path, account.path)}  ({_fmt_kb(row['size_kb'])})")
                stages = workflow.stage_dirs_in(
                    laps.at(conn, account.account_id, generation,
                            [f"{path}/{name}" for name in workflow.STAGE_DIR_NAMES], "path"), path)
                if stages:
                    body.append(f"      {i18n.t('reports.new_task_stages', stages=', '.join(stages))}")
                body.append(f"      {path}")

    lines.append("")
    lines.append(i18n.t("reports.new_tasks_heading"))
    lines.append("-" * 72)
    if not body:
        lines.append(i18n.t("reports.new_tasks_none"))
    else:
        lines.append(i18n.t("reports.new_tasks_count", count=total))
        lines.append(i18n.t("reports.new_tasks_basis"))
        lines.extend(body)
        if total > NEW_TASKS_IN_REPORT:
            lines.append(i18n.t("reports.new_tasks_truncated", shown=NEW_TASKS_IN_REPORT))
    # 판단을 보류한 자리는 조용히 버리지 않는다. 그 수가 많으면 "새 과제가
    # 없다" 가 아니라 **스캔 범위가 밤마다 흔들린다**는 뜻이기 때문이다.
    if unverified:
        lines.append(i18n.t("reports.new_tasks_unverified", count=unverified))


# -- 스캔 중 리소스 변화 ----------------------------------------------------
#
# 이 섹션이 답하는 질문은 하나다: **야간 스캔이 이 서버를 얼마나 흔들었나.**
#
# 사람이 없는 심야에 몰아서 스캔하는 것이 이 프로그램의 전제인데, 그 전제가
# 맞는지는 실제로 재 보기 전에는 모른다. 특히 `du`/`find`는 CPU를 거의 안 쓰고
# I/O 대기를 만들기 때문에, CPU 사용률만 보면 "부하 없음"이라는 잘못된 결론에
# 이른다. 그래서 load average와 iowait을 CPU보다 **위에** 놓는다.

# 시계열을 몇 줄로 요약해 보여줄지. 표본은 수백 개라 그대로 적으면 보고서가
# 시계열로 뒤덮인다. 균등 간격으로 골라 흐름만 보여주고, 정확한 숫자가 필요하면
# DB(scan_load_samples)를 보면 된다.
LOAD_TIMELINE_ROWS = 8


def _fmt_metric(value: Optional[float], metric: str) -> str:
    if value is None:
        return "-"
    if metric == "load_avg":
        return f"{value:.2f}"
    return f"{value:.1f}%"


def _pick_evenly(rows: List, count: int) -> List:
    """목록에서 균등 간격으로 `count`개를 고른다 (처음과 끝은 항상 포함)."""

    if len(rows) <= count:
        return list(rows)
    step = (len(rows) - 1) / (count - 1)
    picked = [rows[int(round(index * step))] for index in range(count)]
    # 반올림이 겹칠 수 있으므로 중복은 제거하되 순서는 유지한다.
    seen = set()
    result = []
    for row in picked:
        key = id(row)
        if key in seen:
            continue
        seen.add(key)
        result.append(row)
    return result


def _has_samples(conn, run_id) -> bool:
    return bool(scan_store.load_samples(conn, run_id))


def _pick_scan_run(runs):
    """부하를 보여 줄 실행 하나를 고른다.

    **가장 최근이 아니라 가장 오래 돈 것**을 고른다. 아침 보고서를 여는 사람이
    알고 싶은 것은 "어젯밤이 서버에 얼마나 부담이었나"인데, 낮에 손으로 한 번
    돌려 본 5분짜리가 그것을 덮어 버리면 안 된다. 밤 실행은 몇 시간짜리라
    길이로 고르면 대개 그것이 잡힌다.

    길이를 모르는 행(아직 안 끝났거나 옛 데이터)은 뒤로 민다.
    """

    best = None
    best_seconds = -1.0
    for run in runs:
        seconds = _run_seconds(run)
        if seconds is None:
            seconds = 0.0
        if seconds > best_seconds:
            best, best_seconds = run, seconds
    return best


def _run_seconds(run):
    """이 실행이 몇 초 돌았나. 알 수 없으면 None."""

    try:
        started = run["started_at"]
        ended = run["ended_at"]
    except (KeyError, IndexError):
        return None
    if not started or not ended:
        return None
    try:
        return (
            datetime.fromisoformat(ended) - datetime.fromisoformat(started)
        ).total_seconds()
    except (TypeError, ValueError):
        return None


def _run_headline(run) -> str:
    """`22:00 시작 · cron · 7시간 12분 · completed` 한 줄."""

    started = formatting.local_datetime_text(run["started_at"])
    seconds = _run_seconds(run)
    return i18n.t(
        "reports.resource_run",
        started=started,
        trigger=_trigger_text(run["triggered_by"]),
        duration=_duration_text(seconds),
        status=run["status"],
    )


def _trigger_text(value: str) -> str:
    """`cron` -> `자동(cron)`. 모르는 값이면 그대로 보여 준다.

    `i18n.t` 는 없는 키를 키 자체로 돌려주므로, 그 경우를 여기서 가려낸다 -
    화면에 `reports.trigger.xyz` 가 뜨면 읽는 사람이 당황한다."""

    key = f"reports.trigger.{value}"
    label = i18n.t(key)
    return value if label == key else label


def _duration_text(seconds) -> str:
    if seconds is None:
        return i18n.t("common.unknown_value")
    minutes = int(seconds // 60)
    if minutes < 60:
        return i18n.t("reports.duration_minutes", minutes=minutes)
    hours, minutes = divmod(minutes, 60)
    return i18n.t("reports.duration_hours", hours=hours, minutes=minutes)


def _append_large_files_section(
    lines: List[str], data_dir: Path, config: config_module.AppConfig
) -> None:
    """눈에 띄는 큰 파일만 싣는다.

    가장 큰 파일 목록을 통째로 실으면 매일 같은 줄이 반복돼 아무도 안 읽는다.
    **어제와 달라졌거나 계정을 혼자 먹고 있는 것**만 싣는 편이 낫다 - 사람이
    손댈 값어치가 있는 것이 그쪽이다.
    """

    rows_by_account = []
    with _scan_db(data_dir) as conn:
        if conn is None:
            return
        for account in config.accounts:
            state = scan_store.get_account_state(conn, account.account_id)
            current = state.last_completed_generation
            if not current:
                continue
            previous = current - 1 if current > 1 else None
            changes = scan_store.large_file_changes(
                conn, account.account_id, current, previous
            )
            if not changes:
                continue
            total = scan_store.measured_total_kb(conn, account.account_id, current)
            notable = [
                item for item in large_files.build(changes, total) if item.is_notable
            ]
            if notable:
                rows_by_account.append((account.name, notable))

    if not rows_by_account:
        return

    lines.append("")
    lines.append(i18n.t("reports.large_heading"))
    lines.append("-" * 72)
    for account_name, items in rows_by_account:
        lines.append(account_name)
        for item in items[:5]:
            share = f"{item.share_pct:.1f}%" if item.share_pct is not None else "-"
            change = formatting.format_large_file_change(item)
            lines.append(
                "  "
                + pad(formatting.format_kb(item.size_kb), 12, ">")
                + pad(share, 9, ">")
                + pad(change, 18, ">")
                + "  "
                + item.path
            )
    lines.append("")
    lines.append(i18n.t("reports.large_caveat"))


def _append_company_section(lines: List[str], data_dir: Path) -> None:
    """스캔이 도는 동안 **서버에서 우리 말고 무엇이 돌았나.**

    부하 숫자만 있으면 "스캔 중 load 8" 이 스캔이 만든 것인지 마침 다른 사람의
    작업 때문인지 가릴 수 없다. 아침에 보고서를 여는 사람이 가장 먼저 묻는
    것이 그것이라, 명령을 따로 치지 않아도 보이게 여기에 싣는다.

    표본이 없으면 절 자체를 만들지 않는다 - 빈 표는 "아무것도 안 돌았다"로
    읽히는데, 사실은 "아직 못 재고 있다"이다.
    """

    with _scan_db(data_dir) as conn:
        if conn is None:
            return
        run = _pick_scan_run(scan_store.last_runs(conn, limit=5))
        if run is None:
            return
        run_id = run["run_id"]
        busiest = scan_store.busiest_processes(
            conn, run_id=run_id, limit=COMPANY_ROWS
        )
        mounts = scan_store.mount_activity(conn, run_id=run_id)
        samples = scan_store.server_samples(conn, run_id=run_id, limit=5000)

    if not busiest and not mounts:
        return

    lines.append("")
    lines.append(i18n.t("reports.company_heading"))
    lines.append("-" * 72)

    if samples:
        summary = loadreport.summarize(samples)
        lines.append(
            i18n.t(
                "reports.company_context",
                cpu=_fmt_pct(summary.others_cpu.average),
                peak=_fmt_pct(summary.others_cpu.peak),
                blocked=f"{summary.blocked_others.average:.1f}"
                if summary.blocked_others.average is not None
                else i18n.t("common.unknown_value"),
            )
        )
        lines.append("")

    others = [item for item in busiest if not item["is_ours"]]
    if others:
        lines.append(
            pad(i18n.t("reports.company_col.user"), 14)
            + pad(i18n.t("reports.company_col.job"), 20)
            + pad(i18n.t("reports.company_col.cpu_peak"), 11, ">")
            + pad(i18n.t("reports.company_col.mem_peak"), 13, ">")
        )
        for item in others:
            lines.append(
                pad(str(item["user_name"] or "-"), 14)
                + pad(str(item["comm"] or "-")[:18], 20)
                + pad(_fmt_pct(item["cpu_peak"]), 11, ">")
                + pad(_fmt_kb(item["rss_peak"]), 13, ">")
            )
    else:
        lines.append(i18n.t("reports.company_alone"))

    if mounts:
        lines.append("")
        for item in mounts:
            # 대기가 왕복보다 크면 병목은 파일서버가 아니라 우리 쪽 슬롯이다.
            # 그 구분이 다음에 병렬을 올릴지 내릴지를 가른다.
            lines.append(
                i18n.t(
                    "reports.company_mount",
                    mount=str(item["mount_point"]),
                    ops=f"{int(item['total_ops'] or 0):,}",
                    rtt=f"{item['rtt_avg']:.2f}" if item["rtt_avg"] is not None else "-",
                    queue=f"{item['queue_avg']:.2f}"
                    if item["queue_avg"] is not None
                    else "-",
                )
            )
        lines.append(i18n.t("reports.company_mount_note"))


def _append_resource_section(lines: List[str], data_dir: Path) -> None:
    with _scan_db(data_dir) as conn:
        if conn is None:
            return
        runs = scan_store.last_runs(conn, limit=5)
        run = _pick_scan_run(runs)
        if run is None:
            return
        rows = scan_store.load_samples(conn, run["run_id"])
        # 같은 기간에 사람이 손으로 돌린 것이 또 있으면 그것도 부하를 만들었다.
        others = [
            other for other in runs
            if other["run_id"] != run["run_id"] and _has_samples(conn, other["run_id"])
        ][:3]

    if not rows:
        return

    samples = [
        loadstat.Snapshot(
            sampled_at=row["sampled_at"],
            elapsed_seconds=row["elapsed_seconds"] or 0.0,
            phase=row["phase"],
            cpu_busy_percent=row["cpu_busy_percent"],
            cpu_iowait_percent=row["cpu_iowait_percent"],
            cpu_scan_top_percent=row["cpu_scan_top_percent"],
            load_avg_1m=row["load_avg_1m"],
            memory_total_kb=row["memory_total_kb"],
            memory_available_kb=row["memory_available_kb"],
            memory_used_percent=row["memory_used_percent"],
            active_accounts=row["active_accounts"] or 0,
        )
        for row in rows
    ]
    changes = loadstat.changes(samples)
    if not changes:
        return

    lines.append("")
    lines.append(i18n.t("reports.resource_heading"))
    lines.append("-" * 72)

    parallel = run["parallel_accounts"] if "parallel_accounts" in run.keys() else None
    # **어느 실행의 숫자인지 먼저 밝힌다.** 예전에는 그냥 "가장 최근 실행"을
    # 실었는데, 낮에 사람이 손으로 한 번 돌리면 아침 보고서에 밤 부하 대신
    # 그 낮 실행이 실렸다. 읽는 사람은 그것이 밤 것인 줄 안다.
    lines.append(_run_headline(run))
    lines.append(
        i18n.t(
            "reports.resource_context",
            samples=len(samples),
            parallel=parallel or 1,
        )
    )
    if others:
        lines.append("")
        lines.append(i18n.t("reports.resource_other_runs"))
        for other in others:
            lines.append("  " + _run_headline(other))
    lines.append("")

    header = (
        pad(i18n.t("reports.resource_col.metric"), 16)
        + pad(i18n.t("reports.resource_col.before"), 12, ">")
        + pad(i18n.t("reports.resource_col.average"), 14, ">")
        + pad(i18n.t("reports.resource_col.peak"), 12, ">")
        + pad(i18n.t("reports.resource_col.delta"), 12, ">")
    )
    lines.append(header)
    for change in changes:
        label = i18n.t(f"reports.resource_metric.{change.metric}")
        delta = change.delta
        delta_text = "-"
        if delta is not None:
            sign = "+" if delta >= 0 else ""
            delta_text = sign + _fmt_metric(delta, change.metric).lstrip("+")
        lines.append(
            pad(label, 16)
            + pad(_fmt_metric(change.before, change.metric), 12, ">")
            + pad(_fmt_metric(change.average, change.metric), 14, ">")
            + pad(_fmt_metric(change.peak, change.metric), 12, ">")
            + pad(delta_text, 12, ">")
        )

    lines.append("")
    lines.append(i18n.t("reports.resource_caveat"))

    during = [sample for sample in samples if sample.phase == loadstat.PHASE_DURING]
    if len(during) < 2:
        return
    lines.append("")
    lines.append(i18n.t("reports.resource_timeline_heading"))
    timeline_header = (
        pad(i18n.t("reports.resource_col.elapsed"), 9, ">")
        + pad(i18n.t("reports.resource_metric.load_avg"), 12, ">")
        + pad(i18n.t("reports.resource_metric.cpu_iowait"), 10, ">")
        + pad(i18n.t("reports.resource_metric.cpu_busy"), 10, ">")
        + pad(i18n.t("reports.resource_col.accounts"), 10, ">")
    )
    lines.append(timeline_header)
    for sample in _pick_evenly(during, LOAD_TIMELINE_ROWS):
        elapsed = f"{int(sample.elapsed_seconds // 60)}m"
        lines.append(
            pad(elapsed, 9, ">")
            + pad(_fmt_metric(sample.load_avg_1m, "load_avg"), 12, ">")
            + pad(_fmt_metric(sample.cpu_iowait_percent, "pct"), 10, ">")
            + pad(_fmt_metric(sample.cpu_busy_percent, "pct"), 10, ">")
            + pad(str(sample.active_accounts), 10, ">")
        )


# -- 밤 성격별 부하 비교 ----------------------------------------------------
#
# 이 섹션이 답하는 질문: **평일 밤과 주말 밤의 부하가 실제로 얼마나 다른가.**
#
# 일간 보고서의 `[스캔 중 리소스 변화]`는 그날 밤 하나만 보여 준다. 그것만으로
# "주말에 동시 3개로 돌려도 되겠나"를 판단하려면 사람이 여러 날 보고서를 열어
# 눈으로 대조해야 하는데, 그렇게 하면 대부분 안 한다. 판단에 필요한 비교를
# 보고서가 직접 해 준다.
#
# ## 왜 '증가폭'으로 비교하는가
#
# 절대값(load 4.2)은 그날의 평소 부하에 좌우된다. 금요일 밤에 다른 배치가
# 돌고 있었다면 스캔과 무관하게 높다. **스캔 직전 대비 증가폭**은 그 차이를
# 상쇄하므로 밤끼리 비교할 수 있다.
#
# ## 왜 평균이 아니라 중앙값인가
#
# 밤 하나가 유난히 무거울 수 있다(큰 계정이 그날 몰렸거나, 다른 작업과 겹쳤거나).
# 표본이 한 주에 몇 개뿐이라 평균은 그 하나에 끌려간다.

# 비교에 쓸 기간. 리소스 표본 보존 기간(`load_sample_retention_days`, 기본 30일)을
# 넘겨 봐야 숫자가 없는 실행만 늘어난다.
# 보고서에 실을 '다른 작업' 줄 수. 다 실으면 아침에 아무도 안 읽는다.
COMPANY_ROWS = 6

NIGHT_COMPARE_DAYS = 30
# 밤별 상세에 적을 최대 줄 수. 한 달치를 다 적으면 요약이 묻힌다.
NIGHT_DETAIL_ROWS = 14


@dataclass
class NightLoad:
    """밤 하나의 부하 요약."""

    started_at: str
    status: str
    weekend_night: bool
    parallel_accounts: int
    duration_hours: Optional[float] = None
    load_delta: Optional[float] = None
    iowait_delta: Optional[float] = None
    load_peak: Optional[float] = None
    iowait_peak: Optional[float] = None

    @property
    def has_numbers(self) -> bool:
        return self.load_delta is not None or self.iowait_delta is not None


def _duration_hours(row) -> Optional[float]:
    try:
        started = datetime.fromisoformat(str(row["started_at"]))
        ended = datetime.fromisoformat(str(row["ended_at"]))
    except (TypeError, ValueError):
        return None
    seconds = (ended - started).total_seconds()
    return seconds / 3600 if seconds > 0 else None


def _snapshots_for(conn, run_id: str) -> List["loadstat.Snapshot"]:
    return [
        loadstat.Snapshot(
            sampled_at=row["sampled_at"],
            elapsed_seconds=row["elapsed_seconds"] or 0.0,
            phase=row["phase"],
            cpu_busy_percent=row["cpu_busy_percent"],
            cpu_iowait_percent=row["cpu_iowait_percent"],
            cpu_scan_top_percent=row["cpu_scan_top_percent"],
            load_avg_1m=row["load_avg_1m"],
            memory_total_kb=row["memory_total_kb"],
            memory_available_kb=row["memory_available_kb"],
            memory_used_percent=row["memory_used_percent"],
            active_accounts=row["active_accounts"] or 0,
        )
        for row in scan_store.load_samples(conn, run_id)
    ]


def collect_night_loads(data_dir: Path, days: int = NIGHT_COMPARE_DAYS) -> List[NightLoad]:
    """최근 실행들을 밤 하나씩의 부하 요약으로 정리한다 (최신순)."""

    result: List[NightLoad] = []
    with _scan_db(data_dir) as conn:
        if conn is None:
            return []
        for row in scan_store.recent_runs(conn, days):
            changes = {change.metric: change for change in loadstat.changes(_snapshots_for(conn, row["run_id"]))}
            load = changes.get("load_avg")
            iowait = changes.get("cpu_iowait")
            keys = row.keys()
            result.append(
                NightLoad(
                    started_at=str(row["started_at"]),
                    status=str(row["status"]),
                    weekend_night=bool(row["weekend_night"]) if "weekend_night" in keys else False,
                    parallel_accounts=(
                        row["parallel_accounts"] if "parallel_accounts" in keys else None
                    ) or 1,
                    duration_hours=_duration_hours(row),
                    load_delta=load.delta if load else None,
                    iowait_delta=iowait.delta if iowait else None,
                    load_peak=load.peak if load else None,
                    iowait_peak=iowait.peak if iowait else None,
                )
            )
    return result


def _median_of(values: List[float]) -> Optional[float]:
    numbers = sorted(value for value in values if value is not None)
    if not numbers:
        return None
    middle = len(numbers) // 2
    if len(numbers) % 2:
        return numbers[middle]
    return (numbers[middle - 1] + numbers[middle]) / 2


def _append_night_comparison(lines: List[str], data_dir: Path) -> None:
    nights = [night for night in collect_night_loads(data_dir) if night.has_numbers]
    if not nights:
        return

    lines.append("")
    lines.append(i18n.t("reports.night_heading"))
    lines.append("-" * 72)
    lines.append(i18n.t("reports.night_intro", days=NIGHT_COMPARE_DAYS))
    lines.append("")

    header = (
        pad(i18n.t("reports.night_col.kind"), 12)
        + pad(i18n.t("reports.night_col.count"), 8, ">")
        + pad(i18n.t("reports.night_col.parallel"), 12, ">")
        + pad(i18n.t("reports.night_col.load_delta"), 17, ">")
        + pad(i18n.t("reports.night_col.iowait_delta"), 19, ">")
        + pad(i18n.t("reports.night_col.duration"), 14, ">")
    )
    lines.append(header)

    for is_weekend in (False, True):
        group = [night for night in nights if night.weekend_night == is_weekend]
        if not group:
            continue
        parallels = sorted({night.parallel_accounts for night in group})
        parallel_text = (
            str(parallels[0]) if len(parallels) == 1 else f"{parallels[0]}~{parallels[-1]}"
        )
        lines.append(
            pad(
                i18n.t("reports.night_weekend" if is_weekend else "reports.night_weekday"), 12
            )
            + pad(str(len(group)), 8, ">")
            + pad(parallel_text, 12, ">")
            + pad(_fmt_delta(_median_of([n.load_delta for n in group]), "load"), 17, ">")
            + pad(_fmt_delta(_median_of([n.iowait_delta for n in group]), "pct"), 19, ">")
            + pad(_fmt_hours(_median_of([n.duration_hours for n in group])), 14, ">")
        )

    lines.append("")
    lines.append(i18n.t("reports.night_caveat"))

    lines.append("")
    lines.append(i18n.t("reports.night_detail_heading"))
    detail_header = (
        pad(i18n.t("reports.night_col.date"), 13)
        + pad(i18n.t("reports.night_col.kind"), 10)
        + pad(i18n.t("reports.night_col.parallel"), 12, ">")
        + pad(i18n.t("reports.night_col.load_peak"), 14, ">")
        + pad(i18n.t("reports.night_col.iowait_peak"), 16, ">")
        + pad(i18n.t("reports.night_col.duration"), 13, ">")
        + "  "
        + i18n.t("reports.night_col.status")
    )
    lines.append(detail_header)
    for night in nights[:NIGHT_DETAIL_ROWS]:
        lines.append(
            pad(formatting.local_date_text(night.started_at), 13)
            + pad(
                i18n.t(
                    "reports.night_weekend" if night.weekend_night else "reports.night_weekday"
                ),
                10,
            )
            + pad(str(night.parallel_accounts), 12, ">")
            + pad(_fmt_metric(night.load_peak, "load_avg"), 14, ">")
            + pad(_fmt_metric(night.iowait_peak, "pct"), 16, ">")
            + pad(_fmt_hours(night.duration_hours), 13, ">")
            + "  "
            + night.status
        )
    if len(nights) > NIGHT_DETAIL_ROWS:
        lines.append(i18n.t("reports.night_detail_more", count=len(nights) - NIGHT_DETAIL_ROWS))


def _fmt_delta(value: Optional[float], kind: str) -> str:
    if value is None:
        return "-"
    sign = "+" if value >= 0 else "-"
    magnitude = abs(value)
    return f"{sign}{magnitude:.2f}" if kind == "load" else f"{sign}{magnitude:.1f}%p"


def _fmt_hours(value: Optional[float]) -> str:
    if value is None:
        return "-"
    return i18n.t("reports.night_hours", hours=f"{value:.1f}")
