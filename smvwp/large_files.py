"""파일 하나가 '비정상적으로' 큰지 가린다 (Qt 없음).

## 무엇을 '튄다'고 볼 것인가

셋 다 사람이 설명할 수 있는 규칙이다. 통계 모형을 쓰지 않는 이유는, 왜
걸렸는지 물었을 때 "중앙값의 3배"라고 답할 수 있어야 하기 때문이다.

- **계정 안에서 비중이 크다** - 파일 하나가 계정 전체의 몇 %를 차지한다.
- **지난 밤보다 많이 컸다** - 같은 경로가 눈에 띄게 늘었다.
- **지난 밤 상위 목록에 없었다** - 새로 생겼거나 그때는 작았다.

세 번째를 "새 파일"이라고 부르지 않는 것에 유의. 우리가 아는 것은 "상위
목록에 없었다"까지다 - 새로 생긴 것인지 그때는 작았던 것인지는 이 데이터로
가릴 수 없고, 지어내면 안 된다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from . import workflow

# 계정 전체에서 이 비율을 넘게 차지하면 그 자체로 눈에 띈다.
SHARE_ALERT_PCT = 5.0

# 지난 밤 대비 이만큼 늘면 튄 것으로 본다.
GROWTH_ALERT_RATIO = 1.5


@dataclass
class LargeFile:
    """큰 파일 하나와 그것을 어떻게 볼지."""

    path: str
    size_kb: int
    previous_kb: Optional[int] = None
    account_total_kb: Optional[int] = None
    # 지난 목록과 견줬는가. False 면 견줄 목록이 아예 없었다 (첫 스캔) - 그때
    # `previous_kb` 가 None 인 것은 "목록에 없었다"가 아니라 "모른다"다.
    compared: bool = True

    @property
    def share_pct(self) -> Optional[float]:
        """계정 전체에서 차지하는 비율."""

        if not self.account_total_kb:
            return None
        return self.size_kb / self.account_total_kb * 100.0

    @property
    def delta_kb(self) -> Optional[int]:
        if self.previous_kb is None:
            return None
        return self.size_kb - self.previous_kb

    @property
    def is_new_to_the_list(self) -> bool:
        """지난 밤 상위 목록에 없었다.

        '새로 생겼다'가 아니다 - 그때는 작았을 수도 있다. 견줄 목록이 없었으면
        아니다 (모르는 것이다)."""

        return self.compared and self.previous_kb is None

    @property
    def grew_sharply(self) -> bool:
        if self.previous_kb is None or self.previous_kb <= 0:
            return False
        return self.size_kb >= self.previous_kb * GROWTH_ALERT_RATIO

    @property
    def dominates_account(self) -> bool:
        share = self.share_pct
        return share is not None and share >= SHARE_ALERT_PCT

    @property
    def is_notable(self) -> bool:
        """화면에서 눈에 띄게 표시할 값어치가 있는가."""

        return self.is_new_to_the_list or self.grew_sharply or self.dominates_account

    def reasons(self) -> List[str]:
        """왜 눈에 띄는지 - i18n 키로. 없으면 빈 목록."""

        out = []
        if self.dominates_account:
            out.append("large.reason.share")
        if self.grew_sharply:
            out.append("large.reason.grew")
        if self.is_new_to_the_list:
            out.append("large.reason.new")
        return out


def build(rows, account_total_kb: Optional[int] = None) -> List[LargeFile]:
    """`(경로, 지금 KB, 이전 KB, 견줬나)` 목록을 `LargeFile` 로.

    `scan_store.large_file_changes` 가 주는 모양을 그대로 받는다. 견줬나가 없는
    세 칸짜리(예전에 남긴 요약)는 견준 것으로 친다 - 예전 뜻 그대로다.
    """

    return [
        LargeFile(
            path=row[0],
            size_kb=row[1],
            previous_kb=row[2],
            account_total_kb=account_total_kb,
            compared=bool(row[3]) if len(row) > 3 else True,
        )
        for row in rows
    ]


@dataclass
class RunGroup:
    """큰 파일을 run 하나로 묶은 줄 (`by_run`). run 밖의 파일은 그 파일이 든 폴더로 묶는다."""

    path: str
    is_run: bool
    files: int = 0
    size_kb: int = 0
    share_pct: Optional[float] = None
    # 지난 상위 목록에 없던 파일 수 (`LargeFile.is_new_to_the_list`).
    new_files: int = 0
    biggest: str = ""


def run_of(path: str, root: str = "") -> Tuple[str, bool]:
    """그 파일이 든 가장 깊은 run 폴더 `(경로, True)` - 없으면 든 폴더 `(경로, False)`.

    run 깊이는 계정마다 다르다 - 정해진 깊이를 보지 않고 위로 올라가며 이름에 `_run_` 이 든 폴더를
    찾는다 (`workflow.is_run_dir`). 계정 경로 자체(`root`)의 이름은 보지 않는다 - 그 위 어딘가에
    `_run_` 이 있으면 계정 전체가 run 하나로 묶였다."""

    parts = path.split("/")
    start = len(root.rstrip("/").split("/")) if root and path.startswith(root.rstrip("/") + "/") else 1
    for index in range(len(parts) - 2, start - 1, -1):
        if workflow.is_run_dir(parts[index]):
            return "/".join(parts[:index + 1]), True
    return (path.rsplit("/", 1)[0] if "/" in path else ""), False


def by_run(files: List[LargeFile], root: str = "",
           account_total_kb: Optional[int] = None) -> List[RunGroup]:
    """큰 파일을 run (없으면 든 폴더) 하나에 한 줄로 - 합계가 큰 것부터.

    2026-12-21: 큰 파일 상위 열다섯 가운데 열둘이 같은 모델의 run 셋에서 나왔다. 정리 부탁은 보통
    run 단위라 파일 줄 열둘보다 run 줄 셋이 실제 일에 맞다."""

    groups: dict = {}
    biggest: dict = {}   # 묶음마다 가장 큰 파일의 크기
    for item in files:
        key, is_run = run_of(item.path, root)
        group = groups.get(key)
        if group is None:
            group = groups[key] = RunGroup(path=key, is_run=is_run)
        group.files += 1
        group.size_kb += item.size_kb
        if item.is_new_to_the_list:
            group.new_files += 1
        if item.size_kb > biggest.get(key, -1):
            biggest[key] = item.size_kb
            group.biggest = item.path
    for group in groups.values():
        if account_total_kb:
            group.share_pct = group.size_kb / account_total_kb * 100.0
    return sorted(groups.values(), key=lambda group: (-group.size_kb, group.path))
