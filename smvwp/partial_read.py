"""'일부만 읽음' 의 자세한 내용 - 어디를 왜 못 읽었나.

스캔은 읽지 못하는 하위 항목(권한 없는 폴더 등)을 만나면 그것만 빼고 나머지를 잰다 -
값은 남지만 실제보다 작다. 예전에는 그 경로에 "읽지 못한 항목 N개" 만 남겨, 화면은
"일부만 읽음 1곳" 밖에 말하지 못했다. 어느 하위 항목을 왜 못 읽었는지 모르면 권한을
요청할지, 대상에서 뺄지, 저절로 풀리기를 기다릴지 정할 수 없다.

체크포인트의 `error_message` 에 남기는 모양 (`walker_message`)::

    읽지 못한 항목 7개 (권한 없음 5 · 입출력 오류 2)    <- 사람이 읽는 첫 줄 (예전과 같음)
    # denied<TAB>5                                       <- 사유별 수
    # io<TAB>2
    % dir<TAB>3                                           <- 종류별 수 (2026-12-16)
    % file<TAB>4
    -d /a/b/secret<TAB>denied                             <- 보기 몇 개 (경로, 사유) - 들어가지 못한 폴더
    -f /a/b/x.dat<TAB>io                                  <-                      정보를 못 읽은 파일

보기 줄의 `-d` · `-f` 는 2026-12-16 부터다. 그 전 것은 `- ` 라 종류를 모른다. 옛 판 창은 `-d` · `-f`
줄을 건너뛴다 (보기만 안 보이고 수 · 사유는 그대로).

`du` 로 잰 것은 du 가 stderr 에 남긴 줄 (`du: cannot read directory '/a/b': Permission
denied`) 을 그대로 둔다. `describe` 가 둘 다, 그리고 보기 줄이 없는 예전 것도 푼다.
"""

from __future__ import annotations

import errno
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import i18n

# 경로마다 남기는 보기 수. 사유별 수는 전부 센다 - 보기는 "어디쯤인가" 만 알려 주면 된다.
SAMPLES = 5

DENIED = "denied"      # 권한 없음 - 주인에게 읽기 권한을 받거나 대상에서 뺀다
STALE = "stale"        # NFS 핸들이 끊김 - 대개 다음 스캔에서 풀린다
IO = "io"              # 입출력 오류 - 저장 장치 쪽 문제일 수 있다
GONE = "gone"          # 재는 사이 없어짐 (시작 경로 자체)
LONG = "long"          # 이름이 너무 김
OTHER = "other"
REASONS = (DENIED, STALE, IO, GONE, LONG, OTHER)

# 못 읽은 것의 종류 - 들어가지 못한 폴더(그 아래 전부를 잃음) · 정보를 못 읽은 파일 (그 파일 하나).
# 모르면 "" (이 판 전에 잰 것, du 의 'cannot access').
KIND_DIR = "dir"
KIND_FILE = "file"
KINDS = (KIND_DIR, KIND_FILE)

_ERRNO = {
    errno.EACCES: DENIED,
    errno.EPERM: DENIED,
    errno.ESTALE: STALE,
    errno.EIO: IO,
    errno.ENOENT: GONE,
    errno.ENOTDIR: GONE,
    errno.ENAMETOOLONG: LONG,
}
# 첫 줄에 쓰는 이름 - 데이터 폴더에 남는 글이라 한국어로 고정한다 (화면은 i18n 으로).
_HEAD_NAMES = {
    DENIED: "권한 없음", STALE: "NFS 핸들 끊김", IO: "입출력 오류",
    GONE: "없어짐", LONG: "이름이 너무 김", OTHER: "기타",
}
# du 가 남기는 사유 글 (C 로캘과 한국어 로캘) -> 사유.
_DU_REASONS = (
    (("permission denied", "허가 거부", "권한이 없"), DENIED),
    (("stale file handle", "오래된 파일 핸들", "stale nfs"), STALE),
    (("input/output error", "입력/출력 오류"), IO),
    (("no such file", "그런 파일이나 디렉터리가 없습니다"), GONE),
    (("file name too long", "파일 이름이 너무 깁니다"), LONG),
)
_COUNT = re.compile(r"읽지 못한 항목 (\d+)개")
# du 가 폴더를 열지 못했을 때 (C 로캘 · 한국어 로캘)
_DU_DIR = ("cannot read directory", "디렉토리를 읽을 수 없", "디렉터리를 읽을 수 없")
# `du: cannot read directory '/a/b': Permission denied` - 따옴표는 로캘에 따라 '' 또는 ‘’.
_DU_LINE = re.compile(r"^du: .*?[‘'\"](?P<path>.+?)[’'\"]\s*(?:[^:]*)?:\s*(?P<why>[^:]+?)\s*$")


