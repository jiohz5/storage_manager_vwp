"""애플리케이션 전역 테마 (폰트 + 팔레트 + 타이포 스케일 + QSS).

## 왜 폰트를 직접 싣는가

화면이 "직접 만든 티" 나는 가장 큰 원인은 QSS 문법이 아니라 **폰트**다.
시스템 기본 한글 폰트(맑은 고딕, RHEL 기본 고딕)는 자간·굵기 단계가 빈약해
무엇을 크게 써도 위계가 생기지 않는다. Pretendard를 앱이 직접 싣으면 어떤
장비에 반입해도 같은 화면이 나온다 - 폐쇄망에서 "그 장비엔 폰트가 없더라"를
겪지 않기 위한 선택이기도 하다.

`smvwp/gui/fonts/`에 Regular/Bold/ExtraBold 세 벌만 둔다 (각 ~1.5MB).
가변폰트(Variable) 한 벌이면 파일이 하나로 끝나지만, **Qt 5는 가변폰트를
Regular/Bold 두 단계로만 읽어들여** 굵기 축을 쓸 수 없다. 실제로 재 보면
weight를 Medium/Black으로 지정해도 렌더가 Normal/Bold와 픽셀 단위로 같다.
정적 세 벌이 오히려 파일 크기도 작고(4.5MB vs 6.4MB) 굵기도 세 단계 나온다.

굵기는 반드시 **weight**로 고른다 (`font-weight` / `QFont.setWeight`).
`setStyleName("Bold")`은 이 폰트 조합에서 Regular로 떨어진다.

## 타이포 스케일

크기를 몇 가지로 못박아 두고 그 안에서만 고른다. "이건 조금 더 크게"를
그때그때 정하면 화면마다 값이 달라져 결국 지저분해진다.

    DISPLAY 30 / TITLE 20 / SUBTITLE 15 / BODY 14 / CAPTION 12

## 색 고르는 규칙

- **회색조는 한 계열로 통일한다.** 파랑 끼가 도는 회색과 중성 회색을 섞으면
  이유 없이 지저분해 보인다.
- **강조색은 하나.** 파랑을 주요 동작(기본 버튼·선택·포커스)에만 쓴다.
- **등급 색은 건드리지 않는다.** 정상/주의/경고/긴급/FULL은 `tiers.py`가 정한
  의미 있는 색이므로 테마가 덮어쓰지 않는다.
- **입체는 테두리 두 색과 옅은 그라데이션으로만 낸다 (2026-12 개편).** 올라온 면(카드·
  단추)은 위 테두리가 밝고 아래가 어둡다, 가라앉은 면(입력 칸·막대 홈)은 반대다
  (`EDGE_LIGHT` / `EDGE_DARK`). 그림자는 떠 있는 것(알림·펼친 메뉴)에만 쓴다 - QSS 에
  box-shadow 가 없어서이기도 하고, 전부에 그림자를 주면 무엇이 떠 있는지 모른다.
- **구역마다 색이 하나 있다** (`HUES`) - 홈 파랑, 상세 스캔 보라, 보고서 청록, 계정관리
  자홍. 옆 메뉴의 아이콘 칸과 화면 머리의 큰 아이콘이 그 색이라 지금 어디인지 색으로도
  보인다. 주요 단추(새로고침·저장)는 구역과 상관없이 늘 파랑 하나다.

## 접근성

색만으로 정보를 전달하지 않는다는 기존 원칙(DESIGN.md)을 그대로 지킨다. 이
테마는 "어디를 먼저 볼지" 돕는 보조 수단이고, 등급·상태는 항상 글자로도
보인다.

## 어두운 화면

색을 뒤집는 것이 아니라 **같은 이름에 다른 값**을 준다 (`LIGHT_TOKENS` /
`DARK_TOKENS`). 화면 코드는 `theme.BG` 처럼 이름만 쓰고, `use()` 가 이 모듈의
값을 갈아 끼운다. 그래서 지킬 것이 셋이다 (`tests/test_theme.py` 가 본다).

- 화면 코드에 색을 박지 않는다 (`#ffffff`, `Qt.white`). 박은 색은 어두운 화면에서
  혼자 밝게 남는다.
- 모듈을 읽을 때 색을 표에 담아 두지 않는다 (`STATE_COLORS = {..: theme.ACCENT}`).
  그 표만 옛 색으로 남는다 - 그릴 때 이름으로 꺼낸다.
- 등급 색은 `tiers.color` 가 아니라 `tier_color` (막대·선) / `tier_text` (글자) 로
  받는다. `tiers.py` 의 색은 흰 바탕용 한 벌이고 보고서도 쓴다 - 거기는 그대로 두고,
  색조는 같게 밝기만 화면에 맞춘다. 노랑(#f9a825) 글자는 흰 바탕에서 1.9:1 이라
  밝은 화면에서도 글자에는 짙은 쪽을 쓴다.

강조색은 둘로 나뉜다. 어두운 바탕 위의 파랑 **글자**는 밝아야 읽히고, 흰 글자를
얹는 파랑 **면**(주요 단추)은 어두워야 읽힌다 - `ACCENT` 와 `ACCENT_FILL`.
밝은 화면에서는 둘이 같다.

어두운 화면이 기본이다 (2026-12 시안 '관제실'). 고른 적이 없으면 어둡게 뜬다.

창을 다시 열지 않고 바뀐다 (옆 메뉴 아래 '라이트 / 다크', `MainWindow._set_dark`).
고른 것은 이 PC 사용자의 env 파일 `~/.storage_manager_vwp/env` 에
`STORAGE_MANAGER_THEME=dark` 한 줄로 남긴다 (`save_mode`) - 데이터 폴더의 `config.json`
은 여러 사람이 같이 쓰므로, 한 사람이 어둡게 바꿨다고 남의 화면까지 바뀌면 안 된다.
환경변수 `STORAGE_MANAGER_THEME` 이 있으면 그것이 먼저다 (`saved_mode`).
"""

from __future__ import annotations

import os
import stat
import tempfile
import zlib
from pathlib import Path
from typing import Dict, Mapping, Optional, Tuple

from .. import tiers

FONT_DIR = Path(__file__).resolve().parent / "fonts"
FONT_FAMILY = "Pretendard"

# 폰트를 못 실었을 때 쓸 대체 순서. 한글이 깨지는 것보다는 낫다.
FALLBACK_FAMILIES = ["Noto Sans KR", "Malgun Gothic", "AppleSDGothicNeo", "sans-serif"]

# -- 팔레트 ----------------------------------------------------------------
# 아래 값은 밝은 화면이다. 어두운 화면 값은 `DARK_TOKENS`, 바꾸는 것은 `use()`.
# 회색조는 푸른 기가 아주 약간 도는 한 계열로 통일한다.
BG = "#edf1f5"          # 창 배경 (카드가 떠 보이도록 흰색보다 약간 어둡게)
SURFACE = "#ffffff"     # 카드·입력칸 배경
SURFACE_SUNKEN = "#f5f8fa"  # 표 헤더처럼 한 단계 눌린 면
BORDER = "#dde4ec"      # 기본 테두리
BORDER_STRONG = "#c8d4e0"
TEXT = "#0a1829"        # 본문 (거의 검정이지만 남색 기를 남겨 딱딱함을 던다)
TEXT_MUTED = "#3d5e78"  # 보조 설명
# 흐린 글자도 흰 바탕에서 4.5:1 을 넘긴다 - 예전 #8fa3b5 는 2.6:1 이라 '-' 칸과 단위가
# 안 읽혔다 (2026-12 점검).
TEXT_FAINT = "#5a6f85"  # 플레이스홀더·빈 칸

ACCENT = "#0145f2"      # 강조 글자·선 (선택·포커스·링크)
ACCENT_FILL = "#0145f2"  # 강조 면 - 흰 글자를 얹는 주요 단추 (어두운 화면에서는 ACCENT 보다 짙다)
ACCENT_HOVER = "#0139cc"
ACCENT_PRESSED = "#012fa8"
ACCENT_SOFT = "#e6edfe"  # 선택 행 배경
ON_ACCENT = "#ffffff"    # 강조 면 위의 글자
PRIMARY_DISABLED = "#a8bdf7"
PRIMARY_DISABLED_TEXT = "#eef2ff"
BUTTON_PRESSED = "#e8eef4"
# 단추 성격 (`role` 속성) - 무엇을 하는 단추인지 색으로 갈린다.
# 창을 여는 것(보기·목록·리포트·설정)은 옅은 파랑, 서버에 일을 시키는 것(스캔·다시 읽기)은
# 옅은 청록. 주요 동작은 채운 파랑(#primary), 지우기·멈추기는 빨강(#danger), 닫기·취소는
# 테두리만 옅게(quiet), 나머지(복사·저장·펼치기)는 흰 바탕.
OPEN_BG = "#e6edfe"
OPEN_TEXT = "#0139cc"
OPEN_BORDER = "#b9cbfb"
RUN_BG = "#dcf3ee"
RUN_TEXT = "#0f5e57"
RUN_BORDER = "#9fd6cc"
DANGER = "#c62828"
DANGER_SOFT = "#fdecec"
DANGER_BORDER = "#eda9a9"
TOOLTIP_BG = "#0a1829"
TOOLTIP_TEXT = "#ffffff"
GOOD_TEXT = "#1e5e23"    # '끝남' 처럼 잘 된 것을 말하는 글자
GOOD_SOFT = "#e8f5e9"
WARN_SOFT = "#fff3e0"
# 변화 - 지난 스캔보다 늘었음(청록)·줄었음(회청). 등급 색(초록·노랑·주황·빨강·보라)과
# 겹치지 않게 고른다. 예전에는 는 것을 주의 노랑·주황으로 칠해, 그냥 는 폴더가 위험으로
# 읽혔다. `*_FILL` 은 막대·면, 맨 이름은 글자.
CHANGE_UP = "#0f766e"
CHANGE_UP_FILL = "#14b8a6"
CHANGE_DOWN = "#475569"
CHANGE_DOWN_FILL = "#94a3b8"

