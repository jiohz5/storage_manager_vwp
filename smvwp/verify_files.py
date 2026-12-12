"""검증별 - DRC · LVS 같은 검증의 로그와 결과 파일을 이름으로 모은다 (Qt 없음, DB 없음).

## 왜 (2026-12-13, 사용자 결정)

사용자: "특정 검증이나 특정 이름의 파일들에 대해 모아서 보는 건 어떤가 - drc*log 라던지 그
동일 dir 에 있는 *sum 에서 summary 파일을 모아서 볼 수 있고, lvs*log 의 lvs 로그면 결과 파일은
*.lvs 결과 파일일 거고." 그리고 "DRC/LVS 는 검증별이라는 사이드바 메뉴에서 제공하자."

## 부하를 더 주지 않는다

크기를 재는 순회(`walker`)가 이미 모든 폴더를 나열하고 파일마다 크기 · 시각을 읽는다. 여기서
더하는 것은 그 이름을 규칙 몇 개에 맞춰 보는 CPU 계산뿐이다 - 파일서버에 더 묻지 않는다
(파일 하나에 1µs 안쪽, 지금 한 항목에 드는 CPU 는 50µs 남짓). **파일 내용은 스캔 중에 열지
않는다** - 열면 run 마다 파일 읽기가 붙고 로그는 수 GB 도 된다. 결과 파일은 사람이 검증별
화면에서 누를 때 그 하나만, 끝부분만 읽는다 (`read_tail`).

## 규칙

규칙 하나 = 검증 종류 이름 · 로그 이름 · 같은 폴더의 결과 이름 (`*` · `?` 이름 무늬, 대소문자
가리지 않음). 결과 파일은 **같은 폴더에 그 종류의 로그가 있을 때만** 남긴다 - `*sum` 같은
넓은 무늬가 검증과 상관없는 폴더의 파일을 끌어오지 않게. 설정 `verify_rules` (설정 파일)로
바꾼다 - 기본은 사용자가 든 두 보기.
"""

from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ROLE_LOG = "log"
ROLE_RESULT = "result"

DEFAULT_RULES: Tuple[dict, ...] = (
    {"kind": "DRC", "log": "drc*log", "result": "*sum"},
    {"kind": "LVS", "log": "lvs*log", "result": "*.lvs"},
)

# 한 계정 한 바퀴에 남기는 파일 수의 상한 - 넘으면 새것(시각)부터 남긴다. 검증 폴더가 몇만
# 개인 계정이 스캔 DB 를 키우지 않게.
KEPT_PER_WALK = 20000
# 화면에서 결과 파일을 열 때 읽는 끝부분 (바이트).
TAIL_BYTES = 64 * 1024


@dataclass(frozen=True)
class Rule:
    kind: str
    log: str
    result: str = ""


@dataclass(frozen=True)
class Hit:
    """규칙에 맞은 파일 하나 (`walker` 가 낸다)."""

    path: str
    kind: str
    role: str
    size_kb: int
    mtime: float


def rules_from(values) -> List[Rule]:
    """설정 값(사전 목록)에서 규칙들 - 모양이 틀린 것은 뺀다 (설정 파일을 손으로 고친다)."""

    rules: List[Rule] = []
    for value in values or ():
        if not isinstance(value, dict):
            continue
        kind = str(value.get("kind") or "").strip()
        log = str(value.get("log") or "").strip()
        result = str(value.get("result") or "").strip()
        if kind and log:
            rules.append(Rule(kind, log, result))
    return rules


def _pattern(text: str) -> str:
    return fnmatch.translate(text)


