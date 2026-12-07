"""창에 계정 일부만 - `gui --accounts …` · `gui --userset 이름` (2026-12-07 사용자 요청).

여럿이 한 데이터 폴더를 보는데, 사람마다 맡은 계정만 보고 싶다. 띄울 때 계정을 주거나
(`--accounts proj_a,proj_b`, `*` `?` 로 여럿), 미리 정해 둔 세트의 이름을 준다
(`--userset cae`). `csh run.csh` 뒤에 그대로 붙이면 된다.

세트는 두 곳에서 찾는다 - 같은 이름이면 내 것이 먼저다.

    ~/.storage_manager_vwp/usersets.conf   나만 (데이터 폴더에 쓸 수 없어도 된다)
    <데이터 폴더>/usersets.conf            모두 같이 (관리자가 둔다)

한 줄에 세트 하나 `이름: 계정, 계정 …` (`#` 뒤는 설명). 계정은 화면의 이름 · 계정 id ·
경로로 부르고, `*` `?` 를 쓰면 여럿이 맞는다. `smvwp_cli.py usersets` 가 세트마다 어느
계정이 맞는지 보여 준다.

## 고른 창은 보기 전용이다

설정 파일을 고른 계정만으로 저장하면 나머지 계정이 지워진다. 창이 수집하면 홈 결과
파일(`view/home.json`)도 고른 계정만이 되어 남의 창이 그것을 버린다. 그래서 고른 창은
수집 · 스캔 · 설정 저장을 하지 않는다 (`save_config` 도 막는다). 결과 파일은 전체 계정의
지문으로 맞춰 보고(`AppConfig.all_accounts`) 고른 계정 것만 남겨 보인다 (`narrow_home`,
`narrow_status`) - 그래서 고른 창도 DB 를 열지 않고 빨리 뜬다."""

from __future__ import annotations

import dataclasses
import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from . import paths

USERSETS_FILE = "usersets.conf"
# 고를 수 있는 계정을 오류 글에 몇 개까지 보이나.
NAMES_SHOWN = 30


class ScopeError(Exception):
    """고른 계정이 없거나 세트를 모를 때 - 창을 띄우지 않고 까닭을 말한다."""


@dataclass
class Scope:
    label: str                                   # 세트 이름, 아니면 '계정 지정'
    accounts: list = field(default_factory=list)  # 고른 계정 (설정 순서)
    unknown: List[str] = field(default_factory=list)   # 맞는 계정이 없던 말


def userset_files(data_dir: Path, home: Optional[Path] = None) -> List[Path]:
    """찾는 차례 - 내 것, 그다음 데이터 폴더."""

    return [paths.pointer_dir(home) / USERSETS_FILE, Path(data_dir) / USERSETS_FILE]


def parse_usersets(text: str) -> Dict[str, List[str]]:
    """`이름: 계정, 계정` 줄들 -> `{이름: [계정 말, …]}`. `#` 뒤와 빈 줄은 건너뛴다."""

    found: Dict[str, List[str]] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        name, sep, rest = line.partition(":")
        if not sep:
            name, sep, rest = line.partition("=")
        name = name.strip()
        if not sep or not name:
            continue
        found.setdefault(name, []).extend(split_names([rest]))
    return found


def read_usersets(data_dir: Path, home: Optional[Path] = None) -> Dict[str, Tuple[List[str], Path]]:
    """`{세트 이름: (계정 말들, 적힌 파일)}` - 같은 이름이면 먼저 찾은 파일(내 것)."""

    sets: Dict[str, Tuple[List[str], Path]] = {}
    for path in userset_files(data_dir, home):
        try:
            text = path.read_text(encoding="utf-8")
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            continue   # 못 읽는 파일은 없는 셈 - 다른 곳의 세트는 쓴다
        for name, names in parse_usersets(text).items():
            sets.setdefault(name, (names, path))
    return sets


# 세트 이름 - 빈칸과 파일 꼴의 기호(: = # ,)는 안 된다 (`--userset 이름` 으로 부른다).
_SET_NAME = re.compile(r"^[^\s:=#,]+$")

