"""사람별로 모아 본다 - 모든 계정에 걸쳐 "누가 얼마나, 무엇부터 정리하면 되나" (Qt 없음).

## 왜

한 사람이 여러 계정에 파일을 둔다. 계정마다의 '사람별' 표와 큰 파일·큰 폴더 표는
있었지만, 한 사람의 몫을 보려면 계정을 하나씩 바꿔 가며 손으로 모아야 했다.

- 사람마다 **전 계정 합계**와 지난 스캔 대비 증감 - 스캔이 크기를 재며 센 주인별 합
  (`AccountScanSnapshot.owners`)을 이름으로 더한다. 새로 재는 것은 없다.
- 사람마다 **정리 대상 상위 몇 개** - 계정마다 남은 큰 폴더·큰 파일 목록에서 그 사람
  것만. 큰 목록에는 주인이 없어 화면이 `stat` 해서 본다 (`facts`). 같은 stat 의 수정
  시각으로 '오래 안 건드림' 을 가린다 - 무엇부터 볼지 고르기 쉽게.

## 지키는 것

이 도구는 지우지 않는다. 여기서 나오는 것은 목록과 글뿐이다. 큰 폴더(바로 든 파일의
합)와 그 안의 큰 파일은 같은 바이트를 두 번 셀 수 있어 정리 대상끼리는 더하지 않는다.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from . import formatting, i18n

# 이보다 오래 안 바뀌었으면 '오래 안 건드림' - 정리 후보로 먼저 본다.
OLD_DAYS = 180
# 사람마다 리포트에 싣는 정리 대상 수 (폴더·파일 따로).
TOP_SHOWN = 5

KIND_DIR = "dir"
KIND_FILE = "file"

# `facts` 의 주인 자리에 오는 '아직 모름' 들 - 찾는 중('…'), 못 읽음('?').
_PENDING = ("", "…", "?")


@dataclass
class Spot:
    """정리 대상 하나 - 큰 폴더(바로 든 파일의 합) 또는 큰 파일."""

    kind: str
    path: str
    account_name: str
    size_kb: int
    mtime: Optional[float] = None

    def age_days(self, now: Optional[float] = None) -> Optional[int]:
        if self.mtime is None:
            return None
        return max(0, int(((now if now is not None else time.time()) - self.mtime) // 86400))

    def is_old(self, now: Optional[float] = None) -> bool:
        days = self.age_days(now)
        return days is not None and days >= OLD_DAYS


@dataclass
class Person:
    name: str
    # 전 계정 합 (스캔이 센 주인별 합). 그 계정들이 주인을 세지 않았으면(du 엔진) None.
    total_kb: Optional[int] = None
    # 지난 스캔과 견줄 수 있던 계정들만의 증감. 견줄 것이 없으면 None.
    delta_kb: Optional[int] = None
    # `[(계정 이름, KB)]` 큰 것부터.
    accounts: List[Tuple[str, int]] = field(default_factory=list)
    spots: List[Spot] = field(default_factory=list)

    def top(self, kind: str, count: int = TOP_SHOWN) -> List[Spot]:
        return [spot for spot in self.spots if spot.kind == kind][:count]

    def old_kb(self, now: Optional[float] = None) -> int:
        """오래 안 건드린 큰 폴더의 합 (파일은 폴더와 겹칠 수 있어 폴더만 센다).

        폴더 후보가 없으면 오래된 큰 파일의 합."""

        dirs = [spot for spot in self.spots if spot.kind == KIND_DIR]
        pool = dirs or self.spots
        return sum(spot.size_kb for spot in pool if spot.is_old(now))


def candidate_paths(accounts) -> List[str]:
    """주인과 수정 시각을 봐야 하는 경로 전부 - 계정마다의 큰 폴더와 큰 파일."""

    paths = []
    for entry in accounts or []:
        paths += [row[0] for row in (getattr(entry, "large_dirs", None) or [])]
        paths += [row[0] for row in (getattr(entry, "large_files", None) or [])]
    return list(dict.fromkeys(paths))


def gather(accounts, facts: Dict[str, Tuple[str, Optional[float]]],
           gone: Optional[str] = None) -> Tuple[List[Person], int]:
    """`(사람들, 아직 주인을 모르는 대상 수)`. 사람은 전 계정 합이 큰 사람부터.

    `facts` 는 `{경로: (주인 이름, 수정 시각 epoch 또는 None)}`. 없어진 경로(주인이
    `gone`)는 정리할 것이 없어 뺀다. 아직 모르는 것은 세기만 한다."""

    gone = gone if gone is not None else i18n.t("paths.owner.gone")
    people: Dict[str, Person] = {}

    def person(name: str) -> Person:
        if name not in people:
            people[name] = Person(name)
        return people[name]

    per_account: Dict[str, Dict[str, int]] = {}
    for entry in accounts or []:
        account = getattr(entry, "account_name", "")
        for row in getattr(entry, "owners", None) or []:
            who = person(str(row.get("name") or row.get("uid")))
            size = int(row.get("size_kb") or 0)
            who.total_kb = (who.total_kb or 0) + size
            previous = row.get("previous_kb")
            if previous is not None:
                who.delta_kb = (who.delta_kb or 0) + size - int(previous)
            per_account.setdefault(who.name, {})
            per_account[who.name][account] = per_account[who.name].get(account, 0) + size

    pending = 0
    for entry in accounts or []:
        account = getattr(entry, "account_name", "")
        rows = [(KIND_DIR, row[0], row[1]) for row in (getattr(entry, "large_dirs", None) or [])]
        rows += [(KIND_FILE, row[0], row[1]) for row in (getattr(entry, "large_files", None) or [])]
        for kind, path, size in rows:
            owner, mtime = facts.get(path, ("", None))
            owner = (owner or "").strip()
            if owner == gone:
                continue
            if owner in _PENDING:
                pending += 1
                continue
            person(owner).spots.append(Spot(kind, path, account, int(size or 0), mtime))

    for who in people.values():
        who.accounts = sorted(per_account.get(who.name, {}).items(), key=lambda pair: -pair[1])
        who.spots.sort(key=lambda spot: -spot.size_kb)
    ordered = sorted(people.values(), key=lambda who: (
        -(who.total_kb if who.total_kb is not None else
          max((spot.size_kb for spot in who.spots), default=0)), who.name))
    return ordered, pending


def age_text(spot: Spot, now: Optional[float] = None) -> str:
    """'오늘' / '12일 전' / '8개월 전' / '2년 전'. 모르면 '-'."""

    days = spot.age_days(now)
    if days is None:
        return i18n.t("common.none")
    if days < 1:
        return i18n.t("people.age.today")
    if days < 60:
        return i18n.t("people.age.days", days=days)
    if days < 730:
        return i18n.t("people.age.months", months=days // 30)
    return i18n.t("people.age.years", years=days // 365)


def report_text(people: List[Person], pending: int = 0, now: Optional[float] = None,
                count: int = TOP_SHOWN, scope: str = "") -> str:
    """사람마다 한 덩이 - 전 계정 합계·증감, 계정별 몫, 정리 대상 상위 폴더·파일.

    `scope` 는 계정 하나의 이름 - 그 계정 안의 사람별이면 (상세 스캔 탭, 2026-12-17) 제목과 합계가 그
    계정을 말하고 계정별 몫 줄은 없다.

    대상 줄은 `크기  계정  마지막 수정  [오래됨]  전체 경로` - 경로가 맨 끝이다
    (길이가 제각각이라 앞에 두면 다른 칸이 줄을 못 맞춘다)."""

    text_width = formatting.text_width

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    old_mark = i18n.t("people.old")
    title = i18n.t("people.report.title_account", account=scope) if scope else i18n.t("people.report.title")
    out = [title, i18n.t("paths.report.made", stamp=stamp),
           i18n.t("people.report.head", people=len(people), days=OLD_DAYS)]
    if pending:
        out.append(i18n.t("people.report.pending", count=pending))
    out.append("")
    for who in people:
        total = (formatting.format_kb(who.total_kb) if who.total_kb is not None
                 else i18n.t("common.none"))
        head = (i18n.t("people.report.person_in", name=who.name, account=scope, total=total) if scope
                else i18n.t("people.report.person", name=who.name, total=total))
        if who.delta_kb is not None:
            head += i18n.t("people.report.delta", delta=formatting.format_kb_delta(who.delta_kb))
        out.append(head)
        if who.accounts and not scope:
            out.append("  " + i18n.t("people.report.accounts") + " " + " · ".join(
                f"{name} {formatting.format_kb(kb)}" for name, kb in who.accounts))
        old = who.old_kb(now)
        if old:
            out.append("  " + i18n.t("people.report.old_sum", size=formatting.format_kb(old),
                                     days=OLD_DAYS))
        for kind, key in ((KIND_DIR, "people.report.dirs"), (KIND_FILE, "people.report.files")):
            spots = who.top(kind, count)
            if not spots:
                continue
            out.append("  " + i18n.t(key, count=len(spots)))
            cells = [(formatting.format_kb(s.size_kb), s.account_name, age_text(s, now),
                      old_mark if s.is_old(now) else "", s.path) for s in spots]
            widths = [max(text_width(row[i]) for row in cells) for i in range(4)]
            for row in cells:
                size, account, age, mark, path = row
                parts = [" " * (widths[0] - text_width(size)) + size,
                         account + " " * (widths[1] - text_width(account)),
                         age + " " * (widths[2] - text_width(age))]
                if widths[3]:
                    parts.append(mark + " " * (widths[3] - text_width(mark)))
                out.append("    " + "  ".join(parts + [path]))
        if not who.spots:
            out.append("  " + i18n.t("people.report.no_spots"))
        out.append("")
    return "\n".join(out).rstrip() + "\n"
