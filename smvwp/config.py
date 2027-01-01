"""설정 파일(JSON) 로드/저장 및 계정 등록.

설정 포맷은 DESIGN.md 2부 4절 결정에 따라 JSON (stdlib만으로 충분,
`tomllib`은 검토 후 채택하지 않음). 데이터 디렉터리 안의 `config.json` 하나에
전역 설정(Settings)과 계정 목록(Account)을 함께 담는다.

쓰기는 항상 임시 파일 작성 후 `os.replace`로 교체하는 원자적 방식을 쓴다 —
쓰다가 중단돼도 기존 config.json이 깨지지 않도록 하기 위함 (DESIGN.md 1부의
"중단 시점이 언제든 재실행이 항상 안전해야 한다"는 불변식을 설정 파일에도
동일하게 적용).
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import MISSING, asdict, dataclass, field, fields
from datetime import date, datetime, timezone
from pathlib import Path
from typing import List, Optional

from . import atomic, i18n, paths, workflow
from .verify_files import DEFAULT_RULES as DEFAULT_VERIFY_RULES

logger = logging.getLogger(__name__)


class ConfigError(ValueError):
    pass


# 보기 전용으로 띄운 프로세스 (`gui --readonly`, 계정을 고른 창, 데이터 폴더에 쓸 수 없는 사람)
# - 설정을 읽기만 한다. 창이 여는 다른 창(스캔 세기 …)도 `load_config` 를 부르므로 하나하나
# 넘기지 않고 프로세스에 한 번 정한다 (`smvwp_cli.gui_start`).
_read_only = False


def set_read_only(on: bool) -> None:
    global _read_only
    _read_only = bool(on)


def is_read_only() -> bool:
    return _read_only


DEFAULT_COLLECTOR_INTERVAL_SECONDS = 15 * 60  # 15분 (DESIGN.md 2부 7절)
DEFAULT_NOTIFICATION_COOLDOWN_MINUTES = 60
DEFAULT_NOTIFICATION_MIN_TIER = "warn"
DEFAULT_SAMPLE_RETENTION_DAYS = 90

# 야간 상세 스캔(DESIGN.md 2부 8절 1번) 관련 기본값. DESIGN.md 1부 3절의
# 22:00~06:00 시간창 정책을 원칙만 계승해 새로 구현한다.
DEFAULT_DETAIL_SCAN_WINDOW_START_HOUR = 22
DEFAULT_DETAIL_SCAN_WINDOW_END_HOUR = 6
DEFAULT_DETAIL_TASK_TIMEOUT_SECONDS = 15 * 60  # 디렉터리 하나당 측정 예산
DEFAULT_DETAIL_SCAN_KEEP_GENERATIONS = 2
DEFAULT_DETAIL_SCAN_TOP_N = 15
DEFAULT_DETAIL_SCAN_MAX_DEPTH = 3

# 표시 언어 (i18n). 저장은 언어 코드로만 하고 라벨은 그때그때 만든다.
DEFAULT_LANGUAGE = i18n.DEFAULT_LANGUAGE

# 알림 전송 방식. 기본은 폐쇄망에서 가장 안전한 로컬 파일 outbox.
NOTIFY_MODE_OUTBOX = "outbox"
NOTIFY_MODE_COMMAND = "command"
NOTIFY_MODE_WEBHOOK = "webhook"
NOTIFY_MODE_DISABLED = "disabled"
NOTIFICATION_MODES = (
    NOTIFY_MODE_OUTBOX,
    NOTIFY_MODE_COMMAND,
    NOTIFY_MODE_WEBHOOK,
    NOTIFY_MODE_DISABLED,
)
DEFAULT_NOTIFICATION_MODE = NOTIFY_MODE_OUTBOX

# -- 계정 성격 -------------------------------------------------------------
#
# 프로젝트 계정과 백업 계정은 **무엇이 정상인가가 반대다.** 프로젝트 계정은
# 과제가 생겼다 끝나면서 오르내리는 것이 정상이고, 백업 계정은 단조 증가가
# 정상이다. 같은 눈으로 보면 둘 중 하나는 반드시 오독된다 - 백업 계정이 계속
# 는다고 놀라거나, 프로젝트 계정이 안 준다고 방치하거나.
#
# 지금 이 값이 실제로 갈라 놓는 것은 두 가지다:
#   1. 과제 생성(`*_run_*`) 감지 - 프로젝트 계정에서만 본다
#   2. (예정) 프로젝트 계정의 BACKUP 하위가 연결된 백업 계정에 잘 들어갔는지
#
# 기존 설정에는 이 값이 없으므로 기본은 `unset`이다. 여기서 임의로 'project'를
# 기본값으로 두지 않는 이유는 `created_by`와 같다 - **모르는 값을 지어내면
# 사용자는 그것이 확인된 값인 줄 안다.**
ACCOUNT_KIND_UNSET = "unset"
ACCOUNT_KIND_PROJECT = "project"
ACCOUNT_KIND_BACKUP = "backup"
ACCOUNT_KINDS = (ACCOUNT_KIND_UNSET, ACCOUNT_KIND_PROJECT, ACCOUNT_KIND_BACKUP)

# 야간 스캔을 계정 몇 개까지 동시에 돌릴지.
#
# ## 왜 직렬(1)이 아닌가 - 대상이 NFS이기 때문이다
#
# 로컬 디스크였다면 병렬은 seek 경합을 부르므로 직렬이 옳다. 그런데 반입
# 대상은 NFS다. 병목이 디스크 탐색이 아니라 **파일 하나당 getattr RPC 왕복**
# 이고, 메타데이터 연산은 읽기·쓰기와 달리 파이프라이닝이 되지 않는다.
# 지연을 감추는 방법은 동시 요청 수를 늘리는 것뿐이다.
#
# `du`는 디렉터리를 한 줄로 걷기 때문에 언제나 요청이 하나만 떠 있다. 실측
# 장비의 RPC 슬롯 상한은 128인데 직렬로는 그중 1개만 쓴다 - 대역폭도 CPU도
# 남는데 왕복 지연을 혼자 다 맞고 있는 상태다.
#
# ## 4인 근거
#
# 실기에서 `bench_parallel.csh`로 잰 값: 동시 2개 1.3배, 동시 4개 2.6배.
# 2->4 구간의 한계 효율이 100%라 4에서 포화가 아니다. 128 슬롯 대비로도
# 한참 낮다. 더 올릴 여지가 있지만, 서버 쪽 부담은 이쪽에서 관측할 수 없으므로
# (DESIGN.md 1부 2절 "부하에 대한 겸손함") 재 본 범위 안에서 멈춘다.
# ## 이 값은 이제 "동시 계정 수"가 아니라 "동시 **볼륨** 수"다
#
# 뒤이은 실측이 단위를 바꿔 놓았다. 같은 트리를 스레드로든 프로세스로든 더
# 쪼개도 4 위로는 안 빨라졌지만(36.0 / 35.7 / 37.1초), 서로 다른 볼륨 둘은
# 각자 제 속도로 돌아 처리량이 배가 됐다. NetApp 이 볼륨 단위로 처리 능력을
# 가르기 때문이다.
#
# 그래서 `nightly_scan.group_accounts_by_volume`이 계정을 볼륨별로 묶고,
# 이 값은 **묶음 몇 개를 동시에 돌릴지의 상한**이 됐다. 같은 볼륨에 몰린
# 계정은 값을 올려도 자동으로 하나씩 돈다 - 예전 주석이 걱정하던 "곱으로
# 늘어나는 동시 du"는 한 볼륨 안에서는 더 이상 일어나지 않는다.
#
# ## 기본값 8 (2026-12, 예전 1)
#
# 예전에는 "재 보지 않은 것을 기본으로 켜지 않는다"며 1이었다. 그 뒤 실기에서
# 서로 다른 export 둘을 동시에 돌려 세 번 쟀고 각자 속도를 지켰다(0.90 / 1.02 /
# 1.04). 그런데도 1로 두니 수십 TB 계정 10개 남짓에 한 바퀴가 며칠 걸렸다 - 밤의
# 장비와 파일러는 놀고 있었다.
#
# 볼륨이 달라도 **파일러는 같을 수 있다**(`ecfiler:/vol/a`와 `ecfiler:/vol/b`).
# 파일러 전체가 버거워지면 NFS 왕복 시간(rtt)이 먼저 오른다 - 스캔 중 터미널
# 한 줄과 `smvwp_cli.py load` 의 NFS 마운트 표가 그것을 보여 준다. 오르면 낮춘다.
DEFAULT_NIGHTLY_PARALLEL_ACCOUNTS = 8

# 설정 파일의 판. **옛 기본값이 그대로 박힌 값을 새 기본값으로 올리는 데** 쓴다.
#
# 설정 창에서 한 번이라도 저장하면 모든 설정이 config.json 에 적힌다 (`save_config`).
# 그러면 기본값을 바꿔도 이미 깔린 곳에는 들어가지 않는다 - 2026-11-30 에
# `checkpoint_workers` 를 4 -> 8 로 올렸지만 실기 설정 파일에는 4 가 적혀 있었다.
# 판이 오르면, 적힌 값이 **그 판 전의 기본값과 같을 때만** 새 기본값으로 바꾼다.
# 사람이 일부러 고른 다른 값은 건드리지 않는다 (옛 기본값과 같은 값을 일부러 고른
# 것은 가릴 수 없다 - 그때는 설정 창에서 다시 고르면 된다).
#
# 판은 설정이 아니라 파일의 표식이다 - config.json 의 `settings` 안에 `settings_revision`
# 으로 적고(`save_config`), 설정 값(`Settings`)에는 들지 않는다.
SETTINGS_REVISION = 2
DEFAULT_UPGRADES = {
    1: (
        ("checkpoint_workers", 4, 8),
        ("nightly_parallel_accounts", 1, 8),
        ("weekend_parallel_accounts", 1, 8),
    ),
    # 2026-12-24 - 빈 갈래가 놀지 않게 (2026-12-16 사용자 "같은 볼륨 계정 2~3개씩 함께 돌려도 좋음")
    2: (
        ("night_volume_accounts", 2, 3),
    ),
}


def upgrade_defaults(values: dict, revision) -> "list":
    """`values` 를 그 자리에서 올리고, 올린 것 `[(이름, 옛, 새)]` 을 돌려준다."""

    try:
        revision = int(revision)
    except (TypeError, ValueError):
        revision = 0
    changed = []
    for step in sorted(DEFAULT_UPGRADES):
        if step <= revision:
            continue
        for name, old, new in DEFAULT_UPGRADES[step]:
            if name in values and values[name] == old:
                values[name] = new
                changed.append((name, old, new))
    return changed


# 계정 **하나 안에서** 체크포인트를 동시에 몇 개 처리할지.
#
# 이것이 실질적인 동시 `du` 개수다. 실기 실측: 같은 트리에서 병렬
# walker(`gdu`)가 `du`보다 4배 빨랐다 - 서버가 아니라 우리 요청 방식이
# 병목이라는 뜻이다. `du`는 한 줄로 걸어 RPC 슬롯 128 중 1개만 쓴다.
#
# 계정 병렬 대신 이쪽을 기본으로 삼는 이유: 밤을 다 먹는 큰 계정 하나가
# 문제였는데, 계정 병렬은 그 계정을 전혀 도와주지 못한다. 체크포인트 병렬은
# 그 계정 안의 디렉터리들을 동시에 돌므로 바로 듣는다.
#
# 8: 예전 실측에서는 4 넘어 평평했지만(1.65배), 밤에는 사람이 없어 요청을 더 띄워도
# 방해받을 사람이 없다 - 실기에서 4·8 을 계정당 초당 처리량으로 다시 견준다
# (계정관리 설정 '계정 안 동시 작업').
DEFAULT_CHECKPOINT_WORKERS = 8

# 상세 스캔을 무엇으로 재는가.
#
# "python" = 파이썬 순회(`walker`), "du" = `du -k` 실행.
#
# ## 파이썬 순회를 기본으로 삼은 근거
#
# 반입 장비 실측(같은 계정, 찬 캐시): `du -sk` 75.4~87.8초 대 순회 36초.
# 그리고 **합계가 정확히 일치했다** - 둘 다 `st_blocks`(실제 점유 블록)를
# 세고 하드링크를 한 번만 세기 때문이다.
#
# 빠른 이유는 CPU 가 아니라 동시성이다. `du` 는 디렉터리를 한 줄로 걸어
# RPC 슬롯 128 중 1개만 쓰는데, 순회는 여러 요청을 동시에 띄워 왕복 지연을
# 감춘다. 야간에 빨리 끝나는 것이 곧 아침 업무에 걸치지 않는 것이다.
#
# ## 대신 잃는 것
#
# `du` 는 별도 프로세스라 `nice`/`ionice` 로 우선순위를 낮출 수 있었다.
# 순회는 이 프로세스 안에서 돌아 그 접두사가 듣지 않는다 - 낮추고 싶으면
# cron 항목 자체를 `nice -n 10 ...` 로 건다.
#
# 되돌리려면 이 값을 "du" 로 두면 된다. 두 엔진은 같은 자리에 그대로 바꿔
# 끼워지므로(`detail_scan.measure_tree`) 다른 설정은 건드릴 필요가 없다.
SCAN_ENGINE_DU = "du"
SCAN_ENGINE_PYTHON = "python"
SCAN_ENGINES = (SCAN_ENGINE_DU, SCAN_ENGINE_PYTHON)
DEFAULT_SCAN_ENGINE = SCAN_ENGINE_PYTHON

# 주말 밤에 쓸 동시 실행 볼륨 수.
#
# **기본값은 평일과 같다.** 야간에는 결재 등 예외적인 경우가 아니면 평일에도
# 사람이 없다는 것이 운영 쪽 판단이라, 요일로 세기를 가를 이유가 없다.
#
# 그래도 값을 따로 두는 이유: 야간 작업이 잡힌 기간에 평일만 낮추는 식으로
# 쓸 여지를 남긴다. 두 값이 같으면 `scan_window.ends_on_weekend` 판정은
# 그대로 돌지만 결과가 갈리지 않는다 - 밤 성격은 계속 기록되므로 주간
# 보고서의 평일/주말 부하 비교는 유효하다. 오히려 **같은 병렬도로 돌 때의
# 비교**라 배경 부하 차이가 더 깨끗하게 드러난다.
DEFAULT_WEEKEND_PARALLEL_ACCOUNTS = DEFAULT_NIGHTLY_PARALLEL_ACCOUNTS

# 스캔 중 리소스를 몇 초마다 찍을지. 체크포인트 하나가 15분까지 갈 수 있어
# "체크포인트가 끝날 때마다"로는 그 15분 안에서 무슨 일이 있었는지 못 본다.
DEFAULT_LOAD_SAMPLE_INTERVAL_SECONDS = 30
DEFAULT_LOAD_SAMPLE_RETENTION_DAYS = 30

# 상시 서버 부하 표본(수집기가 15분마다 뜨는 것)을 얼마나 보관할지.
#
# 스캔 중 표본(30초 주기)보다 훨씬 오래 둔다. 촘촘한 쪽은 "그날 밤 어디서
# 튀었나"를 보는 것이라 지나면 값이 없지만, 이쪽은 **평소 이 서버가 어떤
# 모습인가**를 쌓는 것이라 길수록 낫다. 계절이나 프로젝트 주기에 따라 서버가
# 어떻게 달라지는지는 한 달로는 안 보인다.
#
# 하루 96벌 x (표본 1 + 프로세스 10 + 마운트 몇) 이라 90일이어도 십만 행
# 남짓이다.
DEFAULT_SERVER_SAMPLE_RETENTION_DAYS = 90


@dataclass
class Settings:
    collector_interval_seconds: int = DEFAULT_COLLECTOR_INTERVAL_SECONDS
    notification_cooldown_minutes: int = DEFAULT_NOTIFICATION_COOLDOWN_MINUTES
    notification_min_tier: str = DEFAULT_NOTIFICATION_MIN_TIER
    sample_retention_days: int = DEFAULT_SAMPLE_RETENTION_DAYS
    df_timeout_seconds: int = 10
    detail_scan_window_start_hour: int = DEFAULT_DETAIL_SCAN_WINDOW_START_HOUR
    detail_scan_window_end_hour: int = DEFAULT_DETAIL_SCAN_WINDOW_END_HOUR
    # 주말에는 금요일 start_hour 부터 월요일 end_hour 까지 쭉 돈다 (`scan_window.weekend_block`).
    # 주말 낮에는 사람이 거의 없어, 한 밤에 못 끝나는 큰 계정이 이틀 낮을 놀지 않게.
    detail_scan_weekend_through: bool = True
    # 공휴일 - 고른 날은 주말처럼 전날 start_hour 부터 다음 날 end_hour 까지 쭉 돈다 (주말과
    # 붙으면 한 덩어리). `"YYYY-MM-DD"` 글의 배열, 계정관리 설정 '스캔 일정' 에서 고른다
    # (2026-12-06 사용자 결정). 주말 이어 돌기를 꺼도 고른 날은 이어 돈다.
    detail_scan_holidays: List[str] = field(default_factory=list)
    # 법정공휴일 (`legal_holidays` - 설날 · 추석 · 대체공휴일 · 선거일 · 노동절 · 제헌절 …) 도 주말처럼 쭉 돈다
    # (2026-12-16 사용자 "주말에 법정공휴일도 넣어 줘야"). 위에서 고른 날에 더해진다.
    detail_scan_legal_holidays: bool = True
    # 검증별 - 이름 규칙 `[{kind, log, result}]` (`verify_files`, 2026-12-13 사용자 결정). 순회가
    # 이미 읽는 이름에 맞춰 볼 뿐이라 부하가 늘지 않는다. 설정 파일에서 고친다.
    verify_rules: List[dict] = field(default_factory=lambda: [dict(rule) for rule in DEFAULT_VERIFY_RULES])
    # 폴더 이름 규칙 (`workflow`) - 이름에 이 글이 들면 run 폴더, run 바로 아래의 단계 폴더들(작업 차례대로), 그 가운데
    # 백업본을 두는 곳. 파트마다 이름이 다르면 설정 파일에서 고친다. 고친 뒤 첫 바퀴는 run 이 모두 '모름' 으로 나온다.
    run_dir_marks: List[str] = field(default_factory=lambda: list(workflow.DEFAULT_RUN_MARKS))
    run_stage_dirs: List[str] = field(default_factory=lambda: list(workflow.DEFAULT_STAGE_DIRS))
    run_backup_dir: str = workflow.DEFAULT_BACKUP_DIR
    detail_task_timeout_seconds: int = DEFAULT_DETAIL_TASK_TIMEOUT_SECONDS
    detail_scan_keep_generations: int = DEFAULT_DETAIL_SCAN_KEEP_GENERATIONS
    detail_scan_top_n: int = DEFAULT_DETAIL_SCAN_TOP_N
    # `du -k --max-depth=N`. 출력(=DB 행)만 제한하고 크기 계산은 전체를
    # 돈다. 깊게 잡을수록 트리 화면이 자세해지지만 행이 기하급수로 는다.
    detail_scan_max_depth: int = DEFAULT_DETAIL_SCAN_MAX_DEPTH
    # 어느 계정도 이 날수를 넘겨 못 보는 일은 없게 한다. 야간 스캔은 마지막 스캔
    # 뒤로 많이 변한 계정을 먼저 도는데(`scan_order`), 그것만으로는 그대로인 계정이
    # 끝없이 밀릴 수 있다 - 이 날수가 지난 계정은 변한 계정보다 먼저 돈다.
    detail_scan_max_age_days: int = 14
    # 순회가 크기와 함께 남기는 것의 기준 (파이썬 순회 엔진만).
    # - 이 날수 넘게 안 바뀐 파일을 '오래된 것' 으로 센다 (정리 후보를 찾는 근거).
    # - 깊이 제한(`detail_scan_max_depth`) 아래라도 이 크기를 넘는 폴더는 남긴다.
    #   0 이면 깊이만 본다. 줄 수는 크기로 묶인다 - 50GB 면 30TB 계정에서 층마다
    #   많아야 600줄.
    detail_scan_cold_days: int = 180
    # 백업 계정은 시각이 그대로인 폴더를 다시 읽지 않는다 (`dir_memo`, 2026-12-13) - 그래도 폴더마다
    # 이 날수에서 그 두 배 사이에 한 번은 다시 읽는다. 0 이면 끔 (늘 다 읽음).
    backup_reread_days: int = 30
    # 계정 바로 아래 폴더 크기의 이력을 며칠 남기나 (용량 변화 표의 '추세' 칸).
    folder_history_days: int = 730
    detail_scan_deep_min_kb: int = 50 * 1024 * 1024  # 50GB
    # run 폴더 안에서는 이 크기를 넘는 폴더를 깊이와 무관하게 남긴다 - run 폴더 화면에서
    # run 을 누르면 그 안의 큰 폴더를 펼쳐 보인다. 0 이면 끈다. 줄 수는 크기로 묶인다 -
    # 1GB 면 2TB 짜리 run 에서도 층마다 많아야 2000줄.
    detail_scan_run_min_kb: int = 1024 * 1024  # 1GB
    # 평평한 목록(증가 경로)에 보여줄 최대 깊이.
    #
    # 0 = 측정 단위(계정 바로 아래 디렉터리)만. 1 이상으로 올리면 부모와 자식이
    # 나란히 나와 **합계가 중복**된다 - 300GB짜리 부모와 그 안의 280GB짜리
    # 자식이 같은 목록에 뜨면 "무엇이 큰가"를 읽을 수 없다. 파고드는 것은
    # 평평한 목록이 아니라 트리 화면이 할 일이다.
    growth_list_max_depth: int = 0
    # 야간 스캔에서 동시에 도는 **갈래** 수의 상한 (1 = 직렬) - 갈래마다 계정 하나. 빈 갈래는 도는 계정이
    # 가장 적은 볼륨의 계정부터 집는다 (`lane_queue`). 위 상수의 주석 참고.
    nightly_parallel_accounts: int = DEFAULT_NIGHTLY_PARALLEL_ACCOUNTS
    # 밤 · 주말 · 공휴일에 한 볼륨에서 함께 도는 계정 수 (1 = 예전처럼 하나씩). 2026-12-16 사용자 "같은 볼륨에
    # 있는 계정 2~3개씩 함께 돌려도 좋음 - 밤은 명백히 사람이 없을 것, 주말 주간엔 출근해도". 판 .23.3 까지는
    # 주말 · 공휴일이 이 값과 무관하게 하나씩이라 볼륨 수보다 갈래가 많으면 놀았다 - 2026-12-20 결정 "금 22시 ~
    # 월 06시는 평일 밤처럼" 대로 같이 쓴다 (2026-12-24). 평일 낮은 하나씩 (`nightly_scan.night_per_volume`).
    night_volume_accounts: int = 3
    # 계정 하나 안에서 동시에 띄울 요청 수. `du` 엔진에서는 동시 `du` 프로세스
    # 수이고, 파이썬 순회에서는 순회 스레드 수다 - 어느 쪽이든 "이 계정에서
    # 파일서버에 동시에 몇 개를 물어보는가"라는 뜻은 같다.
    checkpoint_workers: int = DEFAULT_CHECKPOINT_WORKERS
    # 볼륨 묶음을 동시에 돌 때 묶음마다 프로세스를 따로 (`nightly_scan._run_groups_in_processes`).
    # 끄면 예전처럼 한 프로세스 안의 스레드 - 코어 하나에 막힌다.
    scan_in_processes: bool = True
    # 낮 스캔 (`smvwp_cli.py scan --daytime`, cron 이 06~21시 매시 띄운다). 이번 하루에 밤이
    # 못 끝낸 계정만 약하게 잇고, 부하가 문턱을 넘으면 잦아들 때까지 쉰다 (`loadwatch`).
    daytime_scan: bool = True
    daytime_parallel_volumes: int = 1
    daytime_walk_workers: int = 2
    # 과부하 문턱 - 터미널 1분 줄의 판정. 부하 안전장치(`loadguard`)는 쉴 때와 견주고, 이 문턱은 '쉴 때도
    # 무거운가(남의 부하)' 와 왕복 문턱의 절반(쉴 때를 모를 때)에 쓴다. 낮에는 남 CPU 도.
    daytime_max_others_cpu_pct: int = 60
    daytime_max_blocked_others: int = 4
    daytime_max_nfs_rtt_ms: int = 20
    # 밤 · 주말에도 부하 안전장치를 세우나 (`loadguard`, 2026-12-16 - 낮은 늘). 10초마다 부하 시험과 같은
    # 기준으로 재고 30초 걸리면 바로 멈춰 1분 지켜본 뒤 낮춰 다시 건다. 끄면 판정을 줄에 찍기만 한다.
    # (2026-12-07 ~ 12-15 에는 1분 판정 3분이면 동시 볼륨만 낮추던 `NightGovernor` 였다.)
    night_load_guard: bool = True
    # 상세 스캔을 무엇으로 재는가 ("python" | "du"). 위 상수의 주석 참고.
    scan_engine: str = DEFAULT_SCAN_ENGINE
    # GUI 가 야간 시간창에 스스로 상세 스캔을 시작하는가.
    #
    # **기본은 꺼짐**이다. 정규 경로는 cron(`setup_cron.csh`)이고, 그쪽은 사람이
    # 없어도 돈다. 이 값을 켜면 cron 없이 창만으로 밤 스캔이 돌고 창을 닫으면
    # 같이 멈추는데, 그 대가로 **아무도 창을 안 켜 둔 밤은 통째로 빈다.**
    #
    # 둘 다 켜 두어도 안전하다 - `scan_lock`이 프로세스를 가로질러 하나만 돌게
    # 막는다. 다만 그러면 "창을 닫으면 멈춘다"는 성립하지 않는다.
    gui_auto_nightly_scan: bool = False
    # 주말 밤(=끝나는 아침이 토/일인 밤)에 쓸 동시 볼륨 수. 위 상수 참고.
    weekend_parallel_accounts: int = DEFAULT_WEEKEND_PARALLEL_ACCOUNTS
    # 스캔 중 리소스 표본 주기와 보관 기간.
    load_sample_interval_seconds: int = DEFAULT_LOAD_SAMPLE_INTERVAL_SECONDS
    load_sample_retention_days: int = DEFAULT_LOAD_SAMPLE_RETENTION_DAYS
    # 상시 서버 부하 표본(수집기가 15분마다)의 보관 기간. 위 상수 참고.
    server_sample_retention_days: int = DEFAULT_SERVER_SAMPLE_RETENTION_DAYS
    # 부하를 만든 프로세스의 **명령줄**까지 남길지.
    #
    # 남기면 "어떤 작업이 서버를 쓰고 있었나"에 훨씬 잘 답한다 - 이름만으로는
    # `python` 이 수십 개 나올 뿐이다. 다만 그 명령줄에는 **다른 사용자의 작업
    # 내용이 그대로 들어간다** (프로젝트 이름, 파일 경로 등). 이것을 남길지는
    # 운영하는 쪽이 정할 일이라 스위치를 둔다. 끄면 프로세스 이름과 사용자만
    # 남는다.
    record_process_cmdline: bool = True
    language: str = DEFAULT_LANGUAGE
    # 알림 채널. command/webhook은 사내 endpoint가 있을 때만 쓰고, 설정하지
    # 않으면 outbox 그대로 동작한다.
    notification_mode: str = DEFAULT_NOTIFICATION_MODE
    notification_command: List[str] = field(default_factory=list)
    notification_webhook_url: str = ""
    notification_timeout_seconds: int = 10
    # 이 사용률 이상이면 cooldown을 무시하고 **매 수집마다 즉시** 알린다.
    # 등급(긴급 98%)과 따로 두는 이유: 등급은 '어느 색으로 보여줄까'의 기준이고
    # 이 값은 '조용히 있어도 되는가'의 기준이라 성격이 다르다. 98%에서 한 시간에
    # 한 번은 적절하지만 99%를 넘으면 그 한 시간 안에 꽉 찬다.
    immediate_notify_pct: float = 99.0
    # quota 조회 argv (shell 없이 실행). 비어 있으면 quota 열은 '-'로 남는다.
    quota_command: List[str] = field(default_factory=list)
    # 보고서 / 정리 후보 기준
    weekly_report_weekday: int = 4  # 월=0 ... 금=4 (Python weekday 기준)
    cleanup_min_size_kb: int = 100 * 1024 * 1024  # 100GB
    report_retention_days: int = 365
    # 알림 감사 기록(`notify_audit/`)과 상세 스캔 실행 기록(`scan_runs`)을 남기는 날 수.
    # 예전에는 정리 코드가 없어 끝없이 쌓였다 - 1년 (2026-12-06 사용자 결정). 이 도구가 쓴
    # 기록만 지운다. 수집기가 하루 한 번 (`cycle`).
    history_retention_days: int = 365
    # 검색 인덱스 (계정별 opt-in, 기본 꺼짐)
    search_result_limit: int = 500
    # '많이 늘었다' 의 문턱 (`notable.growth_threshold_kb`): 계정 크기의
    # `growth_notice_pct` % 와 `growth_alert_min_kb` 가운데 큰 쪽. 홈의 급증 줄, 상세
    # 스캔 요약의 '살펴볼 것', 경로 급증 알림이 모두 이 값을 쓴다. 통계 추정이 아니라
    # 설명할 수 있는 단순한 값이다 ("계정의 2% 또는 100GB 넘게").
    growth_alert_min_kb: int = 100 * 1024 * 1024  # 100GB (바닥값)
    growth_notice_pct: float = 2.0                # 0 이면 바닥값만
    growth_alert_enabled: bool = True
    # 관리자 PIN 해시 (평문 아님). 비어 있으면 기본 PIN을 쓴다.
    admin_pin_hash: str = ""
    # cron · 수집 · 스캔 · 설정을 바꿀 수 있는 OS 계정 (쉼표로 여럿, `smvwp.admin_user`).
    # 다른 계정은 창이 보기 전용으로 뜨고 바꾸는 명령은 멈춘다. 비우면 처음 값 (2026-12-08).
    admin_users: str = "jioh"
    # FULL 도달 예측 (15분 표본 최소제곱 회귀). 최소 표본을 기대치보다 낮게
    # 잡은 이유는 cron 누락이나 재시작으로 표본이 빠져도 예측이 통째로 멈추지
    # 않게 하기 위함이다.
    full_prediction_enabled: bool = True
    full_prediction_window_hours: int = 3       # 임박 판정 창 (기대 12표본)
    full_prediction_min_samples: int = 4
    full_warn_hours: int = 6                    # 이 시간 내 FULL -> 경고
    full_critical_hours: int = 2                # 이 시간 내 FULL -> 긴급
    trend_short_days: int = 7                   # 단기 추세 (기대 672표본)
    trend_short_min_samples: int = 24           # 6시간치
    trend_long_days: int = 30                   # 장기 추세 (기대 2880표본)
    trend_long_min_samples: int = 96            # 1일치
    full_prediction_max_years: int = 10         # 이보다 먼 예상은 '예측 불가'
    # 급증 판정도 같은 3시간 창을 쓴다 (창을 나누면 설명만 어려워진다).
    capacity_surge_min_kb: int = 100 * 1024 * 1024  # 100GB
    # 수집 신선도 감시. cron이 조용히 안 도는 상황을 잡기 위한 것이라 판정을
    # 넉넉하게 잡는다 - 한두 번 밀린 것으로 경고하면 경고가 일상이 되어
    # 아무도 안 본다.
    freshness_enabled: bool = True
    freshness_stale_multiplier: int = 4      # 최신 표본이 간격의 N배보다 오래되면 지연
    freshness_window_hours: int = 24         # 커버리지를 볼 창
    freshness_min_coverage_pct: int = 50     # 이 미만이면 수집기가 안 도는 것으로 의심
    freshness_min_expected_samples: int = 8  # 창 안 기대 표본이 이보다 적으면 판정 보류


def _current_user() -> str:
    """등록한 사람으로 기록할 OS 계정명. 못 알아내면 빈 문자열."""

    try:
        import getpass

        return getpass.getuser()
    except Exception:  # pragma: no cover - 환경변수가 전혀 없는 경우
        return ""


@dataclass
class Account:
    name: str
    path: str
    enabled: bool = True
    account_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    # 등록한 사람의 OS 계정. 파트마다 담당자가 한둘씩 있는 운영 형태라, 나중에
    # "이 계정 누가 넣었지"를 물어볼 곳이 필요하다. 인증 수단이 아니라 메모다
    # (OS 사용자명은 위조할 수 있고, 이 앱은 그것을 검증하지 않는다).
    created_by: str = field(default_factory=lambda: _current_user())
    # 검색 인덱싱은 계정별 opt-in (기본 꺼짐) - 이름 인덱스는 별도 DB를 꽤
    # 차지할 수 있으므로 필요한 계정만 켠다.
    search_indexing: bool = False
    # 이 계정이 프로젝트 계정인지 백업 계정인지 (ACCOUNT_KINDS 참고).
    kind: str = ACCOUNT_KIND_UNSET
    # 프로젝트 계정일 때, 이 계정의 백업이 들어가는 백업 계정의 account_id.
    # 백업 계정 쪽에는 채우지 않는다 (방향이 있는 관계다). 지금은 화면과
    # 보고서에 표시만 하고, 나중에 "BACKUP 하위가 저기에 정말 들어갔는가"를
    # 대조하는 데 쓴다.
    backup_account_id: str = ""
    # 백업 계정일 때, 그 안에서 백업이 담기는 위치 (계정 경로 아래 절대 경로들). 백업 계정은 이 아래만,
    # 새로 쓰인 것만 잰다 - 계정 전체는 재지 않는다 (2026-12-18 사용자 "새로 생긴 dir 기준으로만" · "계정
    # 전체가 아니라 계정 설정에 담기는 위치를 줄 거야"). 평일 낮에, 그리고 밤에는 프로젝트가 비운 갈래에서.
    # 비어 있으면 그 백업 계정은 재지 않고 홈이 적으라고 알린다 (`nightly_scan.scan_roots`).
    backup_roots: List[str] = field(default_factory=list)

    @property
    def kind_is_project(self) -> bool:
        return self.kind == ACCOUNT_KIND_PROJECT

    @property
    def kind_is_backup(self) -> bool:
        return self.kind == ACCOUNT_KIND_BACKUP


@dataclass
class AppConfig:
    settings: Settings
    accounts: List[Account]
    # 계정 일부만 띄운 창 (`scope.narrow`) 이면 전체 계정 - 결과 파일의 지문을 맞출 때 쓴다.
    # 이것이 있는 설정은 저장하지 않는다 (고른 계정만 남고 나머지가 지워진다). 보통은 None.
    all_accounts: Optional[List[Account]] = None
    # 고른 계정의 이름 (세트 이름, 아니면 '계정 지정') - 창 제목에 보인다.
    scope_label: str = ""


def config_file(data_dir: Path) -> Path:
    return data_dir / "config.json"


# 숫자 설정이 받을 수 있는 범위 `(이름, 최소, 최대, 덧붙일 말)`. 최대가 None 이면
# 위로 열려 있다.
#
# **설정을 하나 더하면 여기 한 줄을 더한다** (빠뜨리면 시험이 잡는다). 예전에는
# 설정마다 if 문 하나였고 문장도 설정마다 모양이 조금씩 달랐다. 범위 밖이면
# 이름과 범위를 담아 ConfigError 를 낸다 - 손으로 고친 config.json 이 잘못됐을
# 때 사람이 보는 문장이다.
_NUMBER_RANGES = (
    ("collector_interval_seconds", 60, None, ""),
    ("notification_cooldown_minutes", 0, None, ""),
    # 0 이면 수집할 때마다 df 이력이 전부 지워진다 (`store.prune_old_samples`).
    ("sample_retention_days", 1, None, ""),
    ("df_timeout_seconds", 1, None, ""),
    ("detail_scan_window_start_hour", 0, 23, ""),
    ("detail_scan_window_end_hour", 0, 23, ""),
    ("detail_task_timeout_seconds", 10, None, ""),
    ("detail_scan_keep_generations", 1, None, ""),
    ("detail_scan_top_n", 1, 200, ""),
    ("detail_scan_max_depth", 1, 12, ""),
    # 음수면 증가 경로 목록이 말없이 텅 빈다.
    ("growth_list_max_depth", 0, None, ""),
    # 상한을 16으로 둔 것은 임의값이 아니다 - 계정 수만큼 du를 동시에 띄우면
    # 파일서버가 감당하는 범위를 넘어설 수 있고, 이 프로그램이 장애의 원인이
    # 되는 것이 가장 나쁜 실패다. 실측용으로 충분히 넓으면서 사고는 막는 선.
    ("nightly_parallel_accounts", 1, 16, ""),
    ("night_volume_accounts", 1, 3, ""),
    ("weekend_parallel_accounts", 1, 16, ""),
    # 상한을 32로 둔 근거: 실기의 RPC 슬롯 상한이 128이고, 순회는 32코어 중
    # 0.19코어(0.6%)밖에 안 쓴다. 즉 우리 쪽에는 여유가 많고 천장은 파일서버에
    # 있다. 그렇다고 128을 열어 주지는 않는다 - 서버 쪽 부담은 이 프로세스에서
    # 관측할 수 없으므로(DESIGN.md 1부 2절), 진단으로 재 본 범위까지만 연다.
    ("checkpoint_workers", 1, 32, ""),
    ("daytime_parallel_volumes", 1, 16, ""),
    ("daytime_walk_workers", 1, 32, ""),
    ("daytime_max_others_cpu_pct", 1, 100, ""),
    ("daytime_max_blocked_others", 0, 10000, ""),
    ("daytime_max_nfs_rtt_ms", 1, 100000, ""),
    ("load_sample_interval_seconds", 5, None, ""),
    ("load_sample_retention_days", 1, None, ""),
    ("server_sample_retention_days", 1, None, ""),
    ("notification_timeout_seconds", 1, None, ""),
    # 끄는 값은 0 하나다 (README). 음수나 100 넘는 값도 결과는 꺼짐이지만
    # 오타일 가능성이 커서 말하고 멈춘다.
    ("immediate_notify_pct", 0, 100, "0이면 끔"),
    ("weekly_report_weekday", 0, 6, "0=월 ~ 6=일"),
    ("cleanup_min_size_kb", 0, None, ""),
    ("report_retention_days", 1, None, ""),
    ("history_retention_days", 1, None, ""),
    ("search_result_limit", 1, 10000, ""),
    ("growth_alert_min_kb", 0, None, ""),
    ("growth_notice_pct", 0, 100, "0이면 바닥값만"),
    ("detail_scan_max_age_days", 1, None, ""),
    ("detail_scan_cold_days", 1, None, ""),
    ("backup_reread_days", 0, None, "0이면 끔"),
    ("folder_history_days", 30, None, ""),
    ("detail_scan_deep_min_kb", 0, None, "0이면 깊이만"),
    ("detail_scan_run_min_kb", 0, None, "0이면 끔"),
    ("full_prediction_window_hours", 1, None, ""),
    ("full_prediction_min_samples", 2, None, "회귀에 최소 2점 필요"),
    ("trend_short_min_samples", 2, None, "회귀에 최소 2점 필요"),
    ("trend_long_min_samples", 2, None, "회귀에 최소 2점 필요"),
    ("full_prediction_max_years", 1, None, ""),
    ("capacity_surge_min_kb", 0, None, ""),
    ("freshness_stale_multiplier", 2, None, "cron 지연 여유"),
    ("freshness_window_hours", 1, None, ""),
    ("freshness_min_coverage_pct", 0, 100, ""),
    ("freshness_min_expected_samples", 1, None, ""),
)


def _check_kinds(settings: Settings) -> None:
    """값의 종류가 기본값과 같은지 본다 - 숫자 자리에는 숫자, 켜고 끄는 자리에는
    true/false.

    손으로 고친 config.json 에서 가장 흔한 실수는 따옴표다. 숫자 자리의 `"60"` 은
    예전에는 비교에서 TypeError 를 내 프로그램이 그냥 죽었고, 켜고 끄는 자리의
    `"false"` 는 **글자라서 참으로 읽혀** 끄려던 기능을 켰다.

    0/1 은 false/true 로 받아 준다. 뜻이 분명한데 거절하면, 그렇게 적어 둔 곳은
    새 판으로 갈아 끼운 다음 날부터 수집이 멈춘다.

    종류를 기본값에서 읽으므로 설정을 새로 더해도 여기에 적을 것은 없다."""

    for spec in fields(Settings):
        default = spec.default if spec.default is not MISSING else spec.default_factory()
        value = getattr(settings, spec.name)
        if isinstance(default, bool):
            if isinstance(value, bool):
                continue
            if isinstance(value, int) and value in (0, 1):
                setattr(settings, spec.name, bool(value))
                continue
            raise ConfigError(_kind_message(spec.name, "true 또는 false", value))
        if isinstance(default, (int, float)):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                continue
            raise ConfigError(_kind_message(spec.name, "숫자", value))


def _kind_message(name: str, expected: str, value) -> str:
    shown = json.dumps(value, ensure_ascii=False, default=repr)
    hint = " - 따옴표 없이 적습니다" if isinstance(value, str) else ""
    return f"{name} 값은 {expected}여야 합니다{hint} (지금: {shown})"


def _check_number_ranges(settings: Settings) -> None:
    """`_NUMBER_RANGES` 를 하나씩 본다. 처음 걸린 것에서 멈춘다."""

    for name, low, high, note in _NUMBER_RANGES:
        value = getattr(settings, name)
        suffix = f" ({note})" if note else ""
        if high is not None and not low <= value <= high:
            raise ConfigError(f"{name} 값은 {low}~{high} 사이여야 합니다{suffix}")
        if high is None and value < low:
            floor = "음수일 수 없습니다" if low == 0 else f"{low} 이상이어야 합니다"
            raise ConfigError(f"{name} 값은 {floor}{suffix}")


def holiday_list(value) -> List[str]:
    """공휴일 목록을 고른다 - `"YYYY-MM-DD"` 글의 배열, 겹친 것은 하나로, 날짜 차례로."""

    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError('detail_scan_holidays는 "YYYY-MM-DD" 글의 배열이어야 합니다')
    days = set()
    for item in value:
        try:
            days.add(date.fromisoformat(item.strip()).isoformat())
        except ValueError:
            raise ConfigError(
                f'detail_scan_holidays에 날짜가 아닌 것이 있습니다: "{item}" (YYYY-MM-DD 로 적습니다)'
            ) from None
    return sorted(days)


def verify_rule_list(value) -> List[dict]:
    """검증별 이름 규칙 - `[{"kind": "DRC", "log": "drc*log", "result": "*sum"}, ...]`.

    종류 · 로그 무늬는 꼭 있어야 하고 결과 무늬는 없어도 된다 (로그만 모은다)."""

    message = 'verify_rules는 {"kind": 종류, "log": 로그 이름 무늬, "result": 결과 이름 무늬} 의 배열이어야 합니다'
    if not isinstance(value, list):
        raise ConfigError(message)
    rules = []
    for item in value:
        if not isinstance(item, dict) or not all(
                isinstance(item.get(key, ""), str) for key in ("kind", "log", "result")):
            raise ConfigError(message)
        kind, log = item.get("kind", "").strip(), item.get("log", "").strip()
        if not kind or not log:
            raise ConfigError(message + f" (종류 · 로그 무늬가 빈 것: {json.dumps(item, ensure_ascii=False)})")
        rules.append({"kind": kind, "log": log, "result": item.get("result", "").strip()})
    return rules


def name_list(key: str, value) -> List[str]:
    """폴더 이름(조각) 목록 - 빈 글이나 `/` 가 들면 안 된다 (빈 글은 모든 이름에 들어 있다)."""

    if not isinstance(value, list) or not value or not all(
            isinstance(item, str) and item.strip() and "/" not in item for item in value):
        raise ConfigError(f"{key}는 폴더 이름의 배열이어야 합니다 (빈 것 · '/' 가 든 것은 안 됩니다)")
    return [item.strip() for item in value]


def _settings_from_dict(raw: dict) -> Settings:
    known = Settings.__dataclass_fields__
    values = {key: value for key, value in raw.items() if key in known}
    for name, old, new in upgrade_defaults(values, raw.get("settings_revision", 0)):
        logger.info("설정 %s: 옛 기본값 %s -> 새 기본값 %s", name, old, new)
    settings = Settings(**values)
    _check_kinds(settings)
    _check_number_ranges(settings)

    from .tiers import LABELS

    if settings.notification_min_tier not in LABELS:
        raise ConfigError("notification_min_tier가 올바른 등급이 아닙니다")
    if settings.scan_engine not in SCAN_ENGINES:
        raise ConfigError(
            "scan_engine은 " + " 또는 ".join(SCAN_ENGINES) + "여야 합니다"
        )
    if not i18n.is_supported(settings.language):
        # 언어는 잘못돼도 앱을 막지 않고 기본값으로 되돌린다 - 표시 문제일 뿐
        # 데이터 무결성 문제가 아니기 때문.
        settings.language = i18n.DEFAULT_LANGUAGE
    if settings.notification_mode not in NOTIFICATION_MODES:
        raise ConfigError(
            f"notification_mode는 {', '.join(NOTIFICATION_MODES)} 중 하나여야 합니다"
        )
    if not isinstance(settings.notification_command, list) or not all(
        isinstance(part, str) for part in settings.notification_command
    ):
        raise ConfigError("notification_command는 문자열 배열이어야 합니다")
    if settings.notification_mode == NOTIFY_MODE_COMMAND and not settings.notification_command:
        raise ConfigError("notification_mode가 command면 notification_command가 필요합니다")
    if settings.notification_mode == NOTIFY_MODE_WEBHOOK and not settings.notification_webhook_url:
        raise ConfigError("notification_mode가 webhook이면 notification_webhook_url이 필요합니다")
    if not isinstance(settings.quota_command, list) or not all(
        isinstance(part, str) for part in settings.quota_command
    ):
        raise ConfigError("quota_command는 문자열 배열이어야 합니다")
    settings.detail_scan_holidays = holiday_list(settings.detail_scan_holidays)
    settings.verify_rules = verify_rule_list(settings.verify_rules)
    settings.run_dir_marks = name_list("run_dir_marks", settings.run_dir_marks)
    settings.run_stage_dirs = name_list("run_stage_dirs", settings.run_stage_dirs)
    settings.run_backup_dir = name_list("run_backup_dir", [settings.run_backup_dir])[0]
    # 두 값의 관계. 범위 하나로는 말할 수 없어 따로 본다.
    if settings.full_critical_hours >= settings.full_warn_hours:
        raise ConfigError("full_critical_hours는 full_warn_hours보다 작아야 합니다")
    if settings.trend_short_days >= settings.trend_long_days:
        raise ConfigError("trend_short_days는 trend_long_days보다 작아야 합니다")
    return settings


def _permission_said(data_dir: Path, file_path: Path, exc: OSError) -> str:
    """설정을 권한 때문에 못 열 때의 말 - 막힌 폴더 · 권한 · 관리자에게 보낼 한 줄 (`share_access`)."""

    from . import share_access

    try:
        said = share_access.entry_problem(Path(data_dir))
    except Exception:  # pragma: no cover - 까닭 찾기가 실패해도 원래 오류는 말한다
        said = None
    return said or f"{file_path} 를 열 권한이 없습니다: {exc}"


def load_config(data_dir: Path, read_only: Optional[bool] = None) -> AppConfig:
    """설정을 읽는다. 파일이 없으면 기본값으로 새로 만들어 저장한다.

    `read_only` (기본: `set_read_only` 로 정한 것) 면 읽기만 한다 - 데이터 폴더에 쓸 수
    있는지 보지 않고, 없는 파일을 만들지 않고, 고칠 것(빠진 id …)이 있어도 쓰지 않는다.
    예전에는 늘 쓰기 권한부터 봐서, 데이터 폴더에 쓸 수 없는 사람은 창이 아예 뜨지 않았다
    (창은 그런 사람을 보기 전용으로 띄우게 되어 있었는데 그 앞에서 막혔다)."""

    read_only = _read_only if read_only is None else bool(read_only)
    if not read_only:
        paths.ensure_writable(data_dir)
    file_path = config_file(data_dir)
    try:
        present = file_path.exists()
    except PermissionError as exc:
        # 데이터 폴더에 들어갈 수(x) 없다 - 744 폴더 (2026-12-16). 파이썬 3.12 의 exists 는
        # 이것을 그대로 던져 남의 창이 파이썬 오류로 멈췄다. 어디가 막혔는지와 고칠 한 줄.
        raise ConfigError(_permission_said(data_dir, file_path, exc)) from exc
    if not present:
        if read_only:
            raise ConfigError(
                f"{file_path} 가 없습니다 - 보기 전용은 설정을 새로 만들지 않습니다. "
                "데이터 폴더에 쓸 수 있는 사람이 먼저 한 번 띄우세요")
        config = AppConfig(settings=Settings(), accounts=[])
        save_config(data_dir, config)
        return config

    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{file_path}의 JSON 형식이 올바르지 않습니다: {exc}") from exc
    except PermissionError as exc:
        raise ConfigError(_permission_said(data_dir, file_path, exc)) from exc
    except OSError as exc:
        raise ConfigError(f"{file_path}를 읽을 수 없습니다: {exc}") from exc

    if not isinstance(raw, dict):
        raise ConfigError(f"{file_path}의 최상위 요소는 JSON 객체여야 합니다")

    try:
        settings = _settings_from_dict(raw.get("settings", {}))
    except ConfigError as exc:
        # 어느 파일을 고치면 되는지 같이 말한다 - 위의 형식 오류와 같은 꼴.
        raise ConfigError(f"{file_path}: {exc}") from exc
    workflow.use(settings)
    accounts = []
    seen_ids = set()
    changed = False
    for item in raw.get("accounts", []):
        # `created_by`가 없는 예전 설정을 읽을 때 기본값(현재 사용자)이 채워지면
        # **남이 등록한 계정이 지금 파일을 연 사람 것으로 둔갑한다.** 모르는
        # 값은 지어내지 않고 비워 두고, 화면에서 '-'로 보여 준다.
        item = {"created_by": "", **item}
        account = Account(**item)
        if not account.account_id or account.account_id in seen_ids:
            account.account_id = uuid.uuid4().hex
            changed = True
        if account.kind not in ACCOUNT_KINDS:
            # 성격 값이 깨졌다고 앱을 못 열게 하지는 않는다 (language와 같은
            # 톤). 표시와 분류의 문제일 뿐 데이터 무결성 문제가 아니다.
            account.kind = ACCOUNT_KIND_UNSET
            changed = True
        seen_ids.add(account.account_id)
        accounts.append(account)

    # 연결된 백업 계정이 그 사이 삭제됐을 수 있다. 없는 id를 들고 있으면
    # 화면에는 빈칸으로 보이는데 파일에는 남아 있어 나중에 "왜 연결이 안
    # 보이지"로 헷갈린다. 읽는 김에 정리한다.
    for account in accounts:
        if account.backup_account_id and account.backup_account_id not in seen_ids:
            account.backup_account_id = ""
            changed = True

    config = AppConfig(settings=settings, accounts=accounts)
    _guard_read_only_invariant(data_dir, config)
    if changed and not read_only:
        save_config(data_dir, config)
    return config


def _guard_read_only_invariant(data_dir: Path, config: AppConfig) -> None:
    """데이터 디렉터리가 모니터링 대상 계정 경로와 겹치지 않는지 매번 확인한다.

    DESIGN.md 1부 1절의 읽기 전용 불변식(데이터 디렉터리 외에는 절대 쓰지 않음)을
    설정을 불러올 때마다 강제한다 - GUI, cron 수집기, 야간 스캔이 모두
    `load_config`를 거치므로 세 경로 전부에서 이 점검이 실행된다.
    """

    try:
        paths.assert_not_inside_monitored_paths(
            data_dir, [account.path for account in config.accounts]
        )
    except paths.DataDirError as exc:
        raise ConfigError(str(exc)) from exc


def save_config(data_dir: Path, config: AppConfig) -> None:
    """설정을 쓴다. 쓰지 못하면 언제나 `ConfigError` - 화면의 저장들은 그것만 받는다
    (예전에는 쓸 수 없는 폴더면 `DataDirError` 가 나가 언어 바꾸기 같은 것이 처리 안 된
    오류로 끝났다)."""

    if getattr(config, "all_accounts", None) is not None:
        raise ConfigError(
            "계정 일부만 띄운 창은 설정을 저장하지 않습니다 - 고른 계정만 남고 나머지가 "
            "지워집니다. 모든 계정으로 띄운 창에서 바꾸세요")
    if _read_only:
        raise ConfigError("보기 전용으로 띄운 창은 설정을 저장하지 않습니다")
    try:
        paths.ensure_writable(data_dir)
    except paths.DataDirError as exc:
        raise ConfigError(str(exc)) from exc
    file_path = config_file(data_dir)
    payload = {
        "settings": dict(asdict(config.settings), settings_revision=SETTINGS_REVISION),
        "accounts": [asdict(account) for account in config.accounts],
    }
    try:
        atomic.write_json(file_path, payload)
    except OSError as exc:
        raise ConfigError(f"{file_path}에 쓸 수 없습니다: {exc}") from exc


def add_account(
    config: AppConfig,
    name: str,
    path: str,
    require_exists: bool = True,
    data_dir: Optional[Path] = None,
    kind: str = ACCOUNT_KIND_UNSET,
) -> Account:
    """계정을 추가한다. `data_dir`을 넘기면 그 자리에서 바로 읽기 전용
    불변식(데이터 디렉터리와 겹치지 않음)을 확인해, 저장 후 다음 실행에서야
    발견되는 것보다 즉시 사용자에게 알려준다."""

    name = name.strip()
    if not name:
        raise ConfigError("계정 이름을 입력하세요")
    if kind not in ACCOUNT_KINDS:
        raise ConfigError(f"알 수 없는 계정 성격입니다: {kind}")

    resolved = Path(path).expanduser()
    if require_exists:
        if not resolved.exists():
            raise ConfigError(f"경로가 존재하지 않습니다: {resolved}")
        if not resolved.is_dir():
            raise ConfigError(f"경로가 디렉터리가 아닙니다: {resolved}")
        if not os.access(str(resolved), os.R_OK):
            raise ConfigError(f"경로를 읽을 수 없습니다: {resolved}")
        resolved = resolved.resolve()

    if data_dir is not None:
        try:
            paths.assert_not_inside_monitored_paths(data_dir, [str(resolved)])
        except paths.DataDirError as exc:
            raise ConfigError(str(exc)) from exc

    if any(existing.path == str(resolved) for existing in config.accounts):
        raise ConfigError(f"이미 등록된 경로입니다: {resolved}")

    account = Account(name=name, path=str(resolved), kind=kind)
    config.accounts.append(account)
    return account


def remove_account(config: AppConfig, account_id: str) -> bool:
    before = len(config.accounts)
    config.accounts = [a for a in config.accounts if a.account_id != account_id]
    return len(config.accounts) != before


def find_account(config: AppConfig, account_id: str) -> Optional[Account]:
    return next((a for a in config.accounts if a.account_id == account_id), None)


def enabled_accounts(config: AppConfig) -> List[Account]:
    return [a for a in config.accounts if a.enabled]


def accounts_of_kind(config: AppConfig, kind: str, enabled_only: bool = True) -> List[Account]:
    source = enabled_accounts(config) if enabled_only else config.accounts
    return [a for a in source if a.kind == kind]


def project_accounts(config: AppConfig, enabled_only: bool = True) -> List[Account]:
    return accounts_of_kind(config, ACCOUNT_KIND_PROJECT, enabled_only)


def backup_accounts(config: AppConfig, enabled_only: bool = True) -> List[Account]:
    return accounts_of_kind(config, ACCOUNT_KIND_BACKUP, enabled_only)


def set_account_kind(config: AppConfig, account_id: str, kind: str) -> bool:
    """계정 성격을 바꾼다. 바뀌었으면 True.

    백업 계정으로 바꾸면 연결된 백업 계정 정보는 지운다 - "백업 계정의 백업
    계정"은 이 모델에 없는 개념이라, 남겨 두면 화면에 뜻 없는 값이 보인다."""

    if kind not in ACCOUNT_KINDS:
        raise ConfigError(f"알 수 없는 계정 성격입니다: {kind}")
    account = find_account(config, account_id)
    if account is None or account.kind == kind:
        return False
    account.kind = kind
    if kind != ACCOUNT_KIND_PROJECT:
        account.backup_account_id = ""
    if kind != ACCOUNT_KIND_BACKUP:
        account.backup_roots = []
    return True


