"""상세 스캔 쪽들의 이름을 한곳에 모은 것 - 쪽 하나가 파일 하나다 (2027-01-02 에 2,874줄을 나눴다).

| 파일 | 쪽 |
|---|---|
| `page_parts.py` | 쪽들이 같이 쓰는 것 (쪽 번호 · 틀 · 칸 · 못 읽은 곳 알약) |
| `summary_page.py` | 요약 |
| `accounts_page.py` | 계정별 |
| `growth_page.py` | 용량 변화 |
| `files_page.py` | 큰 파일 · 큰 폴더 |
| `runs_page.py` | run 폴더별, run 안 보기 |
| `owners_page.py` | 사람별 표 |
| `overview_page.py` · `recent_page.py` · `guide_page.py` · `people_page.py` · `verify_page.py` · `unread_page.py` | 나머지 쪽 |

**쪽은 그리기만 한다** - 무엇을 그릴지(스냅샷, 고른 계정)는 탭(`scan_tab`)이 넘겨 주고, 사람이 고른 것은 신호로
알린다. 쪽은 다른 쪽도, 탭의 계정 고르기도 모른다. 여기에는 이름만 있다 - 새 코드는 그 쪽의 파일에서 바로 들여온다."""

from __future__ import annotations
from .page_parts import (  # noqa: F401
    FINDING_ACCOUNT_ROLE, FINDING_CHIPS, FINDING_TABS, FINDING_TAB_ROLE, RUN_LOOKS, STACK_PARTS,
    TAB_ACCOUNTS, TAB_DIRS, TAB_GROWTH, TAB_GUIDE, TAB_KEYS, TAB_LARGE, TAB_OVERVIEW, TAB_OWNERS, TAB_RECENT,
    TAB_RUNS, TAB_SUMMARY, TAB_UNREAD, TAB_VERIFY, entry_for, fit_table, format_duration, missing_chips,
    missing_text, page_box, page_caption, page_table, partial_parts, removed_chip, removed_item, root_note,
    root_path_item, scan_failure_text, share_size_item, stack_parts, status_text,
)
from .growth_page import (  # noqa: F401
    GROWTH_COLUMN_KEYS, GROWTH_DELTA, GROWTH_FOCUS, GROWTH_OWNER, GROWTH_PATH, GROWTH_SIZE, GROWTH_TREND, GrowthPage,
    growth_change, growth_delta_item, growth_focus_item, growth_totals, trend_item,
)
from .summary_page import SummaryPage  # noqa: F401
from .accounts_page import (  # noqa: F401
    ACCOUNT_HUES, AccountsPage, KIND_CHIPS, SCAN_ACCOUNT_COLUMN_KEYS, SCAN_ACCT_ETA, SCAN_ACCT_KIND, SCAN_ACCT_LAST,
    SCAN_ACCT_MEASURED, SCAN_ACCT_NAME, SCAN_ACCT_NOTE, SCAN_ACCT_PENDING, SCAN_ACCT_PROGRESS,
)
from .files_page import (  # noqa: F401
    DIR_AGE, DIR_AVG, DIR_CHANGE, DIR_COLUMN_KEYS, DIR_FILES, DIR_OWNER, DIR_PATH, DIR_SHARE, DIR_SIZE, LARGE_AGE,
    LARGE_CHANGE, LARGE_COLUMN_KEYS, LARGE_GROUP_KEYS, LARGE_MODES, LARGE_OWNER, LARGE_PATH, LARGE_ROWS_SHOWN,
    LARGE_SHARE, LARGE_SIZE, MANY_FILES, LargeDirsPage, LargeFilesPage, large_file_reasons, large_files_legend,
    mark_large_file_row,
)
from .runs_page import (  # noqa: F401
    BACKUP_CHIPS, FIT_RUN_COLUMNS, INSIDE_COLUMN_KEYS, INSIDE_DIALOG_SIZE, IN_COLD, IN_FILES, IN_FOLDER, IN_SHARE,
    IN_SIZE, IN_TOUCHED, RUN_ACCOUNT, RUN_BACKUP, RUN_CHANGE, RUN_COLD, RUN_COLUMN_KEYS, RUN_FILES,
    RUN_NAME, RUN_OWNER, RUN_SIZE, RUN_TOUCHED, RunInsideDialog, RunInsidePanel, RunsPage, SHARE_LEVEL_ROLE,
    backup_detail,
)
from .owners_page import OWNER_COLUMN_KEYS, OWNER_DELTA, OWNER_FILES, OWNER_NAME, OWNER_SIZE, OwnersPage  # noqa: F401