# 상세 스캔 현황의 상태 색. 등급 색(초록·노랑·주황·빨강·보라)과 섞이지 않게 파랑
# 계열과 회색으로 짓고, 서로는 밝기로도 갈린다 (색만으로 구분하지 않는다 - 글자가
# 늘 같이 있다). '못 봄' 만 주황이다 - 사람이 손봐야 하는 유일한 상태라서다.
SCAN_DONE = ACCENT
SCAN_DOING = "#7da2ff"
SCAN_WAITING = "#d5dde6"
SCAN_UNSEEN = "#ef6c00"
# 서버 부하의 '다른 작업' - '우리 스캔' 은 `SCAN_DONE`. 색만으로도 갈리게 잰 짝이다 (밝음 ΔE 24.7 · 어두움 21.5, 색각
# 이상 9 이상 - `test_load_days`). 앞서 쓰던 강조색과 흐린 글자색은 어두운 화면에서 거의 같아 보였다 (11.9).
OTHER_LOAD = "#6f8296"
# 계정마다 한 색 - 현황의 '지난밤 - 계정마다' 와 '시간대별' 이 같은 계정을 같은 색으로 (2026-12-18 사용자
# "계정별로 색상 구분해서"). 색약에도 이웃끼리 갈리게 검증된 순서 그대로 (파랑 · 주황 · 청록 · 노랑 ·
# 분홍 · 초록 · 보라 · 빨강) - 순서를 바꾸거나 색을 지어 늘리지 않는다. 아홉째부터는 `ACCOUNT_OTHER`
# (이름 글자가 늘 옆에 있어 색만으로 가리지 않는다).
ACCOUNT_COLORS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
ACCOUNT_OTHER = "#9aa7b6"
# 알약(칩) `(배경, 글자)`. 글자는 배경 위에서 4.5:1 이 넘는 것으로 골랐다.
CHIPS = {
    "done": ("#e6edfe", "#0139cc"),
    "doing": (ACCENT_FILL, ON_ACCENT),
    "soft": ("#eef2f6", TEXT_MUTED),
    # 자료 품질 - 며칠 전에 끝난 스캔, 덜 센 곳, 견주기에서 뺀 곳. 위험이 아니라 "이 숫자를
    # 그만큼 덜 믿으라" 는 뜻이라 돌빛 회색이다 (예전에는 경고 주황과 같은 알약이었다).
    "stale": ("#ece7e2", "#57493d"),
    # 변화 알약 - 새 폴더·목록에 없던 파일(는 쪽), 없어짐(준 쪽).
    "change_up": ("#d5f5ef", "#0f5e57"),
    "change_down": ("#e3e8ef", "#334155"),
    "unseen": ("#ffffff", "#3d4b57"),
    # 계정 몫 - 프로젝트(파랑) · 백업(청록). 계정관리 역할 알약 · 요약 '지난밤' 칸과 같은 색.
    "project": (OPEN_BG, OPEN_TEXT),
    "backup": (RUN_BG, RUN_TEXT),
    # 등급 알약 (홈의 '손볼 계정', 사용률 칸, 계정 상세). 기준 색의 옅은 바탕에 짙은 글자.
    "tier_normal": ("#e7f4e8", "#1e5e23"),
    "tier_warn": ("#fff4cf", "#6b4e00"),
    "tier_alert": ("#ffe8d6", "#8a3800"),
    "tier_emergency": ("#ffe1e1", "#8e1c1c"),
    "tier_full": ("#f3e5f5", "#5a1780"),
    # 옆 메뉴 '오류 보고' 의 빨간 숫자 - 꽉 찬 빨강에 흰 글자 (등급 알약보다 세게, 눈에 띄라고).
    "alarm": ("#c62828", "#ffffff"),
    # 크기 단위 (`widgets.CellDelegate` 가 `3.2 TB` 의 단위를 알약으로) - 2026-12-18 사용자 "단위 GB · TB ·
    # MB 별 컬러 알약을 눈에 띄게". 2026-12-29 "색상이 비슷해서 명확히 다른 색상으로" - 남보라 한 색조의 진하기로 갈리던 것을
    # 단위마다 다른 색조로: 회색 · 연두 · 파랑 · 자홍 · 검정. 밝기도 단위 차례로 벌려 색약에게도 갈린다
    # (`tests/test_size_colors.py`). 등급의 노랑 · 주황 · 빨강은 쓰지 않는다 - 큰 것이 위험한 것은 아니다.
    "unit_kb": ("#e2e8f0", "#475569"),
    "unit_mb": ("#6fd6a8", "#053f30"),
    "unit_gb": ("#2563eb", "#ffffff"),
    "unit_tb": ("#a30f66", "#ffffff"),
    "unit_pb": ("#14171f", "#ffffff"),
    # run 트리의 몫 범례 (`SHARE_HEAT` 의 줄 바탕과 같은 색)
    "share_1": ("#f1eeff", "#3b2fc0"),
    "share_2": ("#e3ddff", "#2f2499"),
    "share_3": ("#d2c9ff", "#231a7a"),
}
# 크기 몫의 열기 - run 트리에서 run 안 몫이 큰 폴더의 줄 바탕과 몫 막대 (2026-12-18 사용자 "용량별 색상
# 하이라이트로, 비중으로"). `(몫 하한, 줄 바탕, 막대)` 큰 것부터. 남보라 한 색조의 옅음 -> 짙음 - 많고 적음은 진하기로
# (등급 · 변화 색과 안 섞인다).
SHARE_HEAT = (
    (0.50, "#d2c9ff", "#3b2fc0"),
    (0.20, "#e3ddff", "#5b50e6"),
    (0.05, "#f1eeff", "#8b80f0"),
)
# 등급 색 - 막대·선(`TIER_FILL`)은 `tiers.py` 그대로, 글자(`TIER_TEXT`)는 같은 색조의
# 짙은 쪽, 행 바탕(`ROW_TINTS`)은 `tiers.py` 그대로.
TIER_FILL = dict(tiers.LABELS)
TIER_TEXT = {
    tiers.NORMAL: "#2e7d32",
    tiers.WARN: "#7d5c00",
    tiers.ALERT: "#b04600",
    tiers.EMERGENCY: "#c62828",
    tiers.FULL: "#6a1b9a",
    tiers.UNKNOWN: "#5f6b75",
}
ROW_TINTS = dict(tiers.ROW_BACKGROUNDS)
# 트리맵 덩어리의 채도·명도 `(채도, 깊이마다 채도, 채도 한계, 명도, 깊이마다 명도, 명도 한계)`.
# 밝은 화면은 깊을수록 옅게(흰 바탕 쪽), 어두운 화면은 깊을수록 어둡게(바탕 쪽).
TREEMAP = (105, -34, 24, 205, 18, 252)

# -- 입체 ------------------------------------------------------------------
# 올라온 면(카드·단추)은 위 테두리가 밝고 아래가 어둡다. 가라앉은 면(입력 칸·막대 홈)은
# 반대. 카드는 위(`SURFACE_RAISED`)에서 아래(`SURFACE`)로 옅게 내려간다.
SURFACE_RAISED = "#ffffff"
EDGE_LIGHT = "#ffffff"
EDGE_DARK = "#b4c2d1"
RAISED_TOP = "#ffffff"      # 보통 단추 위쪽
RAISED_BOTTOM = "#eef2f7"   # 보통 단추 아래쪽
INPUT_BG = "#ffffff"        # 써 넣는 칸 (가라앉은 면)
ACCENT_FILL_TOP = "#3d6cf5"     # 주요 단추 위쪽
ACCENT_FILL_BOTTOM = "#0139cc"  # 주요 단추 아래쪽
ACCENT_EDGE = "#7da2ff"         # 주요 단추 위 테두리
# 옆 메뉴 (`sidebar`)
SIDEBAR_TOP = "#fbfcfe"
SIDEBAR_BOTTOM = "#eef2f7"
SIDEBAR_EDGE = "#dde4ec"
# 구역 색 `(면, 글자, 짙은 면, 옅은 면)` - 옆 메뉴 아이콘 칸, 화면 머리 아이콘, 지금 있는 메뉴.
# 글자는 옅은 면과 카드 위에서 4.5:1 을 넘는다 (`tests/test_theme.py`).
HUES = {
    "home": ("#2f5bea", "#1d3fb8", "#1d3fb8", "#e6edfe"),
    "scan": ("#7c3aed", "#5b21b6", "#5b21b6", "#efe9fe"),
    "report": ("#0891b2", "#0e6a82", "#0e7490", "#dff5fa"),
    "accounts": ("#c026d3", "#8e1a9c", "#86198f", "#fae8fc"),
}

# 이름 목록 - 두 화면이 같은 이름을 갖는다.
TOKEN_NAMES = (
    "BG", "SURFACE", "SURFACE_SUNKEN", "BORDER", "BORDER_STRONG",
    "TEXT", "TEXT_MUTED", "TEXT_FAINT",
    "ACCENT", "ACCENT_FILL", "ACCENT_HOVER", "ACCENT_PRESSED", "ACCENT_SOFT", "ON_ACCENT",
    "PRIMARY_DISABLED", "PRIMARY_DISABLED_TEXT", "BUTTON_PRESSED",
    "OPEN_BG", "OPEN_TEXT", "OPEN_BORDER", "RUN_BG", "RUN_TEXT", "RUN_BORDER",
    "DANGER", "DANGER_SOFT", "DANGER_BORDER", "TOOLTIP_BG", "TOOLTIP_TEXT",
    "GOOD_TEXT", "GOOD_SOFT", "WARN_SOFT",
    "CHANGE_UP", "CHANGE_UP_FILL", "CHANGE_DOWN", "CHANGE_DOWN_FILL",
    "SCAN_DONE", "SCAN_DOING", "SCAN_WAITING", "SCAN_UNSEEN", "OTHER_LOAD", "ACCOUNT_COLORS", "ACCOUNT_OTHER",
    "CHIPS", "TIER_FILL", "TIER_TEXT", "ROW_TINTS", "TREEMAP", "SHARE_HEAT",
    "SURFACE_RAISED", "EDGE_LIGHT", "EDGE_DARK", "RAISED_TOP", "RAISED_BOTTOM", "INPUT_BG",
    "ACCENT_FILL_TOP", "ACCENT_FILL_BOTTOM", "ACCENT_EDGE",
    "SIDEBAR_TOP", "SIDEBAR_BOTTOM", "SIDEBAR_EDGE", "HUES",
)
LIGHT_TOKENS = {name: globals()[name] for name in TOKEN_NAMES}

