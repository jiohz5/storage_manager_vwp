"""홈 한 장의 셈 - 가장 찬 계정과 손볼 계정 수, 같은 스토리지 계정을 묶은 표의 줄.

화면(`gui/home_tiles.py` · `gui/home_table.py`)은 여기서 낸 것을 그리기만 한다. 예전에는 본 창이 표를 그리면서 함께
셌다 - 창을 띄우지 않고는 셈을 시험할 수 없었다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, NamedTuple, Optional

from . import priority, tiers


class Home(NamedTuple):
    """홈이 그릴 것 한 벌 - 창이 읽어 쥐고 있는 것을 그대로 건넨다 (그리는 쪽은 아무것도 읽지 않는다)."""

    config: object
    samples: Dict[str, object]      # 계정 -> 지금 df (`store.SampleRecord`)
    forecasts: Dict[str, object]
    trends: Dict[str, object]
    freshness: Dict[str, object]    # 계정 -> 수집이 멈췄나 (`freshness.FreshnessStatus`)
    overview: object = None         # 상세 스캔 현황 (`scan_overview`) - 아직이면 None

    @property
    def measured(self) -> Dict[str, Optional[int]]:
        """계정 -> 상세 스캔이 잰 크기 (KB)."""

        return {item.account_id: item.measured_kb for item in (getattr(self.overview, "accounts", None) or [])}


@dataclass
class Summary:
    """읽은 계정 전체의 요약 (`summarize`)."""

    fullest_id: Optional[str] = None
    fullest_name: Optional[str] = None
    fullest_pct: Optional[float] = None
    fullest_tier: str = tiers.UNKNOWN
    tier_counts: Dict[str, int] = field(default_factory=dict)
    attention: int = 0                 # 주의 이상인 계정
    most_urgent: str = tiers.NORMAL    # 그 가운데 가장 급한 등급
    ok: int = 0
    failed: int = 0

    def count(self, tier: str) -> int:
        return self.tier_counts.get(tier, 0)


def needs_attention(sample) -> bool:
    """손볼 계정 - 수집이 됐고 주의 이상. '손볼 계정' 타일의 수와 표 '손볼 것' 이 같은 기준."""

    return sample is not None and bool(getattr(sample, "ok", True)) and tiers.is_at_least(
        sample.overall_tier, tiers.WARN)


def summarize(accounts, samples) -> Summary:
    """계정 전체의 요약.

    **거른 목록이 아니라 늘 전체를 준다.** 찾기 칸에 한 계정만 남겨 놓고 "모든 계정 정상" 을 읽으면, 보이지 않는
    곳이 꽉 차 있어도 괜찮은 줄 안다 - 멈춘 데이터를 보고 정상이라고 판단하는 것과 같은 종류의 사고다."""

    made = Summary()
    for account in accounts:
        sample = samples.get(account.account_id)
        if sample is None:
            continue
        if sample.byte_pct is not None and (made.fullest_pct is None or sample.byte_pct > made.fullest_pct):
            made.fullest_pct = sample.byte_pct
            made.fullest_name = account.name
            made.fullest_id = account.account_id
            made.fullest_tier = sample.overall_tier
        if not sample.ok:
            made.failed += 1
            continue
        made.ok += 1
        made.tier_counts[sample.overall_tier] = made.count(sample.overall_tier) + 1
        if needs_attention(sample):
            made.attention += 1
        if tiers.severity(sample.overall_tier) > tiers.severity(made.most_urgent):
            made.most_urgent = sample.overall_tier
    return made


def storage_count(samples) -> int:
    """지금 보고 있는 **스토리지** 수 (계정이 아니라).

    '무엇부터 할까' 와 같은 기준(`priority.storage_key`)으로 센다 - 같은 파일시스템·마운트·크기면 한 자리다. 판단이 두
    곳에서 갈리면 우선순위 줄과 이 숫자가 서로 다른 말을 하게 된다."""

    return len({priority.storage_key(sample) for sample in samples.values()
                if getattr(sample, "ok", True) is not False})


def storage_rows(accounts, samples, measured) -> List[tuple]:
    """표의 줄들 `[(계정 또는 None, 묶음), ...]` - 같은 스토리지의 계정들은 스토리지 줄(계정 None) 하나 아래로 모은다.

    `df` 는 계정이 아니라 파일시스템을 잰다. 한 스토리지에 계정이 여럿이면 똑같은 96% 가 여러 줄 떴고, 어느 계정이 그
    스토리지를 채웠는지는 어디에도 없었다. 묶음의 자리는 정렬에서 그 묶음의 첫 계정이 오는 자리다 - 정렬은 그대로
    듣는다. 묶음 안은 상세 스캔이 잰 크기가 큰 계정부터 (모르면 정렬 순서대로)."""

    groups = priority.storage_groups([samples[a.account_id] for a in accounts if a.account_id in samples])
    group_of = {account_id: tuple(group) for group in groups for account_id in group}
    by_id = {account.account_id: account for account in accounts}
    order = {account.account_id: index for index, account in enumerate(accounts)}
    rows, done = [], set()
    for account in accounts:
        group = group_of.get(account.account_id)
        if group is None:
            rows.append((account, None))
            continue
        if group in done:
            continue
        done.add(group)
        members = [by_id[account_id] for account_id in group if account_id in by_id]
        members.sort(key=lambda member: (-(measured.get(member.account_id) or 0), order[member.account_id]))
        rows.append((None, members))
        rows.extend((member, members) for member in members)
    return rows
