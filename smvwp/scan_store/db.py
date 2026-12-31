"""연결과 스키마. 상수(세대 종류·체크포인트 상태)도 여기 둔다 - 모든 조각이 쓴다.

연결 규칙 자체(스키마는 프로세스당 한 번, 만드는 동안 잠금, journal 모드)는
`smvwp.sqlite_db` 에 있다. 여기는 이 DB 의 파일 위치와 스키마뿐이다.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .. import sqlite_db


BASELINE = "baseline"

STATUS_PENDING = "pending"
STATUS_DONE = "done"
STATUS_SPLIT = "split"
STATUS_ERROR = "error"



SCHEMA = """
CREATE TABLE IF NOT EXISTS scan_runs (
    run_id TEXT PRIMARY KEY,
    triggered_by TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    generation INTEGER NOT NULL,
    parent_id INTEGER,
    path TEXT NOT NULL,
    depth INTEGER NOT NULL,
    status TEXT NOT NULL,
    size_kb INTEGER,
    changed_count INTEGER,   -- 없앤 활동 스캔이 쓰던 열. 기존 DB 호환 때문에 남긴다.
    error_message TEXT,
    scanned_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_lookup
    ON scan_checkpoints(account_id, kind, generation, status);

-- 계정별 "가장 큰 파일" 상위 몇 개.
--
-- 디렉터리 합계만으로는 "파일 하나가 비정상적으로 크다"를 볼 수 없다. 순회가
-- 어차피 모든 파일을 stat 하므로 지나가는 김에 붙잡아 둔다. 세대별로 남겨야
-- **지난 밤에 없던 파일**과 **갑자기 커진 파일**을 가릴 수 있다.
CREATE TABLE IF NOT EXISTS baseline_large_files (
    account_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    path TEXT NOT NULL,
    size_kb INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (account_id, generation, path)
);
CREATE INDEX IF NOT EXISTS idx_large_files_gen
    ON baseline_large_files(account_id, generation, size_kb DESC);

-- 바로 든 파일(하위 폴더 제외)이 많은 폴더 상위 몇 개 - 큰 파일과 같은 방식.
--
-- 작은 파일이 많이 모인 곳은 큰 파일 목록에 안 잡힌다. 깊이와 상관없이 남긴다
-- (`walker.LARGEST_DIRS_KEPT`). 세대와 함께 지운다 (`prune_old_generations`).
CREATE TABLE IF NOT EXISTS baseline_large_dirs (
    account_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    path TEXT NOT NULL,
    size_kb INTEGER NOT NULL,
    file_count INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (account_id, generation, path)
);
CREATE INDEX IF NOT EXISTS idx_large_dirs_gen
    ON baseline_large_dirs(account_id, generation, size_kb DESC);

-- 검증 파일 - 이름 규칙(`verify_files`, 설정 verify_rules)에 맞은 로그 · 결과 (검증별 화면).
--
-- 순회가 이미 읽은 이름 · 크기 · 시각만 - 파일을 열지 않는다. 큰 파일과 같은 방식으로
-- 세대마다 남기고 세대와 함께 지운다 (`prune_old_generations`).
CREATE TABLE IF NOT EXISTS baseline_verify_files (
    account_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    path TEXT NOT NULL,
    kind TEXT NOT NULL,
    role TEXT NOT NULL,
    size_kb INTEGER NOT NULL,
    mtime REAL NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (account_id, generation, path, kind)
);
CREATE INDEX IF NOT EXISTS idx_verify_files_gen
    ON baseline_verify_files(account_id, generation, mtime DESC);

-- 합계에 들지 않은 곳 - 못 읽은 폴더 · 파일, 규칙으로 뺀 폴더 · 링크 · 담기는 위치 밖 · 낱개 파일
-- (`smvwp.left_out`, 2026-12-29 사용자 "어디를 못 읽었는지 · 제외한 dir 이 무엇인지").
--
-- 예전에는 체크포인트의 글에 보기 다섯 곳뿐이었고, 나뉜 폴더의 것은 버렸다. 바퀴마다 남기고 바퀴와 함께 지운다.
CREATE TABLE IF NOT EXISTS baseline_left_out (
    account_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    path TEXT NOT NULL,
    kind TEXT NOT NULL,
    reason TEXT,
    count INTEGER,          -- 파일 수 · 이름을 안 남긴 수
    size_kb INTEGER,        -- 낱개 파일의 크기
    folder_kb INTEGER,      -- 이 자리가 든 폴더에서 읽은 양 (모르면 비움)
    owner TEXT,
    mode INTEGER,
    note TEXT,              -- 링크가 가리키는 곳 · 못 읽은 파일 이름 하나
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (account_id, generation, path, kind)
);

CREATE TABLE IF NOT EXISTS baseline_results (
    account_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    path TEXT NOT NULL,
    size_kb INTEGER NOT NULL,
    completed_at TEXT NOT NULL,
    PRIMARY KEY (account_id, generation, path)
);

-- 스캔이 도는 동안 일정 주기로 찍은 리소스 표본.
--
-- scan_runs에도 CPU 요약이 있지만 그것은 실행 하나당 한 줄이라 "밤새 평균
-- 이랬다"까지만 말한다. 정작 알고 싶은 것은 **언제 얼마나 튀었나**이고,
-- 그것은 시계열이 아니면 답할 수 없다. 행 하나가 작아(수십 바이트) 30초
-- 주기로 하룻밤을 채워도 1,000행 남짓이다.
--
-- phase가 'before'인 행은 스캔을 시작하기 전 기준값이다. 이 행이 있어야
-- "스캔 때문에" 튄 것인지 원래 그랬던 것인지 구분할 수 있다.
CREATE TABLE IF NOT EXISTS scan_load_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    sampled_at TEXT NOT NULL,
    phase TEXT NOT NULL,
    elapsed_seconds REAL,
    cpu_busy_percent REAL,
    cpu_iowait_percent REAL,
    cpu_scan_top_percent REAL,
    load_avg_1m REAL,
    memory_total_kb INTEGER,
    memory_available_kb INTEGER,
    memory_used_percent REAL,
    active_accounts INTEGER
);
CREATE INDEX IF NOT EXISTS idx_load_samples_run
    ON scan_load_samples(run_id, sampled_at);

