"""야간 스캔의 빈 갈래가 다음 계정을 집는 규칙 (Qt 없음, DB 없음) - 2026-12-24.

사용자 "차례 전에 끝났다고 하는데 동일 파일서버라고 동시에 안 돌린 건가 · 평일 밤 7x16 인데 너무 안 돌아".

예전에는 실행을 시작할 때 계정을 갈래마다 **미리 나눠** 놓았다. 큰 계정과 같은 갈래에 든 계정은 다른 갈래가
놀고 있어도 앞 계정이 끝나기를 기다렸고, 주말 · 공휴일에는 한 볼륨에 하나씩이라 볼륨이 셋이면 7갈래를 적어
두어도 셋만 돌았다. 이제 계정은 한 줄로 서고 (`scan_order` 의 차례), 빈 갈래가 그 줄에서 집는다:

- **급한 계정** (`scan_order.urgent` - 하다 만 것 · 며칠째 못 끝낸 것) 이 먼저, 줄의 차례 그대로 (오래 못
  끝낸 것부터). 어제 끝낸 계정이 빈 볼륨에 있다고 해서 여드레째 못 끝낸 계정 앞에 서지 않는다.
- 나머지(어제 끝낸 것)끼리는 지금 도는 계정이 **가장 적은 볼륨**의 계정부터, 같으면 줄 앞의 것. 서로 다른
  볼륨을 함께 돌 때 처리량이 갈래만큼 벌어진다 (`nightly_scan.group_accounts_by_volume` 의 실측).
- **뒤 몫** (`after` - 밤의 백업) 은 지금 걸 수 있는 앞 몫이 하나도 없을 때만. 프로젝트가 비운 갈래를 백업이 바로
  받는다 (2026-12-30 사용자 "프로젝트 계정 한 라인 끝나면 바로 시작하면 되지 왜 다 끝날 때까지 기다리는가").
- 한 볼륨에는 `per_volume` 개까지 (설정 `night_volume_accounts` - 2026-12-16 사용자 "같은 볼륨 계정 2~3개씩
  함께 돌려도 좋음"). 같은 볼륨에 갈래를 더 걸어도 빨라지기는 한다 (부하 시험 T1214.1, 볼륨 일곱: 14갈래
  161 · 21갈래 187 · 28갈래 223천/초).

실제 스캔(`nightly_scan`)과 현황의 어림(`night_plan`)이 같은 줄을 쓴다 - 화면의 예고가 실제와 달라지지 않게.
"""

from __future__ import annotations

import threading
from typing import Collection, Dict, List, Mapping, Optional, Sequence

# 뒤 몫의 차례는 여기부터 - 맨 뒤로 다시 세운 앞 몫(`put_back`)도 뒤 몫보다 앞이다.
AFTER_TURN = 100_000


class LaneQueue:
    """차례대로 선 계정들과, 지금 볼륨마다 몇이 도는지. 갈래들이 스레드여도 된다."""

    def __init__(self, accounts: Sequence[object], volumes: Mapping[str, str], per_volume: int = 1,
                 urgent: Collection[str] = (), after: Collection[str] = ()):
        self._volumes = dict(volumes)          # 계정 -> 볼륨 (모르는 계정은 저마다 다른 볼륨으로 본다)
        self._per_volume = max(1, int(per_volume))
        self._urgent = set(urgent)
        self._after = set(after)               # 뒤 몫의 계정
        self._turns: Dict[str, int] = {
            account.account_id: turn + (AFTER_TURN if account.account_id in self._after else 0)
            for turn, account in enumerate(accounts, 1)}
        self._waiting: List[object] = sorted(accounts, key=lambda account: self._turns[account.account_id])
        self._running: Dict[str, int] = {}     # 볼륨 -> 지금 도는 계정 수
        self._lock = threading.Lock()

    def __len__(self) -> int:
        """아직 갈래를 못 받은 계정 수."""

        with self._lock:
            return len(self._waiting)

    def waiting(self) -> List[object]:
        with self._lock:
            return list(self._waiting)

    def volume_of(self, account) -> str:
        return self._volumes.get(account.account_id) or f"?{account.account_id}"

    def turn(self, account) -> int:
        """줄에서 몇째였나 (1부터) - 안전장치가 갈래를 줄이면 작은 쪽이 이어 돈다 (`loadwatch.VolumeGate`)."""

        with self._lock:
            return self._turns.get(account.account_id, len(self._turns) + 1)

    def take(self, first_only: bool = False) -> Optional[object]:
        """빈 갈래가 지금 돌 계정 하나. 없으면 None (다 나갔거나, 남은 계정의 볼륨이 모두 찼다).

        `first_only` 면 뒤 몫은 주지 않는다 - 곧 다시 잴 앞 몫의 갈래를 남겨 둘 때."""

        with self._lock:
            best = None
            for index, account in enumerate(self._waiting):
                busy = self._running.get(self.volume_of(account), 0)
                later = account.account_id in self._after
                if busy >= self._per_volume or (later and first_only):
                    continue
                key = (later, 0, 0, index) if account.account_id in self._urgent else (later, 1, busy, index)
                if best is None or key < best:
                    best = key
            if best is None:
                return None
            account = self._waiting.pop(best[-1])
            volume = self.volume_of(account)
            self._running[volume] = self._running.get(volume, 0) + 1
            return account

    def done(self, account) -> None:
        """집어 간 계정이 갈래를 비웠다 (끝냈든 못 끝냈든)."""

        volume = self.volume_of(account)
        with self._lock:
            left = self._running.get(volume, 0) - 1
            if left > 0:
                self._running[volume] = left
            else:
                self._running.pop(volume, None)

    def put_back(self, account, last: bool = False) -> None:
        """다시 줄에 세운다 - 제 차례 자리에, `last` 면 제 몫의 맨 뒤에 (급하지 않은 것으로)."""

        with self._lock:
            if last:
                self._urgent.discard(account.account_id)
            if last or account.account_id not in self._turns:
                later = account.account_id in self._after
                self._turns[account.account_id] = 1 + max(
                    (turn for name, turn in self._turns.items() if (name in self._after) == later),
                    default=AFTER_TURN if later else 0)
            self._waiting.append(account)
            self._waiting.sort(key=lambda item: self._turns.get(item.account_id, 0))
