"""프로젝트 계정이 건강한가 - 백업이 된 과제와 안 된 과제를 가른다 (Qt 없음).

## 무엇을 보는가

의뢰서 작업은 이 모양으로 남는다 (`workflow` 참고):

    <과제명>/LAYOUT/<NN_run_MMDD>/{BACKUP, CROSSCHECK, SIGNOFF, ...}

과제가 끝나면 `BACKUP` 아래 내용이 백업 계정으로 넘어간다. 그러면 프로젝트
계정 쪽은 정리할 수 있게 된다.

여기서 하는 일은 그 대조다. run 디렉터리마다 **연결된 백업 계정에 대응하는
것이 있는가**를 보고, 세 갈래로 가른다.

- 백업이 확인됨 - 프로젝트 쪽을 정리하면 자리가 빈다.
- 백업이 안 보임 - **이쪽이 더 급하다.** 지금 사라지면 복구할 곳이 없다.
- 아직 백업 단계 전 - `BACKUP` 디렉터리가 아직 없다. 정상이다.

## "지워도 된다"고 말하지 않는다

이것이 이 파일에서 가장 중요한 선이다. 우리가 대조하는 것은 **이름과 크기**지
내용이 아니다. 같은 이름의 디렉터리가 비슷한 크기로 백업 계정에 있다는 것은
강한 정황이지만 증거는 아니다.

"지워도 됩니다"라고 말했다가 그것이 틀리면, 이 도구가 만들 수 있는 가장 나쁜
사고가 된다. 그래서 상태 이름을 `backed_up`(백업이 확인됨)으로 두고, 화면과
보고서도 **정리 후보**까지만 말한다. 지우는 것은 언제나 사람이 확인하고 하는
일이다 (이 프로그램은 어떤 경우에도 파일을 지우지 않는다).

## 다시 뒤지지 않는다

야간 스캔이 이미 두 계정의 디렉터리 경로와 크기를 `baseline_results` 에 넣어
두었다. 대조는 그 기록끼리 한다 - 파일시스템에 추가 부하가 0 이다.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Sequence, Set

logger = logging.getLogger(__name__)

from . import workflow

# 백업 쪽이 프로젝트 쪽의 이 비율 이상이면 "확인됨"으로 본다.
#
# 똑같기를 요구하지 않는 이유: 복사 시점이 달라 몇 파일이 더 붙거나, 블록
# 단위 반올림으로 몇 KB 가 어긋나는 일이 흔하다. 그 정도로 "백업이 덜 됐다"고
# 하면 경고가 매일 떠서 아무도 안 보게 된다.
BACKED_UP_RATIO = 0.95

# 상태값.
NO_LINK = "no_link"              # 연결된 백업 계정이 없다 - 판정할 수 없다
NO_BACKUP_DIR = "no_backup_dir"  # 아직 BACKUP 단계 전 (정상)
# run 아래가 기록에 하나도 없다 - BACKUP 이 없는지 못 본 것인지 모른다 (예전 스캔·du 엔진
# 에서 깊이 3 의 run 이 늘 이랬다). 'BACKUP 전' 이라고 하면 백업된 과제가 할 것 없음으로 읽힌다.
UNSEEN = "unseen"
MISSING = "missing"              # BACKUP 은 있는데 백업 계정에서 못 찾았다
PARTIAL = "partial"              # 찾았는데 크기가 많이 모자란다
BACKED_UP = "backed_up"          # 확인됨 - 정리 후보

# 사람이 먼저 봐야 하는 순서. 위험한 것이 위다.
STATUS_ORDER = (MISSING, PARTIAL, BACKED_UP, UNSEEN, NO_BACKUP_DIR, NO_LINK)

# 위험으로 볼 상태들.
RISKY = (MISSING, PARTIAL)

# 무엇을 열쇠로 맞췄는가.
#
# 백업 계정에 그대로 남는 이름은 **`BACKUP` 아래 항목들**이다. 그것으로 맞추면
# 항목 단위로 "이건 갔고 이건 안 갔다"까지 말할 수 있다.
MATCH_ITEMS = "items"
# 그 항목들은 계정 루트 기준 깊이 5다 (`과제명/LAYOUT/run/BACKUP/항목`) - 기본 깊이(3)
# 아래다. 순회 엔진은 run 바로 아래와 `run/BACKUP` 바로 아래를 깊이와 무관하게 남긴다
# (`walker._keeps_for_backup_match`). 그래도 없으면(du 엔진, 예전 스캔) run 디렉터리
# 이름으로 성기게 맞춘다 - 판정은 되지만 항목 단위로는 말할 수 없다.
MATCH_RUN_NAME = "run"

# 역할을 정하지 않은 계정을 이름으로 백업 쪽으로 보는 말 (`looks_like_backup`).
# 이름·폴더 이름을 영숫자 아닌 것으로 끊은 낱말이 이것이면 (뒤에 s·숫자는 붙어도 된다).
# 'baker'·'feedback'·'archer' 가 걸리지 않게 낱말 전체로 본다.
_BACKUP_WORD = re.compile(r"(backup|bkup|bak|archive)s?\d*")


@dataclass
class RunHealth:
    """과제 실행 디렉터리 하나의 건강 상태."""

    account_id: str
    account_name: str
    run_path: str
    label: str                      # `과제명 / 01_run_0908`
    run_size_kb: int = 0
    # 프로젝트 계정 안의 BACKUP 디렉터리 크기. 없으면 None.
    backup_size_kb: Optional[int] = None
    # 백업 계정에서 찾은 대응 경로와 그 크기.
    mirror_path: str = ""
    mirror_size_kb: Optional[int] = None
    status: str = NO_LINK
    match_by: str = ""
    # 백업 계정에서 못 찾은 항목 이름들. 이것이 있으면 "무엇이 안 갔는지"까지
    # 말할 수 있다 - 사람이 바로 손댈 수 있는 형태다.
    missing_items: List[str] = field(default_factory=list)
    # 대응을 찾은 백업 쪽 계정 (못 찾았으면 빈 값).
    mirror_account_id: str = ""
    # 연결해 둔 백업 계정이 아니라 백업 쪽으로 보이는 계정들 전체에서 찾았는가
    # (`link_plan`). 화면이 '연결 없이 찾음' 을 밝힌다.
    auto_link: bool = False

    @property
    def risky(self) -> bool:
        return self.status in RISKY

    @property
    def reclaimable_kb(self) -> int:
        """정리하면 빌 양.

        **백업이 확인된 것만** 센다. 확인 안 된 것을 더하면 "이만큼 비울 수
        있다"는 숫자가 실제보다 커지고, 그 숫자를 보고 계획을 세운다."""

        if self.status != BACKED_UP:
            return 0
        return self.backup_size_kb or 0

    @property
    def coarse(self) -> bool:
        """성긴 판정인가 - `BACKUP` 아래 항목이 기록에 없어서.

        화면이 이 사실을 밝혀야 한다. 성긴 판정을 정밀한 것처럼 내놓으면
        "확인됨"이 실제보다 강하게 읽힌다. 순회 엔진은 다음 스캔부터 정밀하다
        (du 엔진이면 `detail_scan_max_depth` 를 run 깊이 + 2 로)."""

        return self.match_by == MATCH_RUN_NAME and self.backup_size_kb is not None

    @property
    def coverage(self) -> Optional[float]:
        """백업 쪽이 프로젝트 쪽의 몇 배인가. 잴 수 없으면 None."""

        if not self.backup_size_kb or self.mirror_size_kb is None:
            return None
        return self.mirror_size_kb / self.backup_size_kb