-- 서버 전체의 부하 이력 (스캔과 무관하게 상시).
--
-- `scan_load_samples` 는 **스캔이 도는 동안만** 남는다. 그것만으로는 정작
-- 물어야 할 것에 답할 수 없다 - "이 서버는 평소에 어떤 모습인가."
-- 비교 대상이 없으면 "스캔 중 load 8" 이 높은 것인지 원래 그런 것인지 모른다.
-- 낮에 상세 스캔을 돌려도 되는지 같은 판단은 특히 이 바탕이 없으면 감이 된다.
--
-- 수집기가 15분마다 어차피 돌므로 그때 한 벌씩 뜬다. 스캔 중에는 같은 표에
-- 30초 간격으로 더 촘촘히 들어간다(`source`, `run_id` 로 구분).
CREATE TABLE IF NOT EXISTS server_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sampled_at TEXT NOT NULL,
    source TEXT NOT NULL,
    run_id TEXT,
    interval_seconds REAL,
    cpu_count INTEGER,
    cpu_busy_percent REAL,
    cpu_iowait_percent REAL,
    cpu_steal_percent REAL,
    load_avg_1m REAL,
    load_avg_5m REAL,
    load_avg_15m REAL,
    procs_running INTEGER,
    procs_blocked INTEGER,
    blocked_ours INTEGER,
    blocked_others INTEGER,
    memory_total_kb INTEGER,
    memory_available_kb INTEGER,
    memory_used_percent REAL,
    swap_used_kb INTEGER,
    scan_cpu_percent REAL,
    scan_rss_kb INTEGER,
    scan_process_count INTEGER,
    nfs_ops_per_second REAL,
    nfs_read_bytes_per_second REAL
);
CREATE INDEX IF NOT EXISTS idx_server_samples_time
    ON server_samples(sampled_at);
CREATE INDEX IF NOT EXISTS idx_server_samples_run
    ON server_samples(run_id, sampled_at);