# 어두운 화면 - '관제실' (2026-12 시안). 바탕은 남색 끼가 도는 거의 검정, 카드는 위가 조금
# 밝은 남색 판이다. 글자·선 색은 그 위에서 4.5:1 이 넘게 밝게 올렸다 (`tests/test_theme.py`).
# 등급 색은 같은 색조를 화면에 맞게 밝혔다 (정상 #34d399 · 주의 #fbbf24 · 경고 #fb923c ·
# 긴급 #f43f5e).
_DARK_ACCENT = "#9db6ff"
_DARK_ACCENT_FILL = "#4168f6"
_DARK_TEXT_MUTED = "#a9b8cf"
DARK_TOKENS = {
    "BG": "#070b15",
    "SURFACE": "#0d1526",
    "SURFACE_SUNKEN": "#0a1120",
    "BORDER": "#1c2944",
    "BORDER_STRONG": "#2a3c63",
    "TEXT": "#eef3fb",
    "TEXT_MUTED": _DARK_TEXT_MUTED,
    "TEXT_FAINT": "#8a9bb6",
    "ACCENT": _DARK_ACCENT,
    "ACCENT_FILL": _DARK_ACCENT_FILL,
    "ACCENT_HOVER": "#3a5ff0",
    "ACCENT_PRESSED": "#2f47da",
    "ACCENT_SOFT": "#1d2b4d",
    "ON_ACCENT": "#ffffff",
    "PRIMARY_DISABLED": "#1f2d4d",
    "PRIMARY_DISABLED_TEXT": "#7f93b8",
    "BUTTON_PRESSED": "#0a1120",
    "OPEN_BG": "#1d2b4d",
    "OPEN_TEXT": "#b4c9ff",
    "OPEN_BORDER": "#31456d",
    "RUN_BG": "#0f2f33",
    "RUN_TEXT": "#5eead4",
    "RUN_BORDER": "#1f5c55",
    "DANGER": "#fda4af",
    "DANGER_SOFT": "#3a1428",
    "DANGER_BORDER": "#8a2e45",
    "TOOLTIP_BG": "#1f2d4d",
    "TOOLTIP_TEXT": "#eef3fb",
    "GOOD_TEXT": "#6ee7b7",
    "GOOD_SOFT": "#0f2a24",
    "WARN_SOFT": "#2e2310",
    "CHANGE_UP": "#5eead4",
    "CHANGE_UP_FILL": "#2dd4bf",
    "CHANGE_DOWN": "#cbd5e1",
    "CHANGE_DOWN_FILL": "#64748b",
    # 상세 스캔은 보라 - 끝남은 채운 보라, 하는 중은 밝은 보라, 대기는 가라앉은 칸.
    "SCAN_DONE": "#8b5cf6",
    "SCAN_DOING": "#c4b0ff",
    "SCAN_WAITING": "#1a2438",
    "SCAN_UNSEEN": "#fb923c",
    "OTHER_LOAD": "#94a3bb",
    "ACCOUNT_COLORS": ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"),
    "ACCOUNT_OTHER": "#5b6b85",
    "CHIPS": {
        "done": ("#24224b", "#cdb8ff"),
        "doing": ("#7444ee", "#ffffff"),
        "soft": ("#1a2335", _DARK_TEXT_MUTED),
        "stale": ("#242833", "#e7d3b5"),
        "change_up": ("#12323d", "#5eead4"),
        "change_down": ("#212a3c", "#cbd5e1"),
        "unseen": ("#1a2335", "#fdba74"),
        "project": ("#1d2b4d", "#b4c9ff"),
        "backup": ("#0f2f33", "#5eead4"),
        "tier_normal": ("#123036", "#6ee7b7"),
        "tier_warn": ("#2e2d26", "#fcd34d"),
        "tier_alert": ("#2e2629", "#fdba74"),
        "tier_emergency": ("#321c2f", "#fda4af"),
        "tier_full": ("#2a2748", "#e9d5ff"),
        "alarm": ("#be123c", "#ffffff"),
        "unit_kb": ("#2b3750", "#c3d0e6"),
        "unit_mb": ("#1a7354", "#e0fbf0"),
        "unit_gb": ("#4583f6", "#04101f"),
        "unit_tb": ("#ff86cb", "#3b0524"),
        "unit_pb": ("#f4f6fb", "#10151f"),
        "share_1": ("#161a3d", "#c7c2ff"),
        "share_2": ("#1f2257", "#dcd9ff"),
        "share_3": ("#2b2d74", "#ffffff"),
    },
    "SHARE_HEAT": (
        (0.50, "#2b2d74", "#b8b3ff"),
        (0.20, "#1f2257", "#958eff"),
        (0.05, "#161a3d", "#7c74f5"),
    ),
    "TIER_FILL": {
        tiers.NORMAL: "#34d399",
        tiers.WARN: "#fbbf24",
        tiers.ALERT: "#fb923c",
        tiers.EMERGENCY: "#f43f5e",
        tiers.FULL: "#c084fc",
        tiers.UNKNOWN: "#5b6b84",
    },
    "TIER_TEXT": {
        tiers.NORMAL: "#6ee7b7",
        tiers.WARN: "#fcd34d",
        tiers.ALERT: "#fdba74",
        tiers.EMERGENCY: "#fda4af",
        tiers.FULL: "#e9d5ff",
        tiers.UNKNOWN: _DARK_TEXT_MUTED,
    },
    "ROW_TINTS": {
        tiers.WARN: "#1e2126",
        tiers.ALERT: "#1e1e28",
        tiers.EMERGENCY: "#1f182a",
        tiers.FULL: "#1b1e37",
    },
    "TREEMAP": (110, -22, 40, 104, -14, 52),
    "SURFACE_RAISED": "#131d33",
    "EDGE_LIGHT": "#31456d",
    "EDGE_DARK": "#050910",
    "RAISED_TOP": "#26385f",
    "RAISED_BOTTOM": "#1a2747",
    "INPUT_BG": "#050912",
    "ACCENT_FILL_TOP": "#7398ff",
    "ACCENT_FILL_BOTTOM": "#2f47da",
    "ACCENT_EDGE": "#b7caff",
    "SIDEBAR_TOP": "#0b1222",
    "SIDEBAR_BOTTOM": "#060a13",
    "SIDEBAR_EDGE": "#141d30",
    "HUES": {
        "home": ("#4f7dff", "#b4c9ff", "#2443d6", "#182649"),
        "scan": ("#8b5cf6", "#cdb8ff", "#5b2fd0", "#24224b"),
        "report": ("#06b6d4", "#a5f3fc", "#0e7490", "#0c2f42"),
        "accounts": ("#d946ef", "#f5c2fc", "#a21caf", "#2e1d46"),
    },
}

LIGHT = "light"
DARK = "dark"
MODES = (LIGHT, DARK)
# 고른 적이 없는 사람이 보는 화면 (`saved_mode`).
DEFAULT_MODE = DARK
_mode = LIGHT

# 등급 -> 알약 종류. 정상도 알약이 있다 (계정 상세의 등급 배지).
_TIER_CHIPS = {
    tiers.NORMAL: "tier_normal", tiers.WARN: "tier_warn", tiers.ALERT: "tier_alert",
    tiers.EMERGENCY: "tier_emergency", tiers.FULL: "tier_full",
}


def use(name: str) -> None:
    """화면 색을 바꾼다 - 이 모듈의 이름들에 그 화면의 값을 넣는다.

    이미 그려진 위젯은 저절로 안 바뀐다. 앱에는 `restyle()`, 창에는 다시 그리기가
    따라야 한다 (`MainWindow._set_dark`)."""

    global _mode
    _mode = DARK if name == DARK else LIGHT
    globals().update(DARK_TOKENS if _mode == DARK else LIGHT_TOKENS)


def mode() -> str:
    return _mode


def owner_color(name: str) -> str:
    """사람마다 늘 같은 색 - 이름에서 정한다 (어느 표에서나 같은 사람은 같은 색, 2026-12-21).

    색은 계정 색과 같은 검증된 여덟 (`ACCOUNT_COLORS`) 에서 - 색을 지어 늘리지 않는다. 사람이 여덟을
    넘으면 색이 겹치지만 알약 안에 이름이 늘 같이 있어 색만으로 가리지 않는다. 이름이 없으면 회색."""

    if not name:
        return ACCOUNT_OTHER
    return ACCOUNT_COLORS[zlib.crc32(name.encode("utf-8")) % len(ACCOUNT_COLORS)]


class AccountColor(str):
    """계정 색 - 글로는 `#rrggbb` 그대로라 색을 받는 곳에 다 쓰인다. `hatched` 면 빗금을 얹어 칠한다
    (`overview_widgets.paint_fill`) - 색은 여덟뿐이라, 아홉째 계정부터는 같은 색에 빗금으로 가른다."""

    hatched = False


def account_colors(account_ids) -> Dict[str, str]:
    """`{계정: 색}` - 받은 차례(설정에 적힌 차례)대로. 같은 계정은 현황의 어느 카드에서나, 어느 밤에나 같은 색이다.

    여덟까지는 `ACCOUNT_COLORS`, 열여섯까지는 같은 여덟에 빗금, 그 뒤는 회색 (이름이 늘 옆에 있다)."""

    out: Dict[str, str] = {}
    size = len(ACCOUNT_COLORS)
    for index, account_id in enumerate(dict.fromkeys(account_ids)):
        color = AccountColor(ACCOUNT_COLORS[index % size] if index < 2 * size else ACCOUNT_OTHER)
        color.hatched = size <= index < 2 * size
        out[account_id] = color
    return out


def is_dark() -> bool:
    return _mode == DARK


def tier_color(tier: str) -> str:
    """막대·선·점에 쓰는 등급 색."""

    return TIER_FILL.get(tier, TIER_FILL[tiers.UNKNOWN])


def tier_text(tier: str) -> str:
    """글자에 쓰는 등급 색 - 같은 색조에서 지금 바탕 위에 읽히는 쪽."""

    return TIER_TEXT.get(tier, TIER_TEXT[tiers.UNKNOWN])


def row_tint(tier: str):
    """표 행 바탕. 정상·모름은 칠하지 않는다 (None)."""

    return ROW_TINTS.get(tier)


def tier_chip(tier: str):
    """등급 알약 `(배경, 글자)`."""

    return CHIPS[_TIER_CHIPS.get(tier, "soft")]


def tier_hue(tier: str) -> str:
    """등급이 물들이는 이름 (`hue_table` 의 열쇠, 알약 이름과 같다). 모르는 등급은 빈 글."""

    return _TIER_CHIPS.get(tier, "")


def hue_table() -> Dict[str, Tuple[str, str, str, str]]:
    """구역 색(`HUES`)에 등급 색을 더한 것 - `(면, 글자, 짙은 면, 옅은 면)`.

    홈의 '손볼 계정' 타일은 가장 급한 등급의 색으로 물든다 (`tier_alert` 등). 지금 화면의
    값으로 그때그때 만든다 - 라이트 / 다크를 바꾸면 따라 바뀐다."""

    table = dict(HUES)
    for tier, kind in _TIER_CHIPS.items():
        table[kind] = (tier_color(tier), tier_text(tier), tier_color(tier), CHIPS[kind][0])
    # 홈 '지난 스캔 대비' 타일 - 변화(늘어남)의 청록 (`CHANGE_*`, 용량 변화 막대·알약과 같은 색).
    table["change"] = (CHANGE_UP_FILL, CHANGE_UP, CHANGE_UP_FILL, CHIPS["change_up"][0])
    return table