def _index_by_name(paths: Sequence[str]) -> Dict[str, List[str]]:
    """백업 계정의 경로를 **마지막 성분 이름**으로 묶는다.

    상대 경로를 그대로 맞추지 않는 이유: 백업 계정의 층 구조가 프로젝트 계정과
    같다는 보장이 없다. 현장마다 다르고, 규칙으로 못 박으면 구조가 조금만
    달라도 전부 '백업 안 됨'으로 뒤집힌다.

    run 디렉터리 이름(`01_run_0908`)은 날짜가 들어가 충분히 구별되므로 이것을
    열쇠로 쓴다."""

    index: Dict[str, List[str]] = {}
    for path in paths:
        name = workflow.basename(path)
        if not name:
            continue
        index.setdefault(name, []).append(workflow.normalize(path))
    return index


def _children(project_sizes: Dict[str, int]) -> Dict[str, Dict[str, int]]:
    """폴더마다 **바로 아래** 항목들 `{폴더: {이름: KB}}` - 계정을 한 번만 훑는다.

    예전에는 run 마다 계정 경로 전부를 훑어 `BACKUP` 아래를 골랐다 (run 수 x 경로 수). run 이
    수천, 경로가 수십만이면 수억 번이고, 창의 작업 스레드가 그동안 GIL 을 쥐어 화면이 멈췄다
    (2026-12-10 실기 멈춤 코드 - 화면은 `addWidget`, 다른 스레드는 `workflow.normalize`)."""

    children: Dict[str, Dict[str, int]] = {}
    for path, size_kb in project_sizes.items():
        parent, _, name = workflow.normalize(path).rpartition("/")
        if name and parent:
            children.setdefault(parent, {})[name] = size_kb
    return children


def _backup_items(project_sizes: Dict[str, int], backup_dir: str,
                  children: Optional[Dict[str, Dict[str, int]]] = None) -> Dict[str, int]:
    """`BACKUP` **바로 아래** 항목들 `{이름: KB}`.

    백업 계정에 그대로 남는 것이 이 이름들이다. 한 단계만 본다 - 더 내려가면
    백업 계정 쪽 구조와 맞물리지 않는다. `children` (`_children`) 을 주면 훑지 않고 찾는다."""

    if children is None:
        children = _children(project_sizes)
    return dict(children.get(workflow.normalize(backup_dir), {}))