-- 그 시각에 서버에서 무엇이 돌고 있었나.
--
-- 부하 숫자만 남기면 "그래서 누가 그랬나"에 답할 수 없다. 상위 몇 개만
-- 남긴다 - 프로세스가 수백 개여도 부하를 만든 것은 늘 몇 개이고, 나머지
-- 대부분은 CPU 0.0% 의 잠든 데몬이다.
--
-- `cmdline` 에는 **다른 사용자의 작업 내용이 그대로 남는다.** 어떤 작업이
-- 서버를 쓰고 있었는지 알려면 이름만으로는 부족해서 기본으로 남기되,
-- 설정으로 끌 수 있다 (`record_process_cmdline`).
CREATE TABLE IF NOT EXISTS server_sample_processes (
    sample_id INTEGER NOT NULL,
    pid INTEGER NOT NULL,
    comm TEXT NOT NULL,
    user_name TEXT,
    cpu_percent REAL,
    rss_kb INTEGER,
    state TEXT,
    threads INTEGER,
    is_ours INTEGER NOT NULL DEFAULT 0,
    blkio_percent REAL,
    cmdline TEXT,
    PRIMARY KEY (sample_id, pid)
);

-- NFS 마운트마다 그 구간에 실제로 오간 것.
--
-- 상세 스캔은 CPU 를 거의 안 쓰고 메타데이터 조회를 만든다. CPU 만 남기면
-- "부하가 없었다"는 잘못된 결론이 나온다.
--
-- `avg_queue_ms` 를 `avg_rtt_ms` 와 따로 두는 것이 핵심이다. 왕복이 느린 것
-- (파일서버가 밀림)과 보내지도 못하고 기다린 것(우리 쪽 슬롯 부족)은 할 일이
-- 정반대다 - 뒤쪽인데 병렬을 줄이면 정확히 반대 처방이 된다.
CREATE TABLE IF NOT EXISTS server_sample_mounts (
    sample_id INTEGER NOT NULL,
    mount_point TEXT NOT NULL,
    device TEXT,
    nfs_version TEXT,
    ops INTEGER,
    ops_per_second REAL,
    read_bytes INTEGER,
    write_bytes INTEGER,
    avg_rtt_ms REAL,
    avg_queue_ms REAL,
    queue_share REAL,
    getattr_ops INTEGER,
    lookup_ops INTEGER,
    access_ops INTEGER,
    readdir_ops INTEGER,
    read_ops INTEGER,
    write_ops INTEGER,
    bad_xids INTEGER,
    max_slots INTEGER,
    PRIMARY KEY (sample_id, mount_point)
);

