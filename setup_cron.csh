#!/bin/csh -f
# cron 에 이 도구의 세 줄(15분 수집 · 밤 상세 스캔 · 낮 상세 스캔)을 걸고 내리는 도우미.
#
# 돌리면 다음을 보여 주고 **묻지 않고 바로** 바꾼다 (`smvwp_cli.py cron`, smvwp/cron_setup.py):
#
#   [1] 지금 이 계정의 crontab 에 걸린 우리 줄 셋 - 다른 사람이 넣은 줄은 건드리지 않는다
#   [2] 지금 돌고 있는 수집 · 상세 스캔 - 어느 장비, PID, 언제부터, 옛 판인지
#   [3] 줄마다 그대로 / 바꿈(지금 -> 새로) / 새로 등록 / 지움
#   [4] 돌고 있는 것을 어떻게 하나 - cron 이 띄워 돌던 상세 스캔과 옛 판 스캔은 안전 중지
#       요청 (kill 하지 않는다 - 걷던 폴더를 몇 초 안에 접고 스스로 멈춘다). 사람이 창 ·
#       터미널에서 연 이 판의 스캔과 수집은 그대로
#
# 그리고 한 번에 끝까지 간다 (2026-12-09 - 고를 것 없음): 새 줄을 걸고 -> 멈춘 스캔이 잠금을
# 놓고 마무리(요약 · 보고서)까지 끝낼 때까지 기다리고(최대 15분, 30초마다 한 줄) -> 업데이트 뒤
# 준비(prepare - DB 가 잠겨 있으면 그 단계만 건너뜀) -> 멈춘 스캔을 새 판으로 다시 띄운다 (지금
# 시각의 줄 - 밤이면 밤 스캔, 낮이면 낮 스캔. 새 세션이라 창을 닫아도 돈다). 다 못 기다리면 다시
# 띄운 스캔이 잠금이 빌 때까지 기다렸다가 이어받는다. 지난번에 멈추고 못 띄운 스캔이 있으면
# (아무것도 안 도는데 우리가 건 중지 요청이 남음) 이번에 띄운다.
#
# 기다림 · 준비 · 다시 띄우기는 **뒤에서** 한다 (2026-12-13 - "15분 넘게 기다려 run.csh 를 잊을
# 정도"): 이 스크립트는 줄을 걸고 중지를 요청하면 몇 초 안에 끝나고, 새 세션의 프로세스가 이어
# 하며 <data_dir>/logs/setup_cron.log 에 남긴다 (터미널을 닫아도 돈다). 바로 ./run.csh 를 열어도
# 된다. 예전처럼 여기서 끝까지 보려면 --wait.
#
# 걸기는 관리자(설정의 admin_users, 처음 값 jioh)만 한다. 보기와 내리기는 누구나 - 자기
# crontab 의 우리 줄만 다룬다.
#
# GUI만 쓰는 경우에는 이 스크립트를 실행하지 않아도 된다 - GUI가 켜져 있는 동안은 내부
# 타이머(smvwp.scheduler)가 15분 수집을 대신한다. 야간 상세 스캔(`smvwp_cli.py scan`)은 cron이
# 22:00에 딱 한 번 띄우면 그 프로세스가 계정을 돌아가며 처리하다가 06:00 시간창이 끝나거나
# 안전 중지 요청이 오면 스스로 멈춘다. 강제로 멈추고 싶으면 `smvwp_cli.py scan --stop` -
# 절대 kill/PID로 직접 죽이지 않는다.
#
# 사용법:
#   setenv STORAGE_MANAGER_PYTHON_BIN /installed/python/3.12.x/bin/python3
#   setenv STORAGE_MANAGER_DATA_DIR /path/to/data      (없으면 창이 기억한 곳)
#   ./setup_cron.csh                    # 업데이트 뒤 이것 하나 - 걸기 · 멈추기 · 준비 · 다시 띄우기까지
#                                       #   (기다림부터는 뒤에서 - 바로 끝남, logs/setup_cron.log)
#   ./setup_cron.csh --wait             # 위와 같되 여기서 끝까지 본다 (최대 15분 + 준비)
#   ./setup_cron.csh --show             # 보기만
#   ./setup_cron.csh --collector-only   # 15분 수집만 (밤은 창이 지킬 때, gui_auto_nightly_scan)
#   ./setup_cron.csh --remove           # 우리 줄 셋 내리기 (돌던 상세 스캔은 안전 중지)
#   (--yes 는 예전 호환 - 붙여도 같다)
#
# 파일을 갈아끼우는 동안 15분 수집이 뜨면 반쯤 쓰인 코드를 읽어 그 한 번이 실패할 수 있다 -
# 꺼림칙하면 교체 전에 --remove 로 내려 둔다. --remove 는 파이썬 경로 없이도 돈다 (그때는
# 지울 줄만 보여 주고 지운다).