def _pick_mirror(candidates: Sequence[str], near) -> str:
    """같은 이름이 여럿이면 **이쪽 경로와 폴더 이름이 가장 많이 겹치는 것**을 고른다.

    run 디렉터리 이름은 과제마다 다시 쓰일 수 있다(`01_run_0908` 이 두 과제에
    있을 수 있다). 과제명까지 맞으면 훨씬 확실하다. 그런데 run 이 나오는 깊이가
    계정마다 달라 '계정 루트 바로 아래 = 과제명' 이 아닐 수 있다 - 그래서 한 성분이
    아니라 이쪽 run 까지의 폴더 이름 전부(`near`)와 겹치는 수로 고른다. 같으면 앞의 것.
    (예전처럼 과제명 문자열 하나를 주어도 된다.)"""

    if not candidates:
        return ""
    if isinstance(near, str):
        near = [near] if near else []
    wanted = set(near)
    if not wanted:
        return candidates[0]
    best, best_score = candidates[0], -1
    for path in candidates:
        score = len(wanted.intersection(path.split("/")))
        if score > best_score:
            best, best_score = path, score
    return best


def check_account(
    account_id: str,
    account_name: str,
    account_path: str,
    project_sizes: Dict[str, int],
    backup_sizes: Optional[Dict[str, int]],
    mirror_index: Optional[Dict[str, List[str]]] = None,
) -> List[RunHealth]:
    """프로젝트 계정 하나를 대조한다.

    - `project_sizes` - 이 계정의 `{경로: KB}` (야간 스캔이 남긴 것).
    - `backup_sizes` - 연결된 백업 계정의 같은 것. **None 이면 연결이 없다**는
      뜻이고, 빈 사전이면 연결은 있는데 아직 스캔된 것이 없다는 뜻이다.
      둘은 다른 이야기라 갈라서 받는다.
    - `mirror_index` - `backup_sizes` 의 `_index_by_name`. 같은 백업 쪽을 여러 프로젝트가
      볼 때 한 번 만든 것을 넘긴다 (`_backup_side`). 없으면 여기서 만든다.
    """

    results: List[RunHealth] = []
    if mirror_index is None:
        mirror_index = _index_by_name(list(backup_sizes)) if backup_sizes else {}
    # 자식 줄이 하나라도 기록된 폴더들 - run 아래를 봤는지 (없으면 BACKUP 이 없다고 말할
    # 수 없다). 경로마다 run 을 훑지 않게 한 번에 모은다.
    has_inside = {workflow.normalize(path).rsplit("/", 1)[0] for path in project_sizes}
    children = _children(project_sizes)

    for path, size_kb in project_sizes.items():
        if not workflow.is_run_path(path):
            continue
        item = RunHealth(
            account_id=account_id,
            account_name=account_name,
            run_path=workflow.normalize(path),
            label=workflow.display_label(path, account_path),
            run_size_kb=size_kb,
        )

        backup_dir = workflow.backup_dir_for(path)
        item.backup_size_kb = project_sizes.get(backup_dir)

        if backup_sizes is None:
            item.status = NO_LINK
        elif item.backup_size_kb is None and workflow.normalize(path) not in has_inside:
            item.status = UNSEEN
        elif item.backup_size_kb is None:
            # 아직 BACKUP 을 만들지 않았다. 진행 중인 과제의 정상 상태다.
            item.status = NO_BACKUP_DIR
        else:
            # 이쪽 run 까지의 폴더 이름들 (과제명이 그중 어딘가에 있다).
            task = workflow.relative_parts(path, account_path)[:-1]
            items = _backup_items(project_sizes, backup_dir, children)
            if items:
                _match_items(item, items, mirror_index, backup_sizes, task)
            else:
                _match_run_name(item, path, mirror_index, backup_sizes, task)
        results.append(item)

    results.sort(key=_sort_key)
    return results


def _match_items(item, items, mirror_index, backup_sizes, task) -> None:
    """`BACKUP` 아래 항목 이름으로 맞춘다 (정밀).

    항목마다 따로 찾으므로 **무엇이 안 갔는지**까지 남길 수 있다."""

    item.match_by = MATCH_ITEMS
    matched_kb = 0
    for name in sorted(items):
        found = _pick_mirror(mirror_index.get(name, []), task)
        if not found:
            item.missing_items.append(name)
            continue
        if not item.mirror_path:
            item.mirror_path = found
        matched_kb += backup_sizes.get(found, 0)

    item.mirror_size_kb = matched_kb
    if len(item.missing_items) == len(items):
        # 하나도 못 찾았다. 크기를 따질 것도 없다.
        item.status = MISSING
        return
    covered = item.coverage
    if covered is not None and covered >= BACKED_UP_RATIO and not item.missing_items:
        item.status = BACKED_UP
    else:
        # 일부만 갔거나 크기가 모자란다. 둘 다 "다 됐다"고 하면 안 되는 경우다.
        item.status = PARTIAL


def _match_run_name(item, path, mirror_index, backup_sizes, task) -> None:
    """run 디렉터리 이름으로 맞춘다 (성김).

    `BACKUP` 아래가 기록에 없을 때의 차선책이다 - 깊이 제한 때문에 그런 것이지
    백업이 없어서가 아니므로, 여기서 바로 '없음'이라고 하면 안 된다."""

    item.match_by = MATCH_RUN_NAME
    name = workflow.basename(path)
    item.mirror_path = _pick_mirror(mirror_index.get(name, []), task)
    if not item.mirror_path:
        item.status = MISSING
        return
    item.mirror_size_kb = backup_sizes.get(item.mirror_path, 0)
    covered = item.coverage
    if covered is not None and covered >= BACKED_UP_RATIO:
        item.status = BACKED_UP
    else:
        item.status = PARTIAL


