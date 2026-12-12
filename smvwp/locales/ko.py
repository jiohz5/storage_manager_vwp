"""한국어 UI 문자열.

키는 `en.py` 와 같아야 한다 - `test_i18n` 이 둘을 견준다. 없는 키는 화면에
키가 그대로 보이므로 금방 드러나지만, 보이기 전에 시험이 먼저 잡는다.
"""

STRINGS = {
    # -- 등급 --------------------------------------------------
    "tier.normal": "정상",
    "tier.warn": "주의",
    "tier.alert": "경고",
    "tier.emergency": "긴급",
    "tier.full": "가득참",
    "tier.unknown": "확인불가",
    # -- 공통 --------------------------------------------------
    "common.none": "-",
    "common.save": "저장",
    "common.cancel": "취소",
    "common.close": "닫기",
    "common.back": "뒤로",
    "shell.back_to": "{page}(으)로 돌아갑니다 (Esc)",
    # -- 계정 상세 창 (홈 표에서 두 번 누르면) -------------------
    "detail.title": "{account} - 계정 상세",
    "detail.loading": "읽는 중...",
    "detail.failed": "읽지 못했습니다: {error}",
    "detail.gone": "그 계정을 찾지 못했습니다 (지워졌을 수 있습니다).",
    "detail.partial_failure": "{parts}을(를) 읽지 못했습니다. 나머지는 그대로입니다.",
    "detail.part.sample": "현재 용량",
    "detail.part.trend": "추세",
    "detail.part.forecast": "FULL 예측",
    "detail.part.scan": "야간 스캔 결과",
    "detail.part.health": "백업 대조",
    "detail.backup_link": "백업: {account}",
    "detail.now_heading": "지금",
    "detail.capacity": "사용 / 전체",
    "detail.free": "남은 용량",
    "detail.inode": "inode 사용률",
    "detail.quota": "quota",
    "detail.collected": "최근 수집",
    "detail.error": "수집 오류: {message}",
    "detail.no_sample": "아직 수집된 표본이 없습니다 (수집이 한 번 돌아야 채워집니다).",
    "detail.forecast_heading": "FULL 예측",
    "detail.scan_heading": "야간 상세 스캔",
    "detail.scan_delta": "지난 스캔 대비 {delta}",
    "detail.scan_never": "아직 완료된 상세 스캔이 없습니다.",
    "detail.health_heading": "과제 백업",
    "detail.health_line": "백업 확인 {done}건 · 확인 안 됨 {risky}건",
    "detail.health_none": "대조할 과제 실행 디렉터리가 없습니다.",
    "detail.health_no_link": "연결된 백업 계정이 없어 판정하지 않았습니다.",
    "detail.reclaimable": "정리하면 {size} 빕니다 (백업이 확인된 것만 셉니다)",
    "detail.tab.large": "큰 파일",
    "detail.tab.growth": "용량 변화",
    "detail.tab.health": "과제별 백업",
    "detail.health.col.task": "과제 / 실행",
    "detail.health.col.status": "백업",
    "detail.health.col.size": "크기",
    "detail.health.col.reclaim": "정리 가능",
    "detail.no_rows": "보여 줄 것이 없습니다 (상세 스캔이 한 번 돌아야 채워집니다).",
    "detail.btn.trend": "추세 자세히",
    "detail.btn.scan": "상세 스캔에서 보기",
    "detail.health_unseen": "BACKUP 여부를 알 수 없음 {count}건 (다음 야간 스캔부터 보입니다)",
    "health.tip.backed_up": "백업 계정에서 같은 이름을 비슷한 크기로 찾았습니다. 정리 후보입니다 (지우기 전에 사람이 확인).",
    "health.tip.missing": "BACKUP 은 있는데 백업 계정에서 같은 이름을 찾지 못했습니다. 지금 없어지면 복구할 곳이 없습니다.",
    "health.tip.partial": "백업 계정에 일부만 있거나 크기가 모자랍니다.",
    "health.tip.unseen": "run 폴더 안쪽이 스캔 기록에 없어 BACKUP 이 있는지 모릅니다 (예전 스캔·du 엔진).",
    "health.tip.no_backup_dir": "run 폴더 안에 BACKUP 이 아직 없습니다. 진행 중인 과제의 정상 상태입니다.",
    "health.tip.no_link": "연결된 백업 계정이 없어 판정하지 않았습니다.",
    "health.tip.found": "찾은 곳: {path}",
    "health.tip.coverage": "덮은 비율 {pct}% (백업 쪽 {mirror} / 이쪽 BACKUP {mine})",
    "health.tip.missing_items": "백업 계정에 없는 항목: {items}",
    "health.tip.coarse": "BACKUP 안의 항목 없이 run 폴더 이름과 크기로만 맞췄습니다.",
    "health.status.backed_up": "확인됨",
    "health.status.missing": "백업 없음",
    "health.status.partial": "일부만",
    "health.status.no_backup_dir": "BACKUP 전",
    "health.status.unseen": "알 수 없음",
    "health.status.no_link": "연결 없음",
    "scan.tab.summary": "요약",
    "scan.tab.accounts": "계정별",
    "scan.tab.growth": "용량 변화",
    "scan.tab.dirs": "큰 폴더",
    "dirs.col.path": "폴더",
    "dirs.col.size": "바로 든 파일",
    "dirs.col.files": "파일 수",
    "dirs.col.avg": "평균 크기",
    "dirs.heading": "{account}: 바로 든 파일이 많은 폴더 {count}개",
    "dirs.none": "{account}: 바로 든 파일이 1GB 넘는 폴더를 아직 모르거나 없습니다 (다음 상세 스캔 뒤에 채워집니다).",
    "dirs.new": "목록에 없던 폴더",
    "dirs.band.title": "큰 폴더 {count}개가 계정에서",
    "dirs.chip.many": "파일 1만 개 넘는 폴더 {count}",
    "dirs.chip.grew": "크게 는 폴더 {count}",
    "dirs.tip": (
        "폴더에 바로 든 파일의 합입니다 (하위 폴더는 빼고). 작은 파일이 많이 모인 곳을\n"
        "찾습니다 - 하나하나는 큰 파일 목록에 못 들어도 모이면 수백 GB 입니다.\n"
        "깊이와 상관없이 1GB 넘는 폴더를 큰 것부터 모읍니다. 하위 폴더까지 합친 크기와\n"
        "구조는 '폴더 펼쳐 보기' 에서 봅니다. 두 번 누르면 그 폴더에서 터미널."
    ),
    "scan.tab.large": "큰 파일",
    "scan.tab.runs": "run 폴더별",
    "runs.col.account": "계정",
    "runs.col.run": "과제 / run",
    "runs.col.size": "run 아래 합계",
    "runs.col.touched": "마지막 손댄 때",
    "runs.col.cold": "오래된 몫",
    "runs.all_accounts": "모든 계정",
    "runs.all_accounts_tip": "모든 계정의 run 을 한 표에 - 계정 칸이 섭니다 (계정이 많으면 그리는 데 오래 걸립니다). 끄면 고른 계정만.",
    "runs.pick": "어느 계정의 run 을 볼까요?",
    "runs.pick_hint": "한 계정씩 봅니다 - 고르면 그 계정의 run 폴더가 섭니다 (위 콤보로도 바꿉니다)",
    "runs.pick_placeholder": "계정 고르기 …",
    "runs.pick_item": "{account}  ·  run {count}개  ·  {size}",
    "runs.pick_item_none": "{account}  ·  run 없음",
    "runs.all_name": "모든 계정",
    "runs.heading": "{account}: run 폴더 {count}개",
    "runs.heading_cut": "큰 것과 크게 변한 것 {shown}개만 싣습니다",
    "runs.none": (
        "{account}: run 폴더(이름에 _run_)를 아직 모르거나 없습니다 - 상세 스캔이 끝나면 "
        "채워집니다 (업데이트 직후면 smvwp_cli.py prepare 한 번)."
    ),
    "runs.band.title": "run 폴더 {count}개가",
    "runs.band.share": "잰 용량의 {pct}%",
    "runs.band.change": "지난 스캔 대비 {delta}",
    "runs.chip.new": "새로 만들어진 run 폴더 {count}",
    "runs.chip.new_tip": "지난 스캔이 그 자리를 열어 봤는데 없던 run 입니다.",
    "runs.chip.grew": "크게 늘어난 run 폴더 {count}",
    "runs.chip.grew_tip": "지난 스캔의 1.5배 넘게 커진 run 입니다.",
    "runs.chip.gone": "지워진 run 폴더 {count}",
    "runs.chip.gone_tip": (
        "지난 스캔에는 있었는데 이번 스캔이 그 자리를 열어 봤을 때 없던 run 입니다. "
        "정리를 부탁한 것이 됐는지 여기서 봅니다."
    ),
    "runs.chip.outside": "계정 합계 밖 run {count}",
    "runs.chip.outside_tip": "그 위 폴더를 끝까지 못 재(오류) 계정 잰 합계에 들지 않은 run 입니다 - 목록과 합계에서 뺐습니다. 다음 바퀴가 그 폴더를 다시 잽니다.",
    "runs.chip.stale": "다시 잴 때 없던 run {count}",
    "runs.chip.stale_tip": "큰 폴더를 나눠 잴 때 먼저 남은 run 줄인데, 그 아래를 다시 잴 때는 없었습니다 (지워졌거나 이름이 바뀜) - 목록과 합계에서 뺐습니다.",
    "runs.chip.idle": "6개월 넘게 그대로인 run 폴더 {count}",
    "runs.chip.idle_tip": (
        "그 아래 가장 새 파일도 180일 넘게 된 run 입니다 - 끝난 run 일 가능성이 큽니다. "
        "지워도 된다는 뜻은 아닙니다 (백업·보관본일 수 있습니다)."
    ),
    "runs.new": "새로 만들어짐",
    "runs.new_tip": "지난 스캔이 그 자리를 열어 봤는데 없던 run 입니다.",
    "runs.gone": "지워짐",
    "runs.gone_tip": "지난 스캔 때 {size} 였는데 이번 스캔에는 없습니다.",
    "runs.was": "지난 스캔 때 {size}",
    "runs.unknown_tip": (
        "지난 스캔에 없지만 그때 그 자리를 다 열어 보지 못했습니다 (권한·시간 초과 등) - "
        "새로 생겼는지 모릅니다."
    ),
    "runs.cold_tip": "그 아래 {days}일 넘게 안 바뀐 파일 {size} (설정 detail_scan_cold_days)",
    "runs.tip": (
        "과제 run 폴더(이름에 _run_)마다 그 아래 전부의 합입니다. run 이 어느 깊이에 있든\n"
        "잡고, run 안의 run 은 따로 세지 않습니다. 작업 계정에게 정리를 부탁하는 단위로 봅니다.\n"
        "머리줄을 누르면 지난 스캔 대비 순으로 - 어디서 늘었나. '주인별 정리 부탁' 은 주인마다\n"
        "목록을 묶습니다. 두 번 누르면 그 run 에서 터미널. 이 도구는 지우지 않습니다."
    ),
    "scan.tab.owners": "사람별",
    "owners.col.name": "사람",
    "owners.col.size": "크기",
    "owners.col.delta": "지난 스캔 대비",
    "owners.col.files": "파일 수",
    "owners.none": "{account}: 사람별 사용량이 아직 없습니다 (파이썬 순회 엔진으로 한 바퀴 돌아야 채워집니다).",
    "owners.caption": "{account}: 파일 주인별 - 스캔이 크기를 재며 같이 센 것",
    "owners.band.title": "가장 많이 쓰는 사람",
    "owners.band.sub": "{size} · 계정의 {pct}%",
    "owners.chip.count": "{count}명",
    "people.caption": "모든 계정({count}곳)을 사람별로 - 줄을 고르면 아래에 그 사람의 정리 대상",
    "people.tip": (
        "스캔이 크기를 재며 센 파일 주인별 합을 계정을 넘어 이름으로 더했습니다. 정리 대상은 "
        "계정마다 남은 큰 폴더(바로 든 파일의 합)와 큰 파일 중 그 사람 것입니다 - 폴더와 그 안의 "
        "파일은 겹칠 수 있어 서로 더하지 않습니다. '오래됨' 은 {days}일 넘게 안 바뀐 것입니다. "
        "이 도구는 아무것도 지우지 않습니다."
    ),
    "people.none": "아직 사람별 사용량이 없습니다 (파이썬 순회 엔진으로 한 바퀴 돌아야 채워집니다).",
    "people.band.title": "가장 많이 쓰는 사람 · 모든 계정",
    "people.band.sub": "{size} · 모든 계정의 {pct}%",
    "people.chip.old": "오래 안 건드린 것 {size}",
    "people.chip.pending": "주인 확인 중 {count}",
    "people.chip.pending_tip": "큰 폴더·큰 파일의 주인을 보는 중입니다 - 오는 대로 채웁니다.",
    "people.col.total": "모든 계정",
    "people.col.accounts": "계정별",
    "people.col.old": "오래 안 건드림",
    "people.col.kind": "종류",
    "people.col.path": "경로",
    "people.col.account": "계정",
    "people.col.size": "크기",
    "people.kind.dir": "폴더",
    "people.kind.file": "파일",
    "people.kind.dir_tip": "큰 폴더 - 그 폴더에 바로 든 파일의 합 (하위 폴더 제외)",
    "people.kind.file_tip": "큰 파일 하나",
    "people.spots.caption": "{name}: 정리 대상 {count}개 - 두 번 누르면 그 자리에서 터미널",
    "people.spots.none": "{name}: 큰 폴더·큰 파일 목록에 든 것이 없습니다",
    "people.btn.one": "이 사람 리포트",
    "people.btn.one_tip": "고른 사람의 모든 계정 합계·계정별 몫과 정리 대상 상위(폴더·파일 각 {count}개)를 글로 봅니다. 복사·저장할 수 있습니다.",
    "people.btn.all": "모두 리포트",
    "people.btn.all_tip": "사람마다 모든 계정 합계·계정별 몫과 정리 대상 상위(폴더·파일 각 {count}개)를 한 글로 봅니다.",
    "people.age.today": "오늘",
    "people.age.days": "{days}일 전",
    "people.age.months": "{months}개월 전",
    "people.age.years": "{years}년 전",
    "people.old": "오래됨",
    "people.old_tip": "{days}일 넘게 안 바뀜 - 정리 후보로 먼저 보세요",
    "people.report.title": "사람별 정리 대상 (모든 계정)",
    "people.report.head": "{people}명 · 사람마다 큰 폴더·큰 파일 상위 · 오래됨 = {days}일 넘게 안 바뀜",
    "people.report.pending": "(주인을 아직 못 본 {count}개는 빠졌습니다)",
    "people.report.person": "■ {name}  모든 계정 {total}",
    "people.report.delta": "  (지난 스캔 대비 {delta})",
    "people.report.accounts": "계정별:",
    "people.report.old_sum": "오래 안 건드린 것 {size} ({days}일 넘게)",
    "people.report.dirs": "큰 폴더 상위 {count} (바로 든 파일의 합)",
    "people.report.files": "큰 파일 상위 {count}",
    "people.report.no_spots": "큰 폴더·큰 파일 목록에 든 것 없음",
    "guide.owners": "이 계정을 가장 많이 쓰는 사람: {names}",
    "trend.title": "용량 추세",
    "trend.btn.open": "추세 보기",
    "trend.col": "추세",
    "trend.range_label": "기간",
    "trend.range_days": "최근 {days}일",
    "trend.loading": "불러오는 중...",
    "trend.failed": "불러오지 못했습니다: {error}",
    "trend.no_account": "계정을 고르면 추세가 표시됩니다.",
    "trend.no_data": "이력이 없습니다",
    "trend.no_data_in_range": "이 기간에는 표본이 없습니다. 수집기가 돌아야 쌓입니다.",
    "trend.summary": "지금 {now}% · 이 기간 최저 {low}% / 최고 {high}%",
    "trend.range": "최저 {low}% / 최고 {high}%",
    "trend.change": "기간 동안 {delta}%p",
    "trend.gaps": "표본이 없는 구간 {count}칸 (선이 끊긴 곳)",
    "trend.note": (
        "세로축은 0~100%로 고정입니다. 데이터에 맞춰 늘이면 78%에서 80%로 간 것이 "
        "화면을 꽉 채워 큰일이 난 것처럼 보입니다. 점선은 주의(90%)와 경고(95%)입니다.\n"
        "선이 끊긴 곳은 그때 수집기가 돌지 않은 것입니다 - 이어 그으면 없는 값을 "
        "있는 것처럼 보여주게 되므로 끊어 둡니다."
    ),
    # -- 무엇부터 할까: 줄을 눌렀을 때의 안내 -------------------
    "priority.hint": "줄을 누르면 지금 상황과 할 일을 자세히 봅니다",
    "guide.title": "{account} - 무엇을 하면 되나",
    "guide.title_general": "무엇을 하면 되나",
    "guide.level.critical": "지금 조치",
    "guide.level.high": "오늘 안에",
    "guide.level.medium": "알아 두기",
    "guide.section.situation": "지금 상황",
    "guide.section.why": "왜 먼저인가",
    "guide.section.steps": "무엇을 하면 되나",
    "guide.section.commands": "확인 명령 - 읽기만 하는 명령입니다",
    "guide.loading": "근거를 읽는 중...",
    "guide.bar.now": "지금 {pct}%",
    "guide.bar.after": "정리하면 {after}%",
    "guide.bar.now_after": "지금 {pct}% - 안내대로 정리하면 {after}%",
    "guide.no_evidence": "보여 줄 근거가 아직 없습니다 (야간 상세 스캔이 한 번 돌아야 채워집니다).",
    "guide.never_deletes": "이 도구는 파일을 지우지 않습니다. 정리는 과제 담당자에게 요청하세요.",
    "guide.btn.copy_commands": "명령 복사",
    "guide.btn.copy_path": "경로 복사",
    "guide.btn.account": "계정 상세",
    "guide.btn.scan": "상세 스캔으로",
    "guide.copied": "복사했습니다: {text}",
    "guide.partial": "{parts}을(를) 읽지 못해 근거가 일부 비어 있습니다.",
    "guide.more": " 외 {count}개",
    "guide.coarse_warning": (
        "이 중 일부는 BACKUP 폴더 안쪽을 못 보고 run 폴더 이름과 크기로만 대조했습니다. "
        "정리를 요청하기 전에 백업 쪽을 한 번 열어 보세요."
    ),
    "guide.col.task": "과제 / 실행",
    "guide.col.reclaim": "정리하면",
    "guide.col.backup_size": "백업 쪽 크기",
    "guide.col.backup_at": "백업 위치",
    "guide.col.path": "경로",
    "guide.col.size": "크기",
    "guide.col.delta": "지난 스캔 대비",
    "guide.col.status": "백업",
    "guide.col.missing": "백업에 없는 항목",
    "guide.col.file": "파일",
    "guide.col.share": "계정 비중",
    "guide.evidence.cleanup": "정리 후보 - 백업 계정에 같은 이름·크기로 있는 것이 확인된 과제",
    "guide.evidence.where": "어디가 많이 차지하나 - 지난 스캔 대비 많이 는 경로",
    "guide.evidence.no_backup": "백업이 확인되지 않은 과제",
    "guide.evidence.big_file": "이 계정의 큰 파일 (주황색이 이 줄의 파일)",
    "guide.evidence.surge": "어디서 늘었나 - 지난 스캔 대비 많이 는 경로",
    "guide.full.situation": "{account} 이(가) 속한 스토리지가 {pct}% 찼습니다.",
    "guide.full.numbers": "사용 {used} · 남은 {free}",
    "guide.full.forecast": "지금 속도면 FULL 까지: {forecast}",
    "guide.full.why_now": (
        "100% 가 되면 이 스토리지를 쓰는 모든 작업의 쓰기가 실패합니다. 저장하던 "
        "레이아웃과 돌던 시뮬레이션이 중간에 깨지고, 같은 스토리지를 쓰는 다른 "
        "계정도 함께 막힙니다. 그래서 목록 맨 위에 둡니다."
    ),
    "guide.full.why_soon": (
        "아직 급하지는 않지만 경고 구간입니다. 여유가 있을 때 비워 두면 "
        "급할 때 서두르다 실수할 일이 줄어듭니다."
    ),
    "guide.full.fix.step1": (
        "아래 정리 후보 {count}개(합계 {freeable})는 백업 계정에 같은 이름·크기로 "
        "있는 것이 확인된 과제입니다. 큰 것부터 과제 담당자에게 정리를 요청하세요."
    ),
    "guide.full.fix.step2": (
        "요청하기 전에 확인 명령으로 원본과 백업 쪽 크기를 한 번 비교해 보세요."
    ),
    "guide.full.fix.step3": "정리가 끝나면 홈의 `새로고침`을 누르면 사용률이 바로 바뀝니다.",
    "guide.full.nofix.step1": (
        "아래 목록에서 많이 늘어난 곳을 보고, 그 경로의 담당자에게 정리할 수 있는지 "
        "물어보세요. 더 자세히는 `계정 상세`의 큰 파일·용량 변화에 있습니다."
    ),
    "guide.full.nofix.step2": (
        "정리 후보가 안 나오는 흔한 이유는 백업 계정이 연결되지 않은 것입니다. "
        "`계정 관리`에서 이 계정의 백업 계정을 연결하면 다음 스캔부터 후보가 나옵니다."
    ),
    "guide.full.nofix.step3": (
        "당장 비울 것이 없으면 스토리지 관리자에게 용량 증설이나 쿼터 조정을 요청하세요."
    ),
    "guide.no_backup.situation": (
        "{account} 에서 BACKUP 단계까지 간 과제 {count}개({size})가 연결된 백업 "
        "계정({backup})에서 확인되지 않았습니다."
    ),
    "guide.no_backup.why": (
        "이 과제들은 사본이 한 벌뿐입니다. 실수로 지우거나 스토리지에 문제가 생기면 "
        "되살릴 곳이 없습니다. 용량 문제가 아니라 잃을 위험이라 높게 둡니다."
    ),
    "guide.no_backup.step1": (
        "아래 '백업에 없는 항목'이 백업 계정에서 찾지 못한 폴더 이름입니다. "
        "백업 담당자에게 복사가 됐는지 확인하세요."
    ),
    "guide.no_backup.step2": (
        "'일부만'은 백업 쪽 크기가 원본의 95% 에 못 미치는 것입니다 - 복사가 도중에 "
        "끊겼을 수 있습니다."
    ),
    "guide.no_backup.step3": "백업이 확인될 때까지 이 과제들은 정리 대상에서 빼세요.",
    "guide.no_backup.step4": "백업을 마친 뒤 다음 야간 스캔이 돌면 이 줄은 저절로 사라집니다.",
    "guide.cleanup.situation": (
        "{account} 에 백업이 확인된 과제 {count}개가 있습니다. 정리하면 {freeable} 이(가) 빕니다."
    ),
    "guide.cleanup.why": (
        "스토리지가 급하지는 않지만, 이미 백업된 과제가 원본 자리를 차지하고 있습니다. "
        "여유 있을 때 정리해 두면 급할 때 서두르지 않아도 됩니다."
    ),
    "guide.cleanup.step1": (
        "아래 목록은 BACKUP 안의 폴더들이 백업 계정에 같은 이름·비슷한 크기(95% 이상)로 "
        "있는 과제입니다."
    ),
    "guide.cleanup.step2": "과제 담당자에게 원본을 정리해도 되는지 확인하세요.",
    "guide.cleanup.step3": "요청하기 전에 확인 명령으로 원본과 백업 쪽 크기를 비교해 보세요.",
    "guide.big_file.situation": "{name} 파일 하나가 {size} 로 계정 전체의 {pct}% 를 차지합니다.",
    "guide.big_file.grew": "지난 스캔보다 {delta} 커졌습니다.",
    "guide.big_file.new": "지난 스캔의 큰 파일 목록에는 없던 파일입니다.",
    "guide.big_file.why": (
        "파일 하나가 계정을 이만큼 차지하면 대개 의도치 않게 커진 것입니다 - 끝나지 않은 "
        "시뮬레이션 출력, 남겨 둔 코어 덤프나 로그 같은 것들입니다. 하나만 정리해도 효과가 큽니다."
    ),
    "guide.big_file.step1": "확인 명령으로 파일 주인과 마지막 수정 시각을 보세요.",
    "guide.big_file.step2": (
        "수정 시각이 방금이면 돌고 있는 작업이 계속 키우는 중일 수 있습니다 - 주인에게 알리세요."
    ),
    "guide.big_file.step3": "필요 없는 파일이면 주인에게 정리를 요청하세요.",
    "guide.surge.situation": "{account} 이(가) 지난 스캔보다 {delta} 늘었습니다 (지금 {total}).",
    "guide.surge.why": (
        "하룻밤 사이 이만큼 늘면 대개 특정 작업 하나 때문입니다. 이 속도가 이어지면 "
        "FULL 이 그만큼 앞당겨집니다."
    ),
    "guide.surge.step1": "아래 목록에서 어디가 늘었는지 보세요.",
    "guide.surge.step2": "예정된 작업(새 과제 시작, 대량 시뮬레이션)이면 괜찮습니다.",
    "guide.surge.step3": "예상 밖이면 그 경로의 담당자에게 무엇이 쌓이는지 물어보세요.",
    "guide.unscanned.situation": "상세 스캔이 한 번도 끝나지 않은 계정: {names}",
    "guide.unscanned.why": (
        "정리 후보·큰 파일·급증은 야간 상세 스캔 결과로만 알 수 있습니다. 이 계정들에 "
        "대해 목록이 비어 있는 것은 '문제 없음'이 아니라 '아직 모름'입니다."
    ),
    "guide.unscanned.step1": "`상세 스캔` 탭에서 cron 등록 상태를 확인하세요 (빨간 글씨면 밤에 안 돕니다).",
    "guide.unscanned.step2": "계정이 크면 한 밤에 다 못 돌 수 있습니다 - `계정별` 탭의 진행률을 보세요.",
    "guide.unscanned.step3": "급하면 `지금 상세 스캔 실행`으로 바로 돌릴 수 있습니다.",
    "guide.coarse.situation": "과제 {count}개는 BACKUP 폴더 안쪽을 못 보고 판정했습니다.",
    "guide.coarse.why": (
        "이 스캔 기록에는 BACKUP 안의 폴더 이름이 없습니다 (예전 스캔이거나 du 엔진). "
        "그래서 run 폴더 이름과 전체 크기로만 비교했습니다 - '확인됨'이 실제보다 "
        "강하게 읽힐 수 있습니다."
    ),
    "guide.coarse.step1": "순회 엔진(기본)이면 다음 야간 스캔부터 BACKUP 안의 폴더 이름까지 하나하나 대조합니다.",
    "guide.coarse.step2": "du 엔진을 쓴다면 설정에서 스캔 깊이를 run 폴더 깊이 + 2 (보통 5) 로 올려야 합니다.",
    "guide.coarse.step3": "그 전까지는 정리를 요청하기 전에 백업 쪽을 직접 열어 확인하세요.",
    "priority.heading": "무엇부터 할까",
    "priority.summary": "할 일 {count}건 · 지금 조치 {critical}건 · 정리하면 {freeable} 빕니다",
    "priority.nothing": "지금 먼저 손댈 것이 없습니다.",
    "priority.all_clear": "할 일 없음",
    "priority.unavailable": "우선순위를 계산하지 못했습니다. 아래 표는 그대로 볼 수 있습니다.",
    "priority.unscanned": "아직 상세 스캔이 끝나지 않은 계정 {count}개는 판단에 넣지 못했습니다 ({names})",
    "priority.coarse": "과제 {count}개는 BACKUP 안쪽까지 못 보고 판정했습니다 (다음 야간 스캔부터 정확해집니다)",
    "priority.item.full_shared_with_fix": (
        "{mount} · 계정 {accounts}개 {pct}% - 정리하면 {freeable} 빕니다 (백업 확인된 과제 {count}개)"
    ),
    "priority.item.full_shared": (
        "{mount} · 계정 {accounts}개 {pct}% - 비울 수 있는 것을 아직 못 찾았습니다"
    ),
    "guide.col.account": "계정",
    "guide.col.tasks": "정리 후보 과제",
    "guide.evidence.shared": "이 스토리지를 쓰는 계정들 - 정리할 것이 많은 쪽부터",
    "guide.full.shared": (
        "{mount} 을(를) 계정 {count}개가 함께 쓰고, 지금 {pct}% 찼습니다: {names}"
    ),
    "guide.full.shared_how": (
        "`df` 가 이 계정들에 같은 파일시스템·같은 크기를 돌려주어 한 자리로 묶었습니다."
    ),
    "guide.full.why_shared": (
        "한 계정만 정리해도 같은 스토리지를 쓰는 나머지 계정까지 함께 숨통이 트입니다."
    ),
    "guide.full.shared.step": (
        "아래에서 정리할 것이 가장 많은 계정부터 봅니다. `계정 상세` 로 그 계정의 "
        "과제 목록을 열 수 있습니다."
    ),
    "priority.item.full_with_fix": "{account} {pct}% - 정리하면 {freeable} 빕니다 (백업 확인된 과제 {count}개)",
    "priority.item.full": "{account} {pct}% - 비울 수 있는 것을 아직 못 찾았습니다",
    "priority.item.no_backup": "{account}: 백업이 확인되지 않은 과제 {count}개 ({size}) - 지금 사라지면 복구할 곳이 없습니다",
    "priority.item.cleanup": "{account}: 정리하면 {freeable} 빕니다 (백업 확인된 과제 {count}개)",
    "priority.item.big_file": "{account}: {name} 하나가 {size} - 계정의 {pct}%입니다",
    "priority.item.surge": "{account}: 지난 스캔보다 {delta} 늘었습니다 (지금 {total})",
    "priority.chip.cold": "오래된 폴더",
    "priority.detail.cold": "{name} - {days}일 넘게 그대로",
    "priority.item.cold": "{account}: {name} 의 {size} 가 {days}일 넘게 그대로입니다",
    "guide.cold.situation": "{name} 안의 {size} 가 {days}일 넘게 바뀌지 않았습니다 (폴더의 90% 이상).",
    "guide.cold.why": "오래 안 바뀐 큰 덩어리는 정리할 때 가장 먼저 물어볼 곳입니다. 다만 테이프아웃 보관본처럼 오래됐어도 남겨야 하는 것이 있습니다 - 이 도구는 지워도 된다고 판단하지 않습니다.",
    "guide.cold.step1": "확인 명령으로 안에 무엇이 있는지, 최근에 바뀐 파일이 정말 없는지 보세요.",
    "guide.cold.step2": "백업 계정에 같은 것이 있는지 '계정 상세' 의 과제별 백업에서 보세요.",
    "guide.cold.step3": "보관할 것이 아니면 그 폴더의 주인에게 정리를 요청하세요.",
    "tree.tab.list": "목록",
    "tree.tab.map": "그림",
    "treemap.btn.up": "위로",
    "treemap.btn.home": "처음으로",
    "treemap.rest": "직접 있는 파일",
    "treemap.share": "계정의 {pct}%",
    "treemap.empty": "그릴 것이 없습니다.",
    "treemap.hint": (
        "넓이가 곧 용량입니다. 조각을 두 번 누르면 그 안으로 들어갑니다. "
        "회색은 폴더가 아니라 계산으로 만든 칸이라 들어갈 수 없습니다. "
        "빨간 테두리는 눈에 띄는 것입니다."
    ),
    "digest.run": "지난 스캔",
    "digest.run_took": "걸린 시간 {duration}",
    "digest.running": "도는 중",
    "digest.running_detail": "끝나면 여기에 결과가 채워집니다",
    "digest.never_run": "아직 한 번도 끝나지 않았습니다",
    "digest.status.completed": "끝까지 완주",
    "digest.status.paused": "아침에 멈춤",
    "digest.status.stopped": "중지 요청으로 멈춤",
    "digest.status.error": "오류로 멈춤",
    "digest.status.running": "도는 중",
    "digest.duration_hm": "{hours}시간 {minutes}분",
    "digest.duration_m": "{minutes}분",
    "digest.delta": "전체 증가",
    "digest.delta_detail": "지난 스캔과 견준 계정 {count}개",
    "digest.no_compare": "견줄 지난 스캔이 없습니다",
    "digest.biggest": "가장 많이 는 계정",
    "digest.biggest_detail": "{delta} · 지금 {total}",
    "digest.findings": "살펴볼 것",
    "digest.findings_none": "지금은 눈에 띄는 것이 없습니다",
    "digest.findings_detail": "그중 급한 것 {urgent}건",
    "digest.findings_heading": "살펴볼 것",
    "digest.findings_empty": "눈에 띄는 것이 없습니다. 다른 탭에서 자세히 볼 수 있습니다.",
    "digest.findings_hint": "줄을 누르면 그 계정의 해당 탭으로 갑니다.",
    "digest.item.failed": "{account}: 재지 못한 경로 {count}곳 - 권한이나 오류를 확인하세요",
    "digest.item.partial": "{account}: 권한이 없어 덜 세어진 경로 {count}곳 - 실제 크기는 이보다 큽니다",
    "digest.item.unavailable_unreadable": "{account}: {when} 스캔에서 계정 경로를 열 수 없어 건너뛰었습니다 ({detail}) - 마운트·경로·권한을 확인하세요. 지난 결과를 그대로 보여 줍니다",
    "digest.item.unavailable_empty": "{account}: {when} 스캔에서 계정 경로가 비어 보여 건너뛰었습니다 - 마운트가 빠졌을 수 있습니다. 지난 결과를 그대로 보여 줍니다",
    "digest.item.large_file": "{account}: {name} - {size} ({change})",
    "digest.item.growth": "{account}: 지난 스캔보다 {delta} 늘었습니다 (지금 {total})",
    "digest.item.cold": "{account}: {name} 의 {size} 가 {days}일 넘게 그대로입니다 (마지막 변경 {newest})",
    "digest.chip.failed": "실패",
    "digest.chip.unavailable": "건너뜀",
    "digest.chip.partial": "덜 셈",
    "digest.chip.growth": "늘어남",
    "digest.chip.large_file": "큰 파일",
    "digest.chip.cold": "오래됨",
    "digest.chip.grown": "는 계정 {count}",
    "digest.chip.shrunk": "준 계정 {count}",
    "digest.metric.places": "{count}곳",
    "digest.growth_heading": "계정별 지난 스캔 대비",
    "digest.growth_hint": "누르면 그 계정의 용량 변화로 갑니다.",
    "digest.growth_tip": "{name}: {delta} (지금 {total})",
    "load.title": "서버 부하 이력",
    "load.btn.open": "서버 부하",
    "load.btn.refresh": "새로고침",
    "load.speed_btn": "스캔 세기",
    "load.speed_tip": "밤 · 주말 · 낮에 몇 볼륨을 함께, 계정 하나를 몇 스레드로 훑나.\n'스캔 세기' 에서 바꾸고, 8 · 16 · 32 로 재 보는 명령도 거기 있습니다.",
    "load.speed.night": "평일 밤 {volumes}볼륨 × {workers}",
    "load.speed.weekend": "주말 밤 {volumes}볼륨 × {workers}",
    "load.speed.day": "낮 {volumes}볼륨 × {workers}",
    "speed.title": "스캔 세기",
    "speed.chip.cores": "이 장비 코어 {count}",
    "speed.chip.cores_tip": "순회는 대부분 파일서버를 기다립니다 - 천장은 코어보다 볼륨 수와 파일서버입니다.",
    "speed.chip.volumes": "계정 {accounts} · 볼륨 {volumes}",
    "speed.chip.volumes_tip": "같은 볼륨의 계정은 동시 볼륨과 무관하게 하나씩 돕니다.\n같은 디렉터리를 더 쪼개도 빨라지지 않았고, 다른 볼륨 둘은 처리량이 배가 됐습니다 (실측).",
    "speed.chip.engine": "엔진 {engine}",
    "speed.field.checkpoint_workers": "계정 안 동시 작업 (밤)",
    "speed.field.checkpoint_workers.tip": "계정 하나를 몇 스레드로 훑나 (du 엔진이면 du 몇 개). 1~32.",
    "speed.field.nightly_parallel_accounts": "평일 밤 동시 볼륨",
    "speed.field.nightly_parallel_accounts.tip": "서로 다른 볼륨의 계정을 몇 갈래로 함께 도나. 1~16.",
    "speed.field.weekend_parallel_accounts": "주말 밤 동시 볼륨",
    "speed.field.weekend_parallel_accounts.tip": "주말 밤에 쓰는 동시 볼륨. 1~16.",
    "speed.field.daytime_parallel_volumes": "낮 동시 볼륨",
    "speed.field.daytime_parallel_volumes.tip": "낮 스캔(밤이 못 끝낸 계정만, 06~21시)이 함께 도는 볼륨. 부하가 문턱을 넘으면 쉽니다. 1~16.",
    "speed.field.daytime_walk_workers": "낮 계정 안 스레드",
    "speed.field.daytime_walk_workers.tip": "낮 스캔이 계정 하나를 훑는 스레드. 1~32.",
    "speed.field.scan_in_processes": "볼륨마다 프로세스 따로",
    "speed.field.scan_in_processes.tip": "끄면 한 프로세스 안의 스레드라 파이썬 코어 하나에 막힙니다.",
    "speed.preset_tip": "계정 안 동시 작업을 {count}(으)로",
    "speed.reach_tip": "파일서버에 한꺼번에 걸리는 요청의 위쪽 끝 - 함께 도는 볼륨(실제 볼륨 수까지) × 계정 안 동시 작업.",
    "speed.reach.night": "평일 밤 {volumes}갈래 × {workers} = 동시 {requests}",
    "speed.reach.weekend": "주말 밤 {volumes}갈래 × {workers} = 동시 {requests}",
    "speed.reach.day": "낮 {volumes}갈래 × {workers} = 동시 {requests}",
    "speed.probe": "8 · 16 · 32 로 재 보기 (읽기만)",
    "speed.probe_tip": "터미널에서 돌리면 스레드 1·2·4·8·16·32, 프로세스 1·2·4·8 로 같은 폴더를 재고\n어느 값부터 더 빨라지지 않는지 짧은 코드로 요약합니다. 파일은 읽기만 합니다.",
    "speed.copy": "명령 복사",
    "speed.copied": "복사했습니다",
    "speed.save": "저장",
    "speed.when": "다음 스캔부터 씁니다",
    "speed.view_only": "보기 전용 - 저장할 수 없습니다",
    "speed.suggested": "부하 시험 추천을 채웠습니다 - 저장해야 바뀝니다",
    "load.loadtest_btn": "부하 시험",
    "load.loadtest_tip": "우리가 내놓은 세기(낮 설정 · 계정 안 4 · 8 · 16 · 32 · 밤 설정)를 약한 것부터 잠깐씩\n걸어 보고, 얼마나 얹히는지와 낮 · 밤에 알맞은 세기를 잽니다. 읽기만 합니다.",
    "loadtest.title": "부하 시험",
    "loadtest.chip.cpu": "CPU 논리 {threads} · 물리 {cores}",
    "loadtest.chip.cpu_threads": "CPU 논리 {threads}",
    "loadtest.chip.cpu_tip": "{model} · {sockets}소켓 · {ghz}GHz · {kind}\n{os} · 커널 {kernel} · {vendor}\ntop 기준으로 논리 CPU 하나가 100% - 우리 CPU 알약도 같은 기준입니다 (우리 800% 면 논리 80개 서버의 10%).",
    "loadtest.chip.memory": "메모리 {gb}GB",
    "loadtest.chip.memory_tip": "스왑 {swap}GB - 메모리가 90% 를 넘으면 '메모리' 문제로 칩니다.",
    "loadtest.chip.nfs_tip": "켠 계정이 올라탄 NFS 마운트 {mounts}개 · vers {versions} · {protos} · rsize {rsize}K · nconnect {nconnect}\n켜진 네트워크 장치 {links}개, 가장 빠른 것 {link}Gb",
    "loadtest.chip.ours_machine": "= {cores}코어 - 서버 논리 CPU {cpus}개의 {pct}%",
    "loadtest.spec.virtual": "가상 머신",
    "loadtest.spec.metal": "실 장비",
    "loadtest.chip.volumes": "볼륨 {volumes} · 계정 {accounts}",
    "loadtest.chip.volumes_tip": "단계마다 볼륨 갈래마다 프로세스 하나를 띄워, 아직 안 걸은 폴더부터 읽기만 합니다\n(같은 폴더를 다시 걸으면 NFS 캐시가 데워져 가볍게 보입니다).",
    "loadtest.chip.plan": "{count}단계 · 약 {minutes}분",
    "loadtest.chip.plan_tip": "바탕(안 걸음) {base}초, 그다음 세기마다 {seconds}초씩 걸고 사이에 {rest}초 쉽니다.\n어느 단계가 남에게 과부하면 그보다 센 단계는 걸지 않습니다.",
    "loadtest.seconds_label": "단계마다",
    "loadtest.seconds": "{n}초",
    "loadtest.start": "시작",
    "loadtest.start_tip": "약한 것부터 차례로 겁니다. 언제든 멈출 수 있습니다 - 읽던 폴더를 마치고 멈춥니다.",
    "loadtest.stop": "멈춤",
    "loadtest.view_only": "보기 전용 창에서는 시험을 걸지 않습니다",
    "loadtest.scan_running": "상세 스캔이 도는 중이라 걸지 않습니다 - 끝난 뒤에",
    "loadtest.no_accounts": "켠 계정이 없습니다",
    "loadtest.step.base": "바탕",
    "loadtest.step.day": "낮 설정",
    "loadtest.step.preset": "계정 안",
    "loadtest.step.night": "밤 설정",
    "loadtest.step.weekend": "주말 설정",
    "loadtest.step.label": "{names} {lanes}×{workers}",
    "loadtest.step.base_label": "바탕 (안 걸음)",
    "loadtest.step.tip": "볼륨 {lanes}갈래 × 갈래마다 순회 {workers}스레드 = 파일서버에 동시 요청 {requests}",
    "loadtest.step.base_tip": "아무것도 걸지 않고 잰 바닥 - 걸었을 때와 견줍니다.",
    "loadtest.state.waiting": "기다림",
    "loadtest.state.skipped": "건너뜀",
    "loadtest.state.skipped_tip": "앞 단계가 과부하였거나 멈춰서 걸지 않았습니다.",
    "loadtest.state.prepare": "준비",
    "loadtest.state.rest": "쉬는 중",
    "loadtest.state.running": "{elapsed}/{seconds}초",
    "loadtest.chip.rate": "{rate}/초",
    "loadtest.chip.rate_tip": "초당 훑은 파일 · 폴더 (갈래를 합친 것)",
    "loadtest.chip.ours": "우리 {pct}%",
    "loadtest.chip.ours_tip": "우리 CPU 평균 - top 기준, 코어 하나 = 100%. 가장 높을 때 {peak}%",
    "loadtest.chip.rank": "top {rank}위",
    "loadtest.chip.rank_tip": "우리 묶음(창 · 시험 프로세스)을 작업 하나로 쳤을 때 top 의 순위 (가운데 값)",
    "loadtest.chip.share": "몫 {pct}%",
    "loadtest.chip.share_tip": "그 사이 모든 프로세스가 쓴 CPU 가운데 우리 몫",
    "loadtest.chip.rtt": "NFS {ms}ms",
    "loadtest.chip.rtt_tip": "NFS 왕복(가장 느린 마운트) 평균 · 가장 높을 때 {peak}ms · 바탕 {base}",
    "loadtest.chip.blocked": "남 대기 {count}",
    "loadtest.chip.blocked_tip": "D 상태로 막힌 남의 프로세스 평균 · 가장 많을 때 {peak}",
    "loadtest.chip.others": "남 CPU {pct}%",
    "loadtest.chip.others_tip": "우리를 뺀 나머지가 쓴 CPU (서버 전체 대비)",
    "loadtest.level.ok": "여유",
    "loadtest.level.watch": "주의",
    "loadtest.level.busy": "과부하",
    "loadtest.chip.level": "낮 {day} · 밤 {night}",
    "loadtest.chip.level_tip": "낮 판정은 남 CPU 까지, 밤 판정은 우리가 남에게 주는 영향(NFS 왕복 · 남 대기 · 메모리)만 봅니다.",
    "loadtest.problem.r": "NFS↑",
    "loadtest.problem.d": "남 대기↑",
    "loadtest.problem.c": "1코어 넘음",
    "loadtest.problem.t": "top 1위",
    "loadtest.problem.s": "더 안 빨라짐",
    "loadtest.problem.m": "메모리",
    "loadtest.problem.k": "캐시",
    "loadtest.problem.x": "끊김",
    "loadtest.bar.tip": "서버 CPU 전체 - 우리 {ours}% · 남 {others}% · 여유 {idle}%",
    "loadtest.step.lanes": "볼륨 늘리기",
    "loadtest.chip.plan_range": "{count}단계 +볼륨 늘리기 {extra} · 약 {low}~{high}분",
    "loadtest.best.title": "베스트 수치",
    "loadtest.best.title_tip": "걸어 본 세기 가운데 기간마다 가장 알맞은 것 - 세기 창의 칸 이름과 값으로.\n지금 설정과 견준 빠르기, 우리 CPU 가 서버 전체에서 차지하는 몫을 함께 봅니다.",
    "loadtest.best.day": "낮",
    "loadtest.best.day_tip": "판정이 바탕보다 나빠지지 않고 우리 CPU 가 코어 하나를 넘지 않은 세기 가운데,\n가장 빠른 것의 87% 이상을 내는 가장 약한 것.",
    "loadtest.best.night": "평일 밤",
    "loadtest.best.night_tip": "남에게 과부하가 아닌 세기 가운데(볼륨 늘리기 포함), 가장 빠른 것의 87% 이상을 내는 가장 약한 것\n- 더 세게 걸어도 15% 안 빨라지면 서버에 얹기만 합니다.",
    "loadtest.best.weekend": "주말 · 공휴일",
    "loadtest.best.weekend_tip": "주말 · 공휴일도 남에게 주는 영향만 보는 밤과 같은 기준이라 평일 밤 베스트와 같은 세기입니다.\n견주는 것은 지금 주말 설정입니다.",
    "loadtest.best.waiting": "시험 뒤에",
    "loadtest.best.none": "맞는 세기 없음",
    "loadtest.best.none_tip": "걸어 본 세기가 모두 과부하였거나, 재기 전에 멈췄습니다.",
    "loadtest.best.setting": "{name} {value}",
    "loadtest.best.same": "지금 설정 그대로",
    "loadtest.best.gain": "지금 {now}의 {gain}배",
    "loadtest.best.gain_tip": "같은 시험에서 지금 설정 {now} 은 초당 {now_rate}, 베스트는 {rate}",
    "loadtest.best.now_busy": "지금 것은 과부하",
    "loadtest.best.now_skipped": "지금 {now}: 과부하 뒤라 안 걸음",
    "loadtest.best.ours": "우리 {cores}코어 · 서버의 {pct}%",
    "loadtest.best.ours_tip": "우리 CPU 평균 {ours}% (top 기준, 코어 하나 = 100%) - 서버 논리 CPU {cpus}개 가운데",
    "loadtest.pick.apply": "세기 창에 채워 열기",
    "loadtest.pick.apply_tip": "베스트 수치를 스캔 세기 창에 채워 엽니다 - 저장은 그 창에서 직접 합니다.\n계정 안 동시 작업은 평일 밤 · 주말이 한 칸을 같이 씁니다.",
    "loadtest.code": "피드백 코드",
    "loadtest.code_tip": "폐쇄망이라 복사가 안 되면 이 세 줄(SM T…)을 옮겨 쳐 주세요 - 어려우면 첫 줄과 둘째 줄(이 장비 사양)만.\n터미널에도 같은 띠가 찍히고, 창을 닫을 때 한 번 더 보입니다.",
    "loadtest.copy": "복사",
    "loadtest.copied": "복사했습니다",
    "loadtest.band_title": "★ 부하 시험 코드 ★  아래 줄(SM T…)을 모두 Claude 에게 넘겨 주세요 - 어려우면 첫 줄과 둘째 줄만",
    "loadtest.end.done": "끝 - {count}단계를 다 걸었습니다",
    "loadtest.end.stopped": "멈췄습니다 - {count}단계까지",
    "loadtest.end.busy": "과부하라 더 센 단계는 건너뛰었습니다 - {count}단계까지",
    "loadtest.end.scan": "상세 스캔이 시작돼 멈췄습니다 - {count}단계까지",
    "loadtest.end.error": "오류로 멈췄습니다: {message}",
    "loadtest.end.no_accounts": "켠 계정이 없어 걸지 않았습니다",
    "loadtest.last": "지난 시험 {when} · {host}",
    "loadtest.running": "시험 중 - 창을 닫으면 멈춥니다",
    "loadtest.stopping": "멈추는 중 - 읽던 폴더를 마칩니다",
    "loadtest.chip.read": "읽은 것 - 파일 {files}개 · {size} · {seconds}초 동안",
    "loadtest.live.title": "지금",
    "loadtest.live.prepare": "준비 중",
    "loadtest.live.prepare_tip": "읽을 갈래(프로세스)를 미리 띄웁니다 - 띄우는 CPU 가 첫 단계 숫자에 섞이지 않게.",
    "loadtest.live.base": "바탕 재는 중",
    "loadtest.live.base_tip": "아무것도 걸지 않고 잽니다 - 걸었을 때와 견줄 바닥이고, load 의 '평소' 도 이때 잡습니다.",
    "loadtest.live.measure": "거는 중",
    "loadtest.live.rest": "쉬는 중",
    "loadtest.live.rest_tip": "단계 사이에 쉽니다 - NFS 왕복이 바탕으로 돌아오게.",
    "loadtest.live.stopping": "멈추는 중",
    "loadtest.live.stopping_tip": "읽던 폴더를 마치고 멈춥니다 - 큰 폴더면 몇십 초 걸릴 수 있습니다. 잰 데까지는 남습니다.",
    "loadtest.live.stop_tip": "여기서 바로 멈춥니다. 읽던 폴더를 마치고 나오며, 잰 단계까지는 결과와 코드가 남습니다.",
    "loadtest.live.since": "{seconds}초째",
    "loadtest.live.rest_time": "{left}초 뒤 시작",
    "loadtest.live.threads": "동시 {requests} = 볼륨 {lanes} × 스레드 {workers}",
    "loadtest.live.threads_base": "걸지 않음",
    "loadtest.live.threads_tip": "볼륨 갈래마다 프로세스 하나, 그 안에 스레드 {workers}개 - NFS 에 한꺼번에 거는 요청 {requests}개 (읽기만).",
    "loadtest.live.count": "단계 {index}/{total}",
    "loadtest.live.count_tip": "0 은 바탕(안 걸음). 볼륨 늘리기 단계는 시험이 정하는 대로 늘어납니다.",
    "loadtest.live.left": "남은 약 {minutes}분",
    "loadtest.live.left_seconds": "남은 {seconds}초",
    "loadtest.live.left_tip": "볼륨 늘리기 단계까지 다 돌 때의 시간입니다 - 덜 돌거나 과부하로 멈추면 더 일찍 끝납니다.",
    "loadtest.live.cpu_label": "서버 CPU",
    "loadtest.live.cpu_tip": "서버의 논리 CPU {cpus}개 전체 가운데 쓰이는 몫 (top 의 %Cpu 와 같은 뜻)\n우리 {ours}% · 남 {others}% · 여유 {idle}%",
    "loadtest.live.first_values": "첫 값은 3초 뒤",
    "loadtest.live.ours": "우리 {cores}코어 · 서버의 {pct}%",
    "loadtest.live.ours_tip": "top 기준 우리 프로세스 합 {top}% (코어 하나 = 100%)\nCPU 를 많이 쓰는 순서로 {rank}위",
    "loadtest.live.load": "load {now} · 평소의 {ratio}배",
    "loadtest.live.load_plain": "load {now}",
    "loadtest.live.load_tip": "load average - 1분 {one} · 5분 {five} · 15분 {fifteen}\n논리 CPU {cpus}개 하나당 {per} - 0.7 아래면 여유, 1 을 넘으면 CPU 보다 일이 많습니다 (NFS 대기도 들어갑니다)\n평소 = 시험을 걸기 전의 15분 평균 {usual}",
    "loadtest.live.step_heading": "이 단계",
    "loadtest.live.total_heading": "시험 전체",
    "loadtest.live.files": "파일 {n}",
    "loadtest.live.dirs": "폴더 {n}",
    "loadtest.live.seen_tip": "갈래가 이 단계에서 지금까지 읽은 것 - 1초마다 알리고 3초마다 다시 그립니다.",
    "loadtest.live.size_tip": "읽은 파일 · 폴더의 점유 용량 (du 와 같은 셈, .snapshot 은 빼고).",
    "loadtest.live.total": "파일 {files} · {size} · {elapsed}",
    "loadtest.live.total_tip": "끝난 단계와 지금 단계에서 읽은 것을 더한 것, 그리고 시작부터 지난 시간.",
    "loadtest.live.base_rtt": "바탕 {ms}",
    "loadtest.live.rtt_tip": "가장 느린 NFS 마운트의 왕복 시간 (지금 3초) - 바탕보다 크게 늘면 남도 느려집니다.",
    "loadtest.live.blocked_tip": "남의 프로세스 가운데 디스크 · NFS 를 기다리며 멈춘(D) 것의 수.",
    "loadtest.live.secs": "{s}초",
    "loadtest.live.mins": "{m}분 {s}초",
    "loadtest.live.hours": "{h}시간 {m}분",
    "load.range_label": "기간",
    "load.range_days": "최근 {days}일",
    "load.sort_label": "작업 정렬",
    "load.sort.cpu": "CPU 큰 것부터",
    "load.sort.mem": "메모리 큰 것부터",
    "load.loading": "불러오는 중...",
    "load.failed": "불러오지 못했습니다: {error}",
    "load.no_samples": (
        "아직 부하 표본이 없습니다. 수집기(15분 주기)가 한 번은 돌아야 쌓이기 "
        "시작하고, 시간대별로 판단하려면 며칠은 모여야 합니다."
    ),
    "load.why.out_of_range": "이 기간엔 표본이 없습니다 - 마지막 표본은 {ago}입니다. 그 뒤로 왜 안 쌓였는지는 아래 알약에.",
    "load.why.not_collected": "이 데이터 폴더에서 수집이 돈 흔적이 없습니다 - cron 의 `smvwp_cli.py collect` 가 도는지 보세요.",
    "load.why.old_collector": (
        "df 는 {df_ago} 모였는데 그 수집기가 이 판이 아닙니다 - cron 이 옛 자리의 옛 판을 "
        "부르는 것 같습니다. 새로 푼 곳에서 `./setup_cron.csh` 를 다시 돌려 주세요."
    ),
    "load.why.no_proc": "수집한 장비({host})에서 /proc 을 못 읽어 잴 수 없었습니다.",
    "load.why.blank": "수집할 때 CPU·load 를 못 읽어 빈 표본이라 버렸습니다.",
    "load.why.locked": (
        "수집할 때 스캔 DB 가 잠겨 표본을 미뤄 두었습니다 - 다음 수집 때 넣습니다. "
        "그때 스캔이 돌았는지는 알약에 마우스를 올리면 보입니다."
    ),
    "load.why.pending": "{count}벌 대기",
    "load.why.measure_failed": "수집할 때 부하를 재다 실패했습니다 - 알약에 마우스를 올리면 오류가 보입니다.",
    "load.why.save_failed": "부하 표본을 저장하다 실패했습니다 - 알약에 마우스를 올리면 오류가 보입니다.",
    "load.why.unknown": "마지막 수집이 남긴 말: {outcome}",
    "load.why.gone": "마지막 수집은 표본을 저장했다는데 여기엔 없습니다 - 창이 보는 데이터 폴더: {data_dir}",
    "load.why.chip.collected": "마지막 수집 {ago}",
    "load.why.chip.never": "수집 기록 없음",
    "load.why.chip.samples": "표본 {count}벌 · 마지막 {ago}",
    "load.why.chip.no_samples": "표본 한 번도 없음",
    "load.why.outcome.saved": "표본 저장함",
    "load.why.outcome.no_proc": "/proc 없음",
    "load.why.outcome.blank": "빈 표본",
    "load.why.outcome.locked": "스캔 DB 잠김",
    "load.why.outcome.measure_failed": "재다 실패",
    "load.why.outcome.save_failed": "저장 실패",
    "load.why.outcome.unknown": "모르는 말",
    "load.why.outcome.none": "말 없음 (옛 판)",
    "load.why.outcome_tip_none": "이 수집기는 표본을 어떻게 했는지 남기지 않는 판입니다.",
    "load.summary": (
        "표본 {samples}벌 · 우리 스캔이 없을 때 다른 작업이 쓴 CPU {idle}, "
        "스캔 중에는 {busy} · {best}"
    ),
    "load.best_hour": "가장 한가한 때 {hour} ({verdict})",
    "load.has_room": "여유 있음",
    "load.no_room": "여유 없음",
    "load.mixed_suffix": "  (우리 스캔 섞임)",
    "load.ours_suffix": "  (우리)",
    "load.hours_heading": "시간대별 · 우리 스캔 CPU 와 다른 작업 CPU. 붉은 줄은 이미 붐비는 시간대입니다",
    "load.jobs_heading": "그 시간에 서버를 쓴 작업",
    "load.jobs_note": (
        "CPU 평균은 상위 목록에 들었던 표본들만의 평균입니다. 한가할 때는 목록에 "
        "못 들어 빠지므로 하루 평균보다 높게 나옵니다 - '이 작업이 평소 쓰는 양'으로 "
        "읽으면 안 됩니다. 열 제목을 눌러 정렬할 수 있습니다."
    ),
    "load.mounts_heading": "NFS 마운트",
    "load.mounts_note": (
        "왕복(rtt)은 파일서버가 답하기까지, 대기(queue)는 요청이 보내지기도 전에 "
        "우리 쪽에서 기다린 시간입니다. 대기가 더 크면 병목은 파일서버가 아니라 "
        "이쪽 RPC 슬롯이고, 그때 병렬을 줄이면 정확히 반대 처방입니다."
    ),
    "load.queue_tip": "대기가 왕복보다 큽니다 - 병목이 우리 쪽 RPC 슬롯입니다.",
    "load.col.hour": "시간대",
    "load.col.ours_cpu": "우리 스캔 CPU",
    "load.ours_cell_tip": "스캔이 돌던 표본 {samples}벌의 평균 · 최고 {peak} (서버 전체 용량 대비)",
    "load.jobs_heading_ours": "우리 스캔 작업 · 다른 작업은 가림",
    "load.jobs_none_ours": "이 기간에 잡힌 우리 스캔 작업이 없습니다 - '다른 작업도 보기' 로 전부 봅니다",
    "load.show_others": "다른 작업도 보기",
    "load.show_others_tip": "그 시간에 서버를 쓴 작업 전부 (CPU · 메모리 상위). 우리 것에는 '(우리)' 가 붙습니다.",
    "load.impact.no_scan": "이 기간에 우리 스캔이 돈 표본 없음",
    "load.impact.no_scan_tip": "서버 표본(2분마다)을 뜰 때 우리 스캔 프로세스가 하나도 없었습니다.",
    "load.impact.ours": "우리 스캔 CPU 평균 {avg} · 최고 {peak}",
    "load.impact.ours_tip": "스캔이 돌던 표본 {samples}벌만 - 서버 전체 용량 대비 (코어 전부 = 100%).",
    "load.impact.busy": "서버 바쁨 스캔 중 {scan} · 없을 때 {idle}",
    "load.impact.busy_tip": "CPU 전체 사용률 - 우리 몫까지 들어 있습니다. 두 값의 차가 대략 우리가 더한 것입니다\n(시간대가 달라서 생긴 차도 섞입니다).",
    "load.impact.others": "다른 작업 스캔 중 {scan} · 없을 때 {idle}",
    "load.impact.others_tip": "우리를 뺀 나머지가 쓴 CPU. 스캔 중에 크게 줄었으면 우리가 밀어냈을 수 있습니다\n(시간대가 달라서일 수도 있습니다).",
    "load.impact.waiting": "I/O 대기 우리 {ours} · 남 {others} (스캔 없을 때 남 {idle})",
    "load.impact.waiting_tip": "디스크 · NFS 를 기다리는(D 상태) 프로세스 평균 수. 스캔 중 남의 대기가 늘면\n파일서버를 함께 쓰는 사람이 우리 때문에 기다렸을 수 있습니다.",
    "load.col.others_cpu": "다른 작업 CPU",
    "load.col.load": "load",
    "load.col.waiting": "I/O 대기 작업",
    "load.col.samples": "표본",
    "load.col.user": "사용자",
    "load.col.job": "작업",
    "load.col.cpu_peak": "CPU 최고",
    "load.col.cpu_avg": "CPU 평균",
    "load.col.mem_peak": "메모리 최고",
    "load.col.mount": "마운트",
    "load.col.ops": "요청 수",
    "load.col.rtt": "왕복",
    "load.col.queue": "대기",
    "tree.title": "폴더 펼쳐 보기",
    "tree.btn.view_tip": "지금 펼쳐 둔 만큼을 글로 (들여쓰기는 깊이, 줄 끝에 전체 경로). 더 펼치면 더 들어갑니다.",
    "tree.btn.open": "폴더 펼쳐 보기",
    "tree.btn.expand": "한 단계 더 펼치기",
    "tree.col.path": "폴더",
    "tree.col.size": "크기",
    "tree.col.share": "계정 비중",
    "tree.col.change": "지난 스캔 대비",
    "tree.col.files": "파일 수",
    "tree.col.cold": "{days}일 넘게 그대로",
    "tree.cold_tip": "이 폴더의 {pct}% 가 {days}일 넘게 바뀌지 않았습니다\n가장 최근에 바뀐 파일: {newest}",
    "tree.note.pieced": (
        "시간 초과로 나눠 잰 폴더입니다. 크기는 하위 폴더를 더한 값이라 "
        "이 폴더에 직접 있는 파일은 빠져 있습니다."
    ),
    "tree.note.previous_pieced": "지난 스캔은 이 폴더를 나눠 쟀습니다 - 그때 하위 폴더를 더한 값과 견줬습니다.",
    "tree.loading": "불러오는 중...",
    "tree.busy": "이미 불러오는 중입니다.",
    "tree.failed": "불러오지 못했습니다: {error}",
    "tree.no_account": "계정을 고르면 폴더가 표시됩니다.",
    "tree.no_scan": "아직 완료된 상세 스캔이 없습니다. 한 번은 끝나야 안쪽을 볼 수 있습니다.",
    "tree.rest": "(이 폴더에 직접 있는 파일)",
    "tree.more": "(그 밖 폴더 {count}개)",
    "tree.file": "파일: {name}",
    "tree.new": "지난 스캔에 없던 것",
    "tree.legend": (
        "크기는 자기 자신을 포함한 합계입니다. 하위 폴더를 다 더해도 부모보다 "
        "작으면 그 차이가 '이 폴더에 직접 있는 파일'입니다.\n"
        "회색 줄은 계산으로 만든 줄이라 더 들어갈 수 없습니다. "
        "'지난 스캔 대비'를 계산하지 않는 것도 그래서입니다 - 그때의 하위 구성이 "
        "지금과 같다는 보장이 없어 그럴듯하지만 틀린 수가 됩니다."
    ),
    "common.yes": "예",
    "common.no": "아니오",
    "common.unknown_value": "확인불가",
    # -- 대시보드 ----------------------------------------------
    "app.title": "Storage Manager VWP",
    "app.title_versioned": "Storage Manager VWP · {version}",
    "app.title_view_only": "{title} · 보기 전용",
    "app.title_scoped": "{title} · 보기 전용 · {label} 계정 {count}개",
    "dashboard.df_caveat": (
        "※ 사용률은 계정 경로가 속한 파일시스템 전체 사용량 기준입니다 "
        "(df 특성상 계정 단독 사용량이 아닙니다)."
    ),
    "dashboard.col.name": "이름",
    "dashboard.col.size": "사용량 / 총 용량",
    "dashboard.tip.filesystem": "파일시스템: {value}",
    "dashboard.tip.mount": "마운트: {value}",
    "dashboard.tip.used": "사용량: {value}",
    "dashboard.tip.total": "총 용량: {value}",
    "dashboard.tip.free": "남은 용량: {value}",
    "dashboard.col.byte_pct": "용량 사용률",
    "dashboard.col.collected_at": "최근 수집",
    "dashboard.col.kind": "성격",
    "dashboard.collect_error_short": "수집 실패",
    "dashboard.filter": "이름·경로로 찾기",
    "dashboard.list_filtered": "{total}개 중 {shown}개 보임",
    "dashboard.list_title": "계정 목록",
    "dashboard.list_hint": "행을 두 번 누르면 그 계정의 모든 것을 한 창에서 봅니다",
    "dashboard.time_live_tip": "화면 값은 새로고침에서 방금 df 로 읽은 것 · 남긴 마지막 표본은 {stored}",
    "dashboard.view_only": "보기 전용 - 수집·상세 스캔은 하지 않고 남이 써 둔 결과만 읽습니다",
    "dashboard.view_only_scoped": "보기 전용 · {label} - 계정 {count}개만 봅니다 (전체 {total}개)",
    "scan.view_only_tip": "보기 전용 창입니다 - 스캔은 관리자의 cron 이나 관리자의 창이 돌립니다",
    "dashboard.btn.collect_now": "새로고침",
    "dashboard.btn.collect_now_tooltip": (
        "df로 사용률을 다시 읽어 표를 갱신합니다. 즉시 끝나며 대상 파일시스템에 "
        "부하를 주지 않습니다 (디렉터리를 훑는 것은 '상세 스캔' 탭입니다)."
    ),
    "dashboard.btn.accounts": "계정 관리 / 설정...",
    "dashboard.btn.diagnose": "진단...",
    "dashboard.btn.reports": "보고서...",
    "dashboard.btn.search": "검색...",
    "dashboard.no_accounts": "등록된 계정이 없습니다. '계정 관리'에서 추가하세요.",
    "dashboard.all_normal": "모든 계정 정상 ({count}개 계정)",
    "dashboard.warn_summary": "주의 이상 계정 {count}개 - 가장 급함: {worst}",
    "dashboard.hero_detail": "가장 높은 사용률 · {account}",
    "dashboard.not_collected": "아직 수집되지 않음",
    "dashboard.collect_failed": "수집 실패: {message}",
    "dashboard.measuring": "df 확인 중 {done}/{total} - 끝난 계정부터 바로 고칩니다",
    "dashboard.view_only_live": "보기 전용 - df 로 지금 값만 다시 읽습니다 (저장하지 않음)",
    "dashboard.already_measuring": "이미 df 를 읽는 중입니다 - 끝나는 대로 표가 바뀝니다",
    "dashboard.live_elsewhere": "df 지금 값 {count}개 (실패 {failed}) - 방금 cron 이 수집해 저장·알림은 그쪽 것",
    "dashboard.live_view_only": "보기 전용 - df 지금 값 {count}개 (실패 {failed}), 저장하지 않음",
    "dashboard.collecting": "수집 중...",
    "dashboard.collected": "수집 완료 ({count}개 계정)",
    "data.title": "데이터 폴더",
    "data.btn.open": "데이터 폴더…",
    "data.summary": "모두 {total} · {since}부터 모았습니다",
    "data.summary_empty": "모두 {total} · 아직 모은 데이터가 없습니다",
    "data.loading_start": "데이터 폴더를 읽는 중…",
    "data.loading": "데이터 폴더를 읽는 중 · {item} ({index}/{total})",
    "data.read_failed": "데이터 폴더를 읽지 못했습니다: {message}",
    "data.col.item": "분류",
    "data.col.size": "용량",
    "data.col.count": "개수",
    "data.col.since": "언제부터",
    "data.col.keep": "보관",
    "data.item.config": "설정 (config.json)",
    "data.item.samples": "15분 사용률 표본 (samples.db)",
    "data.item.scan": "상세 스캔 (detail_scan.db)",
    "data.item.search": "이름 목록 (names/ - 이름 검색)",
    "data.item.search_legacy": "예전 검색 DB (search_index.db) - 이제 안 씀, 지워도 됨",
    "data.item.outbox": "알림 (outbox/)",
    "data.item.audit": "알림 감사 기록 (notify_audit/)",
    "data.item.reports": "보고서 (reports/)",
    "data.item.logs": "로그 (logs/)",
    "data.item.state": "상태 파일 (알림 상태·잠금 등)",
    "data.scan.results": "측정 결과 (경로별 크기)",
    "data.scan.checkpoints": "작업 목록 (체크포인트)",
    "data.scan.large_files": "큰 파일 목록",
    "data.scan.runs": "스캔 실행 기록",
    "data.scan.load_samples": "스캔 중 부하 표본",
    "data.scan.server_samples": "서버 부하 표본",
    "data.scan.usage": "사용 기록",
    "data.count.rows": "{count}줄",
    "data.count.files": "파일 {count}개",
    "data.count.accounts": "계정 {count}개",
    "data.count.more": "{count}줄 넘음",
    "data.keep.days": "{days}일",
    "data.keep.generations": "최근 세대 {count}개",
    "data.keep.forever": "지우지 않음",
    "data.keep.capped": "최대 {size}",
    "data.keep.current": "지금 것만",
    "data.keep.per_item": "줄마다 다름",
    "data.failed": "읽지 못함",
    "data.note": "보기만 하는 화면입니다. 오래된 것은 '보관' 칸의 규칙대로 수집과 스캔이 저절로 정리하고, 보관 기간은 계정 관리의 상세 설정에서 바꿉니다. 상세 스캔 DB 는 파일 하나라 용량은 그 줄에만 있고, 아래 줄은 그 안에 든 것의 개수입니다.",
    "dashboard.step.open": "데이터 파일 열기",
    "dashboard.step.samples": "최신 사용률",
    "dashboard.step.history": "30일 추세",
    "dashboard.step.forecast": "FULL 예측",
    "dashboard.step.health": "백업 대조",
    "dashboard.step.scan": "스캔 상태",
    "dashboard.step.plan": "우선순위",
    "dashboard.loading_start": "데이터를 읽는 중…",
    "dashboard.loading": "데이터를 읽는 중 · {step} ({index}/{total})",
    "scan.loading_accounts": "상세 스캔 상태를 읽는 중 · 계정 {index}/{total}",
    "dashboard.collected_elsewhere": "방금 다른 곳(cron 등)에서 수집한 값을 보여 줍니다",
    "dashboard.collected_with_failures": "수집 완료 ({count}개 계정, 실패 {failed}건)",
    "dashboard.collect_error": "수집 오류: {message}",
    # -- 수집 신선도 --------------------------------------------
    "freshness.just_now": "방금",
    "freshness.minutes_ago": "{minutes}분 전",
    "freshness.hours_ago": "{hours}시간 전",
    "freshness.days_ago": "{days}일 전",
    "freshness.never": "수집된 적 없음",
    "freshness.stale_summary": "⚠ 계정 {count}개의 수집이 멈춰 있습니다 (가장 오래된 것: {age})",
    "freshness.gappy_summary": (
        "⚠ 계정 {count}개는 최근 {hours}시간 중 {coverage}%만 수집됐습니다. "
        "cron이 돌지 않아 GUI를 열 때만 수집되고 있을 수 있습니다 "
        "(확인: crontab -l)"
    ),
    # -- 메뉴 --------------------------------------------------
    "tab.home": "홈",
    "tab.scan": "상세 스캔",
    # 다른 말을 쓰는 사람도 찾아야 하므로 두 말을 다 쓴다.
    "menu.language": "언어 (Language)",
    # -- 상세 스캔 ---------------------------------------------
    "scan.headline.running": "{kind} 실행 중",
    "scan.headline.running_pct": "{kind} 실행 중 · {percent}%",
    "scan.headline.idle": "대기 중 · 지난 실행: {status}",
    "scan.headline.never": "대기 중 · 아직 실행한 적 없음",
    "scan.btn.run_now": "지금 상세 스캔 실행",
    "scan.btn.run_now_tooltip": (
        "시간창(22:00~06:00)과 무관하게 지금 실행합니다. 대상 파일시스템에 "
        "부하를 줄 수 있으므로 업무 시간에는 주의해서 사용하세요."
    ),
    "scan.btn.stop": "안전 중지",
    "scan.btn.stop_tooltip": (
        "실행 중인 스캔에 중지를 요청합니다. 강제 종료가 아니라 다음 "
        "체크포인트에서 스스로 멈추고, 완료한 작업은 그대로 보존됩니다."
    ),
    "scan.latest_started": "시작 {started_at}",
    "scan.pending_tasks": "남은 작업 {count:,}개",
    "scan.progress_counts": "디렉터리 {done:,}/{total:,} 완료 ({percent}%)",
    "scan.progress_tip": (
        "시간 초과로 디렉터리를 쪼개면 작업이 더해져 총계가 늘어납니다. "
        "그래서 진행률이 잠깐 뒤로 갈 수 있습니다 - 고장이 아닙니다."
    ),
    "scan.paths_under": "경로는 {root} 기준",
    "scan.status_error": "스캔 상태를 읽을 수 없습니다: {message}",
    "scan.account_label": "계정",
    "scan.col.path": "경로",
    "scan.col.current_size": "현재 크기",
    "scan.col.delta": "이전 스캔 대비",
    "scan.col.delta_dated": "{previous} 대비",
    "scan.col.focus": "가장 많이 변한 곳",
    "scan.col.trend": "추세",
    "scan.trend_tip": "{first} {first_size} → {last} {last_size} (스캔 {count}번)",
    "growth.unmeasured": "지난번 못 잼",
    "growth.unmeasured_tip": (
        "지난 스캔에서 이 폴더를 재지 못해(권한·시간 초과) 그때 얼마였는지 모릅니다. "
        "늘었다고 말하지 않습니다."
    ),
    "growth.focus": "{where} ({delta})",
    "growth.focus.new": "{where} (새 폴더, {delta})",
    "growth.focus.gone": "{where} (없어짐, {delta})",
    "growth.focus.spread": "여러 곳에 고르게",
    "growth.focus.files": "이 폴더에 직접 있는 파일 ({delta})",
    "growth.focus.files_in": "{where}에 직접 있는 파일 ({delta})",
    "growth.focus.tip": "이 폴더의 변화 {total} 가운데 {delta}가 여기서 ({pct}%)",
    "scan.nth": "{n}번째 스캔",
    "scan.select_account": "계정을 선택하면 용량 변화가 표시됩니다.",
    "scan.no_baseline": "{account}: 아직 완료된 기준선이 없습니다 (상세 스캔이 한 바퀴 끝나야 표시됩니다).",
    "scan.growth_caption": "{account}: {current} 스캔 기준, {previous} 스캔과 같은 경로끼리 비교{notice}",
    "scan.baseline_only_caption": (
        "{account}: {current} 스캔 결과만 있습니다 "
        "(비교할 이전 스캔이 없어 증감은 다음 스캔부터 표시됩니다){notice}"
    ),
    "scan.partial_warning": (
        "⚠ 경로 {count}곳은 읽을 수 없는 하위 디렉터리가 있어 실제보다 작게 "
        "측정되었습니다 (권한 부족). 증가량도 그만큼 축소될 수 있습니다."
    ),
    "scan.cpu_usage": (
        "직전 스캔 CPU: 평균 {avg}% · 최대 {peak}% (top 기준, 코어 1개=100%) "
        "· 장비 전체의 {system}%"
    ),
    "scan.memory_usage": "메모리 최대 {peak} (장비 전체의 {percent}%)",
    "scan.failed_warning": (
        "⚠ 경로 {count}곳은 크기를 재지 못했습니다. 아래 사유를 확인하세요 "
        "(권한 부족이면 관리자에게 읽기 권한을 요청하거나 대상에서 제외하면 됩니다)."
    ),
    "scan.failed_more": "  … 외 {count}곳 (전체 목록은 주간 보고서에서)",
    "reports.scan_progress_heading": "[상세 스캔 진행 상황]",
    # -- 상세 스캔 탭: 계정별 현황 표 --------------------------
    "scan.acct.heading": (
        "행을 고르면 오른쪽 위 계정 선택이 따라오고, 두 번 누르면 그 계정의 용량 변화로 갑니다."
    ),
    "scan.acct.name": "계정",
    "scan.acct.kind": "성격",
    "scan.acct.progress": "진행",
    "scan.acct.pending": "남은 작업",
    "scan.acct.measured": "찾은 용량",
    "scan.acct.eta": "예상 남은 시간",
    "scan.acct.last_scan": "최근 스캔",
    "scan.acct.note": "비고",
    "scan.acct.never": "아직 없음",
    "scan.acct.progress_counts": "디렉터리 {done}/{total} 완료",
    "scan.acct.progress_tip": (
        "완료한 디렉터리 / 전체. 전체는 진행 중 늘어날 수 있습니다 - "
        "시간이 오래 걸리는 디렉터리를 쪼개면 작업이 추가되기 때문입니다. "
        "진행률이 가끔 뒤로 가는 것은 고장이 아닙니다."
    ),
    "scan.acct.measured_tip": (
        "이번 스캔에서 지금까지 실제로 측정한 용량입니다. 스캔이 도는 동안 "
        "계속 늘어납니다. 계정 전체 용량이 아니라 '여기까지 세어 본 양'입니다."
    ),
    "scan.acct.eta_value": "약 {duration}",
    "scan.acct.eta_unknown": "측정 중",
    "scan.acct.eta_tip": (
        "이번 스캔이 실제로 낸 속도(디렉터리 하나당 걸린 시간의 중앙값)에 "
        "남은 개수를 곱한 어림값입니다. 미리 계산한 예측이 아닙니다.\n\n"
        "남은 디렉터리가 지나온 것보다 무거우면 더 걸리고, 쪼개기로 작업이 "
        "늘면 값이 커집니다. 표본이 모자라면 '측정 중'으로 남습니다."
    ),
    "scan.acct.note_failed": "실패 {count}곳",
    "scan.acct.note_partial": "일부만 읽음 {count}곳",
    "partial.reason.denied": "권한 없음",
    "partial.reason.stale": "NFS 핸들 끊김",
    "partial.reason.io": "입출력 오류",
    "partial.reason.gone": "재는 사이 없어짐",
    "partial.reason.long": "이름이 너무 김",
    "partial.reason.other": "기타",
    "partial.reason_count": "{reason} {count}",
    "partial.band.account": "{name}: {count}곳",
    "partial.tip.head": "덜 센 경로 {count}곳 - 그 아래 못 읽은 것은 빠져, 실제 크기는 이보다 큽니다",
    "partial.tip.path": "• {path} - 못 읽은 항목 {count}개",
    "partial.tip.path_unknown": "• {path}",
    "partial.tip.sample": "      예) {path} - {reason}",
    "partial.tip.more": "  … 그 밖에 {count}곳",
    "partial.tip.old": "어느 항목을 왜 못 읽었는지는 다음 스캔부터 남습니다.",
    "partial.do.denied": "권한 없음 → 그 폴더 주인에게 읽기 권한을 받거나, 볼 필요가 없으면 스캔 대상에서 빼세요.",
    "partial.do.stale": "NFS 핸들 끊김 → 재는 사이 서버 쪽에서 바뀌었습니다. 대개 다음 스캔에서 풀립니다.",
    "partial.do.io": "입출력 오류 → 저장 장치·NFS 쪽 문제일 수 있습니다. 밤마다 이어지면 관리자에게 알리세요.",
    "partial.do.gone": "재는 사이 없어짐 → 스캔 중에 지워졌습니다. 다음 스캔에서 풀립니다.",
    "partial.do.long": "이름이 너무 김 → 경로가 너무 길거나 깊습니다. 그 폴더를 직접 열어 보세요.",
    "partial.do.other": "기타 → 보기 경로를 직접 열어 보세요.",
    "scan.acct.band.caption": "이번 바퀴 찾은 용량",
    "scan.acct.band.sub": "디렉터리 {done}/{total} ({pct}%) · 계정 {count}개",
    "scan.acct.band.sub_accounts": "계정 {count}개",
    "scan.acct.band.share_tip": "{name}: {size} ({pct}%)",
    "scan.acct.band.failed_tip": "재지 못한 경로 - 계정은 아래 비고 칸, 사유는 그 계정의 용량 변화에 있습니다",
    "scan.acct.band.partial_tip": "권한이 없어 덜 세어진 경로 - 그 계정의 실제 크기는 이보다 큽니다",
    "scan.acct.band.pending": "남은 작업 {count}",
    "scan.acct.band.pending_tip": "이번 바퀴에 아직 재지 않은 디렉터리 수 (아래 '남은 작업' 칸의 합)",
    "reports.large_heading": "[눈에 띄는 큰 파일]",
    "reports.large_caveat": (
        "파일 하나가 계정의 5% 이상을 차지하거나, 지난 스캔보다 1.5배 이상 "
        "커졌거나, 지난 스캔 상위 목록에 없던 것만 싣습니다. "
        "'목록에 없던 파일'은 새로 생겼다는 뜻이 아닙니다 - 그때는 작았을 "
        "수도 있습니다."
    ),
    "large.heading": "{account}: 큰 순서로 {count}개",
    "large.heading_notable": " · 눈에 띄는 것 {notable}개",
    "large.legend": (
        "주황 칸이 눈에 띈 까닭입니다 - 계정 비중 {share}% 이상 · 지난 스캔의 {ratio}배 이상 · "
        "지난 목록에 없던 파일"
    ),
    "paths.col.owner": "주인",
    "paths.col.age": "마지막 수정",
    "paths.hint": "두 번 누르면 그 자리에서 터미널",
    "paths.table_tip": (
        "줄을 두 번 누르면 그 폴더(파일이면 그 파일이 든 폴더)에서 터미널(mate-terminal)이 "
        "열립니다. 오른쪽 버튼으로 경로를 복사할 수 있습니다. 이 도구는 아무것도 지우지 않습니다 - "
        "정리는 주인과 이야기한 뒤 터미널에서 직접 하세요."
    ),
    "paths.menu.terminal": "여기서 터미널 열기",
    "paths.menu.copy": "전체 경로 복사",
    "paths.btn.copy": "목록 복사",
    "paths.btn.copy_tip": "표 전체를 글로 복사합니다 (크기·주인·전체 경로). 메신저나 메일에 붙여 넣으세요.",
    "paths.btn.view": "목록 보기",
    "paths.btn.view_tip": "표 전체를 글로 펼쳐 봅니다 (크기·주인·전체 경로). 마우스로 골라 긁거나 모두 복사, 파일로 저장할 수 있습니다.",
    "paths.viewer.title": "목록",
    "paths.viewer.hint": "{count}줄 - 마우스로 골라 Ctrl+C, 또는 모두 복사",
    "paths.viewer.copy_all": "모두 복사",
    "paths.viewer.copied": "복사했습니다 - 메신저나 메일에 붙여 넣으세요",
    "paths.viewer.saved": "저장했습니다: {path}",
    "paths.btn.owners": "주인별 정리 부탁",
    "paths.btn.owners_tip": "이 표의 경로를 주인마다 묶어 부탁 글을 만듭니다 (주인마다 합계·경로). 그 사람 몫만 복사해 메신저나 메일로 보내세요. 이 도구는 아무것도 지우지 않습니다.",
    "paths.owners.head": "정리 부탁 - 주인 {people}명, {count}개, 합 {size}",
    "paths.owners.note": "(보내기 전에 경로를 한 번 더 확인해 주세요. 없어진 경로는 뺐습니다.)",
    "paths.owners.person": "■ {owner}  - {count}개, {size}",
    "paths.owners.ask": "공용 스토리지에서 아래 경로가 큰 자리를 차지하고 있습니다. 필요 없는 것은 정리해 주시고, 필요한 것이면 알려 주세요.",
    "paths.owners.unknown": "주인 모름",
    "paths.btn.save": "파일로 저장",
    "paths.btn.save_tip": "표 전체를 .txt 파일로 저장합니다 (크기·주인·전체 경로).",
    "paths.save.title": "목록 저장",
    "paths.save.failed": "저장하지 못했습니다: {error}",
    "paths.report.path": "전체 경로",
    "paths.report.made": "만든 때: {stamp} (Storage Manager)",
    "paths.owner.gone": "없음",
    "paths.removed": "없어짐",
    "paths.removed_tip": "새로고침({time})에서 없는 것을 확인했습니다 · 스캔이 잰 크기 {size} 는 합계에서 뺐습니다",
    "paths.chip.removed": "새로고침에 없어진 것 {count} · {size}",
    "paths.chip.removed_tip": (
        "새로고침에서 lstat 으로 다시 봤더니 없는 것입니다. 줄은 맨 아래에 두고 합계에서는 뺐습니다.\n"
        "크기를 다시 잰 것은 아닙니다 - 폴더 안에서 일부만 지운 것은 다음 스캔이 잽니다."
    ),
    "paths.rechecked": "큰 파일·폴더·run {checked}곳 다시 확인 · 없어진 것 {gone}곳",
    "paths.recheck_skipped": "시간이 모자라 {count}곳은 다음 새로고침에",
    "paths.terminal.title": "터미널",
    "paths.terminal.none": (
        "터미널 프로그램(mate-terminal 등)을 찾지 못했습니다.\n"
        "경로를 복사해 두었습니다 - 터미널에서 cd 뒤에 붙여 넣으세요:\n\n{path}"
    ),
    "large.col.path": "파일",
    "large.col.size": "크기",
    "large.col.share": "계정 비중",
    "large.col.change": "지난 스캔 대비",
    "large.none": "{account}: 100MB 이상인 파일이 아직 없습니다.",
    "large.no_scan": "계정을 선택하면 가장 큰 파일이 표시됩니다.",
    "large.new": "목록에 없던 파일",
    "large.reason.share": "계정의 {pct}%를 혼자 차지",
    "large.reason.grew": "지난 스캔보다 {ratio}배",
    "large.reason.new": "지난 스캔 상위 목록에 없었음",
    "large.tip": (
        "순회가 파일을 훑는 김에 100MB 이상인 것 중 큰 순서로 모아 둡니다.\n\n"
        "'목록에 없던 파일'은 새로 생겼다는 뜻이 아닙니다 - 지난 스캔의 상위 "
        "목록에 없었다는 것까지만 알 수 있습니다(그때는 작았을 수도 있습니다)."
    ),
    # -- 기간 표기 ---------------------------------------------
    "duration.under_minute": "1분 미만",
    "duration.minutes": "{minutes}분",
    "duration.hours": "{hours}시간",
    "duration.hours_minutes": "{hours}시간 {minutes}분",
    "duration.days_hours": "{days}일 {hours}시간",
    # -- 과제 생성 (의뢰서 기반 워크플로) ----------------------
    "reports.new_tasks_heading": "[과제 생성]",
    "reports.new_tasks_none": "직전 스캔 이후 새로 생긴 과제가 없습니다.",
    "reports.new_tasks_no_project_accounts": (
        "성격이 '프로젝트'인 계정이 없어 과제 생성을 보지 않았습니다 "
        "(계정 관리 화면에서 성격을 지정하면 다음 보고서부터 나옵니다)."
    ),
    "reports.new_tasks_count": "새로 생긴 과제 {count}건",
    "reports.new_tasks_basis": (
        "  기준: 직전 스캔이 그 폴더의 내용을 봤는데 없었고, 이번 스캔에 나타난 "
        "`*_run_*` 디렉터리"
    ),
    "reports.new_tasks_unverified": (
        "직전 스캔이 들여다보지 않은 자리 {count}곳은 판단을 보류했습니다 "
        "(권한 오류이거나, 시간 초과로 쪼개져 스캔이 닿은 깊이가 밤마다 달랐던 곳입니다)."
    ),
    "reports.new_task_stages": "단계: {stages}",
    "reports.new_tasks_truncated": "  … 계정당 {shown}건까지만 표시했습니다",
    # -- 스캔 중 리소스 변화 ------------------------------------
    "reports.company_heading": "[그때 서버에서 무엇이 돌았나]",
    "reports.company_context": (
        "우리 스캔을 뺀 나머지가 쓴 CPU: 평균 {cpu}, 최고 {peak} · "
        "I/O 를 기다린 남의 작업 평균 {blocked}개"
    ),
    "reports.company_col.user": "사용자",
    "reports.company_col.job": "작업",
    "reports.company_col.cpu_peak": "CPU최고",
    "reports.company_col.mem_peak": "메모리최고",
    "reports.company_alone": "이 시간에 서버를 쓴 다른 작업이 잡히지 않았습니다.",
    "reports.company_mount": (
        "{mount} - {ops}건, 왕복 {rtt}ms, 대기 {queue}ms"
    ),
    "reports.company_mount_note": (
        "  대기가 왕복보다 크면 병목은 파일서버가 아니라 이쪽 RPC 슬롯입니다."
    ),
    "reports.resource_heading": "[스캔 중 리소스 변화]",
    "reports.resource_run": "{started} · {trigger} · {duration} · {status}",
    "reports.resource_other_runs": "같은 기간의 다른 실행 (이것도 부하를 만들었습니다):",
    "reports.trigger.cron": "자동(cron)",
    "reports.trigger.gui": "화면에서 수동 실행",
    "reports.trigger.terminal": "터미널에서 수동 실행",
    "reports.duration_minutes": "{minutes}분",
    "reports.duration_hours": "{hours}시간 {minutes}분",
    # -- 평일 밤 vs 주말 밤 부하 비교 ---------------------------
    "reports.night_heading": "[야간 부하 비교 - 평일 밤 vs 주말 밤]",
    "reports.night_intro": (
        "최근 {days}일. '증가폭'은 그날 스캔 직전 값 대비 최고치라, 밤마다 "
        "평소 부하가 달라도 서로 비교됩니다. 밤의 구분은 **끝나는 아침** "
        "기준입니다 - 금요일 밤은 주말, 일요일 밤은 평일입니다."
    ),
    "reports.night_weekday": "평일 밤",
    "reports.night_weekend": "주말 밤",
    "reports.night_col.kind": "구분",
    "reports.night_col.count": "밤 수",
    "reports.night_col.parallel": "동시볼륨",
    "reports.night_col.load_delta": "load 증가폭",
    "reports.night_col.iowait_delta": "I/O대기 증가폭",
    "reports.night_col.load_peak": "load 최고",
    "reports.night_col.iowait_peak": "I/O대기 최고",
    "reports.night_col.duration": "스캔 시간",
    "reports.night_col.date": "날짜",
    "reports.night_col.status": "상태",
    "reports.night_hours": "{hours}시간",
    "reports.night_caveat": (
        "값은 밤마다의 중앙값입니다 (한 밤이 유난히 무거워도 끌려가지 않게). "
        "주말 밤의 증가폭이 크더라도 '스캔 시간'이 함께 줄었다면 같은 일을 "
        "짧게 끝낸 것이고, 시간이 안 줄었는데 부하만 늘었다면 이 장비에서는 "
        "병렬이 이득이 아닙니다 - 그때는 weekend_parallel_accounts를 내리세요."
    ),
    "reports.night_detail_heading": "밤별 상세",
    "reports.night_detail_more": "  … 외 {count}개 밤",
    "reports.resource_context": (
        "표본 {samples}개 · 동시 실행 볼륨 {parallel}개 기준"
    ),
    "reports.resource_caveat": (
        "여기 숫자는 이 서버에서 본 것뿐입니다. 상세 스캔의 실제 부담은 대개 "
        "파일서버 쪽 I/O인데 그것은 이 프로세스에서 관측할 수 없습니다. "
        "CPU가 낮아도 iowait과 load가 올랐다면 부하가 없었던 것이 아닙니다."
    ),
    "reports.resource_timeline_heading": "시간 흐름 (스캔 시작 이후 경과)",
    "reports.resource_col.metric": "지표",
    "reports.resource_col.before": "스캔 전",
    "reports.resource_col.average": "스캔 중 평균",
    "reports.resource_col.peak": "최고",
    "reports.resource_col.delta": "증가폭",
    "reports.resource_col.elapsed": "경과",
    "reports.resource_col.accounts": "동시계정",
    "reports.resource_metric.load_avg": "load(1분)",
    "reports.resource_metric.cpu_iowait": "I/O대기",
    "reports.resource_metric.cpu_busy": "CPU",
    "reports.resource_metric.memory_used": "메모리",
    "reports.resource_metric.scan_share": "스캔몫",
    "reports.scan_compared_with": "기준: {previous} 스캔 데이터 대비",
    "reports.scan_heading": "{account} ({run} 스캔)",
    "reports.scan_progress": (
        "진행: 디렉터리 {done:,}/{total:,} 완료 ({percent}%) · 대기 {pending:,}"
    ),
    "reports.scan_last_path": "마지막 처리: {when} · {size}",
    "reports.scan_failed_header": "[!] 크기를 재지 못한 경로 {count}곳:",
    "scan.close_while_running_title": "상세 스캔 실행 중",
    "scan.close_while_running_body": (
        "상세 스캔이 돌고 있습니다. 창을 닫으면 스캔도 함께 멈춥니다.\n\n"
        "지금까지 끝낸 디렉터리 결과는 남고, 진행 중이던 디렉터리 하나만 "
        "다음 스캔에서 다시 처리합니다.\n\n닫을까요?"
    ),
    "scan.stopped_on_close": "실행 중이던 작업 {count}개를 정리했습니다.",
    "scan.btn.progress": "진행 상황 보기...",
    "scan.btn.progress_tooltip": (
        "선택한 계정이 어디까지 훑었는지 경로 단위로 봅니다 (읽기 전용)."
    ),
    "scan.current_target": "지금: {account} · {path}",
    "scan.scanning_now": "상세 스캔 진행 중 · {path}",
    "progress.reading": "읽는 중... (창은 그대로 쓸 수 있습니다)",
    "progress.title": "상세 스캔 진행 상황",
    "progress.btn.refresh": "새로고침",
    "progress.summary": (
        "{generation} 스캔 · 완료 {done} / 대기 {pending} / 분할 {split} / "
        "실패 {error} (전체 {total})"
    ),
    "progress.col.path": "경로",
    "progress.col.status": "상태",
    "progress.col.result": "결과",
    "progress.col.scanned_at": "처리 시각",
    "progress.status.pending": "대기",
    "progress.status.done": "완료",
    "progress.status.split": "분할됨",
    "progress.status.error": "실패",
    "notify.urgent_prefix": "즉시 확인",
    "scan.new_path": "신규 (이전 스캔에 없음)",
    "scan.no_change": "변화 없음",
    "scan.confirm_title": "상세 스캔 실행",
    "scan.confirm_body": (
        "야간 시간창과 무관하게 지금 상세 스캔을 실행합니다.\n"
        "대상 파일시스템을 통째로 훑으므로 부하가 생길 수 있습니다.\n\n"
        "계속할까요?"
    ),
    "scan.already_running": "상세 스캔이 이미 실행 중입니다.",
    "scan.started": "상세 스캔 실행 중...",
    "scan.auto_started": "야간 시간창에 들어와 상세 스캔을 시작했습니다.",
    "cron.ok": "cron: 수집·야간 스캔 모두 등록되어 있습니다.",
    "dashboard.forecast_failed": "FULL 예측을 계산하지 못했습니다 (표본은 정상입니다).",
    "cron.none": (
        "cron에 등록된 항목이 없습니다 - 이 창을 닫으면 수집도 야간 스캔도 "
        "돌지 않습니다. setup_cron.csh 를 한 번 실행하세요."
    ),
    "cron.nightly_missing": (
        "cron에 야간 스캔이 없습니다 - 이 창을 닫아 두면 밤에 아무것도 "
        "돌지 않습니다. setup_cron.csh 를 실행하거나, 설정에서 "
        "'야간 자동 스캔'을 켜세요."
    ),
    "cron.collector_missing": (
        "cron에 15분 수집이 없습니다 - 이 창을 닫은 동안 사용량 이력이 "
        "끊겨 예측이 어긋납니다."
    ),
    "cron.nightly_by_gui": (
        "야간 스캔은 이 창이 맡습니다 (cron 미등록). 창을 닫으면 그날 밤은 "
        "돌지 않습니다."
    ),
    "cron.unknown": "cron 등록 여부를 확인하지 못했습니다.",
    "cron.admin": "cron 은 관리자({user}) 계정이 맡습니다 - 보기 전용 창은 그 crontab 을 읽지 않습니다.",
    "cron.every_minutes": "{minutes}분마다",
    "cron.daily_at": "매일 {time}",
    "cron.hourly_between": "{start}~{end}시 매시 {minute}분",
    "plan.title": "스캔 일정",
    "plan.hint": (
        "앞으로 이레 동안 상세 스캔이 도는 때입니다. 설정의 시간창(밤 {start}~{end}시, 주말·공휴일 "
        "이어 돌기)과 이 장비의 crontab 을 겹쳐 그렸습니다. 진한 칸은 밤 - 세게 돕니다. 옅은 칸은 "
        "낮 - 약하게 돌고, 부하가 오르면 쉬고, 밤이 못 끝낸 계정만 잽니다. 노란 칸은 설정으로는 "
        "밤인데 띄울 cron 줄이 없는 때입니다. 위 알약은 crontab 의 우리 줄 셋입니다."
    ),
    "plan.crontab": "이 장비의 crontab (우리 줄)",
    "plan.crontab_unknown": "crontab 을 읽지 못했습니다: {error}",
    "plan.state.on": "걸림",
    "plan.state.off": "꺼 둠 - 주석",
    "plan.state.missing": "없음",
    "plan.night": "밤 세게 · {parallel}",
    "plan.day": "낮 약하게 · {parallel}",
    "plan.night_missing": "밤인데 cron 없음",
    "plan.parallel": "볼륨 {volumes} × {threads}스레드",
    "plan.parallel_weekend": "(주말 볼륨 {volumes})",
    "plan.guard": "과부하면 낮춤",
    "plan.next": "다음 밤 스캔",
    "plan.open": "밤 스캔 시간",
    "plan.next_value": "{when} · {left} 뒤",
    "plan.open_value": "{when} 까지 · {left} 남음",
    "plan.today_at": "오늘 {time}",
    "plan.tomorrow_at": "내일 {time}",
    "plan.minutes": "{minutes}분",
    "plan.hours": "{hours}시간",
    "plan.hours_minutes": "{hours}시간 {minutes}분",
    "plan.days": "{days}일",
    "plan.span": "{day} {start}~{end} · {kind}",
    "plan.kind.night": "밤 (세게)",
    "plan.kind.day": "낮 (약하게, 부하 보며 쉼)",
    "plan.kind.night_missing": "밤인데 띄울 cron 줄이 없음",
    "plan.cron.collector": "수집",
    "plan.cron.nightly": "밤",
    "plan.cron.daytime": "낮",
    "plan.cron.unknown": "cron 모름",
    "plan.cron.unknown_tip": "crontab 을 읽지 못해 등록 여부를 모릅니다 ({error}). 일정은 설정대로 그렸습니다.",
    "plan.cron.admin": "cron · 관리자 {user}",
    "plan.cron.admin_tip": (
        "cron 은 관리자({user}) 계정이 걸고 내립니다 (./setup_cron.csh). 보기 전용 창은 그 계정의 "
        "crontab 을 읽을 수 없어 일정은 설정대로 그렸습니다 - 실제로 도는지는 상태(수집 시각 · 최근 "
        "스캔)로 보세요."
    ),
    "plan.cron.on_tip": "crontab: {line}",
    "plan.cron.window": "창 {hour}시",
    "plan.cron.late_tip": (
        "crontab: {line}\n설정의 시간창은 {hour}시에 열리는데 cron 은 그 뒤에 띄웁니다 - 그만큼 "
        "늦게 시작합니다."
    ),
    "plan.cron.outside_tip": (
        "crontab: {line}\n설정의 시간창({hour}시~) 밖에 띄워서 밤 실행이 시작하자마자 끝납니다. "
        "crontab 의 시각이나 시간창을 맞추세요."
    ),
    "plan.cron.setting_off": "설정에서 끔",
    "plan.cron.day_off_tip": "계정관리 설정의 '낮에도 스캔' 이 꺼져 있어 cron 이 띄워도 곧바로 끝납니다.",
    "plan.cron.by_window": "창이 띄움",
    "plan.cron.off": "꺼 둠",
    "plan.cron.off_tip": "crontab 에 줄은 있는데 주석(#)으로 꺼 두었습니다: {line}",
    "plan.cron.missing": "없음",
    "plan.cron.missing_tip": "crontab 에 이 줄이 없습니다. ./setup_cron.csh 를 한 번 돌리면 생깁니다.",
    "scan.stop_requested": "중지를 요청했습니다. 다음 체크포인트에서 안전하게 멈춥니다.",
    "scan.nothing_running": "실행 중인 상세 스캔이 없습니다.",
    "scan.not_started": "상세 스캔 미실행: {reason}",
    "scan.finished": "상세 스캔 종료 (상태: {status})",
    "scan.failed": "상세 스캔 오류: {message}",
    "scan.window_open": "스캔 시간창 열림 (닫히기까지 약 {minutes}분)",
    "scan.window_open_hours": "스캔 시간창 열림 (닫히기까지 약 {hours}시간)",
    "scan.window_closed": "야간 시간창 아님 (시작 {start:02d}:00 ~ 종료 {end:02d}:00)",
    # -- 계정 다이얼로그 ---------------------------------------
    "accounts.title": "계정 관리 / 설정",
    "accounts.registered": "등록된 계정",
    "accounts.col.name": "이름",
    "accounts.col.path": "경로",
    "accounts.col.owner": "추가한 사람",
    "accounts.col.added": "추가일",
    "accounts.col.scanned": "최근 스캔일",
    "accounts.col.kind": "성격",
    "accounts.parallel_weekday": "야간 동시 스캔 (평일)",
    "accounts.parallel_weekend": "야간 동시 스캔 (주말)",
    "accounts.parallel_hint": (
        "서로 다른 저장소(볼륨)를 한 번에 몇 개까지 동시에 스캔할지. 기본 8 - "
        "밤에는 장비와 파일러가 놀고 있습니다. 1이면 하나씩 돕니다. 같은 볼륨에 있는 계정들은 이 "
        "값을 올려도 자동으로 하나씩 돕니다 - 같은 볼륨을 여럿이 두들기면 "
        "서로를 방해할 뿐 빨라지지 않는다는 것이 실측으로 확인됐습니다. "
        "그래서 계정이 전부 한 볼륨에 있으면 값을 올려도 달라지지 않습니다. "
        "주말 밤은 '끝나는 아침이 토/일인 밤'입니다 - 금요일 밤은 주말, "
        "일요일 밤은 평일입니다 (월요일 아침에 전원이 출근하므로)."
    ),
    "accounts.suffix.accounts": "개",
    "accounts.daytime": "낮에도 스캔 (부하 보며 약하게)",
    "accounts.daytime_hint": (
        "밤이 못 끝낸 계정을 낮(06~22시)에 이어 잽니다. 볼륨 하나씩, 순회 2스레드, "
        "폴더마다 부하를 보고 아래 문턱을 넘으면 잦아들 때까지 쉽니다. 이번 하루에 이미 "
        "잰 계정은 다시 재지 않습니다. cron 의 낮 줄이 띄웁니다 (./setup_cron.csh)."
    ),
    "accounts.day_limits": "과부하 문턱",
    "accounts.day_cpu": "남 CPU",
    "accounts.day_rtt": "NFS 왕복",
    "accounts.day_limits_hint": (
        "하나라도 넘으면 낮 스캔은 쉽니다. 남 CPU 는 이 장비에서 우리 스캔을 뺀 나머지가 "
        "쓰는 CPU, NFS 왕복은 파일러가 답하는 데 걸린 시간 - 오르면 사람들의 ls·빌드도 "
        "느려집니다. 밤에는 NFS 왕복 · 남 대기 · 메모리만 봅니다 (밤의 남 CPU 는 남의 "
        "배치라 우리 탓이 아닙니다). 스캔 중 터미널에 1분마다 찍히는 줄의 '판정' 도 이 문턱입니다."
    ),
    "accounts.night_guard": "밤에 부하가 높으면 낮추기",
    "accounts.night_guard_hint": (
        "밤에 과부하(NFS 왕복 · 남 대기 · 메모리가 문턱을 넘음)가 3분 이어지면 동시 볼륨을 "
        "한 단계씩 낮춥니다 (8 -> 4 -> 2 -> 1 -> 모두 쉼). 메모리가 넘치면 바로 1 까지. "
        "여유가 15분 이어지면 한 단계씩 원래 수치로 되돌립니다. 낮추는 것은 폴더와 폴더 "
        "사이에서 - 재던 폴더는 마저 잽니다. 끄면 판정을 줄에 찍기만 합니다."
    ),
    "accounts.checkpoint_workers": "계정 안 동시 작업",
    "accounts.checkpoint_workers_hint": (
        "계정 하나 안에서 폴더 몇 개를 동시에 잴지. 큰 계정 하나가 밤을 다 먹을 때 "
        "이 값이 그 계정을 빠르게 합니다. 기본 8. 파일서버에 동시에 가는 요청이 "
        "그만큼 늘어나므로, 실행 기록의 계정당 초당 처리량이 오르지 않으면 4로 "
        "돌려 두세요."
    ),
    "accounts.weekend_through": "주말에는 쭉 스캔 (금 22시~월 06시)",
    "accounts.weekend_through_hint": "켜 두면 금요일 밤에 시작한 상세 스캔이 토·일 낮에도 멈추지 않고 월요일 아침까지 이어 돕니다. 한 주말은 한 밤으로 쳐서 같은 계정을 두 번 재지 않습니다.",
    "accounts.holidays": "공휴일에도 쭉 스캔",
    "accounts.holidays_hint": "고른 날은 주말처럼 전날 22시부터 다음 날 06시까지 멈추지 않고 돕니다. 주말과 붙으면 한 덩어리이고(월요일이 공휴일이면 금 22시~화 06시), 한 덩어리는 한 밤으로 쳐서 같은 계정을 두 번 재지 않습니다. 주말 이어 돌기를 꺼도 고른 날은 이어 돕니다.",
    "accounts.holidays.summary": "{count}일 · 다음 {next}",
    "accounts.holidays.past_only": "지난 날 {count}일",
    "accounts.holidays.none": "고른 날 없음",
    "accounts.holidays.tip_pick": "달력에서 날을 누르면 넣고, 다시 누르면 뺍니다.",
    "accounts.holidays.tip_past": "지난 날 {count}일 (스캔에는 안 쓰임)",
    "accounts.holidays.remove_one": "✕  {day} 빼기",
    "accounts.holidays.more": "외 {count}일 - 달력에서 보기",
    "accounts.holidays.remove_past": "지난 날 {count}일 빼기",
    "accounts.auto_scan": "야간 자동 스캔 (이 창이 켜져 있을 때)",
    "accounts.auto_scan_hint": (
        "이 창이 켜져 있으면 야간 시간창(기본 22시)에 상세 스캔을 스스로 "
        "시작합니다. 밤마다 한 번만 시작하고, **창을 닫으면 함께 멈춥니다**.\n\n"
        "대신 그날 아무도 창을 켜 두지 않으면 그 밤은 통째로 빕니다. "
        "사람이 없어도 도는 쪽을 원하시면 이 항목을 끄고 cron에 "
        "등록하세요 (setup_cron.csh).\n\n"
        "둘 다 켜 두어도 안전합니다 - 한 번에 하나만 돌도록 잠금이 막습니다."
    ),
    "accounts.engine": "측정 방법",
    "accounts.engine.python": "파이썬 순회 (빠름)",
    "accounts.engine.du": "du 실행 (예전 방식)",
    "accounts.engine_hint": (
        "상세 스캔에서 용량을 무엇으로 재는지. 파이썬 순회는 파일서버에 "
        "여러 요청을 동시에 띄워 왕복 지연을 감춥니다 - 반입 장비 실측에서 "
        "같은 계정이 du 75~88초 대 순회 36초였고, 합계는 정확히 "
        "일치했습니다.\n\n"
        "du 방식은 별도 프로세스라 nice/ionice로 우선순위를 낮출 수 "
        "있습니다. 순회는 이 프로그램 안에서 돌아 그 설정이 듣지 않으니, "
        "낮추고 싶으면 cron 항목을 'nice -n 10 ...'으로 거세요.\n\n"
        "밤에 문제가 생기면 여기서 du로 되돌리면 됩니다 - 다른 설정은 "
        "그대로 두어도 됩니다."
    ),
    "accounts.col.backup_link": "연결 백업 계정",
    "accounts.kind": "계정 성격",
    "accounts.kind_hint": (
        "프로젝트 계정에서만 과제 생성(*_run_*)을 봅니다. "
        "백업 계정은 단조 증가가 정상이라 같은 눈으로 보면 안 됩니다."
    ),
    "accounts.backup_link_none": "(연결 없음)",
    "accounts.backup_link_needs_backup_account": (
        "연결할 백업 계정이 없습니다. 먼저 성격이 '백업'인 계정을 등록하세요."
    ),
    "account.kind.unset": "미지정",
    "account.kind.project": "프로젝트",
    "account.kind.backup": "데이터 백업",
    "accounts.advanced_settings": "상세 설정",
    "accounts.name_placeholder": "계정 이름 (예: project_a)",
    "accounts.path_placeholder": "모니터링 대상 경로 (예: /user/project_a)",
    "accounts.btn.browse": "경로 찾기...",
    "accounts.btn.add": "계정 추가",
    "accounts.browse_title": "모니터링 대상 디렉터리 선택",
    "accounts.input_required_title": "입력 필요",
    "accounts.input_required_body": "계정 이름과 경로를 모두 입력하세요.",
    "accounts.add_failed": "계정 추가 실패",
    "accounts.remove_title": "목록에서 빼기",
    "accounts.remove_body": "'{name}' 을(를) 목록에서 뺄까요?\n\n{keeps}",
    "accounts.menu.tip": "이 계정의 메뉴 - 성격 · 연결 백업 · 목록에서 빼기 (줄을 오른쪽 눌러도 됩니다)",
    "accounts.menu.kind": "성격 바꾸기",
    "accounts.menu.backup": "연결 백업 고르기",
    "accounts.menu.remove": "목록에서 빼기",
    "accounts.menu.remove_keeps": "폴더와 파일은 그대로 둡니다 - 이 도구는 지우지 않습니다. 수집 이력도 남습니다.",
    "accounts.count": "{count}개",
    "accounts.add_title": "새 계정",
    "accounts.card.schedule": "스캔 일정",
    "accounts.card.parallel": "동시 작업",
    "accounts.card.collect": "수집 · 보관 · 표시",
    "accounts.card.engine": "측정 방법",
    "accounts.card.notify": "알림 · 연동",
    "accounts.card.access": "관리자 · 계정 세트",
    "accounts.access_tip": (
        "관리자만 cron · 수집 · 상세 스캔 · 설정을 바꿉니다 - 다른 계정은 창이 보기 전용으로 뜨고 "
        "바꾸는 명령은 멈춥니다. 계정 세트는 'csh run.csh --userset 이름' 으로 그 계정들만 보기 "
        "전용으로 띄우는 묶음입니다."
    ),
    "accounts.admin_users": "관리자 계정",
    "accounts.admin_users_hint": "OS 로그인 계정(VWP id) - 쉼표로 여럿. 비우면 jioh.",
    "accounts.admin_note_ok": "지금 계정 {user} · 관리자 ({count}명)",
    "accounts.admin_note_out": "지금 계정 {user} 은 이 목록에 없습니다 - 저장하면 다음부터 이 계정의 창은 보기 전용입니다",
    "accounts.admin_out_title": "관리자에서 빠집니다",
    "accounts.admin_out_body": (
        "지금 계정({user})이 관리자 목록({admins})에 없습니다.\n"
        "저장하면 다음부터 이 계정은 창이 보기 전용으로 뜨고 cron · 수집 · 설정을 바꿀 수 없습니다.\n"
        "그래도 저장할까요?"
    ),
    "accounts.usersets": "계정 세트",
    "accounts.usersets_where": "모두 같이 씀 · usersets.conf",
    "accounts.usersets_where_tip": (
        "{path} 에 저장 - 모두 같이 씁니다. 나만 쓰는 세트는 ~/.storage_manager_vwp/usersets.conf "
        "(같은 이름이면 그쪽이 먼저)"
    ),
    "accounts.usersets_save_failed": "계정 세트를 저장하지 못했습니다: {error}",
    "usersets.col.name": "세트 이름",
    "usersets.col.words": "계정 (이름 · 경로, * ? 로 여럿)",
    "usersets.col.match": "맞는 계정",
    "usersets.add": "+ 세트 더하기",
    "usersets.remove": "고른 세트 빼기",
    "usersets.match": "계정 {count}개",
    "usersets.no_match": "맞는 계정 없음",
    "usersets.unknown": "맞는 계정이 없는 말: {names}",
    "usersets.bad_name": "세트 이름 '{name}' 은 쓸 수 없습니다 - 빈칸과 : = # , 없이",
    "usersets.twice": "세트 이름 '{name}' 이 두 번 있습니다",
    "accounts.engine_readonly": "어느 쪽이든 읽기만 합니다 (ls · du · stat · find)",
    "accounts.changes.none": "바뀐 설정 없음",
    "accounts.changes.count": "바뀐 설정 {count}개",
    "accounts.changes.revert": "되돌리기",
    "accounts.save_failed": "저장 실패",
    "accounts.view_only_blocked": "보기 전용 창에서는 계정·설정을 바꾸지 않습니다 - 관리자({admins})가 모든 계정으로 띄운 창에서 바꾸세요",
    "accounts.interval": "수집 주기",
    "accounts.cooldown": "알림 재발송 대기(cooldown)",
    "accounts.retention": "표본 보존 기간",
    "accounts.language": "표시 언어",
    "accounts.notification_mode": "알림 방식",
    "accounts.notification_command": "알림 command (JSON 배열)",
    "accounts.notification_webhook": "알림 webhook 주소",
    "accounts.quota_command": "quota command (JSON 배열)",
    "accounts.suffix.minutes": " 분",
    "accounts.suffix.days": " 일",
    "accounts.none_selected_title": "계정 없음",
    "accounts.none_selected_body": "먼저 계정을 등록하세요.",
    # -- 읽기 가능 범위 -----------------------------------------
    "readability.title": "읽기 권한 확인",
    "readability.all_ok": "확인한 디렉터리 {checked}곳을 모두 읽을 수 있습니다.",
    "readability.all_ok_partial": (
        "확인한 디렉터리 {checked}곳은 모두 읽을 수 있습니다 (일부만 표본 확인)."
    ),
    "readability.some_unreadable": (
        "확인한 디렉터리 {checked}곳 중 {unreadable}곳을 읽을 수 없습니다. "
        "그 하위는 용량 측정에서 빠지므로 크기가 실제보다 작게 나옵니다."
    ),
    "readability.truncated_note": "(경로가 커서 일부만 표본 확인했습니다.)",
    "readability.more": "... 외 {count}곳",
    "readability.root_unreadable": "이 경로 자체를 읽을 수 없습니다.",
    "readability.register_anyway": (
        "그래도 등록할까요? df 기반 사용률과 알림은 정상 동작하며, "
        "상세 스캔의 크기만 하한선으로 보시면 됩니다."
    ),
    # -- 알림 --------------------------------------------------
    "notify.mode.outbox": "파일 outbox",
    "notify.mode.command": "사내 command (stdin)",
    "notify.mode.webhook": "내부 webhook",
    "notify.mode.disabled": "사용 안 함",
    "notify.message": "[{tier}] {account} ({path}) - 용량 {byte_pct} / inode {inode_pct}",
    "notify.growth_message": (
        "[경로 급증] {account} - {path} 이(가) 지난 스캔보다 {delta} 늘었습니다 (현재 {current})"
    ),
    "notify.full_forecast_message": (
        "[FULL 임박] {filesystem} - 약 {hours}시간 후 가득 참 예상 "
        "(대상 계정: {accounts})"
    ),
    "notify.surge_message": (
        "[계정 급증] {filesystem} - 최근 {window}시간 동안 {delta} 늘었습니다 "
        "(대상 계정: {accounts})"
    ),
    # -- FULL 예측 표시 ----------------------------------------
    "forecast.column": "FULL 예상",
    "forecast.unavailable": "예측 불가",
    "forecast.hours": "약 {hours}시간",
    "forecast.days": "약 {days}일",
    "forecast.years": "약 {years}년",
    "forecast.within_hour": "1시간 이내",
    "forecast.pair": "{short} / {long}",
    "forecast.tooltip": (
        "7일 추세: {short}\n30일 추세: {long}\n"
        "최근 {window}시간 기울기: {slope}\n"
        "※ 파일시스템 전체 사용량 기준이며 추정치입니다."
    ),
    "forecast.reason.insufficient_samples": "표본 부족",
    "forecast.reason.not_growing": "증가 추세 아님",
    "forecast.reason.too_far": "예측 범위 초과",
    # 표 칸에 들어가는 짧은 이유. 긴 말(위)은 툴팁에 남는다.
    "forecast.cell.insufficient_samples": "표본 부족",
    "forecast.cell.not_growing": "늘지 않음",
    "forecast.cell.too_far": "아주 느림",
    # -- 최초 실행 안내 ----------------------------------------
    "firstrun.title": "시작하기",
    "firstrun.heading": "Storage Manager VWP를 시작합니다",
    "firstrun.body": (
        "아직 등록된 계정이 없습니다. 아래 진단 결과를 확인한 뒤 모니터링할 "
        "계정 경로를 등록하세요.\n\n"
        "수집 데이터는 모니터링 대상과 분리된 다음 경로에 저장됩니다:\n{path}\n\n"
        "모니터링 대상 경로에는 절대 쓰거나 삭제하지 않습니다."
    ),
    "firstrun.add_account": "계정 등록하기",
    "firstrun.later": "나중에",
    # -- 진단 --------------------------------------------------
    "diagnostics.title": "진단 결과",
    # -- 보고서 ------------------------------------------------
    "reports.title": "보고서",
    "reports.daily": "일간 보고서",
    "reports.weekly": "주간 보고서",
    "reports.cleanup": "정리 후보",
    "reports.generate": "지금 생성",
    "reports.generated": "보고서를 생성했습니다: {path}",
    "reports.none": "아직 생성된 보고서가 없습니다.",
    "scan.section_title": "지난 스캔 대비 용량 변화",
    "reports.view.accounts": "계정 사용률",
    "reports.view.list": "목록",
    "reports.view.none_hint": "위 '지금 생성' 을 누르면 만듭니다",
    "reports.view.tab_view": "보기",
    "reports.view.tab_raw": "원문",
    "reports.view.col.name": "계정",
    "reports.view.col.tier": "등급",
    "reports.view.col.cap": "용량",
    "reports.view.col.inode": "inode",
    "reports.view.col.quota": "quota",
    "reports.view.col.fs": "파일시스템",
    "reports.view.days": "날짜",
    "toast.refreshed": "df 를 지금 다시 읽었습니다 · 계정 {count}개 · {seconds}초",
    "toast.refresh_failed_some": "못 읽은 계정 {failed}개",
    "toast.refresh_error": "다시 읽지 못했습니다 - {message}",
    "toast.elsewhere": "방금 다른 곳에서 읽은 값을 보입니다",
    "toast.report_made": "{kind} 새로 만듦 · {file}",
    "reports.view.latest": "최신",
    "reports.view.local_time": "이 장비 시각",
    "time.weekdays": "월,화,수,목,금,토,일",
    "time.day": "{md}({weekday})",
    "time.day_minute": "{day} {time}",
    # -- 검색 --------------------------------------------------
    "search.title": "이름 검색 (관리자)",
    "search.pin_title": "관리자 확인",
    "search.pin_prompt": "관리자 PIN을 입력하세요:",
    "search.pin_wrong": "PIN이 올바르지 않습니다.",
    "search.pin_caveat": (
        "※ PIN은 운영체제 권한이나 암호화가 아니라 화면 노출을 제한하는 "
        "장치입니다."
    ),
    "search.heading": "파일 · 폴더 이름 찾기",
    "search.info": (
        "밤 크기 스캔이 계정을 끝까지 잴 때 본 이름을 목록으로 남깁니다 - 따로 훑지 않고, 파일 내용은 보지 않습니다.\n"
        "목록은 그 계정을 마지막으로 끝까지 잰 때의 것이라 며칠 묵을 수 있습니다. 찾은 것의 주인 · 마지막 수정은 "
        "지금 다시 보고, 없어졌으면 주인 칸이 '없음' 입니다.\n"
        "목록은 스캔을 도는 계정의 권한으로 만들어져, 자기가 못 여는 폴더의 이름도 보일 수 있습니다.\n"
        "※ PIN은 운영체제 권한이나 암호화가 아니라 화면 노출을 제한하는 장치입니다."
    ),
    "search.pin_default": "기본 PIN",
    "search.all_accounts": "모든 계정 (목록을 켠 것)",
    "search.enable_indexing": "이 계정 이름 목록 남기기",
    "search.enable_tip": (
        "켜면 다음 밤 스캔이 이 계정을 끝까지 잰 뒤부터 찾을 수 있습니다 (따로 훑지 않아 밤이 길어지지 않음).\n"
        "끄면 이 계정의 목록을 지웁니다."
    ),
    "search.chip.off": "목록 꺼짐",
    "search.chip.none": "목록 아직 없음",
    "search.chip.none_tip": "이 계정을 끝까지 잰 바퀴가 아직 없습니다 - 다음 밤 스캔이 이 계정을 끝내면 생깁니다.",
    "search.chip.list": "{count}개 · {when} · {size}",
    "search.chip.lists": "계정 {accounts}/{total} · {count}개 · {size}",
    "search.chip.list_tip": "이름 수 · 그 바퀴를 끝낸 때 · 목록 파일 크기",
    "search.chip.partial": "일부",
    "search.chip.partial_tip": "바퀴 도중에 켜서 그 바퀴의 앞부분 이름은 없습니다 - 다음 바퀴부터 전부입니다.",
    "search.chip.collecting": "다음 바퀴 모으는 중",
    "search.chip.collecting_tip": "지금 재는 바퀴의 이름을 모으고 있습니다 - 그 바퀴가 끝나면 목록이 바뀝니다.",
    "search.chip.more": "더 있음",
    "search.chip.more_tip": "표시 상한까지만 보입니다 - 낱말을 더 넣어 좁혀 주세요 (설정 search_result_limit).",
    "search.query_placeholder": "이름에 든 글자 - 띄어 쓰면 모두 든 것 (예: run_12 .log)",
    "search.query_tip": "영문 대소문자는 가리지 않습니다. 띄어 쓴 낱말이 모두 들어 있는 것만 찾습니다.",
    "search.scope.name": "이름에서",
    "search.scope.path": "경로 전체에서",
    "search.scope_tip": "이름에서: 파일 · 폴더 이름만 봅니다.  경로 전체에서: 위 폴더 이름까지 봅니다.",
    "search.btn.run": "찾기",
    "search.not_indexed_hint": "이름 목록을 켠 계정이 없습니다 - 계정을 고르고 '이 계정 이름 목록 남기기' 를 켜 주세요.",
    "search.no_account": "검색할 계정이 없습니다. '계정 관리'에서 먼저 등록하세요.",
    "search.empty_query": "찾을 글자를 넣고 Enter 나 '찾기' 를 누르세요.",
    "search.read_failed": "이름 목록을 읽지 못했습니다: {message}",
    "search.searching": "찾는 중... (창은 그대로 쓸 수 있습니다)",
    "search.no_results": "'{query}' 가 든 이름이 없습니다 (이름 {lines}개 중).",
    "search.no_lists": "고른 계정에 아직 목록이 없습니다 - 다음 밤 스캔이 그 계정을 끝내면 생깁니다.",
    "search.result_count": "{count}개 찾음 · {seconds}초 · 이름 {lines}개 중",
    "search.stopped": "도중에 멈춤",
    "search.missing": "아직 목록 없음: {names}",
    "search.enabled": "{account}: 켰습니다 - 다음 밤 스캔이 이 계정을 끝까지 재면 찾을 수 있습니다.",
    "search.disabled": "{account}: 껐습니다 - 이 계정의 이름 목록을 지웁니다.",
    "search.col.name": "이름",
    "search.col.folder": "위치",
    "search.col.account": "계정",
    "search.col.owner": "주인",
    "search.col.age": "마지막 수정",
    "search.list_title": "이름 검색 결과",
    "search.change_pin": "PIN 변경...",
    "search.pin_default_warning": "기본 PIN을 그대로 쓰고 있습니다. 변경을 권장합니다.",
    "pin.change_title": "관리자 PIN 변경",
    "pin.current": "현재 PIN",
    "pin.new": "새 PIN",
    "pin.confirm": "새 PIN 확인",
    "pin.mismatch": "새 PIN이 서로 일치하지 않습니다.",
    "pin.too_short": "PIN은 최소 {min_length}자리여야 합니다.",
    "pin.current_wrong": "현재 PIN이 올바르지 않습니다.",
    "pin.changed": "PIN을 변경했습니다.",
    # -- 상세 스캔 현황 (`scan_overview`, `gui/overview_page`) --------------------
    "scan.tab.overview": "현황",
    "overview.weekdays": "월,화,수,목,금,토,일",
    "overview.day": "{month}/{day}({weekday})",
    "overview.part.dawn": "새벽",
    "overview.part.morning": "오전",
    "overview.part.afternoon": "오후",
    "overview.part.evening": "밤",
    "overview.night.now": "지금",
    "overview.night.tonight": "오늘 밤",
    "overview.night.tomorrow": "내일 밤",
    "overview.night.day_after": "모레 밤",
    "overview.night.other": "{day} 밤",
    "overview.night.now_label": "지금 · {end} 까지",
    "overview.night.summary": "{finished}개 끝",
    "overview.night.summary_carry": "{finished}개 끝 · {carry}개 이어서",
    "overview.slot.span": "{start} ~ {end}",
    "overview.slot.carry": "{start} ~ 다음 밤 이어서",
    "overview.slot.resumed": "{name} (이어서)",
    "overview.age.never": "아직 없음",
    "overview.age.today": "오늘",
    "overview.age.yesterday": "어제",
    "overview.age.two_days": "그제",
    "overview.age.days": "{days}일 전",
    "overview.period.doing": "{start} ~ (하는 중)",
    "overview.progress.unseen": "못 봄",
    "overview.progress.estimated": "0 / 약 {total}",
    "overview.size.with_now": "{measured} · 지금 {current} ({delta})",
    "overview.next.done": "이번 바퀴 끝남",
    "overview.next.unseen": "경로를 못 봄",
    "overview.next.order": "{night} · {order}번째",
    "overview.next.later": "그 뒤",
    "overview.pass.title": "모든 계정 한 바퀴",
    "overview.pass.counts": "디렉터리 {done} / {total} · 계정 {finished} / {accounts} 끝남",
    "overview.pass.started": "바퀴 시작",
    "overview.pass.estimated": "{when} (어림)",
    "overview.pass.finish": "완료 예상",
    "overview.pass.stalest": "가장 오래된 값",
    "overview.finish.done": "이번 바퀴를 다 돌았습니다",
    "overview.finish.beyond": "{nights}밤 넘게",
    "overview.finish.value": "{when} · {nights}밤",
    "overview.stalest.value": "{name} · {age}",
    "overview.legend.done": "끝남",
    "overview.legend.doing": "하는 중",
    "overview.legend.waiting": "대기",
    "overview.legend.unseen": "못 봄",
    "overview.legend.width": "칸의 폭은 그 계정의 디렉터리 수입니다. 끝남은 이번 바퀴에 끝낸 계정, 하는 중인 칸은 잰 만큼 채워집니다. 못 봄은 경로를 못 본 계정으로 진행률에 세지 않습니다.",
    "overview.legend.count": "{label} {count}",
    "overview.segment.tip": "{name} · {state} · {progress}",
    "overview.state.done": "끝남",
    "overview.state.doing": "하는 중",
    "overview.state.waiting": "대기",
    "overview.state.unseen": "못 봄",
    "overview.schedule.title": "완료 일정",
    "overview.schedule.hint": "야간 스캔이 도는 순서(하다 만 것 → 한 번도 못 끝낸 것 → 너무 오래된 것 → 스캔 뒤 많이 변한 것 → 오래된 것, 백업 계정은 프로젝트 계정 뒤)대로 밤마다 채운 어림",
    "overview.schedule.empty": "남은 계정이 없습니다 - 이번 바퀴를 다 돌았습니다.",
    "overview.schedule.more": "그 뒤 {count}밤 더",
    "overview.schedule.note": "시각은 디렉터리 하나에 걸린 시간(지난번 중앙값) x 남은 디렉터리로 낸 어림이라, 디렉터리 크기가 고르지 않으면 어긋납니다. 낮에 '지금 상세 스캔 실행' 을 누르면 그만큼 당겨집니다.",
    "overview.accounts.title": "계정별",
    "overview.accounts.hint": "한 바퀴가 여러 밤에 걸치면 디렉터리마다 잰 날이 다릅니다 - '측정 기간' 으로 결과가 언제 것인지 봅니다. 두 번 누르면 그 계정의 모든 것",
    "overview.col.account": "계정",
    "overview.col.progress": "이번 바퀴",
    "overview.col.period": "측정 기간",
    "overview.col.last": "마지막 완료",
    "overview.col.size": "잰 합계",
    "overview.col.next": "다음",
    "overview.size.tip": "지금 쓰는 양은 그 계정만의 값을 알 때만 함께 봅니다 (quota, 또는 계정 경로가 마운트 지점). df 는 파일시스템 전체의 값이라 견주지 않습니다.",
    "overview.runs.title": "최근 7밤에 한 일",
    "overview.runs.empty": "아직 실행 기록이 없습니다.",
    "overview.run.completed": "끝까지 완주",
    "overview.run.paused": "아침 시간창 끝에 멈춤",
    "overview.run.stopped": "사람이 멈춤",
    "overview.run.error": "오류로 끝남",
    "overview.run.running": "도는 중",
    "overview.run.done": "계정 {accounts}개 · 디렉터리 {dirs}개",
    # -- 홈 (개편) --------------------
    "home.title": "스토리지 관리",
    "home.counts": "계정 {accounts}개 · 스토리지 {storages}곳",
    "home.df.text": "df {time} · {age}",
    "home.df.tip": "지금 보이는 사용률은 {time} 에 df 로 읽은 값입니다 (이 장비 시각)",
    "home.df.late": "늦음",
    "home.df.gaps": "빈 시간",
    "home.collected_never": "아직 수집 전",
    "home.dark_mode": "어두운 화면",
    "home.tools": "도구",
    "home.tile.fullest": "가장 찬 스토리지",
    "home.tile.fullest_detail": "{account} · FULL 예상 {forecast}",
    "home.tile.attention": "손볼 계정",
    "home.tile.attention_of": "/ {total}개",
    "home.tile.attention_chip": "{tier} {count}",
    "home.tile.attention_detail": "정상 {normal}개",
    "home.tile.scan": "상세 스캔 · 모든 계정 한 바퀴",
    "home.tile.scan_counts": "{finished} / {accounts} 계정 끝남",
    "home.tile.scan_legend": "끝남 {done} · 하는 중 {doing} · 대기 {waiting} · 못 봄 {unseen}",
    "home.tile.finish_nights": "남은 {count}개 · {nights}",
    "home.tile.finish_left": "남은 {count}개",
    "home.tile.night_count": "{night} {count}개",
    "home.tile.change": "지난 스캔 대비",
    "home.tile.change_of": "{count}개 계정 견줌",
    "home.tile.change_grew": "늘어난 곳 {count}개 · 합 {delta}",
    "home.tile.change_shrank": "줄어든 곳 {count}개 · 합 {delta}",
    "home.tile.change_top_up": "가장 많이 는 곳 · {name} {delta}",
    "home.tile.change_top_down": "가장 많이 준 곳 · {name} {delta}",
    "home.tile.change_flat": "두 바퀴 사이 변화 없음",
    "home.tile.change_tip": "지난 두 바퀴를 다 잰 곳끼리 견준 합입니다 (못 잰 곳은 양쪽에서 뺌).\n누르면 상세 스캔 › 용량 변화",
    "home.tile.attention_tip": "누르면 아래 표에 손볼 계정만",
    "home.gauge.ticks": "눈금: 주의 {warn}% · 경고 {alert}% · 긴급 {emergency}%",
    "home.view.all": "모두 {count}",
    "home.view.attention": "손볼 것 {count}",
    "home.view.tip": "표에 보일 계정 - 손볼 것은 주의 이상 (수집 실패는 빼고)",
    "home.view.none": "손볼 계정이 없습니다 - 모두 정상",
    "home.tonight.title": "{night} 상세 스캔",
    "home.tonight.window": "{start} ~ {end}",
    "home.tonight.empty": "돌 계정이 없습니다 - 이번 바퀴를 다 돌았습니다.",
    "home.tonight.note": "순서: 하다 만 계정 → 한 번도 못 끝낸 계정 → {days}일 넘게 못 본 계정 → 마지막 스캔 뒤로 많이 변한 계정(더 찬 곳부터) → 오래전에 끝낸 계정. 밤은 프로젝트 계정 먼저, 백업 계정은 그 뒤 (낮 스캔은 백업 먼저). 시각은 지난 밤들의 디렉터리당 걸린 시간으로 낸 어림입니다.",
    "home.tonight.why_doing": "하다 만 것 · 남은 디렉터리 {count}개",
    "home.tonight.why_never": "한 번도 못 끝냄 · 디렉터리 약 {count}개",
    "home.tonight.why_old": "{age} 끝남 · 디렉터리 {count}개",
    "home.tonight.why_changed": "스캔 뒤 {delta} 변함 · 디렉터리 {count}개",
    "home.tonight.end": "~{time}",
    "home.tonight.carry": "다음 밤 이어서",
    "home.storage_row": "{mount} · 계정 {count}개",
    "home.scan_line_tip": "이번 바퀴: 디렉터리 {done} / {total}{estimated}",
    "home.scan_line_estimated": " (전체 수는 지난번 기준 어림)",
    "home.account_share_tip": "상세 스캔이 잰 이 계정의 크기 - 스토리지 사용량의 {pct}%",
    "home.account_share_unknown": "상세 스캔이 아직 이 계정을 끝까지 재지 않았습니다",
    "detail.scan_when": "{when} 스캔으로 잰 용량",
    "tree.band.title": "계정 합계",
    "tree.root_tip": "{name}\n{size} · 계정의 {pct}%",
    "scan.size_share": "계정의 {pct}%",
    "large.stack_rest": "그 밖 {count}개 · {size}",
    "large.share_tip": "{path}\n{size} · 계정의 {pct}%",
    "growth.chip.new": "새 폴더",
    "growth.chip.gone": "없어짐",
    "growth.chip.files": "직접 있는 파일",
    "growth.focus.short": "{where}  {delta}",
    "priority.summary_short": "할 일 {count}건 · 지금 조치 {critical}건",
    "priority.chip.no_backup": "백업 없음",
    "priority.chip.cleanup": "정리",
    "priority.chip.big_file": "큰 파일",
    "priority.chip.surge": "급증",
    "priority.detail.full_with_fix": "정리하면 {freeable} 빕니다 · 백업 확인된 과제 {count}개",
    "priority.detail.full": "비울 수 있는 것을 아직 못 찾았습니다",
    "priority.detail.full_shared_with_fix": "계정 {accounts}개가 같이 씀 · 정리하면 {freeable} 빕니다",
    "priority.detail.full_shared": "계정 {accounts}개가 같이 씀 · 비울 것을 아직 못 찾았습니다",
    "priority.detail.no_backup": "백업이 확인되지 않은 과제 {count}개 - 사라지면 복구할 곳이 없습니다",
    "priority.detail.cleanup": "백업 확인된 과제 {count}개를 정리하면 빕니다",
    "priority.detail.big_file": "{name} 하나가 계정의 {pct}%",
    "priority.detail.surge": "지난 스캔보다 늘었습니다 · 지금 {total}",
    "home.tile.attention_failed": " · 수집 실패 {failed}개",
    "home.changes.title": "지난 스캔 대비 용량 변화",
    "home.changes.hint": "누르면 그 계정의 용량 변화",
    "home.changes.empty": "견줄 두 바퀴가 아직 없습니다.",
    "home.changes.tip": "{name}: {previous} → {current} ({delta})",
    "home.changes.excluded": "못 잰 곳 {count}개는 양쪽에서 뺐습니다",
    "freshness.strip_tip": "지난 {hours}시간 중 {coverage}% 수집 - 한 칸이 한 시간, 빈 칸은 그 시간에 못 모은 것",
    "scan.band.total": "계정 전체",
    "scan.band.totals": "{previous} → {current}",
    "scan.band.excluded": "못 잰 곳 {count}개 뺌",
    "scan.band.excluded_tip": "어느 한 바퀴에서라도 못 잰 곳은 양쪽 합계에서 뺐습니다:\n{paths}",
    "scan.band.partial": "덜 센 경로 {count}개",
    "scan.band.failed": "못 잰 경로 {count}개",
    "scan.band.grown": "는 경로 {count}",
    "scan.band.shrunk": "준 경로 {count}",
    "scan.band.counts_tip": "아래 표에 실린 경로 가운데 지난 스캔보다 늘어난 곳 · 줄어든 곳의 수",
    "large.band.title": "큰 파일 {count}개가 계정에서",
    "large.band.of": "{sum} / 계정 {total}",
    "large.chip.dominant": "혼자 큰 파일 {count}",
    "large.chip.grew": "크게 는 파일 {count}",
    "large.chip.new": "목록에 없던 파일 {count}",
    "tree.chip.when": "{when} 스캔",
    "tree.chip.compared": "{previous}과 견줌",
    "tree.chip.dirs": "디렉터리 {count}개",
    "tree.caption_short": "야간 스캔이 남긴 기록을 읽은 것이라 지금 다시 재지 않습니다",
    "tree.legend_short": "회색 줄은 계산으로 만든 줄입니다 - 마우스를 올리면 설명",
    "dashboard.col.scan": "상세 스캔",
    "overview.chip.done": "{age} 끝남",
    "overview.chip.doing": "하는 중 {done}/{total}",
    # 옆 메뉴와 화면 머리 (`gui/shell.py`, 2026-12 시안).
    "shell.brand": "스토리지 관리",
    "shell.badge.new": "새 {count}",
    "shell.badge.new_runs_tip": "지난 스캔 뒤 새로 생긴 run 폴더 {count}개",
    "shell.group.glance": "한눈에",
    "shell.group.manage": "관리",
    "shell.group.tools": "도구",
    "shell.reports": "보고서",
    "shell.accounts": "계정관리 설정",
    "shell.version": "판 {version}",
    "shell.theme.light": "라이트",
    "shell.theme.dark": "다크",
    "shell.theme.tip": "화면 색 - 고른 것은 {path} 에 {name}= 한 줄로 남습니다 (이 PC 사용자만)",
    "shell.theme.tip_env": "환경변수 {name}={value} 가 정해 두어, 다음에 열 때는 그것이 먼저입니다",
    "shell.tool.load": "서버 부하 · 세기",
    "shell.tool.trend": "추세",
    "shell.tool.search": "검색",
    "shell.tool.data": "데이터 폴더",
    "shell.tool.diagnose": "진단",
    "shell.tool.report": "오류 보고",
    "report_issue.title": "오류 보고",
    "report_issue.how": "아래 한 줄을 그대로 Claude 에게 넘겨 주세요. 자세한 줄은 기록 파일에 쌓입니다.",
    "report_issue.none": "이 창에서는 아직 넘길 것이 없습니다.",
    "report_issue.copy": "한 줄 복사",
    "report_issue.copied": "복사했습니다",
    "report_issue.close": "닫기",
    "report_issue.chip.error": "오류 {count}",
    "report_issue.chip.warn": "경고 {count}",
    "report_issue.chip.slow": "느림 {count}",
    "report_issue.file": "기록 파일: {path}",
    "report_issue.no_file": "기록 파일 없이 이 창에서만 셉니다",
    "report_issue.file_tip": "줄마다 시각 · [SM 코드] · 말이 남습니다 (호스트마다 따로, 1MB 씩 셋까지).\n같은 자리의 되풀이는 1분에 한 번만 적고 (+N) 으로 붙입니다.",
    "report_issue.badge_tip": "오류 {error} · 경고 {warn} · 느림 {slow}\n누르면 Claude 에게 넘길 한 줄이 나옵니다",
    "report_issue.badge_none": "이 창에서 난 경고·오류 - 쌓이면 빨간 숫자가 붙습니다",
    "shell.status.progress": "진행 보기",
    "shell.status.running": "{kind} 도는 중",
    "shell.status.running_detail": "계정 {done} / {total} 끝남",
    "shell.status.next": "밤 스캔 {hour} 시작",
    "shell.status.lap": "이번 바퀴 계정 {done} / {total} · {finish}",
    "scan.kind.cron": "밤 스캔",
    "scan.kind.daytime": "낮 스캔",
    "scan.kind.gui": "창에서 연 스캔",
    "scan.kind.terminal": "터미널에서 연 스캔",
    "scan.kind.other": "상세 스캔",
    "now.none": "지금 도는 스캔 없음",
    "now.none_tip": "스캔 잠금을 쥔 프로세스가 '지금 상태' 를 몇 초마다 남깁니다 (데이터 폴더 view/now). 2분 넘게 안 고쳐진 것은 끝난 것으로 봅니다.",
    "now.heading": "지금 도는 스캔",
    "now.working_heading": "지금 재는 곳 {count}",
    "now.working_none": "지금 재는 폴더 없음 (차례를 기다리거나 쉬는 중)",
    "now.col.account": "계정",
    "now.col.path": "지금 재는 폴더",
    "now.col.since": "얼마째",
    "now.elapsed.seconds": "{n}초째",
    "now.elapsed.minutes": "{n}분째",
    "now.elapsed.hours": "{h}시간 {m}분째",
    "now.measured_ago": "잰 때 · {ago}",
    "now.chip.kind_tip": "밤 스캔은 cron(22시~), 낮 스캔은 cron 의 낮 줄(06~21시 매시), 창·터미널에서 연 스캔은 사람이 누른 것입니다.",
    "now.chip.day_mode": "낮 방식",
    "now.chip.day_mode_tip": "시간창 밖(사람이 일하는 때)이라 낮 세기(묶음·스레드)로 돌고, 부하가 높으면 잦아들 때까지 쉽니다.",
    "now.chip.started": "시작 {time} · {host}",
    "now.chip.volumes": "동시 볼륨 {count}",
    "now.chip.volumes_tip": "볼륨(파일서버 묶음)마다 하나씩 동시에 잽니다. 같은 볼륨의 계정은 차례로 - 같은 볼륨을 동시에 두들기면 서로 방해합니다.",
    "now.chip.volumes_allowed": "동시 볼륨 {allowed}/{count}",
    "now.chip.volumes_allowed_tip": "밤 안전장치가 낮췄습니다 - 과부하가 3분 이어지면 한 단계씩 낮추고, 15분 여유면 되돌립니다.",
    "now.chip.workers": "계정 안 동시 {count}",
    "now.chip.workers_tip": "한 계정 안에서 동시에 재는 수 (엔진 {engine} - du 는 폴더 수, 파이썬 순회는 스레드 수).",
    "now.chip.processes": "볼륨마다 프로세스",
    "now.chip.processes_tip": "볼륨 묶음마다 프로세스를 따로 띄웁니다 (코어를 여럿 씁니다).",
    "now.chip.measuring": "우리 몫 재는 중",
    "now.chip.measuring_tip": "스캔이 몇 초마다 우리 몫(CPU·NFS)을 잽니다 - 처음 몇 초는 비교할 값이 없어 비어 있습니다. 리눅스(/proc)에서만 잽니다.",
    "now.chip.ours": "우리 CPU {pct}% · {cores}코어",
    "now.chip.ours_tip": "우리 스캔(du 자식·볼륨 프로세스까지 {processes}개)이 쓴 CPU - 코어 하나 = 1.0, 서버 {cpus}코어의 {pct}%.",
    "now.chip.rank": "top {rank}위",
    "now.chip.share": "쓰이는 CPU 중 {pct}%",
    "now.chip.share_tip": "지금 서버에서 모든 프로세스가 쓰는 CPU(코어 {used}개어치) 가운데 우리 스캔 몫 - top 의 %CPU 를 모두 더한 것에 견줍니다.",
    "now.top.heading": "top 기준 (코어 하나 = 100%) - 우리 스캔은 du 자식·볼륨 프로세스까지 묶어 한 줄",
    "now.top.line": "{place}. {name} · {user} · {pct}%",
    "now.top.ours": "◀ 우리 스캔 (프로세스 {count}개, 가장 큰 것 {biggest}%)",
    "now.bar.ours": "우리 스캔 - 서버 CPU 전체의 {pct}%",
    "now.bar.others": "다른 작업 - 서버 CPU 전체의 {pct}% (여유 {idle}%)",
    "now.bar.tip": "서버 CPU 전체 가운데 우리 스캔(진한 칸) · 다른 작업(흐린 칸) - 나머지는 놀고 있습니다.",
    "now.chip.busy": "서버 전체 {pct}%",
    "now.chip.busy_tip": "스캔이 도는 장비 전체의 CPU 사용률 (우리 것 포함).",
    "now.chip.others": "다른 작업 {pct}%",
    "now.chip.others_tip": "서버 전체에서 우리 스캔을 뺀 몫 - 우리가 남의 작업 자리를 얼마나 남겨 두었나.",
    "now.chip.nfs": "NFS {ops} ops/s",
    "now.chip.nfs_tip": "스캔이 도는 장비 전체의 NFS 요청 - 스캔 중에는 대부분 우리 것입니다 (상세 스캔은 CPU 보다 여기서 티가 납니다).",
    "now.chip.verdict": "판정 {text}",
    "now.chip.verdict_tip": "마지막 서버 표본(2분마다)의 판정 - 과부하면 밤에는 동시 볼륨을 낮추고 낮에는 쉽니다.",
    "now.speed.planned": "▶ {text}",
    "now.speed.planned_tip": "지금 '지금 실행' 을 누르면 이 세기로 돕니다 (밤 시간창 밖이면 낮 세기).",
    "now.speed.running_tip": "지금 도는 스캔이 이 세기로 돕니다. 바꾼 세기는 다음 실행부터 씁니다.",
    "now.speed.btn": "스캔 세기",
    "now.speed.btn_tip": "평일 밤 · 주말 밤 · 낮에 몇 볼륨을 함께, 계정 하나를 몇 스레드로 훑나.\n바꾸고 바로 '지금 실행' 할 수 있습니다.",
    "shell.home.sub": "{counts} · 15분마다 df · 밤마다 상세 스캔",
    "shell.scan.sub.overview": "모든 계정 한 바퀴 - 어디까지 쟀고 언제 끝나나",
    "shell.scan.sub.summary": "밤 스캔이 찾은 것 - 누르면 그 계정의 쪽으로 갑니다",
    "shell.scan.sub.accounts": "계정마다 이번 바퀴 진행·잰 합계·남은 시간",
    "shell.scan.sub.growth": "고른 계정에서 지난 스캔보다 늘고 준 경로",
    "shell.scan.sub.large": "고른 계정의 큰 파일 - 지운 것은 새로고침하면 '없어짐'",
    "shell.scan.sub.dirs": "고른 계정의 큰 폴더 - 지운 것은 새로고침하면 '없어짐'",
    "shell.scan.sub.runs": "과제 run 폴더마다 그 아래 합계와 지난 스캔 대비",
    "shell.scan.sub.owners": "모든 계정을 사람으로 모아 - 누가 얼마나 쓰나",
    # 상세 스캔 › 정리 지침 (`cleanup_guide`, `gui.guide_page`).
    "scan.tab.guide": "정리 지침",
    "shell.scan.sub.guide": "무엇부터 어떻게 비우나 - 백업이 확인된 것부터, 물어볼 것은 뒤로",
    "guide.band.title": "정리 후보 (백업 확인)",
    "guide.band.title_account": "정리 후보 (백업 확인) · {account}",
    "guide.all_accounts": "모든 계정",
    "guide.all_accounts_tip": "모든 계정의 정리 지침을 한 번에 - 표에 계정 칸이 섭니다. 끄면 화면 머리 오른쪽에서 고른 계정 하나만.",
    "guide.band.reclaim": "백업 쪽에서 같은 이름·크기로 확인된 BACKUP",
    "guide.band.first": "먼저 백업 {count}건 {size}",
    "guide.band.review": "물어볼 것 {size}",
    "guide.health_loading": "백업 대조를 읽는 중…",
    "guide.empty": "지금 기록으로는 정리할 것이 보이지 않습니다. 스캔이 한 바퀴 돌면 채워집니다.",
    "guide.chip.no_health": "백업 대조 못 읽음",
    "guide.chip.no_health_tip": "대조 결과를 읽지 못해 1·2 단계가 비어 있습니다 - 없는 것이 아니라 모르는 것입니다.",
    "guide.chip.auto": "연결 없이 찾음 {count}",
    "guide.chip.auto_tip": "연결해 둔 백업 계정이 없어 백업 쪽으로 보이는 계정(역할 '백업' 또는 이름에 backup·bak)에서 찾았습니다.",
    "guide.chip.coarse": "run 이름만 {count}",
    "guide.chip.coarse_tip": "BACKUP 아래 항목이 기록에 없어 run 폴더 이름으로만 맞췄습니다 - 다음 스캔부터 항목 단위로 봅니다.",
    "guide.card.numbers": "{count}건 · {size}",
    "guide.card.none": "없음",
    "guide.step.backed_up": "백업 확인 - 정리 후보",
    "guide.step.backed_up.tip": "run/BACKUP 아래 폴더가 백업 쪽 계정에 같은 이름, 95% 이상 크기로 있습니다.\n프로젝트 쪽 BACKUP 은 정리 후보입니다 - 지우기 전에 두 곳을 확인하세요.",
    "guide.step.backup_first": "백업 먼저",
    "guide.step.backup_first.tip": "BACKUP 은 있는데 백업 쪽에서 안 보이거나 크기가 모자랍니다.\n지금 사라지면 복구할 곳이 없습니다 - 정리 전에 백업부터.",
    "guide.step.idle_runs": "오래 안 바뀐 run",
    "guide.step.idle_runs.tip": "그 아래 가장 새 파일도 기준 날수 넘게 그대로인 run 입니다.\n끝난 과제일 가능성이 큽니다 - 만든 사람에게 물어보세요.",
    "guide.step.cold": "오래된 큰 폴더",
    "guide.step.cold.tip": "거의 통째로(90% 이상) 기준 날수 넘게 그대로인 큰 폴더입니다.",
    "guide.step.large": "큰 파일",
    "guide.step.large.tip": "파일 하나가 10GB 넘는 것입니다. 앞 단계에 든 폴더 안의 것은 뺐습니다.",
    "guide.how.backed_up": "두 곳의 크기를 확인한 뒤 프로젝트 쪽 BACKUP 을 정리하도록 담당자에게 부탁하세요.",
    "guide.how.backed_up.tip": "이름과 크기를 견준 결과입니다 - 내용까지 같다는 증거는 아닙니다.\n아래 '확인 명령' 으로 두 곳을 나란히 보세요 (읽기만 합니다).\n이 프로그램은 어떤 경우에도 파일을 지우지 않습니다.",
    "guide.how.backup_first": "빠진 항목을 백업 계정으로 옮긴 뒤 다음 스캔에서 '백업 확인' 으로 바뀌는지 보세요.",
    "guide.how.backup_first.tip": "'안 보임' 은 백업 쪽 기록에 그 이름이 없다는 뜻입니다.\n백업 계정의 구조가 깊으면 업데이트 뒤 첫 밤에는 못 찾고 둘째 밤부터 찾습니다.",
    "guide.how.idle_runs": "{days}일 넘게 그대로인 run - 만든 사람에게 끝난 과제인지 물어보세요.",
    "guide.how.idle_runs.tip": "'마지막 변경' 은 그 아래 가장 새 파일의 때입니다 (스캔이 남긴 값).\n주인 칸으로 누구에게 물을지 보고, 목록의 '주인별 정리 부탁' 으로 한 번에 보낼 수 있습니다.",
    "guide.how.cold": "{days}일 넘게 거의 그대로인 폴더 - 보관할지 정리할지 주인에게 물어보세요.",
    "guide.how.cold.tip": "오래된 몫은 그 폴더 안에서 기준 날수 넘게 안 바뀐 양입니다.",
    "guide.how.large": "파일 하나가 큰 것 - 지금도 쓰는지 주인에게 확인하세요.",
    "guide.how.large.tip": "덤프·이미지·압축본처럼 한 번 만들고 잊은 것이 많습니다.",
    "guide.col.account": "계정",
    "guide.col.target": "대상",
    "guide.col.size": "크기",
    "guide.col.why": "근거",
    "guide.why.mirror": "→ {account}",
    "guide.why.mirror_tip": "백업 쪽에서 찾은 곳: {path}",
    "guide.why.coarse": "run 이름만",
    "guide.why.missing": "빠짐: {names}",
    "guide.why.more": " 외 {count}",
    "guide.why.short": "백업 쪽 {pct}%",
    "guide.why.unseen": "백업 쪽에 없음",
    "guide.why.first": "백업 먼저",
    "guide.why.cold": "오래된 몫 {pct}%",
    "guide.why.age": "마지막 변경 {age}",
    "guide.why.grew": "지난 스캔보다 {delta}",
    "guide.list_title": "정리 지침 - {step}",
    "guide.list_count": "{count}건",
    "guide.list_cut": "{count}건 중 큰 것 {shown}건",
    "guide.commands": "확인 명령 (읽기만)",
    "guide.commands_tip": "고른 줄을 터미널에서 직접 확인하는 명령입니다. ls·du·find 만 씁니다 - 아무것도 바꾸지 않습니다.",
    "guide.commands_copy": "명령 복사",
    "guide.commands_none": "고를 줄이 없습니다.",
    "guide.brief.button": "브리핑 복사",
    "guide.brief.button_tip": "백업이 확인된 정리 후보를 계정별로 묶은 글 - 메일·메신저에 붙여 넣으세요.",
    "guide.brief.title": "정리 후보 브리핑",
    "guide.brief.head": "[백업 확인 - 정리 후보] {count}건 · {size}",
    "guide.brief.when": "스캔 기준: {when}",
    "guide.brief.caution": "run/BACKUP 아래가 백업 쪽 계정에 같은 이름·비슷한 크기로 있습니다. 이름과 크기를 견준 결과이니 지우기 전에 두 곳을 확인해 주세요.",
    "guide.brief.account": "■ {account} - {count}건 {size}",
    "guide.brief.item": "  - {label}  BACKUP {size}\n      {path}\n      → {mirror}{flags}",
    "guide.brief.auto": "연결 없이 찾음",
    "guide.brief.coarse": "run 이름으로만 맞춤",
    "guide.brief.more": "… 그 밖에 {count}건 (목록 저장으로 전부)",
    # run 폴더 - 백업 칸과 run 안 큰 폴더.
    "runs.col.backup": "백업",
    "runs.backup.backed_up": "백업 계정 확인",
    "runs.backup.missing": "백업 계정에 없음",
    "runs.backup.partial": "백업 계정에 일부",
    "runs.backup.no_backup_dir": "BACKUP 아직 없음",
    "runs.backup.unseen": "모름",
    "runs.backup.no_link": "백업 계정 연결 없음",
    "runs.backup.mine": "BACKUP 있음 {size}",
    "runs.backup.mirror": "백업 쪽 {size}",
    "runs.backup.not_found": "백업 쪽에서 못 찾음",
    "runs.backup.unseen_detail": "BACKUP 여부 기록 없음",
    "runs.backup.tip": "백업 쪽: {account}\n{path}",
    "runs.backup.missing_tip": "백업 쪽에서 못 찾은 항목: {names}",
    "runs.inside.title": "{run} 안 - {size} 넘는 폴더 {count}개",
    "runs.inside.none": "{run} 안에 {size} 넘는 폴더가 기록에 없습니다",
    "runs.inside.shallow": "다음 스캔부터 run 안을 더 깊이 기록합니다",
    "runs.inside.loading": "{run} 안을 읽는 중…",
    "runs.inside.hint": "run 을 고르면 그 안의 큰 폴더가 여기 나옵니다",
    "runs.inside.open": "run 안 보기",
    "runs.inside.open_tip": (
        "고른 run 안의 큰 폴더(설정 detail_scan_run_min_kb, 1GB 넘는 것)를 나무로 띄웁니다.\n"
        "열어 둔 채 표에서 다른 run 을 고르면 따라 바뀝니다. 오른쪽 버튼 메뉴에도 있습니다."),
    "runs.inside.window": "run 안 큰 폴더",
    "runs.inside.col.folder": "폴더",
    "runs.inside.col.share": "run 안 몫",
}
