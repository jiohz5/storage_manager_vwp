"""경로를 칸 폭에 맞춰 줄이기 - 글자 가운데가 아니라 **폴더 조각 단위**로 (Qt 없음).

2026-12-21 사용자 "결과 전반에 path 생략이 시인성이 좋게 되었는지 점검". 표는 경로를 글자 가운데에서
줄였다 (`Qt.ElideMiddle`). 그러면 줄임표가 조각 한가운데에 떨어져, 정작 어느 과제인지 말하는 조각이
사라졌다 - `users/kim/2026_Q4_crash_an…new/05_run_1215_case02/output/d3plot01` 에서 모델 이름
(`model_v14_frontal_offset_new`) 이 `…new` 가 됐고, 같은 모양의 줄이 잇따라 무엇이 다른지 읽히지 않았다.

이제 조각을 통째로 남기거나 통째로 뺀다 (빠진 자리는 `…` 하나). 남기는 차례:

1. 마지막 조각 (파일 · 폴더 이름) - 늘.
2. run 조각 (이름에 `_run_`, 가장 깊은 것) 과 그 위 조각 (과제 · 모델) - 이 도구에서 일의 단위.
3. 맨 앞 조각 (계정 바로 아래 - `users` · `archive`), 마지막 바로 위 조각, 둘째 조각 (대개 사람).
4. 나머지는 뒤에서부터.

넣어 봐서 칸을 넘는 조각은 건너뛰고 다음 것을 넣어 본다. 이름 하나도 칸보다 길면 부르는 쪽이 그
이름을 글자 단위로 줄인다.
"""

from __future__ import annotations

from typing import Callable, Iterable, List, NamedTuple, Optional, Set

from . import workflow

GAP = "…"

DIR = "dir"        # 보통 폴더 조각
RUN = "run"        # run 폴더 조각 (이름에 `_run_`)
LEAF = "leaf"      # 마지막 조각 - 굵게
SEP = "sep"        # `/`
ELIDED = "gap"     # 빠진 조각들 자리 `…`


class Piece(NamedTuple):
    text: str
    kind: str


def _order(dirs: List[str]) -> List[int]:
    """남길 차례 (`dirs` 의 번호)."""

    count = len(dirs)
    wanted: List[int] = []
    runs = [index for index, name in enumerate(dirs) if workflow.is_run_dir(name)]
    if runs:
        wanted += [runs[-1], runs[-1] - 1]
    wanted += [0, count - 1, 1]
    wanted += list(range(count - 1, -1, -1))
    seen: List[int] = []
    for index in wanted:
        if 0 <= index < count and index not in seen:
            seen.append(index)
    return seen


def pieces(dirs: List[str], kept: Iterable[int], leaf: str, absolute: bool = False) -> List[Piece]:
    kept = set(kept)
    out: List[Piece] = [Piece("/", SEP)] if absolute else []
    in_gap = False
    for index, name in enumerate(dirs):
        if index in kept:
            out += [Piece(name, RUN if workflow.is_run_dir(name) else DIR), Piece("/", SEP)]
            in_gap = False
        elif not in_gap:
            out += [Piece(GAP, ELIDED), Piece("/", SEP)]
            in_gap = True
    out.append(Piece(leaf, LEAF))
    return out


def width(parts: Iterable[Piece], measure: Callable[[str], float],
          strong: Optional[Callable[[str], float]] = None) -> float:
    strong = strong or measure
    return sum(strong(part.text) if part.kind == LEAF else measure(part.text) for part in parts)


def fit(path: str, room: float, measure: Callable[[str], float],
        strong: Optional[Callable[[str], float]] = None) -> List[Piece]:
    """`path` 를 `room` 폭에 맞춘 조각들. `measure` 는 보통 글꼴의 폭, `strong` 은 굵은 글꼴 (마지막 조각)."""

    text = path or ""
    if not text:
        return []
    absolute = text.startswith("/")
    body = text.strip("/")
    if "/" not in body:
        return ([Piece("/", SEP)] if absolute and body else []) + [Piece(body or text, LEAF)]
    parts = body.split("/")
    leaf, dirs = parts[-1], parts[:-1]
    everything = pieces(dirs, range(len(dirs)), leaf, absolute)
    if width(everything, measure, strong) <= room:
        return everything
    kept: Set[int] = set()
    for index in _order(dirs):
        trial = pieces(dirs, kept | {index}, leaf, absolute)
        if width(trial, measure, strong) <= room:
            kept.add(index)
    return pieces(dirs, kept, leaf, absolute)


def joined(parts: Iterable[Piece]) -> str:
    return "".join(part.text for part in parts)


def place_name(path: str) -> str:
    """한 줄 글에 쓸 짧은 이름 - 이름만으로는 같은 것이 여럿이라 (`d3plot01`) run 을 곁들인다.

    `…/05_run_1215_case02/output/d3plot01` -> `05_run_1215_case02 … d3plot01`, run 바로 아래면
    `05_run_1215_case02/d3plot01`, run 이 없으면 `위 폴더/이름`."""

    body = (path or "").rstrip("/")
    parts = [part for part in body.split("/") if part]
    if not parts:
        return path or ""
    name = parts[-1]
    above = parts[:-1]
    runs = [index for index, part in enumerate(above) if workflow.is_run_dir(part)]
    if runs:
        run_index = runs[-1]
        joiner = "/" if run_index == len(above) - 1 else " … "
        return f"{above[run_index]}{joiner}{name}"
    if above:
        return f"{above[-1]}/{name}"
    return name