def looks_like_backup(account) -> bool:
    """백업 쪽 계정으로 보이나 - 역할이 '백업' 이거나, 역할이 없고 이름이 그렇다.

    실기는 역할을 정해 두지 않는다 (기본값 '미정'). 그래도 계정 이름은 대개
    `pd_backup`·`cae_bak` 처럼 스스로 말한다. 역할을 정했으면 그것이 이긴다."""

    # 역할 칸이 없는 계정 모양(화면 · 시험의 간이 계정)은 이름으로만 본다.
    if getattr(account, "kind_is_backup", False):
        return True
    if getattr(account, "kind_is_project", False):
        return False
    for text in (getattr(account, "name", ""), workflow.basename(getattr(account, "path", "") or "")):
        for word in re.split(r"[^0-9a-z]+", (text or "").lower()):
            if word and _BACKUP_WORD.fullmatch(word):
                return True
    return False


@dataclass
class LinkPlan:
    """대조할 계정 하나와, 그 대응을 찾을 백업 쪽 계정들."""

    account: object
    backup_ids: List[str]
    auto: bool = False      # 연결이 아니라 백업 쪽으로 보이는 계정 전체에서 찾는다


def link_plan(config) -> List[LinkPlan]:
    """켜진 계정 중 대조할 것과 어디서 찾을지 - **백업 계정을 연결해 둔 계정만**, 그 백업 계정에서.

    예전에는 연결이 없으면 백업 쪽으로 보이는 켜진 계정 전부(`looks_like_backup`)에서 저절로 찾았고
    (2026-12-04, `auto`), 백업이 있는 프로젝트는 '연결 없음' 으로 남겼다. 2026-12-18 사용자 "백업 계정과
    매칭 안 된 계정은 별도의 백업 계정을 쓰는 것이 아니니 '무엇부터 할까' 등에서 관련 표현도 제거" -
    연결이 없는 계정은 대조하지 않는다. 그러면 '백업 먼저' · '백업 확인' · run 표의 백업 칸 · 홈의 백업
    줄 어디에도 그 계정의 백업 말이 나오지 않는다 (남겨 둔 옛 결과도 대조할 계정만 읽으니 함께 빠진다).
    백업 쪽 계정(누군가의 연결 대상)은 대조하지 않는다 - 거기에도 run 사본이 있어 같은 과제가 두 번 나온다."""

    from . import config as config_module

    accounts = config_module.enabled_accounts(config)
    targets = {account.backup_account_id for account in accounts if account.backup_account_id}
    return [LinkPlan(account, [account.backup_account_id]) for account in accounts
            if account.backup_account_id and account.account_id not in targets]


def backup_item_names(sizes: Dict[str, int]) -> Set[str]:
    """`<run>/BACKUP/` 바로 아래 항목 이름들 - 백업 쪽에서 찾을 이름."""

    names: Set[str] = set()
    for path in sizes:
        parent, _, name = workflow.normalize(path).rpartition("/")
        if not name or workflow.basename(parent) != workflow.backup_dir_name():
            continue
        if workflow.is_run_path(parent.rpartition("/")[0]):
            names.add(name)
    return names


def watch_names(conn, account_id: str) -> Set[str]:
    """이 계정을 스캔할 때 깊이와 무관하게 남길 폴더 이름 (`save_results` 가 남긴 것).

    백업 쪽 계정만 줄이 있다. 프로젝트의 `run/BACKUP` 아래 이름이라, 백업 계정이
    `연도/팀/과제/<항목>` 처럼 run 없이 깊이 4 이상에 두어도 대조가 찾는다."""

    import json

    row = conn.execute("SELECT names FROM backup_watch WHERE account_id = ?", (account_id,)).fetchone()
    if row is None:
        return set()
    try:
        return set(json.loads(row["names"]))
    except (TypeError, ValueError):
        return set()


def _sort_key(item: RunHealth):
    """위험한 것부터, 같은 상태 안에서는 큰 것부터."""

    try:
        rank = STATUS_ORDER.index(item.status)
    except ValueError:  # pragma: no cover - 방어적 처리
        rank = len(STATUS_ORDER)
    return (rank, -(item.backup_size_kb or item.run_size_kb or 0))


@dataclass
class HealthSummary:
    """여러 계정을 합친 요약."""

    items: List[RunHealth]
    # 계정마다 무엇을 견준 것인가 (`_input_key`).
    inputs: Dict[str, str] = field(default_factory=dict)
    # 그 뒤로 새 바퀴를 끝낸 계정 - 스캔이 도는 동안에는 지난 바퀴의 대조를 보인다 (`check_all`).
    older: FrozenSet[str] = frozenset()

    @property
    def risky(self) -> List[RunHealth]:
        return [item for item in self.items if item.risky]

    @property
    def cleanable(self) -> List[RunHealth]:
        return [item for item in self.items if item.status == BACKED_UP]

    @property
    def reclaimable_kb(self) -> int:
        return sum(item.reclaimable_kb for item in self.items)

    def count(self, status: str) -> int:
        return sum(1 for item in self.items if item.status == status)

    @property
    def coarse_count(self) -> int:
        """성기게 판정한 과제 수.

        화면이 이 수를 밝혀야 한다. 성긴 판정을 정밀한 것처럼 내놓으면
        "확인됨"이 실제보다 강하게 읽힌다."""

        return sum(1 for item in self.items if item.coarse)