-- 서버 부하 창이 읽는 날마다 묶음 (`server_days`) - 작업(사람·이름·우리 것)별, 마운트별.
--
-- 창은 30일 동안 그 시간에 서버를 쓴 작업과 마운트를 보인다. 스캔 중에는 1분마다 상위 10개를
-- 남기므로 30일이면 수십만 줄이고, NFS 위에서 그것을 두 번 GROUP BY 하느라 창이 한참 걸려
-- 떴다 (2026-12-08 실기). 지난 날은 다시 바뀌지 않으니 수집기가 하루 한 줄씩 묶어 두고, 창은
-- 묶은 날은 여기서, 오늘 · 범위 첫날 · 아직 안 묶은 날만 원래 표에서 읽는다. 날은 UTC 날짜다
-- (`sampled_at` 앞 10자). 평균은 합과 개수로 남겨야 날끼리 합칠 수 있다. `source` 는 보존
-- 기간이 달라(`prune_server_samples`) 함께 지우려고 남긴다.
CREATE TABLE IF NOT EXISTS server_daily_jobs (
    day TEXT NOT NULL,
    source TEXT NOT NULL,
    user_name TEXT NOT NULL,
    comm TEXT NOT NULL,
    is_ours INTEGER NOT NULL,
    samples INTEGER,
    cpu_sum REAL,
    cpu_n INTEGER,
    cpu_peak REAL,
    rss_peak INTEGER,
    cmdline TEXT,
    PRIMARY KEY (day, source, user_name, comm, is_ours)
);
CREATE TABLE IF NOT EXISTS server_daily_mounts (
    day TEXT NOT NULL,
    source TEXT NOT NULL,
    mount_point TEXT NOT NULL,
    device TEXT NOT NULL,
    samples INTEGER,
    total_ops INTEGER,
    ops_sum REAL,
    ops_n INTEGER,
    ops_peak REAL,
    read_bytes INTEGER,
    rtt_sum REAL,
    rtt_n INTEGER,
    rtt_peak REAL,
    queue_sum REAL,
    queue_n INTEGER,
    queue_share_peak REAL,
    PRIMARY KEY (day, source, mount_point, device)
);
-- 묶은 날과 그때 그날의 표본 수 - 늦게 들어온 표본(잠겨 미뤄 둔 것)이 있으면 다시 묶는다.
CREATE TABLE IF NOT EXISTS server_daily_done (
    day TEXT PRIMARY KEY,
    samples INTEGER NOT NULL,
    rolled_at TEXT NOT NULL
);
-- 서버 부하 창의 '스캔 중 · 없음' 과 '시간대별' 이 읽는 묶음 (`server_days.profile`) - UTC 날 ·
-- UTC 시 · 출처 · 우리 스캔이 돌던 표본인가(`loadreport.scan_was_running`)마다 지표의 합 · 개수 ·
-- 최고 (`loadreport.SUM_METRICS` 와 같은 이름). 창이 30일치 표본을 한 줄씩 읽어 셈하느라 늦게
-- 떴다 (2026-12-11 실기). 시각을 못 읽은 표본은 hour = -1 (시간대별에는 안 든다).
CREATE TABLE IF NOT EXISTS server_daily_hours (
    day TEXT NOT NULL,
    hour INTEGER NOT NULL,
    source TEXT NOT NULL,
    scanning INTEGER NOT NULL,
    samples INTEGER NOT NULL,
    others_cpu_sum REAL,
    others_cpu_n INTEGER,
    others_cpu_peak REAL,
    cpu_busy_sum REAL,
    cpu_busy_n INTEGER,
    cpu_busy_peak REAL,
    cpu_iowait_sum REAL,
    cpu_iowait_n INTEGER,
    cpu_iowait_peak REAL,
    load_avg_sum REAL,
    load_avg_n INTEGER,
    load_avg_peak REAL,
    blocked_sum REAL,
    blocked_n INTEGER,
    blocked_peak REAL,
    blocked_others_sum REAL,
    blocked_others_n INTEGER,
    blocked_others_peak REAL,
    memory_used_sum REAL,
    memory_used_n INTEGER,
    memory_used_peak REAL,
    nfs_ops_sum REAL,
    nfs_ops_n INTEGER,
    nfs_ops_peak REAL,
    ours_cpu_sum REAL,
    ours_cpu_n INTEGER,
    ours_cpu_peak REAL,
    blocked_ours_sum REAL,
    blocked_ours_n INTEGER,
    blocked_ours_peak REAL,
    rule INTEGER,          -- 어느 규칙으로 묶었나 (`server_days.HOURS_RULE`) - 옛 규칙의 날은 다시 묶는다
    scan_seconds REAL,     -- 스캔이 스스로 뜬 표본들이 잰 시간의 합
    PRIMARY KEY (day, hour, source, scanning)
);

-- 누가 이 도구를 어떻게 쓰는지.
--
-- 몇 명이 쓸지, 무엇을 보러 들어오는지, 스캔을 직접 돌리는 사람이 있는지가
-- 아직 미지수다. 물어봐서 알 수 있는 것이 아니라(사람은 자기가 무엇을 얼마나
-- 쓰는지 잘 기억하지 못한다) 쓰는 순간을 그때그때 남긴다.
--
-- **굵직한 행동만** 남긴다. 탭을 옮긴 것까지 남기면 행 수만 불고 정작 알고
-- 싶은 것이 잡음에 묻힌다. 검색을 했다는 사실은 남기되 무엇을 검색했는지는
-- 남기지 않는다.
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    happened_at TEXT NOT NULL,
    user_name TEXT,
    host_name TEXT,
    action TEXT NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_usage_events_time
    ON usage_events(happened_at);

-- 야간 스캔이 끝날 때 남긴 헬스체크 대조 결과 (프로젝트 계정마다 한 줄).
--
-- 대조는 프로젝트와 연결된 백업 계정의 디렉터리 전체를 읽는다 (계정 20개면 73MB).
-- 창은 이것을 열 때마다 했는데, 입력(세대·연결·이름·경로)이 같으면 답도 같다.
-- 스캔이 남긴 것을 창이 입력이 같을 때만 쓴다 (`health.check_all`).
CREATE TABLE IF NOT EXISTS health_results (
    account_id TEXT PRIMARY KEY,
    input_key TEXT NOT NULL,
    items TEXT NOT NULL,
    computed_at TEXT NOT NULL
);