set app_dir = "$0:h"
if ("$app_dir" == "$0") set app_dir = "."
cd "$app_dir"
set app_dir = "$cwd"

# 압축을 풀며 실행 권한이 빠졌으면 옆 스크립트까지 되살린다 - 풀 때마다 `chmod +x` 를
# 치지 않게 (그 한 번은 `csh run.csh` 처럼 부르면 된다). 남의 파일이라 못 바꾸면 조용히 넘어간다.
set nonomatch
chmod +x "$app_dir"/*.csh "$app_dir"/*.sh >& /dev/null
unset nonomatch

# 우리 줄의 표식 (smvwp/cron_status.py 와 같아야 한다). 명령줄 전체가 아니라 이 주석으로
# 찾기 때문에, 파이썬 경로나 데이터 디렉터리가 바뀌어도 계속 알아본다.
set collector_marker = "# storage_manager_vwp_v2_collector"
set nightly_marker = "# storage_manager_vwp_v2_nightly_scan"
set daytime_marker = "# storage_manager_vwp_v2_daytime_scan"

if (! $?STORAGE_MANAGER_PYTHON_BIN) then
    if ($#argv > 0) then
        if ("$argv[1]" == "--remove") then
            # 파이썬 없이 내리기 - 지울 줄을 먼저 보여 준다. crontab 자체가 없으면 오류 문구가
            # 나오는데 거기에는 표식이 없으므로 0 이 된다.
            set found = `crontab -l |& grep -c storage_manager_vwp_v2_`
            if ("$found" == "0") then
                echo "이 도구가 등록한 cron 항목이 없습니다. 지울 것이 없습니다."
                exit 0
            endif
            echo "지울 줄 (이 계정의 crontab, 다른 줄은 그대로):"
            crontab -l | grep storage_manager_vwp_v2_
            echo "(돌고 있는 상세 스캔은 건드리지 않습니다 - 멈추려면 smvwp_cli.py scan --stop)"
            # 여기서는 표준출력만 통과시킨다. 오류 문구가 파이프에 섞이면 그것이
            # crontab 줄로 들어간다.
            crontab -l | grep -v "$collector_marker" | grep -v "$nightly_marker" | grep -v "$daytime_marker" | crontab -
            if ($status != 0) then
                echo "ERROR: crontab 수정에 실패했습니다."
                exit 1
            endif
            echo "cron 항목 ${found}개를 지웠습니다. 업데이트가 끝나면 다시 거세요: ./setup_cron.csh"
            exit 0
        endif
    endif
    echo "ERROR: STORAGE_MANAGER_PYTHON_BIN이 설정되지 않았습니다."
    echo '  setenv STORAGE_MANAGER_PYTHON_BIN /installed/python/3.12.x/bin/python3'
    exit 2
endif

set python_bin = "$STORAGE_MANAGER_PYTHON_BIN"
if (! -x "$python_bin") then
    echo "ERROR: 지정한 Python 실행 파일을 실행할 수 없습니다: $python_bin"
    exit 2
endif
if ($?PYTHONHOME) then
    unsetenv PYTHONHOME
endif

if ($?STORAGE_MANAGER_DATA_DIR) then
    exec "$python_bin" "$app_dir/smvwp_cli.py" cron --data-dir "$STORAGE_MANAGER_DATA_DIR" $argv:q
endif
exec "$python_bin" "$app_dir/smvwp_cli.py" cron $argv:q