def summarize(per_account: Sequence[Sequence[RunHealth]]) -> HealthSummary:
    merged: List[RunHealth] = []
    for group in per_account:
        merged.extend(group)
    merged.sort(key=_sort_key)
    return HealthSummary(items=merged)


# ---------------------------------------------------------------------------
# 저장된 스캔 결과로 대조하기
# ---------------------------------------------------------------------------


def _sizes_for(conn, account_id: str, generation) -> Optional[Dict[str, int]]:
    """이 계정의 그 세대 `{경로: KB}`. 완료된 스캔이 없으면 None."""

    from .scan_store import laps

    if not generation:
        return None
    return {row["path"]: row["size_kb"] for row in laps.every(conn, account_id, generation, "path, size_kb")}


# 남겨 둔 대조 결과의 형식. `RunHealth` 의 열이나 대조 규칙을 바꾸면 올린다 - 옛 것은
# 쓰지 않고 다시 대조한다. 깜빡해도 다음 야간 스캔이 새 규칙으로 다시 남긴다.
STORED_FORMAT = 3


def check_all(data_dir, config, cache: Optional[dict] = None, apart: bool = False) -> HealthSummary:
    """설정에 있는 프로젝트 계정들을 한 번에 대조한다 (읽기만 한다).

    파일시스템을 다시 뒤지지 않는다 - 야간 스캔이 남긴 기록끼리 맞춘다. 다만
    대조는 계정마다 그 세대의 디렉터리를 전부 읽는다 (경로 수만 개면 수 MB).
    그래서 두 겹으로 피한다:

    - 야간 스캔이 끝날 때 남긴 결과(`save_results`)가 있고 그 입력(세대·연결·
      이름·경로)이 지금과 같으면 그것을 쓴다. 창을 열 때마다 하던 대조가 없어진다.
    - `cache` 를 주면 세대와 계정 설정이 그대로인 동안 지난 답을 돌려준다 (홈은
      15분마다 부른다). 같은 `cache` 로 두 스레드가 부르면 차례로 - 뒤의 것은 앞의 답을 쓴다.
      창의 홈과 상세 스캔 탭이 한 `cache` 를 나눠 쓴다 (2026-12-14 실기: 두 작업 스레드가 같은
      대조를 함께 해 CPU 와 GIL 을 두 배로 쥐었다).

    `apart` - 창에서 부를 때. 다시 대조할 계정이 하나라도 있으면 그 대조를 **자식 프로세스**에서
    한다 (`_compare_apart`). 창의 작업 스레드에서 하면 경로 수백만을 묶는 동안 GIL 을 쥐어 화면이
    멈췄다 (2026-12-14 실기 V1214.1 - 백업 대조를 한 번으로 줄인 뒤에도 `_index_by_name` ·
    `tree_entries` 에서 멈춤). 남겨 둔 결과만 읽으면 되는 때는 그대로 이 프로세스에서.

    창은 **스캔이 도는 동안에는 새로 끝난 계정을 스스로 견주지 않는다** (`_scan_will_save`) - 손에 든 것이나
    남겨 둔 지난 바퀴의 대조를 보이고 (`HealthSummary.older`), 스캔이 끝나며 남기면 그것으로 바뀐다. 이름 ·
    경로 · 연결을 바꾼 계정은 바로 견준다.
    """

    if cache is None:
        return _check_all(data_dir, config, None, apart)
    import threading

    with cache.setdefault("lock", threading.Lock()):
        return _check_all(data_dir, config, cache, apart)


def _check_all(data_dir, config, cache: Optional[dict], apart: bool = False,
               waiting: Optional[bool] = None) -> HealthSummary:
    """`waiting` - 세대만 어긋난 남겨 둔 결과를 그대로 쓰나. None 이면 창(`apart`)에서 부를 때만 스스로 정한다."""

    from . import config as config_module
    from . import scan_store

    summary: Optional[HealthSummary] = None
    with scan_store.session(data_dir) as conn:
        generations = _generations(conn)
        keys = {row["account_id"]: row["input_key"]
                for row in conn.execute("SELECT account_id, input_key FROM health_results")}
        if waiting is None:
            waiting = apart and _needs_compare(config, generations, keys) and _scan_will_save(data_dir, conn)
        if cache is not None:
            settings, laps = _cache_key(config_module.enabled_accounts(config), generations)
            seen = (settings, tuple(sorted(keys.items())))
            # 기다리는 동안은 손에 든 것을 그대로 - 스스로 견준 것이면 남겨 둔 것보다 새것이다
            if cache.get("seen") == seen and (waiting or cache["laps"] == laps):
                cache["summary"] = _dated(cache["summary"], config, generations)
                return cache["summary"]
        if not (apart and _needs_compare(config, generations, keys, waiting)):
            stored = {row["account_id"]: row
                      for row in conn.execute("SELECT account_id, input_key, items FROM health_results")}
            projects = list(_each_project(conn, config, generations, stored, waiting))
            summary = summarize([items for _account_id, _key, items in projects])
            summary.inputs = {account_id: key for account_id, key, _items in projects}
            summary = _dated(summary, config, generations)
    if summary is None:
        # DB 는 닫고서 - 자식이 대조하는 동안 이 프로세스는 기다리기만 한다 (GIL 을 쥐지 않는다)
        summary = _compare_apart(data_dir, config, waiting)
    if cache is not None:
        cache["seen"], cache["laps"], cache["summary"] = seen, None if waiting else laps, summary
    return summary


