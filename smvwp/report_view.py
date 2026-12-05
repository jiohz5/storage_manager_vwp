"""보고서 글을 절로 나눈다 - 보고서 창이 절마다 카드로 그린다 (`gui.reports_dialog`).

보고서는 텍스트 파일이다 (닫힌 망에서 터미널·메일로 그대로 읽는다). 창은 그 글을 다시
읽어 그린다 - 같은 내용을 두 군데서 만들지 않고, 지난날 보고서 파일도 같은 모양으로 보인다.

읽는 규칙 (`reports.py` 가 쓰는 모양 그대로):

- 첫 줄 `Storage Manager VWP - <이름>`, 둘째 줄이 ISO 시각이면 만든 때.
- `=` 줄은 큰 구분, `-` 줄은 제목 밑줄 (또는 계정 표의 끝).
- `[...]` 로 시작하는 줄은 절 제목. `[A] B` 는 `A · B`.
- `-` 줄 바로 위의 `계정`/`Account` 로 시작하는 줄은 일간 보고서의 계정 표 머리 - 아래 줄들이
  계정 행이고, 다음 `-` 줄 뒤의 한 문단은 표의 끝말 (`주의 이상 계정 n개 ...`).
- 절 밖의 `※`/`*` 로 시작하는 문단은 머리말, 그 밖의 줄은 제목 없는 절.

Qt 없음 - 시험과 창이 같이 쓴다.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Tuple

from . import tiers

PREFIX = "Storage Manager VWP - "
# 계정 표 머리의 첫 칸 (`reports.build_daily_report` 가 박아 쓴다).
TABLE_HEADS = ("계정", "Account")
# 등급이 무거운 순 - 띠의 알약·막대 순서.
TIER_ORDER = (tiers.FULL, tiers.EMERGENCY, tiers.ALERT, tiers.WARN, tiers.NORMAL, tiers.UNKNOWN)

_PCT = r"(\d+(?:\.\d+)?%|\S+)"
_ROW = re.compile(rf"^(?P<name>\S+)\s+(?P<tier>\S+)\s+(?P<cap>{_PCT})\s+(?P<inode>{_PCT})\s+"
                  rf"(?P<quota>{_PCT})\s+(?P<fs>.*)$")
# 늘어난 양 (`+1.5 GB`, `+12%`) - 본문에서 청록으로.
_UP = re.compile(r"(?<![\w.])\+\d[\d,.]*\s?(?:[KMGTP]B|%)")
# 계정 줄 `- 이름 (...)`, `- 이름: ...` - 이름만 굵게.
_ACCOUNT_LINE = re.compile(r"^- ([^\s:(]+)(.*)$")


@dataclass
class AccountRow:
    """계정 표 한 줄. 수집 전·실패 줄은 등급 없이 `note` 만."""

    name: str
    tier: Optional[str] = None
    cap_pct: Optional[float] = None
    inode_pct: Optional[float] = None
    quota_pct: Optional[float] = None
    filesystem: str = ""
    note: str = ""


@dataclass
class AccountTable:
    header: str = ""
    rows: List[AccountRow] = field(default_factory=list)
    footer: List[str] = field(default_factory=list)


@dataclass
class Section:
    title: str = ""
    lines: List[str] = field(default_factory=list)


@dataclass
class Report:
    title: str = ""
    stamp: Optional[str] = None
    preamble: List[str] = field(default_factory=list)
    accounts: Optional[AccountTable] = None
    sections: List[Section] = field(default_factory=list)

    def tier_counts(self) -> List[Tuple[str, int]]:
        """`[(등급, 계정 수), ...]` - 무거운 등급부터, 0 인 등급은 뺀다."""

        if self.accounts is None:
            return []
        counts = {}
        for row in self.accounts.rows:
            if row.tier:
                counts[row.tier] = counts.get(row.tier, 0) + 1
        return [(tier, counts[tier]) for tier in TIER_ORDER if counts.get(tier)]


def _is_rule(line: str, char: str) -> bool:
    text = line.strip()
    return len(text) >= 20 and set(text) == {char}


def _heading(text: str) -> str:
    """`[과제 생성]` -> `과제 생성`, `[주간 보고서] 용량 변화` -> `주간 보고서 · 용량 변화`."""

    end = text.index("]")
    head, rest = text[1:end].strip(), text[end + 1:].strip()
    return f"{head} · {rest}" if rest else head


def _pct(text: str) -> Optional[float]:
    if text.endswith("%"):
        try:
            return float(text[:-1])
        except ValueError:
            return None
    return None


def _row(line: str, labels) -> AccountRow:
    match = _ROW.match(line.strip())
    if match and match["tier"] in labels:
        return AccountRow(
            name=match["name"], tier=labels[match["tier"]], cap_pct=_pct(match["cap"]),
            inode_pct=_pct(match["inode"]), quota_pct=_pct(match["quota"]),
            filesystem=match["fs"].strip(),
        )
    parts = line.strip().split(None, 1)
    return AccountRow(name=parts[0] if parts else "", note=parts[1] if len(parts) > 1 else "")


def parse(text: str) -> Report:
    lines = text.splitlines()
    report = Report()
    index = 0
    if lines and lines[0].startswith(PREFIX):
        report.title = lines[0][len(PREFIX):].strip()
        index = 1
        if index < len(lines):
            try:
                datetime.fromisoformat(lines[index].strip())
                report.stamp = lines[index].strip()
                index += 1
            except ValueError:
                pass
    labels = {tiers.label(code): code for code in TIER_ORDER}

    current: Optional[Section] = None
    in_notes = False
    while index < len(lines):
        line = lines[index].rstrip()
        text = line.strip()
        following = lines[index + 1] if index + 1 < len(lines) else ""
        index += 1
        if _is_rule(line, "="):
            current, in_notes = None, False
            continue
        if text.startswith("[") and "]" in text:
            current = Section(_heading(text))
            report.sections.append(current)
            in_notes = False
            if _is_rule(following, "-"):
                index += 1
            continue
        if text and _is_rule(following, "-"):
            index += 1
            if report.accounts is None and text.split()[0] in TABLE_HEADS:
                index = _read_table(lines, index, report, text, labels)
                current, in_notes = None, False
            else:
                current = Section(text)
                report.sections.append(current)
            continue
        if _is_rule(line, "-"):
            continue
        if not text:
            in_notes = False
            if current is not None:
                current.lines.append("")
            continue
        if current is None:
            if in_notes or text.startswith(("※", "* ")):
                report.preamble.append(text)
                in_notes = True
                continue
            current = Section("")
            report.sections.append(current)
        current.lines.append(line)

    for section in report.sections:
        while section.lines and not section.lines[-1].strip():
            section.lines.pop()
        while section.lines and not section.lines[0].strip():
            section.lines.pop(0)
    return report


def _read_table(lines: List[str], index: int, report: Report, header: str, labels) -> int:
    """계정 행을 다음 `-` 줄까지, 그 뒤 한 문단을 끝말로. 다음 읽을 줄 번호를 돌려준다."""

    table = AccountTable(header=header)
    report.accounts = table
    while index < len(lines) and not _is_rule(lines[index], "-"):
        if lines[index].strip():
            table.rows.append(_row(lines[index], labels))
        index += 1
    index += 1   # 닫는 줄
    while index < len(lines) and lines[index].strip() and not lines[index].strip().startswith("["):
        table.footer.append(lines[index].strip())
        index += 1
    return index


def body_html(lines: List[str], up_color: str, family: str = "") -> str:
    """절 본문을 서식 글로 - 계정 줄(`- 이름`)의 이름 굵게, 늘어난 양 청록, 줄 맞춤은 그대로.

    보고서는 칸을 띄어쓰기로 맞춘다 - 고정폭 글꼴(`family`)과 `pre-wrap` 으로 맞춤을 지키고,
    창보다 긴 줄(경로)은 접는다."""

    out = []
    for line in lines:
        escaped = html.escape(line)
        account = _ACCOUNT_LINE.match(line)
        if account:
            escaped = f"- <b>{html.escape(account.group(1))}</b>{html.escape(account.group(2))}"
        else:
            escaped = _UP.sub(
                lambda match: f'<span style="color: {up_color}; font-weight: 600;">{match.group(0)}</span>',
                escaped)
        out.append(escaped)
    font = f" font-family: '{family}';" if family else ""
    return f'<div style="white-space: pre-wrap;{font}">' + "<br>".join(out) + "</div>"
