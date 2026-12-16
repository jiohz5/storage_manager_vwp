"""스캔 세기 - 동시 볼륨·스레드 여섯 값을 한 곳에서 (Qt 없음, `gui/speed_dialog.py` 가 쓴다).

## 무엇이 세기를 정하나

- **동시 볼륨** (`nightly_parallel_accounts` 평일 밤 · `weekend_parallel_accounts` 주말 밤 ·
  `daytime_parallel_volumes` 낮): 서로 다른 볼륨의 계정을 몇 갈래로 함께 도나. 같은 볼륨의
  계정은 이 값과 무관하게 하나씩 돈다 (`nightly_scan.group_accounts_by_volume` - 같은
  디렉터리를 쪼개도 빨라지지 않았고 다른 볼륨 둘은 처리량이 배가 됐다는 실측).
- **계정 안 동시 작업** (`checkpoint_workers` 밤 · `daytime_walk_workers` 낮): 계정 하나를
  몇 스레드(du 엔진이면 du 몇 개)로 훑나.
- **볼륨마다 프로세스** (`scan_in_processes`): 갈래마다 프로세스를 따로 - 끄면 한 프로세스
  안의 스레드라 파이썬 코어 하나에 막힌다.

'동시 요청' 어림 = min(동시 볼륨, 실제 볼륨 수) x 계정 안 동시 작업. 파일서버에 한꺼번에
걸리는 요청의 위쪽 끝이다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Mapping, Tuple

from . import config as config_module

PRESETS = (4, 8, 16, 32)

# 이 창이 바꾸는 값 - 이 밖의 설정은 건드리지 않는다.
NUMBER_FIELDS = (
    "nightly_parallel_accounts",
    "night_volume_accounts",
    "weekend_parallel_accounts",
    "checkpoint_workers",
    "daytime_parallel_volumes",
    "daytime_walk_workers",
)
FIELDS = NUMBER_FIELDS + ("scan_in_processes",)


def limits(name: str) -> Tuple[int, int]:
    """설정 검사(`config._NUMBER_RANGES`)가 받아 주는 범위 - 화면의 칸도 같은 범위."""

    for field_name, low, high, _note in config_module._NUMBER_RANGES:
        if field_name == name:
            return int(low), int(high if high is not None else low)
    raise KeyError(name)


@dataclass(frozen=True)
class Reach:
    volumes: int     # 실제로 함께 도는 볼륨 갈래
    workers: int     # 갈래마다 동시 작업
    requests: int    # 위쪽 끝 - 볼륨 x 작업


def reach(parallel: int, workers: int, volumes: int) -> Reach:
    """설정과 실제 볼륨 수로 함께 도는 갈래와 동시 요청 어림. 볼륨 수를 모르면(0) 설정대로."""

    lanes = min(parallel, volumes) if volumes > 0 else parallel
    lanes = max(1, lanes)
    return Reach(lanes, workers, lanes * workers)


def volume_count(accounts: Iterable[config_module.Account]) -> int:
    """켜진 계정이 올라탄 볼륨 수 (`paths.group_by_volume` - 야간 스캔이 묶는 그대로)."""

    from . import paths

    enabled = [(account.account_id, account.path) for account in accounts if account.enabled]
    if not enabled:
        return 0
    return len(paths.group_by_volume(enabled))


def lane_room(accounts: Iterable[config_module.Account], per_volume: int) -> int:
    """켜진 계정으로 함께 돌 수 있는 갈래 - 볼륨마다 `per_volume` 까지 (평일 밤, `nightly_scan.volume_lanes`)."""

    from . import paths

    enabled = [(account.account_id, account.path) for account in accounts if account.enabled]
    if not enabled:
        return 0
    return sum(min(max(1, int(per_volume)), len(ids)) for ids in paths.group_by_volume(enabled).values())


def probe_command(account_path: str) -> str:
    """스레드 1·2·4·8·16·32, 프로세스 1·2·4·8 로 재 보는 명령 (읽기만 - `smvwp_cli.py probe`)."""

    from .cleanup_guide import quote

    return ('$STORAGE_MANAGER_PYTHON_BIN smvwp_cli.py probe --data-dir "$STORAGE_MANAGER_DATA_DIR" '
            f"--path {quote(account_path)}")


def current(settings: config_module.Settings) -> Dict[str, object]:
    return {name: getattr(settings, name) for name in FIELDS}


def apply(data_dir: Path, values: Mapping[str, object]) -> config_module.AppConfig:
    """설정 파일을 **다시 읽어** 이 값들만 바꾸고 저장한다 - 그 사이 다른 창이 바꾼 것을 덮지
    않게. 범위를 넘으면 쓰기 전에 `ConfigError`, 이 창의 값이 아니면 `ValueError`."""

    unknown = sorted(set(values) - set(FIELDS))
    if unknown:
        raise ValueError(f"스캔 세기 값이 아닙니다: {', '.join(unknown)}")
    config = config_module.load_config(data_dir)
    for name, value in values.items():
        if name == "scan_in_processes":
            setattr(config.settings, name, bool(value))
            continue
        low, high = limits(name)
        number = int(value)
        if not low <= number <= high:
            raise config_module.ConfigError(f"{name} 값은 {low}~{high} 사이여야 합니다")
        setattr(config.settings, name, number)
    config_module.save_config(data_dir, config)
    return config