def _dated(summary: HealthSummary, config, generations) -> HealthSummary:
    """`older` 를 지금 세대에 맞춘 것. 달라진 것이 없으면 받은 것 그대로 (화면이 다시 그리지 않게)."""

    older = frozenset(plan.account.account_id for plan in link_plan(config)
                      if summary.inputs.get(plan.account.account_id) != _input_key(plan, generations))
    return summary if older == summary.older else replace(summary, older=older)


# 스캔은 끝난 뒤 이 안에 대조를 남긴다 - 그보다 지났으면 못 남긴 것이다.
SAVING_MINUTES = 60


def _scan_will_save(data_dir, conn) -> bool:
    """도는 스캔(끝나며 남긴다)이나 막 끝난 스캔(지금 남기는 중)이 있나 (`nightly_scan._save_health`).

    그때 창이 스스로 대조하면 같은 일을 두 번, 그것도 스캔이 쓰는 DB 에서 한다. 2026-12-25 실기 - 계정이 하나
    끝날 때마다 세대가 바뀌어 홈이 대조에 603.7초."""

    from datetime import datetime, timedelta, timezone

    from . import scan_lock, scan_store

    if scan_lock.is_locked(data_dir):
        return True
    run = scan_store.latest_run(conn)
    since = datetime.now(timezone.utc) - timedelta(minutes=SAVING_MINUTES)
    return bool(run and run["ended_at"] and run["ended_at"] >= since.isoformat())


def _usable(kept: Optional[str], wanted: str, waiting: bool) -> bool:
    """남겨 둔 결과의 입력(`kept`)이 지금 것(`wanted`)인가. `waiting` 이면 세대는 안 본다."""

    if kept is None or kept == wanted or not waiting:
        return kept == wanted
    import json

    old, new = json.loads(kept), json.loads(wanted)
    # 앞의 것이 형식 · 설정이다. 형식이 다르면 뒤의 모양도 달라 보지 않는다.
    return old[:-2] == new[:-2] and [pair[0] for pair in old[-1]] == [pair[0] for pair in new[-1]]


def _needs_compare(config, generations, keys, waiting: bool = False) -> bool:
    """남겨 둔 결과(`{계정: 입력}`)를 못 쓰는 계정이 있나 - 있으면 디렉터리를 읽어 대조해야 한다."""

    return any(not _usable(keys.get(plan.account.account_id), _input_key(plan, generations), waiting)
               for plan in link_plan(config))


def _compare_apart(data_dir, config, waiting: bool = False) -> HealthSummary:
    """`_check_all` 을 자식 프로세스(spawn)에서 - 창 프로세스는 답을 받기만 한다.

    자식은 데몬이라 창을 닫으면 함께 끝난다. 자식을 못 띄우면(OSError) 예전처럼 이 프로세스에서.
    자식 안에서 난 오류는 여기서 다시 낸다 (부르는 쪽이 '헬스체크 실패' 로 남긴다)."""

    import multiprocessing

    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    try:
        child = context.Process(target=_check_all_entry, args=(str(data_dir), config, sender, waiting),
                                name="smvwp-health", daemon=True)
        child.start()
    except OSError as exc:
        receiver.close()
        sender.close()
        logger.warning("백업 대조를 자식 프로세스로 못 띄워 여기서 합니다: %s", exc)
        return _check_all(data_dir, config, None, waiting=waiting)
    sender.close()
    try:
        kind, value = receiver.recv()
    except EOFError:
        raise RuntimeError(f"백업 대조 프로세스가 답 없이 끝났습니다 (끝 코드 {child.exitcode})") from None
    finally:
        receiver.close()
        child.join(5)
    if kind == "error":
        raise value
    return value


def _check_all_entry(data_dir: str, config, sender, waiting: bool) -> None:
    """자식 프로세스에서 - 모듈 맨 위 함수여야 한다 (spawn 이 이름으로 찾는다)."""

    from pathlib import Path

    try:
        try:
            workflow.use(config.settings)       # 새 프로세스다 - 설정을 읽는 길을 지나지 않았다
            answer = ("ok", _check_all(Path(data_dir), config, None, waiting=waiting))
        except Exception as exc:  # 창 쪽에서 다시 낸다
            answer = ("error", exc)
        try:
            sender.send(answer)
        except Exception as exc:  # 오류가 피클로 안 넘어가면 글로
            sender.send(("error", RuntimeError(f"{type(exc).__name__}: {exc}")))
    finally:
        sender.close()


