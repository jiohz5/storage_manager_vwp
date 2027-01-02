"""Storage Manager VWP - 여러 프로젝트 · 백업 계정의 용량을 모으고, 밤마다 훑고, 보여 주는 도구.

어디에 무엇이 있나:

- 모으기: `collector` (15분마다 df) → `store` (표본 DB), `servermon` (서버 부하)
- 훑기: `nightly_scan` (밤 · 낮 실행) → `walker` (폴더 순회) → `scan_store` (결과 DB). 세기와 안전장치는
  `scan_window` · `loadguard` · `pick_scan`
- 읽어 내기: `dashboard` · `scan_status` · `night_story` · `recent_growth` · `cleanup_guide` · `unread` … - Qt 를 모른다.
  화면의 숫자는 모두 여기서 나온다
- 보이기: `gui/` (그리기만), `reports` (글 보고서), `notifications` · `notifier` (알림)
- 터미널: 저장소 맨 위의 `smvwp_cli.py`

왜 이렇게 나눴는지는 DESIGN.md, 지금 상태와 결정은 NEXT.md 에 있다. 이름이 `smvwp` 인 것은 예전 `storage_manager/`
구현과 한 PYTHONPATH 에 놓여도 섞이지 않게 하려는 것이다.
"""

from __future__ import annotations

# 판 - 고친 날짜 (같은 날 두 번이면 `.2`). 반입은 ZIP 을 풀어 `smvwp/` 를 갈아 끼우는
# 것이라 실기에서 git 으로 "그 고친 것이 들어갔나" 를 볼 수 없다 - 창 제목과
# `smvwp_cli.py --version` 이 이 값을 보인다. **고쳐서 내보낼 때마다 올린다.**
__version__ = "2027.01.02.2"