# 계정관리 창이 저장할 때 맨 위에 쓰는 말 (그 밖의 주석은 남지 않는다).
USERSETS_HEADER = (
    "# 계정 세트 - csh run.csh --userset 이름 (그 계정들만 보기 전용으로)\n"
    "# 한 줄에 하나 - 이름: 계정, 계정   (이름 · 계정 id · 경로, * ? 로 여럿)\n"
    "# 계정관리 창의 '관리자 · 계정 세트' 에서 고친다. 손으로 고쳐도 되지만 창에서 저장하면 주석은\n"
    "# 이 머리말만 남는다.\n"
)


def valid_set_name(name: str) -> bool:
    return bool(_SET_NAME.match(name or ""))


def shared_file(data_dir: Path) -> Path:
    """모두 같이 쓰는 세트 파일 - 계정관리 창이 고치는 쪽 (내 홈의 것은 손으로)."""

    return Path(data_dir) / USERSETS_FILE


def read_shared(data_dir: Path) -> List[Tuple[str, List[str]]]:
    """모두 같이 쓰는 세트 - 적힌 차례대로. 없거나 못 읽으면 빈 목록."""

    try:
        text = shared_file(data_dir).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return []
    return list(parse_usersets(text).items())


def format_usersets(sets) -> str:
    """`[(이름, [계정 말])]` -> usersets.conf 글 (머리말 + 한 줄에 세트 하나)."""

    lines = [f"{name}: {', '.join(words)}" for name, words in sets if name and words]
    return USERSETS_HEADER + "".join(line + "\n" for line in lines)


def write_usersets(data_dir: Path, sets) -> Path:
    """모두 같이 쓰는 세트 파일을 통째로 다시 쓴다 (원자적으로 - 읽는 쪽이 반쯤 쓴 것을 안 본다)."""

    from . import atomic

    path = shared_file(data_dir)
    atomic.write_text(path, format_usersets(sets))
    return path


def split_names(values: Optional[Iterable[str]]) -> List[str]:
    """`["a,b", "c d"]` -> `["a", "b", "c", "d"]` - 쉼표 · 띄어쓰기 어느 쪽으로 나눠도."""

    out: List[str] = []
    for value in values or ():
        out.extend(part for part in re.split(r"[\s,]+", value or "") if part)
    return out


def _matches(account, word: str) -> bool:
    names = (account.name, account.account_id, account.path.rstrip("/"))
    lowered = word.lower()
    if any(ch in word for ch in "*?["):
        return any(fnmatch.fnmatchcase(value.lower(), lowered) for value in names if value)
    return any(value and value.lower() == lowered for value in names) or (
        word.rstrip("/") == account.path.rstrip("/"))


def pick(accounts: Sequence, words: Sequence[str]) -> Tuple[list, List[str]]:
    """`(고른 계정 - 설정 순서, 아무것도 안 맞은 말)`."""

    chosen = set()
    unknown = []
    for word in words:
        hits = [account.account_id for account in accounts if _matches(account, word)]
        if not hits:
            unknown.append(word)
        chosen.update(hits)
    return [account for account in accounts if account.account_id in chosen], unknown


def choose(config, data_dir: Path, names: Optional[Sequence[str]] = None,
           userset: Optional[str] = None, home: Optional[Path] = None) -> Optional[Scope]:
    """인자로 고른 계정. 아무것도 안 줬으면 None (모든 계정).

    세트를 모르거나 맞는 계정이 하나도 없으면 `ScopeError` - 빈 창을 띄우는 것보다 낫다."""

    words = split_names(names)
    label = ""
    if userset:
        sets = read_usersets(data_dir, home)
        if userset not in sets:
            known = ", ".join(sorted(sets)) or "(없음)"
            where = " · ".join(str(path) for path in userset_files(data_dir, home))
            raise ScopeError(f"계정 세트 '{userset}' 를 찾지 못했습니다.\n"
                             f"있는 세트: {known}\n찾은 곳: {where}")
        words = sets[userset][0] + words
        label = userset
    if not words:
        if userset:
            raise ScopeError(f"계정 세트 '{userset}' 에 계정이 적혀 있지 않습니다.")
        return None
    chosen, unknown = pick(config.accounts, words)
    if not chosen:
        shown = ", ".join(account.name for account in config.accounts[:NAMES_SHOWN])
        more = f" 외 {len(config.accounts) - NAMES_SHOWN}개" if len(config.accounts) > NAMES_SHOWN else ""
        raise ScopeError(f"고른 말에 맞는 계정이 없습니다: {', '.join(unknown)}\n"
                         f"계정: {shown}{more}")
    return Scope(label=label or "계정 지정", accounts=chosen, unknown=unknown)