class SavedCount(NamedTuple):
    """`save_results` 의 답 - 대조할 프로젝트 계정 수와 그 가운데 이번에 다시 대조한 수."""

    total: int
    compared: int


def save_results(data_dir, config) -> SavedCount:
    """프로젝트 계정마다 대조해 스캔 DB 에 남긴다 - 스캔이 끝날 때와 `prepare` 가 부른다.

    입력(`_input_key` - 세대 · 연결 · 이름 · 경로)이 남겨 둔 것과 같은 계정은 다시 읽지 않는다.
    예전에는 늘 프로젝트 · 백업 계정의 디렉터리를 다 다시 읽었다 - 스캔이 끝날 때마다(낮 스캔은
    매시), 멈춘 스캔의 마무리에서, 준비에서 또 (2026-12-11 실기 setup_cron 준비 430초). 그 긴 읽기는
    그동안 남의 커밋도 세운다. 바뀐 계정만 다시 대조하고, 바뀐 것이 없으면 쓰지도 않는다.
    설정에서 빠진 계정의 줄은 지운다.

    백업 쪽 계정마다 '깊어도 남길 이름' 도 남긴다 (`watch_names`, 다음 스캔이 쓴다). 프로젝트마다
    그 이름을 함께 남겨 두어 (`watch_names` 칸) 안 바뀐 프로젝트의 디렉터리도 읽지 않는다."""

    import json
    from dataclasses import asdict

    from . import scan_store

    with scan_store.session(data_dir) as conn:
        generations = _generations(conn)
        stored = {row["account_id"]: row for row in conn.execute(
            "SELECT account_id, input_key, items, watch_names FROM health_results")}
        sized: Dict[str, Optional[Dict[str, int]]] = {}
        now = scan_store.utc_now_iso()
        fresh = []
        plans = link_plan(config)
        watched: Dict[str, Set[str]] = {}
        compared = 0
        for plan in plans:
            account_id = plan.account.account_id
            key = _input_key(plan, generations)
            row = stored.get(account_id)
            items = _stored_items(row, key)
            names = _stored_names(row) if items is not None else None
            if items is None:
                items = _compare(conn, plan, generations, sized)
                compared += 1
            if names is None:
                # 백업 쪽이 없는 계정은 찾을 곳이 없다 - 읽지 않는다.
                names = (backup_item_names(_read_sizes(conn, sized, generations, account_id) or {})
                         if plan.backup_ids else set())
                fresh.append((account_id, key, json.dumps([asdict(item) for item in items], ensure_ascii=False),
                              now, json.dumps(sorted(names), ensure_ascii=False)))
            for backup_id in plan.backup_ids:
                watched.setdefault(backup_id, set()).update(names)
        wanted = {plan.account.account_id for plan in plans}
        gone = [account_id for account_id in stored if account_id not in wanted]
        watch_now = {row["account_id"]: _json_names(row["names"])
                     for row in conn.execute("SELECT account_id, names FROM backup_watch")}
        watch_new = {backup_id: names for backup_id, names in watched.items() if names}
        if fresh or gone or watch_now != watch_new:
            conn.executemany("DELETE FROM health_results WHERE account_id = ?",
                             [(account_id,) for account_id in gone])
            conn.executemany(
                "INSERT OR REPLACE INTO health_results (account_id, input_key, items, computed_at, watch_names) "
                "VALUES (?, ?, ?, ?, ?)", fresh)
            if watch_now != watch_new:
                conn.execute("DELETE FROM backup_watch")
                conn.executemany("INSERT INTO backup_watch VALUES (?, ?, ?)", [
                    (backup_id, json.dumps(sorted(names), ensure_ascii=False), now)
                    for backup_id, names in watch_new.items()
                ])
            conn.commit()
    return SavedCount(len(plans), compared)


def _generations(conn) -> Dict[str, Optional[int]]:
    """계정마다 완료된 세대 (스캔 상태에 줄이 없는 계정은 빠진다). 쓰지 않는다."""

    return {
        row["account_id"]: row["last_completed_generation"]
        for row in conn.execute(
            "SELECT account_id, last_completed_generation FROM account_scan_state"
        )
    }


def _cache_key(accounts, generations) -> tuple:
    """대조 결과를 바꾸는 것 전부 - `(계정 설정, 완료 세대)`.

    연결이 없으면 백업 쪽 계정 전부에서 찾으므로 어느 계정의 세대든 답을 바꿀 수 있다 -
    세대는 통째로 넣는다."""

    return (
        tuple((account.account_id, account.name, account.path, account.kind,
               account.backup_account_id) for account in accounts),
        tuple(sorted(generations.items())),
    )


def _input_key(plan: LinkPlan, generations) -> str:
    """계정 하나의 대조 입력. 이것이 같으면 대조 결과도 같다."""

    import json

    account = plan.account
    return json.dumps([
        STORED_FORMAT, account.account_id, account.name, account.path, plan.auto,
        generations.get(account.account_id),
        [[backup_id, generations.get(backup_id)] for backup_id in plan.backup_ids],
    ], ensure_ascii=False)