def reason_of(exc: BaseException) -> str:
    """`OSError` 를 사유 열쇠로."""

    return _ERRNO.get(getattr(exc, "errno", None), OTHER)


def reason_of_text(text: str) -> str:
    lowered = (text or "").lower()
    for needles, reason in _DU_REASONS:
        if any(needle in lowered for needle in needles):
            return reason
    return OTHER


def _ranked(reasons: Dict[str, int]) -> List[Tuple[str, int]]:
    return sorted(((key, count) for key, count in reasons.items() if count),
                  key=lambda item: (-item[1], REASONS.index(item[0])
                                    if item[0] in REASONS else len(REASONS)))


def walker_message(count: int, reasons: Dict[str, int],
                   samples: Sequence[tuple], kinds: Optional[Dict[str, int]] = None) -> Optional[str]:
    """순회가 못 읽은 것을 체크포인트에 남길 글로 (없으면 None).

    보기는 `(경로, 사유)` 또는 `(경로, 사유, 종류)` - 종류는 `KIND_DIR` · `KIND_FILE` (모르면 "")."""

    if not count:
        return None
    ranked = _ranked(reasons)
    head = f"읽지 못한 항목 {count}개"
    if ranked:
        head += " (" + " · ".join(f"{_HEAD_NAMES.get(key, key)} {n}" for key, n in ranked) + ")"
    lines = [head]
    lines += [f"# {key}\t{n}" for key, n in ranked]
    lines += [f"% {key}\t{n}" for key, n in sorted((kinds or {}).items()) if key in KINDS and n]
    for sample in sorted(samples)[:SAMPLES]:
        path, reason = sample[0], sample[1]
        kind = sample[2] if len(sample) > 2 else ""
        mark = {KIND_DIR: "-d", KIND_FILE: "-f"}.get(kind, "-")
        lines.append(f"{mark} {path}\t{reason}")
    return "\n".join(lines)


@dataclass
class Partial:
    """덜 센 경로 하나 - 못 읽은 항목 수, 사유별 수, 보기."""

    path: str
    count: Optional[int] = None                                  # 모르면 None
    reasons: List[Tuple[str, int]] = field(default_factory=list)  # 많은 것부터
    samples: List[Tuple[str, str]] = field(default_factory=list)  # (경로, 사유)
    sample_kinds: List[str] = field(default_factory=list)        # 보기마다 종류 (`KIND_*`, 모르면 "")
    kinds: Dict[str, int] = field(default_factory=dict)          # 종류별 수 (모르면 비어 있다)

    def kind_of(self, index: int) -> str:
        return self.sample_kinds[index] if index < len(self.sample_kinds) else ""

    @property
    def known(self) -> bool:
        """사유나 보기를 아나 - 이 판 전에 잰 것은 수만 있다."""

        return bool(self.reasons or self.samples)


