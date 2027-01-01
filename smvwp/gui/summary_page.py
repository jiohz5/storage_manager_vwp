"""상세 스캔 > 요약 - 카드 넷, 지난밤 띠, 살펴볼 것, 가장 많이 바뀐 폴더.

쪽은 그리기만 한다: 무엇을 그릴지는 탭(`scan_tab`)이 넘겨 주고, 고른 것은 `finding_chosen(계정id, 탭)` 으로 알린다."""

from __future__ import annotations

from ..qt.QtCore import Qt, pyqtSignal
from ..qt.QtGui import QColor
from ..qt.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import formatting, i18n, night_story, scan_digest, scan_headline, tiers
from .. import path_fit, read_speed, run_history, unread
from . import overview_widgets, theme, visuals, widgets
from .page_parts import (
    FINDING_ACCOUNT_ROLE, FINDING_CHIPS, FINDING_TABS, FINDING_TAB_ROLE, RUN_LOOKS, TAB_GROWTH, TAB_OVERVIEW,
    missing_text, page_box,
)


class SummaryPage(QWidget):
    """카드 넷과 살펴볼 것, 계정별 증감.

    표를 읽고 스스로 요약을 만들라고 하면 대부분 안 읽는다. 아침에 사람이
    실제로 묻는 넷을 카드 하나씩으로 세운다: 잘 돌았나, 얼마나 늘었나, 어느
    계정이, 손댈 것이 있나. 근거는 다른 탭에 그대로 있다.

    2026-12-05: 카드가 글자뿐이었고 살펴볼 것은 같은 회색 문장이 줄줄이였다 ("밋밋함").
    카드마다 아이콘 칸과 상태를 따르는 색 · 알약, 살펴볼 것은 줄마다 종류 알약 · 계정 ·
    오른쪽 값 · 아래 설명 (`visuals.ActionDelegate`, 홈의 '무엇부터 할까' 와 같은 모양), 옆에
    계정마다 지난 스캔 대비 막대 (`visuals.ChangeList`).

    2026-12-17 사용자 "항상 모든 것은 선택한 계정 내에서 보여 줘야지, 계정 상관없이 모두 합친 값은 원하던
    바가 아냐" - 화면 머리에서 고른 계정 하나 (`scan_digest.build(account_id=)`): 이 계정 지난 바퀴 · 이
    계정 증감 · 가장 많이 바뀐 폴더 · 이 계정 살펴볼 것, 옆 막대는 이 계정의 폴더, 지난밤은 이 계정의 칸만.
    계정을 안 고른 요약(계정이 없을 때)만 예전처럼 모든 계정."""

    # 살펴볼 것 한 줄을 눌렀다 (계정 id, 갈 탭).
    finding_chosen = pyqtSignal(str, int)
    # '못 읽은 곳 N' · '뺀 곳 N' 을 눌렀다 (`unread.GROUPS` 의 어느 묶음).
    unread_chosen = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # 고른 계정 (`show_digest`) - 빈 글이면 모든 계정의 요약
        self._account_id = ""
        layout = page_box(self)

        cards = QHBoxLayout()
        cards.setSpacing(10)
        self.card_run = widgets.StatCard(icon="moon", hue="scan")
        self.card_delta = widgets.StatCard(icon="trend", hue="report")
        self.card_biggest = widgets.StatCard(icon="users", hue="accounts")
        self.card_findings = widgets.StatCard(icon="warn", hue="")
        for card in (
            self.card_run, self.card_delta, self.card_biggest, self.card_findings
        ):
            cards.addWidget(card, 1)
        layout.addLayout(cards)

        # 지난밤 - 어느 계정을 어느 몫으로 언제부터 언제까지 (`night_story`, 2026-12-16)
        layout.addSpacing(6)
        self.night_box = QWidget()
        night = QVBoxLayout(self.night_box)
        night.setContentsMargins(0, 0, 0, 0)
        night.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.night_title = QLabel()
        self.night_title.setObjectName("sectionTitle")
        head.addWidget(self.night_title)
        self.night_when = QLabel()
        self.night_when.setObjectName("caption")
        head.addWidget(self.night_when)
        self.night_chips = overview_widgets.ChipRow(self.night_box, spacing=4)
        head.addWidget(self.night_chips, 1)
        night.addLayout(head)
        self.night_note = QLabel()
        self.night_note.setObjectName("caption")
        self.night_note.setWordWrap(True)
        night.addWidget(self.night_note)
        self.night_line = overview_widgets.RunTimeline()
        self.night_line.chosen.connect(lambda account_id: self.finding_chosen.emit(account_id, TAB_OVERVIEW))
        # 함께 돈 계정이 많으면 줄이 늘어 창을 밀지 않게 굴린다 (화면 1080 px 이하).
        self.night_scroll = widgets.clear_scroll(self.night_line)
        night.addWidget(self.night_scroll)
        self.night_box.setVisible(False)
        layout.addWidget(self.night_box)

        layout.addSpacing(6)
        body = QHBoxLayout()
        body.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(4)
        self.findings_caption = QLabel()
        self.findings_caption.setObjectName("sectionTitle")
        caption_row = QHBoxLayout()
        caption_row.setSpacing(8)
        caption_row.addWidget(self.findings_caption)
        # 이 계정 크기에 빠져 있는 곳 - 못 읽은 곳과 일부러 뺀 곳. 누르면 그 쪽 (`unread_page`).
        self._unread_group = unread.UNREAD
        self.unread_button = self._chip_button(lambda: self.unread_chosen.emit(self._unread_group))
        self.skipped_button = self._chip_button(lambda: self.unread_chosen.emit(unread.SKIPPED))
        for button in (self.unread_button, self.skipped_button):
            caption_row.addWidget(button)
        caption_row.addStretch(1)
        left.addLayout(caption_row)
        self.findings_hint = QLabel()
        self.findings_hint.setObjectName("caption")
        self.findings_hint.setWordWrap(True)
        left.addWidget(self.findings_hint)

        # 실패·권한 부족·튀는 파일·크게 는 계정을 한 목록으로 모은다. 한 줄을
        # 누르면 그 계정의 해당 탭으로 간다 - 요약이 근거로 가는 입구다.
        self.findings_list = QListWidget()
        self.findings_list.setObjectName("findings")
        self.findings_list.setFrameShape(QListWidget.NoFrame)
        self.findings_list.setSelectionMode(QListWidget.NoSelection)
        self.findings_list.setFocusPolicy(Qt.NoFocus)
        # 문장이 폭을 넘으면 옆으로 밀지 않고 접는다.
        self.findings_list.setWordWrap(True)
        self.findings_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.findings_list.setResizeMode(QListWidget.Adjust)
        self.findings_list.viewport().setCursor(Qt.PointingHandCursor)
        self.findings_list.itemClicked.connect(self._on_finding_clicked)
        # 한 줄을 알약(종류) + 계정 + 값 + 설명으로 그린다. 칸의 글자는 예전 문장 그대로.
        self.findings_list.setMouseTracking(True)
        self.findings_list.setItemDelegate(visuals.ActionDelegate(self.findings_list))
        left.addWidget(self.findings_list, 1)
        body.addLayout(left, 3)

        # 오른쪽 - 계정마다 지난 스캔 대비. 누르면 그 계정의 용량 변화.
        right = QVBoxLayout()
        right.setSpacing(4)
        self.growth_caption = QLabel()
        self.growth_caption.setObjectName("sectionTitle")
        right.addWidget(self.growth_caption)
        self.growth_hint = QLabel()
        self.growth_hint.setObjectName("caption")
        right.addWidget(self.growth_hint)
        self.growth_list = visuals.ChangeList()
        # 계정 하나면 줄이 폴더라 (id = 경로) 그 계정의 용량 변화로 간다.
        self.growth_list.chosen.connect(
            lambda row_id: self.finding_chosen.emit(self._account_id or row_id, TAB_GROWTH))
        holder = QWidget()
        holder_box = QVBoxLayout(holder)
        holder_box.setContentsMargins(0, 4, 6, 0)
        holder_box.addWidget(self.growth_list)
        holder_box.addStretch(1)
        # 계정이 많으면 막대가 창 최소 높이를 끌어올리지 않게 굴린다.
        self.growth_scroll = widgets.clear_scroll(holder)
        right.addWidget(self.growth_scroll, 1)
        self.growth_empty = QLabel()
        self.growth_empty.setObjectName("muted")
        self.growth_empty.setWordWrap(True)
        self.growth_empty.setVisible(False)
        right.addWidget(self.growth_empty)
        right.addStretch(0)
        body.addLayout(right, 2)
        layout.addLayout(body, 1)

    @staticmethod
    def _chip_button(call) -> QPushButton:
        button = QPushButton()
        button.setObjectName("chipButton")
        button.setProperty("flat", True)      # 고르는 메뉴가 아니다 - 오른쪽에 화살표 자리가 없다
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _checked=False: call())
        button.setVisible(False)
        return button

    def retranslate(self) -> None:
        self.findings_caption.setText(i18n.t("digest.findings_heading"))
        self.findings_hint.setText(i18n.t("digest.findings_hint"))
        one = bool(self._account_id)
        self.growth_caption.setText(i18n.t("digest.folders_heading" if one else "digest.growth_heading"))
        self.growth_hint.setText(i18n.t("digest.folders_hint" if one else "digest.growth_hint"))

    def show_digest(self, digest, root: str = "") -> None:
        """아침에 사람이 실제로 묻는 것은 넷뿐이다 - 잘 돌았나, 얼마나 늘었나,
        어느 계정이, 손댈 것이 있나. 표 셋을 읽고 스스로 요약을 만들게 하는
        대신 답을 먼저 세운다. 계정 하나로 좁힌 요약이면 (`digest.account_id`) 그 계정의 넷 -
        `root` 는 그 계정 경로 (폴더를 계정 안 경로로)."""

        self._account_id = digest.account_id
        if digest.account_id:
            self._show_account(digest, root)
            return

        # 1. 잘 돌았나
        self.card_run.set_label(i18n.t("digest.run"))
        if digest.is_running:
            self.card_run.show_value(
                i18n.t("digest.running"), i18n.t("digest.running_detail")
            )
            self.card_run.set_hue("scan")
            self.card_run.set_chips([])
        elif digest.scanned_at:
            look = RUN_LOOKS.get(digest.run_status, ("", "soft"))
            self.card_run.show_value(
                formatting.scan_label(digest.scanned_at),
                i18n.t("digest.run_took", duration=self._duration_text(digest.run_seconds)),
            )
            self.card_run.set_hue(look[0])
            self.card_run.set_chips(
                [(scan_headline.status_text(digest.run_status), look[1])] if digest.run_status else [])
        else:
            # 아직 한 번도 안 끝났다. '-' 를 세우고 무엇을 하면 되는지 적는다 -
            # 빈 카드는 고장으로 읽힌다.
            self.card_run.show_value("-", i18n.t("digest.never_run"))
            self.card_run.set_hue("")
            self.card_run.set_chips([])

        # 2. 얼마나 늘었나 - 늘어난 계정·줄어든 계정 수를 알약으로.
        self.card_delta.set_label(i18n.t("digest.delta"))
        compared = [item for item in digest.growth if item.delta_kb is not None]
        if digest.total_delta_kb is None:
            self.card_delta.show_value("-", i18n.t("digest.no_compare"))
            self.card_delta.set_chips([])
        else:
            self.card_delta.show_value(
                formatting.format_kb_delta(digest.total_delta_kb),
                i18n.t("digest.delta_detail", count=digest.accounts_compared),
                # 늘어난 것만 물들인다. 줄어든 것은 좋은 소식이라 경고가 아니다.
                color=(
                    theme.CHANGE_UP if digest.total_delta_kb > 0 else None
                ),
            )
            grown = sum(1 for item in compared if item.delta_kb > 0)
            shrunk = sum(1 for item in compared if item.delta_kb < 0)
            chips = []
            if grown:
                chips.append((i18n.t("digest.chip.grown", count=grown), "change_up"))
            if shrunk:
                chips.append((i18n.t("digest.chip.shrunk", count=shrunk), "change_down"))
            self.card_delta.set_chips(chips)

        # 3. 어느 계정이 - 그 계정이 지난번보다 몇 % 늘었나를 알약으로.
        self.card_biggest.set_label(i18n.t("digest.biggest"))
        biggest = digest.biggest
        if biggest is None:
            self.card_biggest.show_value("-", i18n.t("digest.no_compare"))
            self.card_biggest.set_chips([])
        else:
            self.card_biggest.show_value(
                biggest.name,
                i18n.t(
                    "digest.biggest_detail",
                    delta=formatting.format_kb_delta(biggest.delta_kb),
                    total=formatting.format_kb(biggest.total_kb),
                ),
            )
            self.card_biggest.set_chips(self._growth_chip(biggest))

        self._show_finding_card(digest)
        self._show_findings(digest)
        self._show_growth(compared)

    def _show_finding_card(self, digest) -> None:
        # 4. 손댈 것 - 종류마다 몇 건인지 알약 둘.
        self.card_findings.set_label(i18n.t("digest.findings"))
        if not digest.findings:
            self.card_findings.show_value("0", i18n.t("digest.findings_none"))
            self.card_findings.set_hue("tier_normal")
            self.card_findings.set_icon("check")
            self.card_findings.set_chips([])
        else:
            self.card_findings.show_value(
                str(len(digest.findings)),
                i18n.t("digest.findings_detail", urgent=digest.urgent_count) if digest.urgent_count
                else i18n.t("digest.findings_calm"),
                color=theme.tier_text(tiers.ALERT) if digest.urgent_count else None,
            )
            self.card_findings.set_hue("tier_alert" if digest.urgent_count else "tier_warn")
            self.card_findings.set_icon("warn")
            counts = {}
            for finding in digest.findings:
                counts[finding.kind] = counts.get(finding.kind, 0) + 1
            chips = []
            for kind, (key, chip_kind) in FINDING_CHIPS.items():
                if counts.get(kind):
                    chips.append((f"{i18n.t(key)} {counts[kind]}", chip_kind))
            self.card_findings.set_chips(chips[:3])

    def _show_account(self, digest, root: str) -> None:
        """계정 하나 - 이 계정 지난 바퀴 · 이 계정 증감 · 가장 많이 바뀐 폴더 · 이 계정 살펴볼 것."""

        name = digest.account_name or digest.account_id
        # 1. 이 계정 지난 바퀴 - 언제 끝냈나, 재는 데 얼마 (나눠 쟀으면 며칠에 걸쳐), 지금 도는 바퀴는 어디까지.
        self.card_run.set_label(i18n.t("digest.account_run"))
        if digest.scanned_at:
            took, span = name, self._duration_text(digest.pass_seconds) if digest.pass_seconds is not None else ""
            if digest.need_seconds:
                need = formatting.length_text(digest.need_seconds)
                took = i18n.t("digest.account_run_need", need=need)
                if digest.stretches > 1 and span:
                    took = i18n.t("digest.account_run_split", need=need, count=digest.stretches, duration=span)
            elif span:
                took = i18n.t("digest.account_run_took", duration=span)
            self.card_run.show_value(formatting.scan_label(digest.scanned_at), took)
            self.card_run.set_hue("scan")
        else:
            self.card_run.show_value("-", i18n.t("digest.account_never", account=name))
            self.card_run.set_hue("")
        chips = []
        if digest.working_total and digest.working_done < digest.working_total:
            share = digest.working_share
            percent = int(100 * (digest.working_done / digest.working_total if share is None else share))
            chips.append((i18n.t("digest.account_working", percent=percent), "doing",
                          i18n.t("digest.account_working_tip", done=digest.working_done,
                                 total=digest.working_total)))
        self.card_run.set_chips(chips)

        # 2. 이 계정 증감 - 지난 바퀴 대비, 몇 %.
        growth = digest.growth[0] if digest.growth else None
        self.card_delta.set_label(i18n.t("digest.account_delta"))
        if growth is None or growth.delta_kb is None:
            self.card_delta.show_value("-", i18n.t("digest.no_compare"))
            self.card_delta.set_chips([])
        else:
            self.card_delta.show_value(
                formatting.format_kb_delta(growth.delta_kb),
                i18n.t("digest.account_delta_detail", total=formatting.format_kb(growth.total_kb)),
                color=theme.CHANGE_UP if growth.delta_kb > 0 else None)
            self.card_delta.set_chips(self._growth_chip(growth))

        # 3. 가장 많이 바뀐 폴더 - 이름만 크게, 계정 안 경로는 툴팁.
        self.card_biggest.set_label(i18n.t("digest.account_folder"))
        top = digest.folders[0] if digest.folders else None
        if top is None:
            self.card_biggest.show_value("-", i18n.t("digest.no_compare"))
            self.card_biggest.setToolTip("")
        else:
            inside = formatting.relative_path(top.path, root) if root else top.path
            self.card_biggest.show_value(
                inside.rstrip("/").rsplit("/", 1)[-1] or inside,
                i18n.t("digest.biggest_detail", delta=formatting.format_kb_delta(top.delta_kb),
                       total=formatting.format_kb(top.current_kb)),
                color=theme.CHANGE_UP if top.delta_kb > 0 else theme.CHANGE_DOWN)
            self.card_biggest.setToolTip(top.path)
        self.card_biggest.set_chips([])

        # 4. 이 계정 살펴볼 것 - 모든 계정 때와 같은 꼴.
        self._show_finding_card(digest)
        self._show_findings(digest)
        rows = [(item.path, formatting.relative_path(item.path, root) if root else item.path, item.delta_kb,
                 i18n.t("digest.folder_tip", path=item.path, delta=formatting.format_kb_delta(item.delta_kb),
                        total=formatting.format_kb(item.current_kb)))
                for item in digest.folders]
        self.growth_list.set_rows(rows)
        self.growth_scroll.setVisible(bool(rows))
        self.growth_empty.setVisible(not rows)
        self.growth_empty.setText(i18n.t("digest.no_compare"))

    def show_unread(self, tally) -> None:
        """'못 읽은 곳 N' · '뺀 곳 N' 알약 (`unread.Tally`) - 없는 것은 숨긴다.

        작은 자리(1GB 미만 폴더 안이거나 . 으로 시작하는 숨김)는 수에 넣지 않고 툴팁에 따로 - 그것뿐이면 흐린
        '참고 · 못 연 곳 N' (2026-12-21 사용자 "1GB 미만이면 그냥 참고 차원으로")."""

        self._unread_group = unread.UNREAD if tally.unread else unread.MINOR
        lines = [i18n.t("unread.button_tip")]
        if tally.minor:
            lines.append(i18n.t("unread.minor_count", count=f"{tally.minor:,}"))
        self.unread_button.setVisible(bool(tally.unread or tally.minor))
        self.unread_button.setText(missing_text(tally))
        self.unread_button.setToolTip("\n".join(lines))
        self.unread_button.setProperty("tone", "warn" if tally.unread else "quiet")
        self.skipped_button.setVisible(bool(tally.skipped))
        self.skipped_button.setText(i18n.t("unread.button_skipped", count=f"{tally.skipped:,}"))
        self.skipped_button.setToolTip(i18n.t("unread.button_skipped_tip"))
        self.skipped_button.setProperty("tone", "plain")
        for button in (self.unread_button, self.skipped_button):
            button.style().unpolish(button)
            button.style().polish(button)

    # 지난밤 칸이 한꺼번에 보이는 줄 수 - 넘으면 굴린다
    NIGHT_ROWS_SHOWN = 4
    # 칸 결과 -> 오른쪽 끝 띠 (`RunTimeline.MARKS`)
    NIGHT_MARKS = {
        night_story.OUT_DONE: "done", night_story.OUT_CARRY: "carry", night_story.OUT_RUNNING: "running",
        night_story.OUT_UNAVAILABLE: "warn", night_story.OUT_FAILED: "bad", night_story.OUT_CUT: "bad",
    }
    # 결과 알약 `(결과, 알약 종류)` - 이 차례로
    NIGHT_OUTCOME_CHIPS = (
        (night_story.OUT_DONE, "tier_normal"), (night_story.OUT_CARRY, "doing"),
        (night_story.OUT_RUNNING, "doing"), (night_story.OUT_NOT_REACHED, "soft"),
        (night_story.OUT_UNAVAILABLE, "tier_alert"), (night_story.OUT_FAILED, "tier_emergency"),
        (night_story.OUT_CUT, "tier_emergency"), (night_story.RESULT_NOT_OPENED, "soft"),
    )

    def show_night(self, story, account_id: str = "", name: str = "") -> None:
        """지난밤 - 머리 한 줄(때 · 알약)과 시간 막대. 이야기가 없으면 숨긴다. `account_id` 면 그
        계정의 칸만 (`night_story.Story.only`) - 그 밤 차례에 없었으면 그렇다고 한 줄."""

        self.night_box.setVisible(story is not None)
        if story is None:
            return
        whole = story
        if account_id:
            story = story.only(account_id)
        self.night_title.setText(run_history.run_name(story))
        self.night_when.setText(self._night_when(story))
        missing = whole.journaled and not story.journaled
        self.night_note.setVisible(not story.journaled)
        self.night_scroll.setVisible(story.journaled)
        if not story.journaled:
            self.night_chips.set_chips([])
            self.night_note.setText(i18n.t("night.not_in_run", account=name or account_id) if missing
                                    else i18n.t("night.not_journaled"))
            return
        self.night_chips.set_chips(self._night_chips(story, account_id))
        items = []
        for row, block in story.placed():
            end = block.ended or story.ended or story.now or block.started
            items.append((row, block.started, end, block.backup, self._night_mark(block), block.name,
                          self._night_tip(block), block.account_id))
        axis_end = story.ended or story.now or story.started
        self.night_line.set_story(story.started or axis_end, axis_end, story.lanes, items, story.holds)
        shown = min(story.lanes, self.NIGHT_ROWS_SHOWN)
        self.night_scroll.setFixedHeight(shown * self.night_line.LANE + self.night_line.AXIS + 4)

    def _night_mark(self, block) -> str:
        mark = self.NIGHT_MARKS.get(block.outcome, "")
        if mark in ("done", "carry") and block.unread:
            return "warn"
        return mark

    @staticmethod
    def _clock(moment) -> str:
        return formatting.minute_text(moment) if moment else "?"

    def _night_when(self, story) -> str:
        start = self._clock(story.started)
        if story.running:
            return i18n.t("night.when_running", start=start)
        seconds = (story.ended - story.started).total_seconds() if story.started and story.ended else None
        return i18n.t("night.when", start=start, end=self._clock(story.ended),
                      duration=self._duration_text(seconds))

    def _night_chips(self, story, account_id: str = "") -> list:
        """`[(글, 알약 종류, 툴팁)]` - 몫 둘, 결과, 앞당긴 백업, 함께 돈 수, 안전장치. 계정을 골랐으면 함께 돈 수
        자리에 그 계정이 읽은 파일 · 분당 파일 · 세기 · 기대 대비."""

        chips = []
        names = {}
        for block in story.blocks:
            names.setdefault(block.share, []).append(block.name)
            names.setdefault(block.result, []).append(block.name)
        shares = story.shares()
        for share in ("project", "backup"):
            if shares.get(share):
                chips.append((i18n.t(f"night.chip.{share}", count=shares[share]), share,
                              i18n.t(f"night.chip.{share}_tip") + "\n" + ", ".join(names.get(share, []))))
        counts = story.counts()
        for outcome, kind in self.NIGHT_OUTCOME_CHIPS:
            if counts.get(outcome):
                chips.append((i18n.t(f"night.out.{outcome}", count=counts[outcome]), kind,
                              i18n.t(f"night.out.{outcome}_tip") + "\n" + ", ".join(names.get(outcome, []))))
        pulled = story.pulled_backups
        if pulled:
            chips.append((i18n.t("night.chip.pulled", count=len(pulled)), "tier_warn",
                          i18n.t("night.chip.pulled_tip") + "\n" + ", ".join(block.name for block in pulled)))
        if account_id:
            chips += [chip for block in story.blocks for chip in self._speed_chips(block.speed)]
        else:
            chips.append((i18n.t("night.chip.lanes", count=story.lanes), "soft",
                          i18n.t("night.chip.lanes_tip", parallel=story.parallel)))
        if story.holds or story.downs:
            chips.append((i18n.t("night.chip.guard", holds=len(story.holds), downs=story.downs), "tier_alert",
                          i18n.t("night.chip.guard_tip", lowest=story.lowest or "-")))
        return chips

    @staticmethod
    def _speed_chips(speed) -> list:
        """고른 계정 하나가 얼마나 빨리 읽었나 (`read_speed`) - 모르면 없다."""

        if speed is None or speed.count is None:
            return []
        tip = read_speed.tip(speed)
        chips = [(text, "soft", tip) for text in (read_speed.files_line(speed), read_speed.rate_text(speed)) if text != "-"]
        level, verdict = read_speed.level_chip(speed), read_speed.verdict_chip(speed)
        if level is not None:
            note = read_speed.level_note(speed)
            chips.append((f"{level[0]} · {note}" if note else level[0], level[1], read_speed.level_tip(speed)))
        return chips + ([(*verdict, tip)] if verdict is not None else [])

    def _night_tip(self, block) -> str:
        lines = [f"{block.name} · {i18n.t('night.share.' + block.share)}"]
        lines.append(i18n.t("night.tip.span", start=self._clock(block.started), end=self._clock(block.ended),
                            duration=self._duration_text(block.seconds)))
        lines.append(i18n.t("night.tip.why", reason=i18n.t(f"night.reason.{block.reason}")))
        lines.append(i18n.t("night.tip.result", result=i18n.t(f"night.result.{block.result}")))
        if block.done_dirs is not None:
            lines.append(i18n.t("night.tip.dirs", done=block.done_dirs or 0, failed=block.failed_dirs or 0,
                                partial=block.partial_dirs or 0, left=block.left_dirs or 0))
        if block.volume:
            lines.append(i18n.t("night.tip.volume", volume=block.volume))
        speed = read_speed.line(block.speed)
        if speed:
            lines.append(speed)
        lines.append(i18n.t("night.tip.click"))
        return "\n".join(lines)

    @staticmethod
    def _growth_chip(growth) -> list:
        """지난번 크기 대비 몇 % 늘었나. 지난번이 0 이면 (새로 생긴 계정) 알약 없음."""

        before = (growth.total_kb or 0) - (growth.delta_kb or 0)
        if before <= 0 or not growth.delta_kb:
            return []
        pct = growth.delta_kb * 100 / before
        text = f"{pct:+.0f}%" if abs(pct) >= 10 else f"{pct:+.1f}%"
        return [(text, "change_up" if pct > 0 else "change_down")]

    def _show_growth(self, compared) -> None:
        """오른쪽 막대 - 견준 계정만, 많이 는 순 (`scan_digest.build` 가 정렬해 둔다)."""

        rows = [
            (item.account_id, item.name, item.delta_kb,
             i18n.t("digest.growth_tip", name=item.name,
                    delta=formatting.format_kb_delta(item.delta_kb),
                    total=formatting.format_kb(item.total_kb)))
            for item in compared
        ]
        self.growth_list.set_rows(rows)
        self.growth_scroll.setVisible(bool(rows))
        self.growth_empty.setVisible(not rows)
        self.growth_empty.setText(i18n.t("digest.no_compare"))

    def _show_findings(self, digest) -> None:
        self.retranslate()
        self.findings_list.clear()
        if not digest.findings:
            item = QListWidgetItem(i18n.t("digest.findings_empty"))
            item.setForeground(QColor(theme.TEXT_MUTED))
            self.findings_list.addItem(item)
            return
        for finding in digest.findings:
            text = self._finding_text(finding)
            item = QListWidgetItem(text)
            if finding.urgent:
                item.setForeground(QColor(theme.tier_text(tiers.ALERT)))
            item.setToolTip(text + (chr(10) + finding.path if finding.path else ""))
            item.setData(FINDING_ACCOUNT_ROLE, finding.account_id)
            item.setData(FINDING_TAB_ROLE, FINDING_TABS.get(finding.kind, TAB_GROWTH))
            item.setData(visuals.ActionDelegate.CARD_ROLE, self._finding_card(finding, text, alone=bool(digest.account_id)))
            self.findings_list.addItem(item)

    @classmethod
    def _finding_card(cls, finding, text: str, alone: bool = False) -> dict:
        """살펴볼 것 한 줄의 카드 재료 - 종류 알약, 계정, 오른쪽 값, 아래 설명.

        설명은 문장에서 앞의 `계정: ` 을 뗀 것이다 - 계정은 제목에 이미 있다. `alone` (계정 하나를 골라 본 요약)이면
        제목이 그 자리다 - 줄마다 같은 계정 이름이 굵게 서고, 정작 어디인지는 흐린 둘째 줄에 있었다 (2027-01-02)."""

        key, chip_kind = FINDING_CHIPS.get(finding.kind, ("digest.chip.growth", "soft"))
        metric, metric_tier, metric_change = "", None, False
        if finding.kind == scan_digest.FINDING_PARTIAL and getattr(finding, "minor", False):
            # 작은 자리뿐 - 참고로만 (흐린 알약, 노랑 수 없이)
            key, chip_kind = "digest.chip.partial_minor", "soft"
            metric = i18n.t("digest.metric.places", count=finding.count)
        elif finding.kind in (scan_digest.FINDING_FAILED, scan_digest.FINDING_PARTIAL):
            metric = i18n.t("digest.metric.places", count=finding.count)
            metric_tier = tiers.EMERGENCY if finding.kind == scan_digest.FINDING_FAILED else tiers.WARN
        elif finding.kind == scan_digest.FINDING_GROWTH:
            metric = formatting.format_kb_delta(finding.delta_kb)
            metric_change = True
        elif finding.size_kb:
            metric = formatting.format_kb(finding.size_kb)
        prefix = f"{finding.account}: "
        title, detail = finding.account, text[len(prefix):] if text.startswith(prefix) else text
        if alone:
            title, detail = cls._place_and_why(finding, detail)
            if finding.kind in (scan_digest.FINDING_FAILED, scan_digest.FINDING_PARTIAL):
                metric = ""       # 몇 곳인지는 제목에 있다
        return {
            "level": 1 if finding.urgent else 2,
            "chip": (i18n.t(key), chip_kind),
            "title": title,
            "metric": metric,
            "metric_tier": metric_tier,
            "metric_change": metric_change,
            "detail": detail,
        }

    @classmethod
    def _place_and_why(cls, finding, detail: str) -> tuple:
        """계정 하나의 요약에서 한 줄의 `(제목, 설명)` - 어디가, 왜. 크기는 오른쪽 값이 말한다."""

        if finding.kind == scan_digest.FINDING_LARGE_FILE:
            return path_fit.place_name(finding.path), cls._large_why(finding)
        if finding.kind == scan_digest.FINDING_COLD:
            return path_fit.place_name(finding.path), i18n.t(
                "digest.short.cold", days=finding.count, newest=formatting.epoch_date_text(finding.when))
        if finding.kind == scan_digest.FINDING_GROWTH:
            return i18n.t("digest.short.growth"), i18n.t(
                "digest.short.growth_now", total=formatting.format_kb(finding.size_kb))
        what, _dash, why = detail.partition(" - ")
        return what, why

    def _on_finding_clicked(self, item) -> None:
        """살펴볼 것 한 줄에서 그 계정의 해당 탭으로 간다.

        요약만 있고 근거로 가는 길이 없으면, 사람이 계정 이름을 외워 콤보에서
        다시 찾아야 한다. 그러면 요약은 읽고 끝나는 글이 된다."""

        account_id = item.data(FINDING_ACCOUNT_ROLE)
        if not account_id:
            return
        self.finding_chosen.emit(account_id, item.data(FINDING_TAB_ROLE) or TAB_GROWTH)

    @staticmethod
    def _finding_text(finding) -> str:
        """살펴볼 것 한 줄을 사람 문장으로.

        표의 한 행이 아니라 문장으로 쓰는 것은 의도다 - 이 목록은 훑어보라고
        있는 것이고, 훑을 때는 열을 따라 읽는 것보다 문장이 빠르다."""

        if finding.kind == scan_digest.FINDING_UNAVAILABLE:
            return formatting.unavailable_text(
                finding.reason, finding.detail, finding.when, finding.account
            )
        if finding.kind == scan_digest.FINDING_FAILED:
            return i18n.t(
                "digest.item.failed", account=finding.account, count=finding.count
            )
        if finding.kind == scan_digest.FINDING_PARTIAL:
            return i18n.t(
                "digest.item.partial_minor" if getattr(finding, "minor", False) else "digest.item.partial",
                account=finding.account, count=finding.count
            )
        if finding.kind == scan_digest.FINDING_LARGE_FILE:
            return i18n.t(
                "digest.item.large_file",
                account=finding.account,
                # 이름만이면 run 이 다른 같은 이름(`d3plot01`)이 구별되지 않는다 - run 을 곁들인다
                name=path_fit.place_name(finding.path),
                size=formatting.format_kb(finding.size_kb),
                change=SummaryPage._large_why(finding),
            )
        if finding.kind == scan_digest.FINDING_COLD:
            return i18n.t(
                "digest.item.cold",
                account=finding.account,
                name=path_fit.place_name(finding.path),
                size=formatting.format_kb(finding.size_kb),
                days=finding.count,
                newest=formatting.epoch_date_text(finding.when),
            )
        return i18n.t(
            "digest.item.growth",
            account=finding.account,
            delta=formatting.format_kb_delta(finding.delta_kb),
            total=formatting.format_kb(finding.size_kb),
        )

    @staticmethod
    def _large_why(finding) -> str:
        """큰 파일이 눈에 띈 까닭 - 증감, 새로 보임, 첫 스캔이면 (견줄 목록이 없다) 비중."""

        if finding.delta_kb is not None:
            return formatting.format_kb_delta(finding.delta_kb)
        if finding.compared:
            return i18n.t("large.new")
        return i18n.t("large.reason.share", pct=f"{finding.pct or 0:.0f}")

    @staticmethod
    def _duration_text(seconds) -> str:
        if seconds is None:
            return i18n.t("common.none")
        hours, rest = divmod(int(seconds), 3600)
        minutes = rest // 60
        if hours:
            return i18n.t("digest.duration_hm", hours=hours, minutes=minutes)
        return i18n.t("digest.duration_m", minutes=minutes)
