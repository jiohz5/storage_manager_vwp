"""정리 지침 - 무엇부터 어떻게 비우나 (Qt 없음).

## 왜

상세 스캔은 '무엇이 큰가' 를 표 여럿으로 보여 줬다 (용량 변화·큰 파일·큰 폴더·run 폴더·
사람별). 그런데 '그래서 무엇부터 어떻게' 는 사람이 표를 오가며 짜 맞춰야 했다. 여기서
그 순서를 정한다 - **확실한 것부터, 사람에게 물어야 하는 것은 뒤로.**

1. 백업 확인 - `run/BACKUP` 아래가 백업 쪽 계정에 같은 이름·비슷한 크기로 있다. 프로젝트
   쪽 BACKUP 은 정리 후보다 (따로 브리핑 - `briefing_text`).
2. 백업 먼저 - BACKUP 은 있는데 백업 쪽에서 안 보이거나 모자란다. 지금 사라지면 복구할
   곳이 없다 - 정리 전에 백업부터.

1 · 2 는 **백업 계정을 연결해 둔 계정만** (2026-12-18 사용자 "정리 지침의 백업 먼저는 백업 계정이
연동된 경우만 해당", "매칭 안 된 계정은 별도의 백업 계정을 쓰는 것이 아니니 관련 표현도 제거").
대조(`health.link_plan`)도 연결한 계정만 하지만, 그 전에 남긴 결과(연결 없이 찾던 때)가 와도 뺀다.
3. 오래 안 바뀐 run - 그 아래 가장 새 파일도 기준 날수(180일) 넘게 그대로. 끝난 과제일
   가능성이 크다 - 만든 사람에게 묻는다.
4. 오래된 큰 폴더 - 거의 통째로 기준 날수 넘게 그대로인 큰 폴더 (`scan_store.cold_folders`).
5. 큰 파일 - 파일 하나가 큰 것.

앞 단계에 든 경로 안의 것은 뒤 단계에서 빼서 **같은 용량을 두 번 세지 않는다.**

## 계정 하나로

상세 스캔의 다른 쪽처럼 화면 머리 오른쪽에서 고른 계정 하나만 본다 (`build(account_id=)`,
2026-12-08). 겹침 덜어 내기는 계정 전부로 한 뒤 고르므로 계정마다의 합은 전부의 합과 같다.
고르기는 단계마다 300줄로 자르기 **전에** 한다 - 자른 뒤 고르면 작은 계정의 줄이 빠진다.

## "지워도 된다" 고 말하지 않는다

`health` 와 같은 선이다. 백업 확인도 이름과 크기를 견준 정황일 뿐이다. 그래서 단계마다
'확인 명령' 을 붙이되 **읽기만 하는 것**(ls·du·find)만 준다. 지우는 것은 사람이 한다.

## 다시 재지 않는다

야간 스캔이 남긴 것(스냅샷 요약, 대조 결과)만 읽는다 - 이 화면을 연다고 파일서버에 부하가
가지 않는다.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import formatting, health, i18n, path_check, workflow
from .scan_store import RUN_NOTE_GONE

STEP_BACKED_UP = "backed_up"
STEP_BACKUP_FIRST = "backup_first"
STEP_IDLE_RUNS = "idle_runs"
STEP_COLD = "cold"
STEP_LARGE = "large"
# 사람이 보는 순서 그대로다.
STEPS = (STEP_BACKED_UP, STEP_BACKUP_FIRST, STEP_IDLE_RUNS, STEP_COLD, STEP_LARGE)

# 단계마다 싣는 줄의 상한 - 합계는 자르기 전 전부로 센다.
ITEMS_PER_STEP = 300
# 이보다 작은 파일은 '큰 파일' 단계에 싣지 않는다. 스캔 요약의 큰 파일은 계정마다 20개
# 남짓이라 작은 것도 섞여 있다 - 지침으로 내밀 만한 것만.
LARGE_FILE_MIN_KB = 10 * 1024 * 1024   # 10GB


@dataclass
class GuideItem:
    """손볼 것 하나."""

    step: str
    account_id: str
    account_name: str
    path: str                      # 볼 경로 (백업 단계는 run/BACKUP)
    label: str                     # 사람이 읽는 이름 (`과제A / 01_run_0908`), run 이 아니면 계정 기준 경로
    size_kb: int                   # 이 단계에서 세는 양
    run_path: str = ""
    total_kb: Optional[int] = None  # 그것을 담은 것의 크기 (run 전체 등) - 비중을 보일 때
    mirror_path: str = ""          # 백업 쪽에서 찾은 곳
    mirror_account: str = ""       # 그 계정 이름
    auto_link: bool = False        # 연결이 아니라 찾아서 맞췄나
    coarse: bool = False           # run 이름으로만 맞췄나 (BACKUP 아래가 기록에 없음)
    missing: List[str] = field(default_factory=list)   # 백업 쪽에서 못 찾은 항목
    coverage: Optional[float] = None
    newest: Optional[float] = None   # 그 아래 가장 새 파일의 때 (epoch)
    cold_kb: Optional[int] = None
    previous_kb: Optional[int] = None   # 큰 파일 - 지난 스캔 때 크기


@dataclass
class GuideStep:
    key: str
    items: List[GuideItem] = field(default_factory=list)
    count: int = 0          # 자르기 전 수
    total_kb: int = 0       # 자르기 전 합


@dataclass
class Guide:
    steps: List[GuideStep]
    cold_days: int = 180
    # 대조를 읽지 못했으면 False - 백업 두 단계가 비어 있어도 '없음' 이 아니라 '모름' 이다.
    health_known: bool = True
    # 지난 바퀴의 대조인가 - 스캔이 도는 동안 (`health.HealthSummary.older`).
    health_older: bool = False
    # 계정 하나만 보는 지침이면 그 계정 (`build(account_id=)`). None 이면 모든 계정.
    account_id: Optional[str] = None
    account_name: str = ""

    def step(self, key: str) -> GuideStep:
        return next(step for step in self.steps if step.key == key)

    @property
    def reclaimable_kb(self) -> int:
        """백업이 확인된 양 - 가장 확실한 정리 후보."""

        return self.step(STEP_BACKED_UP).total_kb

    @property
    def review_kb(self) -> int:
        """사람에게 물어볼 양 (오래 안 바뀐 run·오래된 큰 폴더·큰 파일)."""

        return sum(self.step(key).total_kb for key in (STEP_IDLE_RUNS, STEP_COLD, STEP_LARGE))

    @property
    def empty(self) -> bool:
        return not any(step.count for step in self.steps)


def _covered(path: str, taken: Dict[str, int]) -> bool:
    """`path` 가 앞 단계에 든 경로와 같거나 그 안인가 - 그러면 이미 센 것이다."""

    normalized = workflow.normalize(path)
    return any(normalized == root or normalized.startswith(root + "/") for root in taken)


def _inner_kb(path: str, taken: Dict[str, int]) -> int:
    """`path` 안에 든, 앞 단계에서 이미 센 양 - 이 줄에서는 덜어 낸다."""

    prefix = workflow.normalize(path) + "/"
    return sum(size for root, size in taken.items() if root.startswith(prefix))


def _finish(step: GuideStep, items: List[GuideItem]) -> GuideStep:
    items.sort(key=lambda item: (-item.size_kb, item.path))
    step.count = len(items)
    step.total_kb = sum(item.size_kb for item in items)
    step.items = items[:ITEMS_PER_STEP]
    return step


def build(health_summary, snapshot, accounts, cold_days: int = 180,
          now: Optional[float] = None, account_id: Optional[str] = None) -> Guide:
    """대조 결과(`health.check_all`)와 스캔 스냅샷으로 지침을 만든다.

    `health_summary` 가 None 이면 대조를 못 읽은 것 - 백업 두 단계는 비고 `health_known`
    이 거짓이다. `accounts` 는 설정의 계정들 (찾은 백업 계정 이름을 적으려고).
    `account_id` 를 주면 그 계정의 줄만 싣는다 - 겹침은 계정 전부로 덜어 낸 뒤다."""

    now = time.time() if now is None else now
    names: Dict[str, str] = {account.account_id: account.name for account in accounts}
    roots: Dict[str, str] = {account.account_id: getattr(account, "path", "") for account in accounts}
    entries = list(getattr(snapshot, "accounts", None) or ())

    def inside(entry, path: str) -> str:
        """계정 기준 경로 - 파일 이름만으로는 `top.oas` 가 스무 줄이라 어느 것인지 몰랐다 (2027-01)."""

        return formatting.relative_path(path, roots.get(entry.account_id, ""))

    # 앞 단계에 든 경로와 센 양 - 뒤 단계는 그 안의 것을 빼고, 그것을 담은 것은 덜어 낸다.
    taken: Dict[str, int] = {}

    backed, first = [], []
    linked = {account.account_id for account in accounts if getattr(account, "backup_account_id", "")}
    for item in (health_summary.items if health_summary is not None else ()):
        if item.status not in (health.BACKED_UP,) + tuple(health.RISKY):
            continue
        if item.auto_link or item.account_id not in linked:
            continue
        backup_dir = workflow.backup_dir_for(item.run_path)
        guide_item = GuideItem(
            step=STEP_BACKED_UP if item.status == health.BACKED_UP else STEP_BACKUP_FIRST,
            account_id=item.account_id, account_name=item.account_name, path=backup_dir,
            label=item.label, size_kb=item.backup_size_kb or 0, run_path=item.run_path,
            total_kb=item.run_size_kb, mirror_path=item.mirror_path,
            mirror_account=names.get(item.mirror_account_id, item.mirror_account_id),
            auto_link=item.auto_link, coarse=item.coarse, missing=list(item.missing_items),
            coverage=item.coverage,
        )
        (backed if item.status == health.BACKED_UP else first).append(guide_item)
        taken[workflow.normalize(backup_dir)] = guide_item.size_kb

    idle = []
    for entry in entries:
        runs = getattr(entry, "runs", None) or {}
        for row in runs.get("rows") or []:
            newest = row.get("newest")
            if row.get("note") == RUN_NOTE_GONE or not newest:
                continue
            if (now - newest) < cold_days * 86400:
                continue
            if _covered(row["path"], taken) or path_check.is_gone(row["path"], entry.current_scan_at):
                continue
            # 그 안의 BACKUP 이 앞 단계에 들었으면 그 밖의 몫만 남긴다.
            size_kb = (row["kb"] or 0) - _inner_kb(row["path"], taken)
            if size_kb <= 0:
                continue
            idle.append(GuideItem(
                step=STEP_IDLE_RUNS, account_id=entry.account_id, account_name=entry.account_name,
                path=row["path"], label=inside(entry, row["path"]), size_kb=size_kb,
                run_path=row["path"], total_kb=row["kb"], newest=newest, cold_kb=row.get("cold"),
            ))
    taken.update((workflow.normalize(item.path), item.size_kb) for item in idle)

    cold = []
    for entry in entries:
        for folder in getattr(entry, "cold_folders", None) or ():
            path = folder.get("path") or ""
            if not path or _covered(path, taken) or path_check.is_gone(path, entry.current_scan_at):
                continue
            size_kb = (folder.get("cold_kb") or 0) - _inner_kb(path, taken)
            if size_kb <= 0:
                continue
            cold.append(GuideItem(
                step=STEP_COLD, account_id=entry.account_id, account_name=entry.account_name,
                path=path, label=inside(entry, path), size_kb=size_kb,
                total_kb=folder.get("size_kb"), newest=folder.get("newest_mtime"),
                cold_kb=folder.get("cold_kb"),
            ))
    taken.update((workflow.normalize(item.path), item.size_kb) for item in cold)

    large = []
    for entry in entries:
        for row in getattr(entry, "large_files", None) or ():
            path, size_kb = row[0], row[1] or 0
            if size_kb < LARGE_FILE_MIN_KB or _covered(path, taken):
                continue
            if path_check.is_gone(path, entry.current_scan_at):
                continue
            large.append(GuideItem(
                step=STEP_LARGE, account_id=entry.account_id, account_name=entry.account_name,
                path=path, label=inside(entry, path), size_kb=size_kb,
                previous_kb=row[2] if len(row) > 2 else None,
            ))

    def mine(items: List[GuideItem]) -> List[GuideItem]:
        # 자르기(`_finish`) 전에 고른다.
        return items if account_id is None else [item for item in items if item.account_id == account_id]

    steps = [
        _finish(GuideStep(STEP_BACKED_UP), mine(backed)),
        _finish(GuideStep(STEP_BACKUP_FIRST), mine(first)),
        _finish(GuideStep(STEP_IDLE_RUNS), mine(idle)),
        _finish(GuideStep(STEP_COLD), mine(cold)),
        _finish(GuideStep(STEP_LARGE), mine(large)),
    ]
    older = getattr(health_summary, "older", frozenset())
    return Guide(steps=steps, cold_days=cold_days, health_known=health_summary is not None,
                 health_older=bool(older) if account_id is None else account_id in older,
                 account_id=account_id,
                 account_name=names.get(account_id, account_id) if account_id is not None else "")


# ---------------------------------------------------------------------------
# 확인 명령 - 읽기만 한다
# ---------------------------------------------------------------------------

_QUOTE_BREAK = "'" + "\\" + "''"


def quote(path: str) -> str:
    """csh·sh 모두에서 한 낱말로 - 작은따옴표로 싸고, 안의 작은따옴표는 끊어 잇는다."""

    return "'" + path.replace("'", _QUOTE_BREAK) + "'"


def commands(item: GuideItem, cold_days: int = 180) -> List[str]:
    """그 줄을 사람이 직접 확인할 명령들. **읽기만 하는 것**(ls·du·find)만 준다."""

    if item.step in (STEP_BACKED_UP, STEP_BACKUP_FIRST):
        lines = [f"du -sh {quote(item.path)}/*"]
        if item.mirror_path:
            mirror = item.mirror_path
            # 항목으로 맞췄으면 찾은 곳은 항목 하나다 - 그 옆 형제들과 견준다.
            if not item.coarse:
                mirror = mirror.rsplit("/", 1)[0] or mirror
            lines.append(f"du -sh {quote(mirror)}/*")
        return lines
    if item.step == STEP_IDLE_RUNS:
        return [f"du -sh {quote(item.path)}",
                f"find {quote(item.path)} -type f -mtime -{cold_days} | head"]
    if item.step == STEP_COLD:
        return [f"du -sh {quote(item.path)}",
                f"find {quote(item.path)} -type f -mtime -{cold_days} | head"]
    return [f"ls -l {quote(item.path)}"]


# ---------------------------------------------------------------------------
# 따로 브리핑 - 백업이 확인된 정리 후보
# ---------------------------------------------------------------------------


def briefing_text(guide: Guide, scanned_at: str = "") -> str:
    """'백업 확인 - 정리 후보' 를 남에게 넘길 글로 (메일·메신저에 붙인다)."""

    step = guide.step(STEP_BACKED_UP)
    lines = [i18n.t("guide.brief.head", count=step.count, size=formatting.format_kb(step.total_kb))]
    if scanned_at:
        lines.append(i18n.t("guide.brief.when", when=scanned_at))
    lines.append(i18n.t("guide.brief.caution"))
    lines.append("")
    by_account: Dict[str, List[GuideItem]] = {}
    for item in step.items:
        by_account.setdefault(item.account_name, []).append(item)
    for account, items in by_account.items():
        total = sum(item.size_kb for item in items)
        lines.append(i18n.t("guide.brief.account", account=account, count=len(items),
                            size=formatting.format_kb(total)))
        for item in items:
            where = item.mirror_account or "-"
            flags = []
            if item.coarse:
                flags.append(i18n.t("guide.brief.coarse"))
            lines.append(i18n.t("guide.brief.item", label=item.label,
                                size=formatting.format_kb(item.size_kb), path=item.path,
                                mirror=f"{where}: {item.mirror_path}" if item.mirror_path else where,
                                flags=(" (" + ", ".join(flags) + ")") if flags else ""))
    if step.count > len(step.items):
        lines.append(i18n.t("guide.brief.more", count=step.count - len(step.items)))
    return "\n".join(lines)