def narrow(config, scope: Scope):
    """고른 계정만 든 설정 - 전체 계정은 결과 파일 지문을 맞추려고 따로 쥔다."""

    return dataclasses.replace(config, accounts=list(scope.accounts),
                               all_accounts=list(config.accounts), scope_label=scope.label)


def is_narrowed(config) -> bool:
    return getattr(config, "all_accounts", None) is not None


def _ids(config) -> set:
    return {account.account_id for account in config.accounts}


def _about(action, ids: set, names: set) -> bool:
    """오늘 할 일 한 줄이 고른 계정 것인가 - 같은 스토리지를 쓰는 줄은 그 중 하나라도."""

    if action.account_id:
        if action.account_id in ids:
            return True
    elif action.account in names:
        return True
    return any(len(member) > 1 and member[1] in ids for member in (action.shared or ()))


def narrow_home(data, config):
    """전체 계정의 홈 한 장에서 고른 계정 것만 (`dashboard.DashboardData`)."""

    if data is None or not is_narrowed(config):
        return data
    ids = _ids(config)
    names = {account.name for account in config.accounts}
    plan = getattr(data, "plan", None)
    if plan is not None:
        plan = dataclasses.replace(
            plan,
            actions=[item for item in plan.actions if _about(item, ids, names)],
            accounts_without_scan=[name for name in plan.accounts_without_scan if name in names],
        )
    return dataclasses.replace(
        data,
        samples={key: value for key, value in (data.samples or {}).items() if key in ids},
        forecasts={key: value for key, value in (data.forecasts or {}).items() if key in ids},
        trends={key: value for key, value in (data.trends or {}).items() if key in ids},
        plan=plan,
    )


def narrow_status(snapshot, config):
    """전체 계정의 상세 스캔 상태에서 고른 계정 것만 (`scan_status.StatusSnapshot`)."""

    if snapshot is None or not is_narrowed(config):
        return snapshot
    ids = _ids(config)
    return dataclasses.replace(
        snapshot, accounts=[entry for entry in snapshot.accounts if entry.account_id in ids])


def listing(config, data_dir: Path, home: Optional[Path] = None) -> List[str]:
    """`smvwp_cli.py usersets` 의 줄들 - 세트마다 맞는 계정, 안 맞은 말."""

    sets = read_usersets(data_dir, home)
    lines = ["계정 세트를 찾는 곳 (같은 이름이면 앞의 것):"]
    lines += [f"  {path}{'' if path.exists() else '  (없음)'}" for path in userset_files(data_dir, home)]
    if not sets:
        lines += ["", "세트가 없습니다. 위 파일 하나에 한 줄씩 적으세요:",
                  "  cae: proj_a, proj_b, cae_*      # 이름: 계정 이름 · id · 경로, * ? 로 여럿",
                  "띄우기: csh run.csh --userset cae   (또는 --accounts proj_a,proj_b)"]
        return lines
    for name in sorted(sets):
        words, path = sets[name]
        chosen, unknown = pick(config.accounts, words)
        lines.append("")
        lines.append(f"[{name}] 계정 {len(chosen)}개 - {path}")
        lines.append("  " + (", ".join(account.name for account in chosen) or "(맞는 계정 없음)"))
        if unknown:
            lines.append("  맞는 계정 없음: " + ", ".join(unknown))
    lines += ["", "띄우기: csh run.csh --userset <이름>   (보기 전용으로 뜹니다)"]
    return lines