def describe(path: str, message: Optional[str]) -> Partial:
    """체크포인트의 `error_message` 를 풀어 `Partial` 로."""

    lines = (message or "").splitlines()
    found = _COUNT.search(lines[0]) if lines else None
    if found:
        reasons: Dict[str, int] = {}
        kinds: Dict[str, int] = {}
        samples: List[Tuple[str, str]] = []
        sample_kinds: List[str] = []
        for line in lines[1:]:
            if line.startswith("# ") and "\t" in line:
                key, _, number = line[2:].partition("\t")
                if number.strip().isdigit():
                    reasons[key.strip()] = int(number)
            elif line.startswith("% ") and "\t" in line:
                key, _, number = line[2:].partition("\t")
                if number.strip().isdigit() and key.strip() in KINDS:
                    kinds[key.strip()] = int(number)
            elif line.startswith(("-d ", "-f ", "- ")) and "\t" in line:
                kind = {"-d ": KIND_DIR, "-f ": KIND_FILE}.get(line[:3], "")
                body = line[3:] if kind else line[2:]
                sample, _, reason = body.rpartition("\t")
                samples.append((sample, reason.strip() or OTHER))
                sample_kinds.append(kind)
        return Partial(path, int(found.group(1)), _ranked(reasons), samples, sample_kinds, kinds)

    # du 의 stderr - 줄마다 못 읽은 것 하나. 'cannot read directory' 는 들어가지 못한 폴더다.
    counted: Counter = Counter()
    kind_counted: Counter = Counter()
    samples = []
    sample_kinds = []
    for line in lines:
        match = _DU_LINE.match(line.strip())
        if not match:
            continue
        reason = reason_of_text(match.group("why"))
        kind = KIND_DIR if any(needle in line.lower() for needle in _DU_DIR) else ""
        counted[reason] += 1
        if kind:
            kind_counted[kind] += 1
        if len(samples) < SAMPLES:
            samples.append((match.group("path"), reason))
            sample_kinds.append(kind)
    if counted:
        return Partial(path, sum(counted.values()), _ranked(dict(counted)), samples, sample_kinds,
                       dict(kind_counted))
    return Partial(path)


def describe_all(details: Iterable[Tuple[str, Optional[str]]]) -> List[Partial]:
    # `(경로, 글[, 읽은 KB])` - 세 칸이어도 앞의 둘만 본다.
    return [describe(item[0], item[1]) for item in details]


def reason_name(key: str) -> str:
    return i18n.t(f"partial.reason.{key}") if key in REASONS else key


def totals(parts: Iterable[Partial]) -> List[Tuple[str, int]]:
    """경로들을 합친 사유별 수, 많은 것부터."""

    counted: Counter = Counter()
    for part in parts:
        for key, count in part.reasons:
            counted[key] += count
    return _ranked(dict(counted))


def reasons_text(reasons: Sequence[Tuple[str, int]], limit: int = 2) -> str:
    """`권한 없음 5 · 입출력 오류 2` - 화면 알약 옆에 붙는 짧은 글 (모르면 빈 글)."""

    return " · ".join(
        i18n.t("partial.reason_count", reason=reason_name(key), count=f"{count:,}")
        for key, count in list(reasons)[:limit]
    )


def _relative(path: str, base: Optional[str]) -> str:
    if base:
        base = base.rstrip("/\\")
        if path == base:
            return "."
        for sep in ("/", "\\"):
            if path.startswith(base + sep):
                return path[len(base) + 1:]
    return path


def tooltip(parts: Sequence[Partial], base: Optional[str] = None, limit: int = 8) -> str:
    """덜 센 경로마다 몇 개를 왜 못 읽었나, 보기 경로, 그리고 사유별로 할 일."""

    lines = [i18n.t("partial.tip.head", count=len(parts))]
    for part in list(parts)[:limit]:
        where = _relative(part.path, base)
        if part.count is None:
            lines.append(i18n.t("partial.tip.path_unknown", path=where))
        else:
            why = reasons_text(part.reasons, limit=len(REASONS))
            lines.append(i18n.t("partial.tip.path", path=where, count=f"{part.count:,}")
                         + (f" ({why})" if why else ""))
        for sample, reason in part.samples[:3]:
            lines.append(i18n.t("partial.tip.sample", path=_relative(sample, part.path),
                                reason=reason_name(reason)))
    if len(parts) > limit:
        lines.append(i18n.t("partial.tip.more", count=len(parts) - limit))
    seen = {key for part in parts for key, _count in part.reasons}
    if parts and not any(part.known for part in parts):
        lines.append(i18n.t("partial.tip.old"))
    for key in REASONS:
        if key in seen:
            lines.append(i18n.t(f"partial.do.{key}"))
    return "\n".join(lines)