def _luminance(color: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def ink_on(color: str) -> str:
    """색 면(오늘 밤 순번 네모 등) 위의 글자 - 흰 글자와 짙은 글자 중 더 읽히는 쪽.
    짙은 글자는 밝은 화면이면 본문색, 어두운 화면이면 창 바탕색 (오려 낸 듯 보인다)."""

    ground = _luminance(color)

    def contrast(ink: str) -> float:
        high, low = sorted((ground, _luminance(ink)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    best = max((ON_ACCENT, BG if is_dark() else TEXT), key=contrast)
    # 중간 밝기의 계정 색(파랑)에서는 본문색도 모자라다 (4.3) - 그때만 검정 (갈래 그림의 이름은 11px 이다).
    return best if contrast(best) >= 4.5 else max((best, "#000000"), key=contrast)


def treemap_fill(hue: int, depth: int):
    """트리맵 덩어리 칠 `(색조, 채도, 명도)` - 깊을수록 바탕 쪽으로."""

    sat, sat_step, sat_bound, val, val_step, val_bound = TREEMAP
    saturation = max(sat_bound, sat + depth * sat_step)
    value = val + depth * val_step
    value = min(val_bound, value) if val_step > 0 else max(val_bound, value)
    return hue, saturation, value


def recede(color, amount: int):
    """`QColor` 를 바탕 쪽으로 한 단계 - 밝은 화면은 어둡게, 어두운 화면은 밝게
    (흰 바탕 위 회색은 짙어져야, 검은 바탕 위 회색은 옅어져야 눈에 띈다)."""

    return color.lighter(amount) if is_dark() else color.darker(amount)


def palette_values(name: str) -> list:
    """그 화면이 쓰는 색 값 전부 (시험이 '박힌 색이 없는가' 를 볼 때 쓴다)."""

    tokens = DARK_TOKENS if name == DARK else LIGHT_TOKENS
    values = []

    def collect(value) -> None:
        if isinstance(value, str) and value.startswith("#"):
            values.append(value)
        elif isinstance(value, dict):
            for inner in value.values():
                collect(inner)
        elif isinstance(value, (tuple, list)):
            for inner in value:
                collect(inner)

    collect(list(tokens.values()))
    collect(list(raised_colors(tokens).values()))
    return values


# -- 타이포 스케일 ----------------------------------------------------------
FONT_DISPLAY = 30   # 히어로 숫자
FONT_PAGE_TITLE = 26  # 화면 머리 제목 (옆 메뉴 개편)
FONT_TITLE = 20     # 화면·섹션 제목
FONT_SUBTITLE = 15  # 카드 안 소제목
FONT_BODY = 14      # 본문·표
FONT_CAPTION = 12   # 보조 설명·단위

WEIGHT_BOLD = "bold"
WEIGHT_HEAVY = "900"  # -> ExtraBold

RADIUS = "10px"      # 버튼·입력칸
RADIUS_CARD = "16px"  # 카드

# 칸에 위젯(콤보, 배지, 막대)을 넣는 표의 objectName. 이 이름을 단 표는 아래
# `::item` 세로 패딩에서 빠진다 - 그 패딩이 글자뿐 아니라 **칸 위젯의 기하까지**
# 밀어 넣기 때문이다. 테마와 화면이 같은 문자열을 봐야 하므로 여기 한 곳에 둔다.
TABLE_WITH_WIDGETS = "cellWidgetTable"
# 고정폭 글꼴 - 반입 장비에 있을 법한 차례로 (폐쇄망이라 더 깔 수 없다). 한글은 앱 글꼴이 대신 그린다.
FIXED_FONTS = ("DejaVu Sans Mono", "Liberation Mono", "D2Coding", "NanumGothicCoding", "Consolas",
               "Courier New")
FIXED_FAMILY = ", ".join([f'"{name}"' for name in FIXED_FONTS] + ["monospace"])
# 그 표의 칸 안쪽 좌우 여백 - 칸 위젯은 이만큼 좁아진다 (칸 폭을 위젯에 맞출 때 더한다).
CELL_WIDGET_PAD = 8

# 카드 안쪽 여백과 카드 사이 간격. 레이아웃 코드가 같은 값을 쓰도록 여기 둔다.
PAD_CARD = 20
GAP_SECTION = 14


def load_fonts() -> bool:
    """번들 폰트를 등록한다. 성공하면 True.

    `QApplication`이 만들어진 뒤에 불러야 한다 (Qt 요구사항)."""

    from ..qt.QtGui import QFontDatabase

    loaded = False
    for path in sorted(FONT_DIR.glob("Pretendard-*.otf")):
        if QFontDatabase.addApplicationFont(str(path)) != -1:
            loaded = True
    return loaded


def font_stack() -> str:
    """QSS `font-family`에 넣을 후보 목록."""

    families = [FONT_FAMILY, *FALLBACK_FAMILIES]
    return ", ".join(f"'{name}'" for name in families)


# 내 것이 아닌 폴더가 이미 있을 때 대신 쓰는 폴더 (`tempfile.TemporaryDirectory`, 프로세스에 하나 - 끝날 때 지운다).
_picture_folder = None


def picture_folder() -> str:
    """그려 둔 작은 그림(화살표)의 폴더 - 이 사용자의 것일 때만 쓴다.

    `/tmp` 는 모두가 쓰고 폴더 이름은 짐작할 수 있다 - 남이 먼저 만들어 두면(심볼릭 링크로도) 남의 폴더에 쓰거나 남이
    둔 그림을 읽게 된다. 진짜 폴더이고 주인이 나일 때만 쓰고, 아니면 이 프로세스만의 새 폴더를 쓴다 (2027-01-02)."""

    import getpass

    global _picture_folder
    try:
        who = getpass.getuser()
    except Exception:  # noqa: BLE001 - 이름을 못 얻어도 폴더는 만든다
        who = "user"
    folder = os.path.join(tempfile.gettempdir(), f"smvwp-ui-{who}")
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        info = os.lstat(folder)
        getuid = getattr(os, "getuid", None)      # 윈도우(개발 PC)에는 없다 - 임시 폴더가 사용자마다 따로다
        if stat.S_ISDIR(info.st_mode) and (getuid is None or info.st_uid == getuid()):
            return folder
    except OSError:
        pass
    if _picture_folder is None:
        _picture_folder = tempfile.TemporaryDirectory(prefix="smvwp-ui-")
    return _picture_folder.name


def arrow_images() -> dict:
    """콤보·숫자 칸의 화살표 그림 `{이름: 경로}` - 지금 화면 색으로 그려 임시 폴더에 둔다.

    QSS 에서 `::drop-down` 을 꾸미면 Qt 는 기본 화살표를 그리지 않는다. 그래서 콤보가
    글자 칸처럼 보였다 (누를 수 있는지 모른다). 그림 파일은 반입물에 넣지 않는다 - SVG 는
    장비에 따라 그림 플러그인이 없을 수 있어, 여기서 PNG 로 그린다. 못 그리면 빈 사전
    (화살표만 빠지고 창은 뜬다)."""

    try:
        from ..qt.QtCore import QPointF, Qt
        from ..qt.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

        folder = picture_folder()
        shapes = {"down": ((4, 8), (12, 16), (20, 8)), "up": ((4, 16), (12, 8), (20, 16)),
                  "check": ((5, 12.5), (10, 17.5), (19, 7))}
        made = {}
        for name, color in (("", TEXT_MUTED), ("_off", TEXT_FAINT), ("_on", ON_ACCENT)):
            for shape, points in shapes.items():
                path = os.path.join(folder, f"{shape}{name}_{color.lstrip('#')}.png").replace("\\", "/")
                if not os.path.isfile(path):
                    image = QImage(24, 24, QImage.Format_ARGB32)
                    image.fill(Qt.transparent)
                    painter = QPainter(image)
                    # 그리다 예외가 나도 end() 는 꼭 - 그리는 중인 그림이 지워지면 프로세스가 죽는다
                    # ("Cannot destroy paint device that is being painted", 리눅스 PySide6 첫 실행).
                    try:
                        painter.setRenderHint(QPainter.Antialiasing)
                        pen = QPen(QColor(color), 3.2)
                        pen.setCapStyle(Qt.RoundCap)
                        pen.setJoinStyle(Qt.RoundJoin)
                        painter.setPen(pen)
                        # 점 낱개(`*points`)는 PyQt5 만 받는다 - 둘 다 받는 QPolygonF 로.
                        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
                    finally:
                        painter.end()
                    if not image.save(path, "PNG"):
                        return {}
                made[shape + name] = path
        return made
    except Exception:  # noqa: BLE001 - 꾸밈일 뿐이다
        return {}


def _arrow_rules(images: dict) -> str:
    """화살표 그림을 쓰는 QSS 줄 (그림이 없으면 빈 글)."""

    if not images:
        return ""
    return f"""
QComboBox::down-arrow {{ image: url({images["down"]}); width: 11px; height: 11px; }}
QComboBox::down-arrow:disabled {{ image: url({images["down_off"]}); }}
QSpinBox::up-arrow {{ image: url({images["up"]}); width: 9px; height: 9px; }}
QSpinBox::up-arrow:disabled, QSpinBox::up-arrow:off {{ image: url({images["up_off"]}); }}
QSpinBox::down-arrow {{ image: url({images["down"]}); width: 9px; height: 9px; }}
QSpinBox::down-arrow:disabled, QSpinBox::down-arrow:off {{ image: url({images["down_off"]}); }}
QCheckBox::indicator:checked {{ image: url({images["check_on"]}); }}
QPushButton#chipButton::menu-indicator {{
    image: url({images["down"]}); subcontrol-origin: padding; subcontrol-position: right center;
    right: 7px; width: 9px; height: 9px;
}}
"""


def _vertical(*stops) -> str:
    """위에서 아래로 내려가는 QSS 그라데이션 - `stops` 는 색 여럿(고르게) 또는 `(자리, 색)`."""

    pairs = []
    for index, stop in enumerate(stops):
        if isinstance(stop, tuple):
            pairs.append(f"stop:{stop[0]} {stop[1]}")
        else:
            at = index / (len(stops) - 1) if len(stops) > 1 else 0
            pairs.append(f"stop:{at:g} {stop}")
    return "qlineargradient(x1:0, y1:0, x2:0, y2:1, " + ", ".join(pairs) + ")"


def _mix(color: str, other: str, amount: float) -> str:
    """두 색을 섞는다 - `amount` 만큼 `other` 쪽으로 (0 이면 그대로, 1 이면 `other`)."""

    first = [int(color[index:index + 2], 16) for index in (1, 3, 5)]
    second = [int(other[index:index + 2], 16) for index in (1, 3, 5)]
    mixed = [round(a + (b - a) * amount) for a, b in zip(first, second)]
    return "#" + "".join(f"{value:02x}" for value in mixed)


# 색을 입힌 단추 - (이름, 바탕 토큰, 테두리 토큰). `raised_colors` 가 올라온 면 색을 만든다.
RAISED_ROLES = (("open", "OPEN_BG", "OPEN_BORDER"), ("run", "RUN_BG", "RUN_BORDER"),
                ("danger", "DANGER_SOFT", "DANGER_BORDER"))


def raised_colors(tokens: dict) -> dict:
    """색을 입힌 단추의 올라온 면 색 - `{이름: (면 위, 면 아래, 위 테두리, 아래 테두리)}`.

    바탕·테두리 색을 위는 흰색 쪽, 아래는 검정 쪽으로 섞는다 - 색조는 그대로다. 어두운
    화면의 `EDGE_LIGHT`(남색) 쪽으로 섞었더니 빨간 '지우기' 위가 보랏빛이 됐다. 옅은 바탕(밝은
    화면)은 위를 많이 밝히고, 어두운 바탕은 조금 밝히고 아래를 더 가라앉힌다. 토큰에서만
    나오는 색이라 화면을 바꾸면 같이 바뀐다 (`palette_values` 도 이 색을 센다)."""

    if _luminance(tokens["BG"]) < 0.2:
        lift, sink, edge_lift, edge_sink = 0.07, 0.3, 0.15, 0.35
    else:
        lift, sink, edge_lift, edge_sink = 0.55, 0.05, 0.45, 0.18
    colors = {}
    for name, base_key, border_key in RAISED_ROLES:
        base, border = tokens[base_key], tokens[border_key]
        colors[name] = (_mix(base, "#ffffff", lift), _mix(base, "#000000", sink),
                        _mix(border, "#ffffff", edge_lift), _mix(border, "#000000", edge_sink))
    return colors


def _raised(base: str, colors) -> tuple:
    """`(면, 위 테두리, 아래 테두리)` - 주요 단추(`primary_face`)와 같은 세 자리 그라데이션."""

    face_top, face_bottom, edge_top, edge_bottom = colors
    return _vertical(face_top, (0.52, base), face_bottom), edge_top, edge_bottom


def _hue_rules() -> str:
    """구역 색으로 물든 카드 (`setProperty("hue", "scan")`) - 오른쪽 위에서 그 색이 옅게 번진다.
    등급 이름(`tier_alert` 등)으로도 물든다 (`hue_table`)."""

    rules = []
    for name, (_base, ink, _deep, soft) in hue_table().items():
        rules.append(
            f'QFrame#card[hue="{name}"], QFrame#tileLink[hue="{name}"] {{ background: '
            f"qradialgradient(cx:1, cy:0, radius:1.15, fx:1, fy:0, stop:0 {soft}, "
            f"stop:0.62 {SURFACE_RAISED}, stop:1 {SURFACE}); }}"
        )
        # 화면 머리의 '상세 스캔 ›' 처럼 구역 색 글자.
        rules.append(f'QPushButton#crumb[hue="{name}"] {{ color: {ink}; }}')
    return "\n".join(rules) + "\n"


def stylesheet(arrows: "dict | None" = None) -> str:
    """앱 전체에 적용할 QSS. `arrows` 는 `arrow_images()` (없으면 화살표 줄을 뺀다)."""

    stack = font_stack()
    card_face = _vertical(SURFACE_RAISED, SURFACE)
    raised_face = _vertical(RAISED_TOP, RAISED_BOTTOM)
    primary_face = _vertical(ACCENT_FILL_TOP, (0.52, ACCENT_FILL), ACCENT_FILL_BOTTOM)
    primary_hover = _vertical(ACCENT_FILL_TOP, (0.6, ACCENT_HOVER), ACCENT_FILL_BOTTOM)
    chunk_face = _vertical(ACCENT_FILL_TOP, ACCENT_FILL)
    sidebar_face = _vertical(SIDEBAR_TOP, SIDEBAR_BOTTOM)
    raised = raised_colors(DARK_TOKENS if _mode == DARK else LIGHT_TOKENS)
    open_face, open_top, open_bottom = _raised(OPEN_BG, raised["open"])
    run_face, run_top, run_bottom = _raised(RUN_BG, raised["run"])
    danger_face, danger_top, danger_bottom = _raised(DANGER_SOFT, raised["danger"])
    return _arrow_rules(arrows or {}) + _hue_rules() + f"""
/* ---------- 전역 ---------- */
/* 바탕은 창만 칠한다. 모든 위젯에 창 바탕을 주었더니 카드에 얹은 판 · 체크 칸 · 펼침 단추 · 스크롤바 자리마다 창 바탕색
   네모가 떴고(어두운 화면에서는 검은 네모), 그때마다 그 위젯에 '투명' 을 적어 마흔 곳이 넘었다 (2027-01 화면 점검). */
QWidget {{
    color: {TEXT};
    font-family: {stack};
    font-size: {FONT_BODY}px;
}}
QMainWindow, QDialog {{ background: {BG}; }}
QAbstractScrollArea::corner {{ background: transparent; border: none; }}

/* 알림·펼친 메뉴처럼 떠 있는 것 - 위 테두리를 밝게 (그림자는 `visuals.float_shadow`). */
QToolTip {{
    background: {TOOLTIP_BG};
    color: {TOOLTIP_TEXT};
    border: 1px solid {BORDER_STRONG};
    border-top-color: {EDGE_LIGHT};
    padding: 7px 10px;
    border-radius: 8px;
    font-size: {FONT_CAPTION}px;
}}

/* ---------- 메뉴 ---------- */
QMenuBar {{ background: {SURFACE}; border-bottom: 1px solid {BORDER}; padding: 3px 6px; }}
QMenuBar::item {{ padding: 6px 12px; border-radius: 8px; background: transparent; }}
QMenuBar::item:selected {{ background: {ACCENT_SOFT}; color: {ACCENT}; }}
/* 팝업 창은 네모다 - 테두리를 둥글리면 모서리 바깥이 창 바탕으로 남아 선 밖으로 삐져나와 보인다
   (2026-12-08 실기). 테두리는 네모, 줄만 둥글게. */
QMenu {{
    background: {SURFACE_RAISED}; border: 1px solid {BORDER_STRONG};
    border-radius: 0px; padding: 5px;
}}
QMenu::item {{ padding: 7px 24px 7px 12px; border-radius: 6px; background: transparent; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; color: {ACCENT}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 8px; }}

/* ---------- 달력 (계정관리 설정의 공휴일 고르기 - `holiday_picker`) ---------- */
/* 그냥 두면 날짜 칸이 검고 앞뒤 단추가 Qt 기본 초록 화살표다. 앞뒤 아이콘은 코드가 단다. */
QCalendarWidget QWidget#qt_calendar_navigationbar {{
    background: {SURFACE_SUNKEN}; border-bottom: 1px solid {BORDER};
}}
QCalendarWidget QToolButton {{
    color: {TEXT}; background: transparent; border: none; border-radius: 6px;
    padding: 4px 8px; font-weight: {WEIGHT_BOLD};
}}
QCalendarWidget QToolButton:hover {{ background: {ACCENT_SOFT}; color: {ACCENT}; }}
QCalendarWidget QToolButton::menu-indicator {{ image: none; width: 0px; }}
QCalendarWidget QAbstractItemView {{
    background: {SURFACE_RAISED}; color: {TEXT}; border: none; outline: 0;
    /* 커서(마지막 누른 날)는 칠하지 않는다 - 공휴일로 고른 날만 면이 있다 (넣었다 뺀 날이
       커서 색으로 남아 고른 것처럼 보였다). */
    selection-background-color: transparent; selection-color: {TEXT};
}}
QCalendarWidget QAbstractItemView:disabled {{ color: {TEXT_FAINT}; }}

/* ---------- 카드 ---------- */
/* 올라온 판 - 위가 조금 밝고, 위 테두리는 밝게 아래 테두리는 어둡게. */
QFrame#card, QFrame#hero, QFrame#tileLink {{
    background: {card_face};
    border: 1px solid {BORDER};
    border-top-color: {EDGE_LIGHT};
    border-bottom-color: {EDGE_DARK};
    border-radius: {RADIUS_CARD};
}}
/* 가라앉은 홈 - 막대·일정 띠·작은 상태 칸이 들어앉는 자리. */
QFrame#well {{
    background: {INPUT_BG};
    border: 1px solid {BORDER};
    border-top-color: {EDGE_DARK};
    border-bottom-color: {EDGE_LIGHT};
    border-radius: 12px;
}}

/* ---------- 타이포 ---------- */
QLabel#display {{ font-size: {FONT_DISPLAY}px; font-weight: {WEIGHT_HEAVY}; }}
QLabel#display[change="up"] {{ color: {CHANGE_UP}; }}
QLabel#display[change="down"] {{ color: {CHANGE_DOWN}; }}
QLabel#title {{ font-size: {FONT_TITLE}px; font-weight: {WEIGHT_HEAVY}; }}
QLabel#pageTitle {{ font-size: {FONT_PAGE_TITLE}px; font-weight: {WEIGHT_HEAVY}; }}
QLabel#sectionTitle {{ font-size: {FONT_SUBTITLE}px; font-weight: {WEIGHT_BOLD}; color: {TEXT}; }}
QLabel#muted {{ color: {TEXT_MUTED}; }}
QLabel#caption {{ color: {TEXT_MUTED}; font-size: {FONT_CAPTION}px; }}
QLabel#faint {{ color: {TEXT_FAINT}; font-size: {FONT_CAPTION}px; }}
QLabel#captionWarn {{ color: {DANGER}; font-size: {FONT_CAPTION}px; }}
QLabel#statLabel {{ color: {TEXT_MUTED}; font-size: {FONT_CAPTION}px; }}
QLabel#bandValue {{ font-size: 26px; font-weight: {WEIGHT_HEAVY}; }}
QLabel#statValue {{ font-size: {FONT_TITLE}px; font-weight: {WEIGHT_HEAVY}; }}
/* 살펴볼 것 목록: 카드 위에 얹히므로 자기 배경과 테두리를 갖지 않는다. */
QListWidget#findings {{ background: transparent; border: none; }}
QListWidget#findings::item {{ padding: 9px 4px; border-bottom: 1px solid {BORDER}; }}
QListWidget#findings::item:hover {{ background: {SURFACE_SUNKEN}; }}
/* 토스트 - 오른쪽 아래에 잠깐 (`shell.Toast`). 떠 있는 것이라 올라온 면. */
QFrame#toast {{
    background: {raised_face}; border: 1px solid {BORDER_STRONG};
    border-top-color: {EDGE_LIGHT}; border-bottom-color: {EDGE_DARK}; border-radius: 12px;
}}
QLabel#toastText {{ color: {TEXT}; font-weight: {WEIGHT_BOLD}; }}
QToolButton#toastClose {{ background: transparent; border: none; border-radius: 6px; padding: 3px; }}
QToolButton#toastClose:hover {{ background: {SURFACE_SUNKEN}; }}
/* 보고서 날짜 목록 - 등급 점과 날짜 (`reports_dialog.day_list`). */
QListWidget#dayList {{ background: transparent; border: none; }}
QListWidget#dayList::item {{ padding: 7px 6px; border-radius: 8px; color: {TEXT}; }}
QListWidget#dayList::item:hover {{ background: {SURFACE_SUNKEN}; }}
QListWidget#dayList::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}

/* ---------- 버튼 ---------- */
/* 올라온 단추 - 카드처럼 위가 밝다. 누르면 가라앉는다(테두리 밝고 어두운 쪽이 뒤바뀜). */
QPushButton {{
    background: {raised_face};
    color: {TEXT};
    border: 1px solid {BORDER_STRONG};
    border-top-color: {EDGE_LIGHT};
    border-bottom-color: {EDGE_DARK};
    border-radius: {RADIUS};
    padding: 8px 16px;
    font-weight: {WEIGHT_BOLD};
    min-height: 20px;
}}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{
    background: {BUTTON_PRESSED}; border-top-color: {EDGE_DARK}; border-bottom-color: {EDGE_LIGHT};
}}
QPushButton:disabled {{ color: {TEXT_FAINT}; background: {SURFACE_SUNKEN}; border-color: {BORDER}; }}

/* 주요 동작 하나만 채운 버튼으로 둔다 - 전부 강조하면 아무것도 강조되지 않는다.
   구역 색과 상관없이 늘 파랑이다. */
QPushButton#primary {{
    background: {primary_face};
    color: {ON_ACCENT};
    border: 1px solid {ACCENT_FILL};
    border-top-color: {ACCENT_EDGE};
    border-bottom-color: {ACCENT_FILL_BOTTOM};
}}
QPushButton#primary:hover {{ background: {primary_hover}; border-color: {ACCENT_HOVER}; border-top-color: {ACCENT_EDGE}; }}
QPushButton#primary:pressed {{ background: {ACCENT_PRESSED}; border-color: {ACCENT_PRESSED}; }}
QPushButton#primary:disabled {{
    background: {PRIMARY_DISABLED}; border-color: {PRIMARY_DISABLED}; color: {PRIMARY_DISABLED_TEXT};
}}

/* 무엇을 하는 단추인지 (`role` 속성) - 창을 연다 / 서버에 일을 시킨다 / 닫는다.
   색을 입힌 단추도 올라온 면이다 (주요 단추처럼 위가 밝고, 누르면 가라앉는다) - 한 색 납작한
   면이라 새로고침 옆에서 종이처럼 보였다. */
QPushButton[role="open"] {{
    background: {open_face}; color: {OPEN_TEXT}; border-color: {OPEN_BORDER};
    border-top-color: {open_top}; border-bottom-color: {open_bottom};
}}
QPushButton[role="open"]:hover {{ border-color: {OPEN_TEXT}; }}
QPushButton[role="open"]:pressed {{
    background: {OPEN_BG}; border-top-color: {open_bottom}; border-bottom-color: {open_top};
}}
QPushButton[role="run"] {{
    background: {run_face}; color: {RUN_TEXT}; border-color: {RUN_BORDER};
    border-top-color: {run_top}; border-bottom-color: {run_bottom};
}}
QPushButton[role="run"]:hover {{ border-color: {RUN_TEXT}; }}
QPushButton[role="run"]:pressed {{
    background: {RUN_BG}; border-top-color: {run_bottom}; border-bottom-color: {run_top};
}}
QPushButton[role="quiet"] {{
    background: transparent; color: {TEXT_MUTED}; border-color: {BORDER}; font-weight: normal;
}}
QPushButton[role="quiet"]:hover {{ color: {TEXT}; background: {SURFACE_SUNKEN}; border-color: {BORDER_STRONG}; }}
QPushButton[role]:disabled {{ color: {TEXT_FAINT}; background: {SURFACE_SUNKEN}; border-color: {BORDER}; }}

/* 되돌리기 어려운 동작은 색으로 구분한다 */
QPushButton#danger {{
    color: {DANGER}; background: {danger_face}; border-color: {DANGER_BORDER};
    border-top-color: {danger_top}; border-bottom-color: {danger_bottom};
}}
QPushButton#danger:hover {{ border-color: {DANGER}; }}
QPushButton#danger:pressed {{
    background: {DANGER_SOFT}; border-top-color: {danger_bottom}; border-bottom-color: {danger_top};
}}
QPushButton#danger:disabled {{ color: {TEXT_FAINT}; border-color: {BORDER}; background: {SURFACE_SUNKEN}; }}

/* ---------- 입력 ---------- */
/* 써 넣는 칸은 가라앉은 면 - 위 테두리가 어둡고 아래가 밝다. */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {{
    background: {INPUT_BG};
    border: 1px solid {BORDER_STRONG};
    border-top-color: {EDGE_DARK};
    border-radius: {RADIUS};
    padding: 8px 12px;
    selection-background-color: {ACCENT_FILL};
    selection-color: {ON_ACCENT};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QComboBox:focus {{
    border: 1px solid {ACCENT};
}}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
    background: {SURFACE_SUNKEN}; color: {TEXT_FAINT};
}}
/* 고칠 수 있는 칸은 올리면 테두리가 살아난다 - 보기만 하는 칸은 눌린 면에 옅은 테두리 */
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover {{ border-color: {ACCENT}; }}
QLineEdit[readOnly="true"], QPlainTextEdit[readOnly="true"], QTextEdit[readOnly="true"] {{
    background: {SURFACE_SUNKEN}; border: 1px solid {BORDER}; color: {TEXT};
}}
QLineEdit[readOnly="true"]:hover, QPlainTextEdit[readOnly="true"]:hover,
QTextEdit[readOnly="true"]:hover {{ border-color: {BORDER}; }}
/* 고르는 칸(콤보)은 올라온 단추 모양 - 써 넣는 칸이 아니라 정해진 것 중 하나다.
   `combobox-popup: 0` - 목록을 칸 바로 아래에 줄 목록으로 연다. Fusion 의 기본(메뉴처럼 칸 위에 겹쳐
   여는 것)은 줄을 메뉴 항목으로 그려 테두리 없는 흰 단추 더미처럼 보였고, 줄 수 제한도 안 들었다. */
QComboBox {{
    font-weight: {WEIGHT_BOLD}; background: {raised_face};
    border-top-color: {EDGE_LIGHT}; border-bottom-color: {EDGE_DARK};
    combobox-popup: 0;
}}
/* 펼침 칸 - 화살표(`_arrow_rules`)와 옅은 칸막이로 '누르면 목록이 열린다' 를 보인다 */
QComboBox {{ padding-right: 34px; }}
QComboBox:hover, QSpinBox:hover {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 28px; border: none; border-left: 1px solid {BORDER};
}}
/* 펼친 목록 - 네모난 테두리 하나, 줄은 칸막이 없이 고른 줄 · 올린 줄만 칠한다 (줄 칠하기는
   `_install_combo_rows` 가 붙이는 QStyledItemDelegate 가 있어야 듣는다). */
QComboBox QAbstractItemView {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER_STRONG};
    border-radius: 0px;
    padding: 4px;
    font-weight: normal;
    selection-background-color: {ACCENT_SOFT};
    selection-color: {ACCENT};
    outline: none;
}}
QComboBox QAbstractItemView::item {{
    min-height: 26px; padding: 3px 10px; border: none; border-radius: 5px;
    color: {TEXT}; background: transparent; font-weight: normal;
}}
QComboBox QAbstractItemView::item:hover {{ background: {SURFACE_SUNKEN}; color: {TEXT}; }}
QComboBox QAbstractItemView::item:selected {{
    background: {ACCENT_SOFT}; color: {ACCENT}; font-weight: {WEIGHT_BOLD};
}}
QSpinBox {{ padding-right: 28px; }}
QSpinBox::up-button, QSpinBox::down-button {{
    width: 24px; border: none; border-left: 1px solid {BORDER}; background: transparent;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {SURFACE_SUNKEN}; }}

/* ---------- 표 ---------- */
QTableWidget, QTreeWidget, QListWidget {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-top-color: {EDGE_DARK};
    border-radius: {RADIUS_CARD};
    outline: none;
}}
QTableWidget::item, QListWidget::item {{ padding: 9px 8px; border: none; }}
/* 나무 표 - 좌우 여백은 표와 같다 (`widgets.CellDelegate.PAD`), 세로는 겹겹이 펼쳐 보는 표라 조금 낮게 */
QTreeWidget::item {{ padding: 6px 8px; border: none; }}
/* 줄마다 아주 옅은 가로선 - 세로 격자는 없다 (`widgets.read_only_table(row_lines=True)`, 2026-12-21).
 * 넓은 표에서 눈이 줄을 잃지 않게. 마우스가 올라간 줄 전체 강조는 `widgets.RowHover`. */
QTableWidget[rowLines="true"]::item {{ border-bottom: 1px solid {BORDER}; }}
/* 마우스가 올라간 줄 끝의 작은 단추 묶음 (`path_actions.RowActions`) - 줄 위에 떠 있는 띠 */
QFrame#rowActions {{ background: {SURFACE}; border: 1px solid {BORDER_STRONG}; border-radius: 8px; }}
QFrame#rowActions QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 3px; }}
QFrame#rowActions QToolButton:hover {{ background: {ACCENT_SOFT}; }}
/* 칸에 위젯을 넣는 표는 세로 패딩을 뺀다.
 *
 * `::item` 의 패딩은 글자만 밀어 넣는 것이 아니라 **칸 위젯의 기하까지** 밀어
 * 넣는다. 9px 짜리 위아래 패딩이면 41px 칸에 위젯이 23px 만 남고, 콤보는 자기
 * 안쪽 여백에 밀려 글자가 몇 픽셀만 보인다. 행 높이를 아무리 올려도 패딩이
 * 같은 비율로 먹으므로 해결되지 않는다 - 빼는 것이 답이다.
 *
 * 가로 패딩은 남긴다. 글자 칸이 격자에 딱 붙는 것을 막아 준다.
 * 글자는 어차피 세로 가운데 정렬이라 세로 패딩이 없어도 자리가 같다. */
QTableWidget#{TABLE_WITH_WIDGETS}::item {{ padding: 0px {CELL_WIDGET_PAD}px; }}
QTableWidget::item:selected, QTreeWidget::item:selected, QListWidget::item:selected {{
    background: {ACCENT_SOFT};
    color: {TEXT};
}}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: {SURFACE_SUNKEN};
    color: {TEXT_MUTED};
    padding: 11px 8px;
    border: none;
    border-bottom: 1px solid {EDGE_DARK};
    font-size: {FONT_CAPTION}px;
    font-weight: {WEIGHT_BOLD};
}}
QTableCornerButton::section {{ background: {SURFACE_SUNKEN}; border: none; }}

/* ---------- 탭 ---------- */
/* 선택된 탭만 카드처럼 띄우고 나머지는 배경에 눕힌다. */
QTabWidget::pane {{
    border: none;
    background: {BG};
    top: -1px;
}}
QTabBar {{ background: transparent; }}
QTabBar::tab {{
    background: transparent;
    color: {TEXT_MUTED};
    border: none;
    padding: 10px 20px;
    margin-right: 2px;
    font-weight: {WEIGHT_BOLD};
    border-top-left-radius: {RADIUS};
    border-top-right-radius: {RADIUS};
}}
QTabBar::tab:selected {{ background: {BG}; color: {ACCENT}; }}
QTabBar::tab:hover:!selected {{ color: {TEXT}; }}

/* 카드 안의 하위 탭. 바깥 탭처럼 면을 띄우면 카드 위에 덩어리가 하나 더
   생겨 어수선하다 - 밑줄 하나로 지금 어디인지만 알린다. */
QTabBar#subTabs::tab {{
    background: transparent;
    color: {TEXT_MUTED};
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0px;
    padding: 8px 14px;
    margin-right: 6px;
}}
QTabBar#subTabs::tab:selected {{
    background: transparent;
    color: {ACCENT};
    border-bottom: 2px solid {ACCENT};
}}
QTabBar#subTabs::tab:hover:!selected {{ color: {TEXT}; }}
QFrame#subTabsRule {{ background: {BORDER}; border: none; }}

/* ---------- 머리줄 (홈·상세 스캔 이동) ---------- */
QFrame#nav {{ background: {INPUT_BG}; border: 1px solid {BORDER}; border-top-color: {EDGE_DARK}; border-radius: 12px; }}
QPushButton#navButton {{
    background: transparent; border: 1px solid transparent; border-radius: 9px;
    padding: 7px 18px; color: {TEXT_MUTED}; min-height: 18px;
}}
QPushButton#navButton:checked {{
    background: {raised_face}; color: {TEXT};
    border-color: {BORDER_STRONG}; border-top-color: {EDGE_LIGHT}; border-bottom-color: {EDGE_DARK};
}}
QPushButton#navButton:hover:!checked {{ color: {TEXT}; background: transparent; }}
QToolButton#tools {{
    background: {raised_face}; border: 1px solid {BORDER_STRONG};
    border-top-color: {EDGE_LIGHT}; border-bottom-color: {EDGE_DARK}; border-radius: {RADIUS};
    padding: 8px 14px; font-weight: {WEIGHT_BOLD};
}}
QToolButton#tools:hover {{ border-color: {ACCENT}; }}
QToolButton#tools::menu-indicator {{ subcontrol-position: right center; right: 6px; }}
/* 홈 타일 - 눌러서 상세 스캔으로 가는 타일은 손 모양과 테두리로 알린다. */
QFrame#tileLink:hover {{ border-color: {ACCENT}; }}

/* ---------- 펼침 버튼 ---------- */
/* 접힌 설정을 여는 버튼. 일반 버튼처럼 보이면 "눌러야 하는 것"으로 읽히므로,
   테두리 없이 제목처럼 두고 화살표로만 상태를 알린다. */
QToolButton#disclosure {{
    border: none;
    background: transparent;
    padding: 6px 2px;
    font-size: {FONT_SUBTITLE}px;
    font-weight: {WEIGHT_BOLD};
    color: {TEXT};
}}
QToolButton#disclosure:hover {{ color: {ACCENT}; }}
/* 상태 카드의 '자세히' - 옆 단추들과 높이가 같고 더 조용하다 */
QToolButton#statusToggle {{
    border: none; border-radius: 8px; padding: 7px 8px; color: {TEXT_MUTED}; font-weight: {WEIGHT_BOLD};
}}
QToolButton#statusToggle:hover {{ background: {ACCENT_SOFT}; color: {ACCENT}; }}

/* ---------- 진행 막대 ---------- */
/* 가라앉은 홈에 밝게 차오르는 막대. 얇게 둬서 "일하는 중"만 알린다. */
QProgressBar {{
    background: {INPUT_BG};
    border: 1px solid {BORDER};
    border-top-color: {EDGE_DARK};
    border-radius: 3px;
}}
QProgressBar::chunk {{ background: {chunk_face}; border-radius: 3px; }}

/* ---------- 스크롤바 ---------- */
/* 기본 스크롤바가 가장 '초보 티' 나는 부분이라 손본다 */
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 3px; }}
QScrollBar::handle:vertical {{ background: {BORDER_STRONG}; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {TEXT_FAINT}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 3px; }}
QScrollBar::handle:horizontal {{ background: {BORDER_STRONG}; border-radius: 5px; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: {TEXT_FAINT}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ---------- 기타 ---------- */
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 17px; height: 17px; }}
/* 체크 칸 - 테두리가 바탕에 묻히면(어두운 화면) 칸이 있는 줄도 모른다 */
QCheckBox::indicator {{
    border: 2px solid {BORDER_STRONG}; border-radius: 4px; background: {INPUT_BG};
}}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT_FILL}; border-color: {ACCENT_FILL}; }}
QCheckBox::indicator:disabled {{ background: {SURFACE_SUNKEN}; border-color: {BORDER}; }}
QStatusBar {{ background: {SIDEBAR_BOTTOM}; border-top: 1px solid {SIDEBAR_EDGE}; color: {TEXT_MUTED}; }}
QStatusBar::item {{ border: none; }}
QFrame#divider {{ background: {BORDER}; border: none; max-height: 1px; min-height: 1px; }}

/* ---------- 옆 메뉴와 화면 머리 (`shell`) ---------- */
QFrame#sidebar {{
    background: {sidebar_face};
    border: none; border-right: 1px solid {SIDEBAR_EDGE};
}}
QFrame#scanArea {{ background: transparent; border: none; }}
QLabel#navGroup {{ color: {TEXT_FAINT}; font-size: {FONT_CAPTION}px; font-weight: {WEIGHT_BOLD}; }}
QLabel#brandName {{ color: {TEXT}; font-size: {FONT_SUBTITLE}px; font-weight: {WEIGHT_HEAVY}; }}
QLabel#navStatusTitle {{ color: {TEXT}; font-size: {FONT_CAPTION + 1}px; font-weight: {WEIGHT_BOLD}; }}
QPushButton#crumb {{
    background: transparent; border: none; padding: 0px; min-height: 0px;
    color: {ACCENT}; font-size: {FONT_CAPTION + 1}px; font-weight: {WEIGHT_BOLD}; text-align: left;
}}
QPushButton#crumb:hover {{ color: {TEXT}; }}
QToolButton#footButton {{
    background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px;
}}
QToolButton#footButton:hover {{ border-color: {BORDER_STRONG}; }}
QToolButton#footButton::menu-indicator {{ image: none; width: 0px; }}
QFrame#segmented {{
    background: {INPUT_BG}; border: 1px solid {BORDER}; border-top-color: {EDGE_DARK};
    border-radius: 10px;
}}
QPushButton#segment {{
    background: transparent; border: 1px solid transparent; border-radius: 8px;
    padding: 4px 10px; min-height: 0px; color: {TEXT_MUTED};
    font-size: {FONT_CAPTION + 1}px; font-weight: {WEIGHT_BOLD};
}}
QPushButton#segment:hover:!checked {{ color: {TEXT}; }}
QPushButton#segment:disabled {{ color: {TEXT_FAINT}; }}
QPushButton#segment:checked {{
    background: {raised_face}; color: {TEXT};
    border-color: {BORDER_STRONG}; border-top-color: {EDGE_LIGHT}; border-bottom-color: {EDGE_DARK};
}}
/* 계정관리 - 표 칸의 알약 단추 (성격 · 연결 백업, 누르면 고르는 메뉴 - `account_dialog.ChipButton`).
   흰 콤보 상자가 칸마다 서 있던 것 (점검 13). 성격 색은 단추 역할 색을 빌린다 - 프로젝트 파랑,
   데이터 백업 청록, 미지정은 점선. */
QPushButton#chipButton {{
    margin: 3px 0;   /* 줄마다 위아래로 떨어지게 - 칸을 꽉 채워 서로 붙어 있었다 */
    background: {SURFACE_SUNKEN}; color: {TEXT_MUTED}; border: 1px dashed {BORDER_STRONG};
    border-radius: 11px; padding: 3px 22px 3px 10px; min-height: 0px;
    font-size: {FONT_CAPTION + 1}px; font-weight: {WEIGHT_BOLD};
}}
QPushButton#chipButton[tone="project"] {{ background: {OPEN_BG}; color: {OPEN_TEXT}; border: 1px solid {OPEN_BORDER}; }}
QPushButton#chipButton[tone="backup"] {{ background: {RUN_BG}; color: {RUN_TEXT}; border: 1px solid {RUN_BORDER}; }}
QPushButton#chipButton[tone="plain"] {{ background: {SURFACE_SUNKEN}; color: {TEXT}; border: 1px solid {BORDER_STRONG}; }}
/* 요약의 '못 읽은 곳' - 알릴 것은 노랑, 작은 자리뿐이면 흐린 '참고' (2026-12-21). */
QPushButton#chipButton[tone="warn"] {{ background: {CHIPS["tier_warn"][0]}; color: {CHIPS["tier_warn"][1]}; border: 1px solid {BORDER_STRONG}; }}
QPushButton#chipButton[tone="quiet"] {{ background: transparent; color: {TEXT_FAINT}; border: 1px dashed {BORDER}; }}
QPushButton#chipButton[flat="true"] {{ padding-right: 10px; }}
QPushButton#chipButton:hover {{ border-color: {ACCENT}; }}
QPushButton#chipButton:disabled {{
    background: transparent; color: {TEXT_FAINT}; border: 1px solid transparent; padding-right: 10px;
}}
/* 행 끝 ⋯ - 성격 바꾸기 · 연결 백업 · 목록에서 빼기 (점검 4). */
QToolButton#rowMenu {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px; }}
QToolButton#rowMenu:hover {{ background: {raised_face}; border-color: {BORDER_STRONG}; }}
QFrame#addRow {{ background: transparent; border: 1px dashed {BORDER_STRONG}; border-radius: 12px; }}
QLabel#addRowTitle {{ color: {TEXT}; font-weight: {WEIGHT_BOLD}; }}
/* 창 아래에 붙은 저장 줄 - 바뀐 설정 수 (점검 6). */
QFrame#saveBar {{ background: {SURFACE}; border: none; border-top: 1px solid {BORDER_STRONG}; }}
QLabel#changesLabel {{ color: {TEXT_MUTED}; font-weight: {WEIGHT_BOLD}; }}
QLabel#changesLabel[changed="true"] {{ color: {ACCENT}; }}
/* 현황 범례 알약 - 막대 색 견본과 '끝남 4' (`overview_page.LegendChip`). */
QFrame#legendChip {{ background: {SURFACE_SUNKEN}; border: 1px solid {BORDER}; border-radius: 11px; }}
/* 화면 머리의 df 칩 - 가라앉은 알약 안에 빛나는 점과 시각 (`shell.DfChip`). */
QFrame#dfChip {{
    background: {INPUT_BG}; border: 1px solid {BORDER}; border-top-color: {EDGE_DARK};
    border-bottom-color: {EDGE_LIGHT}; border-radius: 17px;
}}
QLabel#dfText {{ color: {TEXT}; font-size: {FONT_CAPTION + 1}px; }}

/* 스플리터 손잡이는 끌 수 있다는 것만 알리면 된다 - 선을 그으면 카드 사이에
   경계가 하나 더 생겨 지저분해진다. */
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: {BORDER}; border-radius: 2px; }}
"""


def qpalette():
    """Qt 팔레트 - QSS 가 닿지 않는 곳(체크 상자 안, 메시지 상자, 비활성 글자)도
    같은 색을 쓰게 한다. 없으면 어두운 화면에서 체크 상자만 흰 네모로 뜬다."""

    from ..qt.QtGui import QColor, QPalette

    palette = QPalette()
    roles = {
        QPalette.Window: BG, QPalette.WindowText: TEXT,
        QPalette.Base: SURFACE, QPalette.AlternateBase: SURFACE_SUNKEN,
        QPalette.Text: TEXT, QPalette.Button: SURFACE, QPalette.ButtonText: TEXT,
        QPalette.BrightText: DANGER, QPalette.Highlight: ACCENT_FILL,
        QPalette.HighlightedText: ON_ACCENT, QPalette.Link: ACCENT,
        QPalette.ToolTipBase: TOOLTIP_BG, QPalette.ToolTipText: TOOLTIP_TEXT,
        QPalette.Light: SURFACE, QPalette.Midlight: BORDER, QPalette.Mid: BORDER_STRONG,
        QPalette.Dark: BORDER_STRONG, QPalette.Shadow: BORDER_STRONG,
    }
    placeholder = getattr(QPalette, "PlaceholderText", None)  # Qt 5.12+
    if placeholder is not None:
        roles[placeholder] = TEXT_FAINT
    for role, value in roles.items():
        palette.setColor(role, QColor(value))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(TEXT_FAINT))
    return palette


def restyle(app) -> None:
    """지금 화면 색으로 앱 팔레트와 QSS 를 다시 입힌다.

    비웠다가 입힌다 - 입힌 채 갈아 끼우면 색과 글꼴이 바뀌었다는 알림이 겹겹의 자식에게 되풀이해 내려가, 밝게 ·
    어둡게를 누를 때 창이 두 배 반 오래 멈췄다. 두 길의 그림은 같다."""

    app.setStyleSheet("")
    app.setPalette(qpalette())
    app.setStyleSheet(stylesheet(arrow_images()))


# -- 고른 화면을 남기는 곳 - 이 PC 사용자의 env 파일 ---------------------------------
#
# `~/.storage_manager_vwp/env` (데이터 폴더 위치를 적어 두는 `data_dir` 와 같은 폴더) 에
# `이름=값` 줄로. 사람이 열어 읽고 고칠 수 있고, 다른 줄과 주석은 건드리지 않는다.
THEME_ENV = "STORAGE_MANAGER_THEME"


def env_file(home: Optional[Path] = None) -> Path:
    from .. import paths

    return paths.pointer_dir(home) / "env"


def _env_line(line: str):
    """`이름=값` 줄이면 (이름, 값), 아니면 None. `export ` 와 값을 감싼 따옴표는 벗긴다."""

    text = line.strip()
    if not text or text.startswith("#") or "=" not in text:
        return None
    if text.startswith("export "):
        text = text[len("export "):].lstrip()
    name, _, value = text.partition("=")
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return name.strip(), value


def read_env(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        pair = _env_line(line)
        if pair is not None:
            values[pair[0]] = pair[1]
    return values


def write_env(path: Path, name: str, value: str) -> None:
    """`name` 의 값만 바꾼다 - 다른 줄과 주석은 그대로, 같은 이름이 여럿이면 한 줄로.

    옆에 다 쓴 뒤 바꿔 끼운다 - 쓰다 끊겨도 반쪽 파일이 남지 않는다."""

    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out = []
    written = False
    for line in lines:
        pair = _env_line(line)
        if pair is not None and pair[0] == name:
            if not written:
                out.append(f"{name}={value}")
                written = True
            continue
        out.append(line)
    if not written:
        if not out:
            out.append("# storage_manager_vwp - 이 PC 사용자의 설정 (창에서 고르면 고쳐 쓴다)")
        out.append(f"{name}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def env_override(environ: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """환경변수 `STORAGE_MANAGER_THEME` 이 화면 이름이면 그것 (env 파일보다 먼저)."""

    environ = os.environ if environ is None else environ
    value = (environ.get(THEME_ENV) or "").strip().lower()
    return value if value in MODES else None


def _legacy_mode() -> Optional[str]:
    """예전 판이 남긴 것 (`QSettings`, 리눅스면 `~/.config/smvwp/`). 읽기만 한다."""

    try:
        from ..qt.QtCore import QSettings

        value = QSettings(QSettings.IniFormat, QSettings.UserScope, "smvwp",
                          "storage_manager_vwp").value("theme", "")
    except Exception:  # noqa: BLE001 - 표시 설정일 뿐
        return None
    return value if value in MODES else None


def saved_mode(environ: Optional[Mapping[str, str]] = None, home: Optional[Path] = None) -> str:
    """이 PC 사용자가 고른 화면 - 환경변수, env 파일, 예전 판의 설정 순. 고른 적이 없거나
    못 읽으면 어두운 화면 (2026-12 개편의 기본). 못 읽어도 창은 떠야 한다."""

    chosen = env_override(environ)
    if chosen:
        return chosen
    try:
        value = read_env(env_file(home)).get(THEME_ENV, "").strip().lower()
    except (OSError, UnicodeError):
        value = ""
    if value in MODES:
        return value
    return _legacy_mode() or DEFAULT_MODE


def save_mode(name: str, home: Optional[Path] = None) -> None:
    """고른 화면을 env 파일에 남긴다. 못 남겨도 이번 창은 그대로 바뀐다."""

    try:
        write_env(env_file(home), THEME_ENV, name)
    except (OSError, UnicodeError):
        pass


def combo_rows(combo) -> None:
    """콤보의 목록 줄을 QSS(`QComboBox QAbstractItemView::item`)로 칠하게 한다.

    콤보의 기본 줄 그리개(QItemDelegate 계열)는 QSS 의 `::item` 을 안 본다 - 고른 줄 · 올린 줄
    색과 줄 높이가 안 들어 목록이 맨 글자 더미로 보였다. QStyledItemDelegate 로 바꾼다 (한 번만,
    콤보가 처음 다듬어질 때 - `_install_hand_cursor` 의 거르개가 부른다)."""

    from ..qt.QtWidgets import QStyledItemDelegate

    if getattr(combo, "_smvwp_rows", False):
        return
    combo._smvwp_rows = True
    if not isinstance(combo.itemDelegate(), QStyledItemDelegate):
        combo.setItemDelegate(QStyledItemDelegate(combo))


def _install_hand_cursor(app) -> None:
    """누를 수 있는 것(단추·콤보·탭·체크) 위에서는 손 모양 커서 - 누를 수 있다는 신호.

    QSS 에는 커서가 없다. 위젯이 처음 다듬어질 때(Polish) 한 번 붙인다. 이미 커서를
    정한 위젯(`setCursor`)은 건드리지 않는다."""

    from ..qt.QtCore import QEvent, QObject, Qt
    from ..qt.QtWidgets import QAbstractButton, QComboBox, QTabBar

    if getattr(app, "_smvwp_hand_cursor", None) is not None:
        return

    class _HandCursor(QObject):
        def eventFilter(self, watched, event):  # noqa: N802 - Qt 규약
            if event.type() == QEvent.Polish:
                if (isinstance(watched, (QAbstractButton, QComboBox, QTabBar))
                        and not watched.testAttribute(Qt.WA_SetCursor)):
                    watched.setCursor(Qt.PointingHandCursor)
                if isinstance(watched, QComboBox):
                    combo_rows(watched)
            return False

    import atexit

    hand = _HandCursor(app)
    app.installEventFilter(hand)
    app._smvwp_hand_cursor = hand

    def _remove() -> None:
        # 파이썬이 내려갈 때 앱이 지워지면서 보내는 이벤트가 이미 치워진 파이썬 거르개에 닿아
        # 프로세스가 죽었다 (시험 전체를 돈 뒤 Segmentation fault). 내려가기 전에 뗀다.
        try:
            app.removeEventFilter(hand)
        except RuntimeError:  # 앱이 먼저 지워졌다
            pass

    atexit.register(_remove)
    app.aboutToQuit.connect(_remove)


def apply(app, name: str = LIGHT) -> None:
    """`QApplication`에 폰트와 테마를 적용한다.

    Fusion 스타일을 먼저 지정한다 - 플랫폼 기본 스타일은 QSS를 부분적으로만
    받아들여 장비마다 다르게 보이는데, Fusion은 어디서나 같게 그려진다.
    반입 대상이 여러 장비라 이 일관성이 중요하다."""

    from ..qt.QtGui import QFont

    use(name)
    # 바탕은 한 번만 - `setStyle` 은 떠 있는 모든 위젯을 처음부터 다시 다듬는다. 색만 바꿀 때는 `restyle`.
    if app.property("smvwpStyle") != "fusion":
        app.setStyle("Fusion")
        app.setProperty("smvwpStyle", "fusion")
    load_fonts()
    # QSS의 font-family만으로도 대부분 먹지만, 기본 폰트를 함께 지정해야
    # QSS가 닿지 않는 곳(네이티브 파일 대화상자 등)까지 일관되게 보인다.
    # 스케일 값은 QSS와 같은 px 기준이므로 setPixelSize를 쓴다 (setPointSize를
    # 쓰면 같은 숫자가 훨씬 큰 글자가 되어 QSS와 어긋난다).
    base_font = QFont(FONT_FAMILY)
    base_font.setPixelSize(FONT_BODY)
    app.setFont(base_font)
    _install_hand_cursor(app)
    restyle(app)