def _clean_root(path: str) -> str:
    text = str(path or "").strip().replace("\\", "/")
    while "//" in text:
        text = text.replace("//", "/")
    return text.rstrip("/") or text


def set_backup_roots(config: AppConfig, account_id: str, roots) -> bool:
    """백업 계정의 '담기는 위치' 들을 정한다. 바뀌었으면 True.

    위치는 그 계정 경로이거나 그 아래여야 한다 (다른 계정을 재게 되지 않게). 빈 줄은 버리고, 같은 것 ·
    다른 위치 아래에 든 것은 하나로 (두 번 재지 않게). 백업 계정이 아니면 `ConfigError`."""

    account = find_account(config, account_id)
    if account is None:
        return False
    if not account.kind_is_backup:
        raise ConfigError(i18n.t("accounts.roots.not_backup"))
    base = _clean_root(account.path)
    cleaned: List[str] = []
    for raw in roots or ():
        root = _clean_root(raw)
        if not root:
            continue
        # 실기는 `/...`. 개발 PC 의 시험 경로(`C:/...`)도 받는다.
        if not (root.startswith("/") or (len(root) > 2 and root[1] == ":" and root[2] == "/")):
            raise ConfigError(i18n.t("accounts.roots.absolute", path=root))
        if root != base and not root.startswith(base + "/"):
            raise ConfigError(i18n.t("accounts.roots.outside", path=root, base=base))
        cleaned.append(root)
    cleaned = sorted(set(cleaned))
    kept = [root for root in cleaned
            if not any(other != root and root.startswith(other + "/") for other in cleaned)]
    if kept == list(account.backup_roots or []):
        return False
    account.backup_roots = kept
    return True


def set_backup_link(config: AppConfig, account_id: str, backup_account_id: str) -> bool:
    """프로젝트 계정에 연결 백업 계정을 지정한다. 바뀌었으면 True."""

    account = find_account(config, account_id)
    if account is None:
        return False
    if backup_account_id:
        target = find_account(config, backup_account_id)
        if target is None:
            raise ConfigError("연결할 백업 계정을 찾을 수 없습니다")
        if target.account_id == account_id:
            raise ConfigError("자기 자신을 백업 계정으로 연결할 수 없습니다")
        if not target.kind_is_backup:
            raise ConfigError("연결 대상은 성격이 '백업'인 계정이어야 합니다")
    if account.backup_account_id == backup_account_id:
        return False
    account.backup_account_id = backup_account_id
    return True