def _stored_items(row, key, waiting: bool = False) -> Optional[List[RunHealth]]:
    """남겨 둔 결과가 지금 입력의 것이면(`_usable`) 그 목록, 아니면 None (다시 대조한다)."""

    import json

    if row is None or not _usable(row["input_key"], key, waiting):
        return None
    try:
        return [RunHealth(**item) for item in json.loads(row["items"])]
    except (TypeError, ValueError):
        return None


def _json_names(text) -> Optional[Set[str]]:
    import json

    if text is None:
        return None
    try:
        return set(json.loads(text))
    except (TypeError, ValueError):
        return None


def _stored_names(row) -> Optional[Set[str]]:
    """남겨 둔 줄의 '깊어도 남길 이름' - .11.4 까지 남긴 줄에는 없다 (None)."""

    try:
        return _json_names(row["watch_names"])
    except (IndexError, KeyError):
        return None


def _read_sizes(conn, sized, generations, account_id: str):
    """`_sizes_for` 를 계정마다 한 번만 (`sized` 에 담아 둔다)."""

    if account_id not in sized:
        sized[account_id] = _sizes_for(conn, account_id, generations.get(account_id))
    return sized[account_id]


def _each_project(conn, config, generations, stored, waiting: bool = False):
    """대조할 계정마다 `(계정, 무엇을 견준 것인가, RunHealth 목록)` (`link_plan` · `_input_key`).

    남겨 둔 결과를 쓸 수 있으면(`_usable`) 그것을, 아니면 디렉터리를 읽어 대조한다 (`_compare`)."""

    sized: dict = {}
    for plan in link_plan(config):
        account_id, key = plan.account.account_id, _input_key(plan, generations)
        row = stored.get(account_id)
        remembered = _stored_items(row, key, waiting)
        if remembered is not None:
            yield account_id, row["input_key"], remembered
        else:
            yield account_id, key, _compare(conn, plan, generations, sized)


class _BackupSide(NamedTuple):
    """백업 쪽 계정들을 합친 것 - 경로 `{경로: KB}`, 경로마다 어느 계정인가, 이름 색인."""

    sizes: Dict[str, int]
    owner: Dict[str, str]
    index: Dict[str, List[str]]


def _backup_side(conn, backup_ids: Sequence[str], generations, sized) -> _BackupSide:
    """백업 쪽 계정들을 한 번만 합치고 색인한다 - `sized` 에 `("backup side", id...)` 로 둔다.

    연결이 없는 프로젝트는 모두 **같은** 백업 쪽 계정 전부에서 찾는다 (`link_plan`). 예전에는
    프로젝트마다 그 경로 전부를 다시 합치고 이름으로 묶었다 (프로젝트 수 x 백업 경로 수). 백업
    경로가 수백만이면 계정 하나에 몇 초씩이고, 창의 작업 스레드가 그동안 GIL 을 쥐어 화면이
    멈췄다 (2026-12-14 실기 - 홈의 백업 대조 338.7초, 화면 멈춤 18.9초 · 다른 스레드는
    `_index_by_name`)."""

    key = ("backup side",) + tuple(backup_ids)
    side = sized.get(key)
    if side is None:
        merged: Dict[str, int] = {}
        owner: Dict[str, str] = {}
        for backup_id in backup_ids:
            for path, size_kb in (_read_sizes(conn, sized, generations, backup_id) or {}).items():
                merged[path] = size_kb
                owner[workflow.normalize(path)] = backup_id
        side = _BackupSide(merged, owner, _index_by_name(list(merged)) if merged else {})
        sized[key] = side
    return side


def _compare(conn, plan: LinkPlan, generations, sized) -> List[RunHealth]:
    """계정 하나를 디렉터리를 읽어 대조한다. 연결된 백업 계정은 설정에 없어도 id 로 스캔 DB 에서
    읽는다. 읽은 디렉터리와 합친 백업 쪽(`_backup_side`)은 `sized` 에 두어 같은 부름 안에서 다시
    읽거나 묶지 않는다."""

    account = plan.account
    project_sizes = _read_sizes(conn, sized, generations, account.account_id)
    if not project_sizes:
        return []

    backup_sizes: Optional[Dict[str, int]] = None
    owner: Dict[str, str] = {}
    index: Optional[Dict[str, List[str]]] = None
    if plan.backup_ids:
        side = _backup_side(conn, plan.backup_ids, generations, sized)
        owner, index = side.owner, side.index
        # 연결은 있는데 아직 스캔이 없으면 **빈 사전**이다 (연결이 없는 것과 달라야
        # 판정 문구가 갈린다). 저절로 찾는데 찾을 곳이 한 번도 안 돌았으면 '연결
        # 없음' 과 같다 - '안 보임' 이라고 겁주지 않는다.
        backup_sizes = side.sizes if (side.sizes or not plan.auto) else None

    items = check_account(
        account.account_id, account.name, account.path, project_sizes, backup_sizes,
        mirror_index=index if backup_sizes else None,
    )
    for item in items:
        item.mirror_account_id = owner.get(item.mirror_path, "")
        item.auto_link = plan.auto and backup_sizes is not None
    return items