-- 백업 쪽 계정마다 '깊이와 무관하게 남길 폴더 이름' (`health.watch_names`).
--
-- 프로젝트의 `run/BACKUP` 아래 이름이다. 백업 계정은 `연도/팀/과제/<항목>` 처럼 run
-- 없이 깊이 4 이상에 항목을 두기도 해, 깊이 제한대로 재면 대조가 못 찾았다. 대조가
-- 끝날 때 남기고(`health.save_results`) 다음 스캔이 읽는다.
CREATE TABLE IF NOT EXISTS backup_watch (
    account_id TEXT PRIMARY KEY,
    names TEXT NOT NULL,
    computed_at TEXT NOT NULL
);

-- 야간 스캔이 끝날 때 남긴 스캔 탭 요약 (계정마다 한 줄, 완료된 세대의 것).
--
-- 상위·증가 경로, 이전 크기, 큰 파일 변화, 덜 센 경로는 세대가 끝나면 바뀌지 않는다.
-- 그런데 창은 열 때마다 이것을 결과 표에서 줄마다 찾아 읽었다 (계정 20개면 14MB,
-- NFS 요청 3천여 번 - 창을 열 때의 가장 큰 읽기). 스캔이 남긴 것을 창이 세대와
-- 설정이 같을 때만 쓴다 (`nightly_scan.get_status_snapshot`).
-- 계정 바로 아래 폴더의 크기 - 바퀴를 끝낼 때마다 한 줄씩, 오래 (`folder_history_days`).
-- 스캔 결과는 두 바퀴만 남아 "언제부터 이렇게 늘었나" 에 답하지 못했다. 용량 변화 표의
-- '추세' 칸이 읽는다 (`results.record_folder_history`).
CREATE TABLE IF NOT EXISTS folder_history (
    account_id TEXT NOT NULL,
    path TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    size_kb INTEGER NOT NULL,
    PRIMARY KEY (account_id, path, completed_at)
);

-- 파일 주인(uid)별 사용량 - 세대마다 계정에 사람 수만큼 몇 줄. 측정 단위마다 더해
-- 쌓는다 (`results.add_owners`). 이름은 스캔한 장비에서 바꿔 둔다 (창은 다른 장비에
-- 뜰 수 있다). 세대와 함께 지운다 (`prune_old_generations`).
CREATE TABLE IF NOT EXISTS baseline_owners (
    account_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    uid INTEGER NOT NULL,
    name TEXT,
    size_kb INTEGER NOT NULL,
    file_count INTEGER NOT NULL,
    PRIMARY KEY (account_id, generation, uid)
);

CREATE TABLE IF NOT EXISTS scan_summaries (
    account_id TEXT PRIMARY KEY,
    input_key TEXT NOT NULL,
    payload TEXT NOT NULL,
    computed_at TEXT NOT NULL
);

-- 화면이 쓰는 작은 값 몇 개 (이름 - 값). 지금은 '모든 계정 한 바퀴' 를 언제
-- 시작했는가 하나다 (`nightly_scan.advance_pass`, `scan_overview`).
CREATE TABLE IF NOT EXISTS scan_meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

-- 한 실행이 계정마다 무엇을 했나 (`run_accounts`, 요약 탭 '지난밤'). 시작할 때 차례대로 깔고
-- (planned), 계정을 시작 · 끝낼 때 고친다. 실행 기록과 함께 지운다.
CREATE TABLE IF NOT EXISTS scan_run_accounts (
    run_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    account_name TEXT NOT NULL,
    position INTEGER NOT NULL,
    phase INTEGER NOT NULL,
    lane INTEGER NOT NULL,
    volume TEXT,
    share TEXT NOT NULL,
    reason TEXT NOT NULL,
    deferred INTEGER NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT,
    ended_at TEXT,
    done_dirs INTEGER,
    failed_dirs INTEGER,
    partial_dirs INTEGER,
    left_dirs INTEGER,
    PRIMARY KEY (run_id, account_id)
);

