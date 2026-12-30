"""첫 바퀴의 남은 시간 - 끝낸 바퀴가 없는 계정은 df 가 아는 파일 수로 (Qt 없음).

2026-12-30 사용자 "새로 등록한 계정 중에 하나는 13시간 정도 소요 예상처럼 나왔지만 막상 새벽 01:24 종료함".

지난 바퀴가 있으면 남은 폴더들에 그때 든 시간을 안다 (`pass_time.left_seconds`). 없으면 `지금까지 폴더 하나의 평균 x 남은
폴더 수` 였다. 큰 폴더는 예산(15분)을 다 쓰고 수백 개로 쪼개지므로, 그 15분이 평균에 들고 수백 개가 남은 수에 든다 - 흉내
낸 계정 여덟 개(실제 3.3시간)에서 도는 동안 0.3시간 ~ 30시간을 오갔다.

걸리는 시간은 용량도 폴더 수도 아니라 **파일 수**로 정해진다. 그 볼륨의 파일 수는 수집기가 15분마다 읽는다 (`df` 의 inode)
- 지금까지 센 파일과 견주면 얼마나 왔는지 나온다. 계정이 볼륨을 혼자 쓰면 그 값이고, 볼륨을 나눠 쓰면 남의 파일까지 든
값이라 위로만 막는다."""

from __future__ import annotations

import logging
import posixpath
from pathlib import Path
from typing import Optional

from . import pass_time, scan_store, store

logger = logging.getLogger(__name__)


def by_files(spent: float, counted: Optional[int], whole: Optional[int]) -> Optional[float]:
    """파일 `whole` 개 가운데 `counted` 개를 세는 데 `spent` 초 - 나머지를 셀 시간. 근거가 모자라면 None."""

    if not spent or not counted or not whole or whole <= counted:
        return None
    return spent * (whole - counted) / counted


def own_files(sample, path: str) -> Optional[int]:
    """그 계정만의 파일 수 - 계정 경로가 그 볼륨의 마운트 지점일 때만. 아니면 None."""

    mount = (getattr(sample, "mount_point", None) or "").rstrip("/")
    if not getattr(sample, "ok", False) or not mount or mount != (path or "").rstrip("/"):
        return None
    return getattr(sample, "inode_used", None)


def left_seconds(conn, data_dir: Path, account_id: str, generation: int, pending,
                 so_far: pass_time.PassTime) -> Optional[float]:
    """끝낸 바퀴가 없는 계정의 하는 중인 바퀴에 남은 시간 (초). 모르면 None."""

    mean = pass_time.left_seconds(None, pending, so_far)
    if not pending or not so_far.seconds or so_far.rough:
        return mean
    try:
        with store.session(Path(data_dir)) as samples:
            sample = store.latest_samples(samples, [account_id]).get(account_id)
        if sample is None or not sample.ok or not sample.inode_used:
            return mean
        counted = scan_store.measured_files(conn, account_id, generation)
        left = by_files(so_far.seconds, counted, sample.inode_used)
        if left is None:
            return mean
        roots = scan_store.seeded_roots(conn, account_id, scan_store.BASELINE, generation)
    except Exception:  # 어림이다 - 못 읽으면 예전 셈으로
        logger.debug("첫 바퀴의 파일 수를 읽지 못했습니다: %s", account_id, exc_info=True)
        return mean
    if roots and own_files(sample, posixpath.dirname(roots[0].rstrip("/"))) is not None:
        return left
    return left if mean is None else min(left, mean)