class Matcher:
    """순회가 폴더 하나를 읽을 때 쓴다 - `wanted(이름)` 으로 거르고, 폴더를 다 읽은 뒤 `pick`."""

    def __init__(self, rules: Sequence[Rule]):
        self.rules = list(rules)
        self._logs = [re.compile(_pattern(rule.log), re.IGNORECASE) for rule in self.rules]
        self._results = [re.compile(_pattern(rule.result), re.IGNORECASE) if rule.result else None
                         for rule in self.rules]
        parts = [_pattern(rule.log) for rule in self.rules]
        parts += [_pattern(rule.result) for rule in self.rules if rule.result]
        # 파일마다 한 번만 맞춰 본다 - 대개 아무것도 안 맞는다.
        self._any = re.compile("|".join(f"(?:{part})" for part in parts), re.IGNORECASE) if parts else None

    def __bool__(self) -> bool:
        return self._any is not None

    def wanted(self, name: str) -> bool:
        return self._any is not None and self._any.match(name) is not None

    def pick(self, folder: str, seen: Iterable[Tuple[str, int, float]]) -> List[Hit]:
        """폴더 하나에서 거른 `(이름, 바이트, 시각)` 들 -> 남길 것.

        로그가 있는 종류만, 그 종류의 결과는 같은 폴더의 것만. 한 파일이 두 종류에 맞으면 둘 다
        (종류마다 따로 본다)."""

        seen = list(seen)
        hits: List[Hit] = []
        for index, rule in enumerate(self.rules):
            logs = [item for item in seen if self._logs[index].match(item[0])]
            if not logs:
                continue
            result = self._results[index]
            results = [item for item in seen if result is not None and result.match(item[0])
                       and not self._logs[index].match(item[0])]
            for role, items in ((ROLE_LOG, logs), (ROLE_RESULT, results)):
                for name, size, mtime in items:
                    hits.append(Hit(os.path.join(folder, name), rule.kind, role,
                                    int(size) // 1024, float(mtime)))
        return hits


def matcher_for(settings) -> Optional[Matcher]:
    """설정의 규칙으로 - 규칙이 없으면 None (순회가 아무것도 안 본다)."""

    matcher = Matcher(rules_from(getattr(settings, "verify_rules", DEFAULT_RULES)))
    return matcher if matcher else None


@dataclass
class Run:
    """화면의 한 줄 - 폴더 하나의 검증 하나 (로그 · 결과 묶음)."""

    account_id: str
    kind: str
    folder: str
    latest: float                      # 그 폴더의 로그 · 결과 가운데 가장 새 시각
    logs: List[Tuple[str, int, float]]       # (경로, KB, 시각)
    results: List[Tuple[str, int, float]]


def group(rows: Iterable[tuple]) -> List[Run]:
    """`(계정, 경로, 종류, 역할, KB, 시각)` 줄들 -> 폴더 · 종류마다 한 줄, 새것부터."""

    runs: Dict[tuple, Run] = {}
    for account_id, path, kind, role, size_kb, mtime in rows:
        folder = os.path.dirname(path)
        key = (account_id, kind, folder)
        run = runs.get(key)
        if run is None:
            run = runs[key] = Run(account_id, kind, folder, 0.0, [], [])
        (run.logs if role == ROLE_LOG else run.results).append((path, int(size_kb), float(mtime)))
        run.latest = max(run.latest, float(mtime))
    for run in runs.values():
        run.logs.sort(key=lambda item: -item[2])
        run.results.sort(key=lambda item: -item[2])
    return sorted(runs.values(), key=lambda run: (-run.latest, run.folder, run.kind))


def read_tail(path: str, limit: int = TAIL_BYTES) -> Tuple[str, bool]:
    """결과 파일의 끝부분 `(글, 잘렸나)` - 사람이 화면에서 누를 때만 부른다 (읽기 전용).

    OSError 는 부르는 쪽이 받는다 (권한 없음 · 없어짐을 그대로 보인다)."""

    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        start = max(0, size - limit)
        handle.seek(start)
        data = handle.read(limit)
    text = data.decode("utf-8", errors="replace")
    if start:
        # 잘린 첫 줄은 버린다 - 줄 가운데부터 보이면 읽기 어렵다.
        text = text.split("\n", 1)[1] if "\n" in text else text
    return text, bool(start)