-- 바퀴마다 크기가 크게 바뀐 곳 - 폴더 · 큰 파일 · 파일 많은 폴더 (`changes`, '최근 늘어난 곳').
-- 결과 표는 두 바퀴만 남아 '이번 주 · 이번 달 무엇이 늘었나' 에 답하지 못했다. 바퀴를 끝낼 때
-- 바로 앞 바퀴와 견줘 1GB 넘게 바뀐 것만 한 줄씩, 40일. 전 · 지금 KB 가 비면 모른다 (목록에
-- 없던 파일) · 없어졌다.
CREATE TABLE IF NOT EXISTS size_changes (
    account_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    at TEXT NOT NULL,
    since TEXT,
    before_kb INTEGER,
    after_kb INTEGER,
    note TEXT,
    PRIMARY KEY (account_id, kind, path, at)
);
CREATE INDEX IF NOT EXISTS idx_size_changes_at ON size_changes(at);

CREATE TABLE IF NOT EXISTS account_scan_state (
    account_id TEXT PRIMARY KEY,
    last_completed_generation INTEGER,
    last_baseline_completed_at TEXT,
    previous_baseline_completed_at TEXT,
    unavailable_at TEXT,
    unavailable_reason TEXT,
    unavailable_detail TEXT
);
"""


def db_path(data_dir: Path) -> Path:
    return data_dir / "detail_scan.db"


# 나중에 추가된 scan_runs 열. `CREATE TABLE IF NOT EXISTS`는 이미 있는 표에
# 열을 더해 주지 않으므로, 기존 데이터 디렉터리에서도 열리도록 따로 채운다.
# (데이터를 지우고 다시 만들게 하면 그동안 쌓인 스캔 이력이 날아간다.)
_COLUMNS_ADDED = {
    # 계정마다 그 밤에 시간을 어디에 썼나 · 왜 그렇게 끝났나 (`run_accounts.ended`, 2026-12-18 사용자
    # "왜 끝 기록이 없는지 · 차례 전에 끝난 이유는 · 색인이나 다른 기능 때문인지도 확인").
    "scan_run_accounts": {
        "note": "TEXT",            # 끝난 까닭 코드 (`run_accounts.NOTE_*`) + '|' + 세부
        # 걸은 파일 + 폴더 수. 판 .18.1 ~ .30.2 는 이것이 늘 0 이었다 (순회가 센 수를 옮기지 않았다).
        "items": "INTEGER",
        # 2026-12-31 사용자 "파일이 몇 개고 분당 몇 개의 파일을 어느 세기로 · 기대되는 속도로 읽었는지" (`read_speed`)
        "files": "INTEGER",           # 걸은 파일 (`du` 엔진이면 비어 있다)
        "kept_files": "INTEGER",      # 그 가운데 폴더 기억에서 꺼낸 것 - 다시 읽지 않았다 (백업 계정)
        "measured_files": "INTEGER",  # 그 가운데 결과가 된 것 (끊긴 폴더를 다시 읽은 몫을 뺀 것)
        "held_seconds": "REAL",       # 부하 안전장치로 선 시간. 비었으면 옛 줄 - 걸은 시간에 선 동안이 들어 있다
        "walk_seconds": "REAL",    # 파일서버를 걸은 시간 (체크포인트마다 더함)
        "save_seconds": "REAL",    # 잰 것을 스캔 DB 에 넣은 시간 (잠김을 기다린 것 포함)
        "wait_seconds": "REAL",    # 그 가운데 DB 가 잠겨 쉬었다 다시 한 시간
        "index_seconds": "REAL",   # 바퀴를 끝내고 이름 목록(찾기 색인)을 이은 시간
    },
    # 그 프로젝트의 `run/BACKUP` 아래 이름 (JSON 목록) - 다시 대조하지 않는 프로젝트의 디렉터리를
    # 읽지 않고 백업 쪽 '깊어도 남길 이름' 을 모은다 (`health.save_results`, 2026-12-11).
    "health_results": {
        "watch_names": "TEXT",
    },
    # 2026-12-30 - '스캔 중' 을 가르는 규칙이 바뀌었다 (`loadreport.scan_was_running`). 표시가 없는 날은 다시 묶는다.
    "server_daily_hours": {
        "rule": "INTEGER",
        "scan_seconds": "REAL",
    },
    "scan_runs": {
        "cpu_system_percent_avg": "REAL",
        "cpu_system_percent_peak": "REAL",
        "cpu_top_percent_avg": "REAL",
        "cpu_top_percent_peak": "REAL",
        "load_avg_1m": "REAL",
        "cpu_count": "INTEGER",
        "rss_peak_kb": "INTEGER",
        "memory_total_kb": "INTEGER",
        "memory_peak_percent": "REAL",
        # 지금 어느 경로를 훑고 있는지. **체크포인트에 'running' 상태를 새로
        # 만들지 않은 것은 의도다** - 재개 가능성이 "pending만 보면 된다"는
        # 단순한 불변식에 기대고 있는데(1부 7절), 중간 상태를 넣으면 프로세스가
        # 죽었을 때 그 행을 되돌리는 복구 로직이 따로 필요해진다. 실행 행에
        # 적어 두면 그런 위험 없이 표시용 정보만 얻는다.
        "current_path": "TEXT",
        "current_kind": "TEXT",
        "current_account_id": "TEXT",
        "current_started_at": "TEXT",
        # 이 실행이 계정을 몇 개씩 동시에 돌렸는가. 리소스 시계열을 나중에
        # 비교할 때 **가장 먼저 알아야 하는 조건**이라 실행 행에 박아 둔다
        # (설정값은 그 사이 바뀔 수 있어 나중에 config를 봐도 소용없다).
        "parallel_accounts": "INTEGER",
        # 이 밤이 주말 밤이었는가 (끝나는 아침이 토/일).
        #
        # 나중에 started_at으로 다시 계산하면 될 것 같지만 그러면 안 된다 -
        # 시간창 설정(detail_scan_window_end_hour)이 그 사이 바뀌면 같은 밤이
        # 다르게 판정된다. 판정한 시점의 사실을 그대로 박아 둔다.
        "weekend_night": "INTEGER",
        # 어느 세기 묶음으로 돌았나 - day · night · weekend (`nightly_scan.mode_of`). 요약의 '지난밤' 이
        # 낮 실행을 건너뛰고 밤 · 주말 실행을 고른다. 이 열 전의 실행은 비어 있다 (`weekend_night` ·
        # `triggered_by` 로 어림).
        "mode": "TEXT",
        # 갈래마다 순회 스레드 몇으로 걸었나 (2026-12-24) - `parallel_accounts` 와 함께 '7x16' 이다. 안전장치는
        # 바꾼 때만 적으므로, 아무 일 없이 돈 밤은 이 열이 있어야 무슨 세기였는지 말할 수 있다.
        "walk_threads": "INTEGER",
        # 왜 끝났나 - `runs.END_*` + '|' + 세부 (누가 멈췄나 · 오류 코드와 글). 2026-12-24 사용자 "오류로 끝남 · 사람이
        # 멈춤으로 끝나기도 하고 · 아침 시간창 끝에 멈춤이 뭐지" - 상태 하나로는 누가 · 왜를 말할 수 없었다.
        "end_note": "TEXT",
        # 사람이 계정을 골라 돌린 실행이면 고른 계정 수 (`run_nightly_scan(only=)`). 평소 실행은 비어 있다.
        "picked": "INTEGER",
    },
    "baseline_results": {
        # `du -k` 한 번이 서브트리 전체를 주므로 부모와 자식이 함께 들어온다.
        # 평평한 목록(증가 경로)은 얕은 것만 보여야 읽히고, 트리 화면은 전부
        # 필요하다 - 깊이를 저장해 두 용도를 한 표로 감당한다.
        "depth": "INTEGER",
        # 순회가 같은 stat 에서 곁다리로 모은 것 (`walker.WalkOutcome.details`).
        # 크기만으로는 "어디가 큰가" 까지다 - 지워도 되는지(언제부터 안 바뀌었나),
        # inode 를 누가 먹는지(파일 수)는 이것이 있어야 답한다. `du` 엔진으로 잰
        # 줄과 이 열이 생기기 전의 줄은 비어 있다 (NULL = 모름).
        "file_count": "INTEGER",
        "newest_mtime": "INTEGER",   # 가장 최근에 바뀐 파일의 수정 시각 (epoch 초)
        "cold_kb": "INTEGER",        # 오래 안 바뀐 양 (`detail_scan_cold_days`)
        "own_kb": "INTEGER",         # 그 폴더에 직접 있는 파일의 크기
        # `file_count` 가운데 바뀌지 않은 폴더라 다시 읽지 않은 것 (`dir_memo`, 2026-12-31) - 백업 계정만. 이것이 없으면 새벽
        # 두 시 칸에 '4.1억' 이 떴다 - 두 시간 만에 4억 개를 읽은 것이 아니라 폴더가 그대로인 것을 확인했을 뿐이다.
        "kept_files": "INTEGER",
    },
    "account_scan_state": {
        # 계정 목록에 "최근 스캔일"을 보여주려면 기준선을 언제 완주했는지가
        # 필요하다. 기존에는 세대 번호만 남기고 시각은 안 남겼다.
        "last_baseline_completed_at": "TEXT",
        # 그 직전 세대를 끝낸 시각. 화면은 증가 경로를 "어제 -> 오늘" 처럼 두 스캔의
        # 날짜로 말하는데, 그 날짜를 결과 표에서 찾으면(`generation_completed_at`)
        # 세대의 행을 전부 읽어야 했다 - 창을 열 때마다 계정 수 x 2 번. 세대를
        # 끝낼 때 앞 값을 여기로 옮겨 두면 한 줄이다.
        "previous_baseline_completed_at": "TEXT",
        # 계정 경로를 못 봐 그 밤을 건너뛴 때와 까닭 (`nightly_scan._unavailable_reason`).
        # 창은 cron 로그를 볼 수 없어서, 여기 남겨야 화면과 보고서가 알릴 수 있다.
        # 경로가 다시 보이면 지운다.
        "unavailable_at": "TEXT",
        "unavailable_reason": "TEXT",
        "unavailable_detail": "TEXT",
        # 그 세대를 끝낼 때 표본(`df`/quota)이 말하던 사용량 (KB). 지금 값과 견주면
        # '스캔 뒤로 얼마나 변했나' 가 나오고, 야간 스캔은 많이 변한 계정을 먼저 돈다
        # (`scan_order`). 그때 표본이 없었으면 비어 있다.
        "used_kb_at_scan": "INTEGER",
    },
}


def _initialize(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # 걷어 낸 표. **밤마다 모든 경로의 증감을 기록하고 60세대를 보관**했는데
    # (경로 5만 개면 300만 줄) 읽는 화면이 없었다 - NFS 위에서 쓰기만 하는
    # 비용이었다. 기존 DB 에서는 한 번 지우고, 그 뒤로는 아무 일도 하지 않는다.
    conn.execute("DROP TABLE IF EXISTS growth_history")
    for table, columns in _COLUMNS_ADDED.items():
        sqlite_db.add_missing_columns(conn, table, columns)
    # 얕은 행만 찾는 인덱스 (`results._shallow`). 상위 경로·증가 경로·잰 용량 합계는
    # 깊이 0~1 행 수십 개만 보면 되는데, 이 인덱스가 없으면 세대의 행을 전부
    # 읽었다 (경로 수만 개 계정이면 계정마다 수 MB, NFS 에서는 그만큼 왕복).
    # 깊이 열이 위에서 붙으므로 SCHEMA 가 아니라 여기서 만든다. 기존 DB 에서는
    # 처음 한 번 표를 훑어 만든다 (실측: 결과 46만 줄에 +22MB).
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_results_depth "
        "ON baseline_results(account_id, generation, depth, size_kb)"
    )



def journal_mode(data_dir: Path) -> Optional[str]:
    """지금 DB가 실제로 쓰고 있는 journal 모드 (진단용). 못 읽으면 None."""

    return sqlite_db.journal_mode(db_path(data_dir))


def connect(data_dir: Path) -> sqlite3.Connection:
    """연결 규칙(스키마는 프로세스당 한 번, journal 모드)은 `sqlite_db` 에 있다."""

    return sqlite_db.connect(db_path(data_dir), data_dir, _initialize)


def session(data_dir: Path):
    """`with scan_store.session(data_dir) as conn:` - 블록이 끝나면 연결을 닫는다."""

    return sqlite_db.session(connect, data_dir)


def patient_session(data_dir: Path):
    """`session` 과 같되 잠겨 있으면 기다렸다 다시 (`sqlite_db.patient`) - 스캔 프로세스가 쓴다."""

    return sqlite_db.patient(connect, data_dir)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
