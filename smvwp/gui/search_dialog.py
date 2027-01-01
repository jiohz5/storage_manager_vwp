"""관리자 전용 이름 검색 창 - 파일·폴더 **이름**으로 어디 있는지 찾는다 (내용은 보지 않는다).

PIN 을 맞춰야 열린다. 다만 이것은 **화면 노출 제한**이지 보안 경계가 아니며
(`smvwp.admin_auth` 참고), 그 사실을 ⓘ 에 그대로 적어 둔다 - 실제보다 강한 보호로 오해하면
안 되기 때문이다. 이름 목록은 스캔을 도는 계정의 권한으로 만들어져, 자기가 못 여는 폴더의
이름도 보일 수 있다 (2026-12-06 사용자 결정 'PIN 관리자만').

목록은 밤 크기 순회가 남긴다 (`smvwp.search_index`) - 여기서 훑지 않는다. 켜면 다음 밤
스캔이 그 계정을 끝까지 잰 뒤부터 찾을 수 있다. 목록을 읽고 찾는 일은 전부 작업 스레드에서
한다 (NFS 위 파일이라 화면을 붙잡지 않게).
"""

from __future__ import annotations

from collections import deque
from pathlib import Path

from ..qt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from .. import admin_auth, config as config_module
from .. import formatting, i18n, search_index
from ..scheduler import ThreadWorker
from . import dialogs, path_actions, shell, widgets
from .overview_widgets import Chip
from .pin_dialog import PinChangeDialog

COLUMN_KEYS = ["search.col.name", "search.col.folder", "search.col.account",
               "search.col.owner", "search.col.age"]
(COL_NAME, COL_FOLDER, COL_ACCOUNT, COL_OWNER, COL_AGE) = range(5)
SCOPE_NAME = "name"
SCOPE_PATH = "path"
ALL_ACCOUNTS = ""


class _Task(ThreadWorker):
    """이름 목록 일 하나 (`(종류, fn)`) - 결과는 `(종류, 값)`. 머리 읽기·찾기·지우기."""

    THREAD_NAME = "smvwp-search"

    def _work(self, kind: str, fn):
        return kind, fn()


class SearchDialog(QDialog):
    def __init__(self, data_dir: Path, config: config_module.AppConfig, parent=None):
        super().__init__(parent)
        self._data_dir = data_dir
        self._config = config
        self._stopping = False
        self.setWindowTitle(i18n.t("search.title"))
        self.resize(1040, 640)

        # 일은 한 줄로 세워 차례로 돈다 - 상태를 읽는 중에 '찾기' 를 눌러도 버려지지 않는다.
        self._task = _Task(self)
        self._task.finished.connect(self._on_done)
        self._task.failed.connect(self._on_failed)
        self._queue = deque()
        self._build_ui()

    def exec(self):  # noqa: N802 (Qt 이름 - PyQt5 · PySide6 둘 다 `exec`)
        if not self._prompt_for_pin():
            return QDialog.Rejected
        self._stopping = False
        self._refresh_state()
        return super().exec()

    # -- PIN ---------------------------------------------------------
    def _prompt_for_pin(self) -> bool:
        pin, ok = QInputDialog.getText(
            self.parent(),
            i18n.t("search.pin_title"),
            f"{i18n.t('search.pin_prompt')}\n\n{i18n.t('search.pin_caveat')}",
            QLineEdit.Password,
        )
        if not ok:
            return False
        if not admin_auth.verify_pin(pin, self._config.settings.admin_pin_hash):
            QMessageBox.warning(
                self.parent(), i18n.t("search.pin_title"), i18n.t("search.pin_wrong")
            )
            return False
        return True

    # -- UI ----------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(i18n.t("search.heading"))
        title.setObjectName("sectionTitle")
        head.addWidget(title)
        self.info = shell.InfoTip(i18n.t("search.info"))
        head.addWidget(self.info)
        head.addStretch(1)
        # 기본 PIN 을 그대로 쓰고 있으면 눈에 띄게 알린다.
        self.pin_warning = Chip(i18n.t("search.pin_default"), "alarm")
        self.pin_warning.setToolTip(i18n.t("search.pin_default_warning"))
        self.pin_warning.setVisible(
            admin_auth.is_using_default(self._config.settings.admin_pin_hash))
        head.addWidget(self.pin_warning)
        change_pin_btn = QPushButton(i18n.t("search.change_pin"))
        change_pin_btn.setProperty("role", "quiet")
        change_pin_btn.clicked.connect(self._change_pin)
        head.addWidget(change_pin_btn)
        root.addLayout(head)

        account_row = QHBoxLayout()
        account_row.setSpacing(8)
        self.account_combo = QComboBox()
        self.account_combo.addItem(i18n.t("search.all_accounts"), ALL_ACCOUNTS)
        for account in self._config.accounts:
            self.account_combo.addItem(account.name, account.account_id)
        self.account_combo.currentIndexChanged.connect(self._refresh_state)
        account_row.addWidget(self.account_combo)
        self.indexing_check = QCheckBox(i18n.t("search.enable_indexing"))
        self.indexing_check.setToolTip(i18n.t("search.enable_tip"))
        self.indexing_check.stateChanged.connect(self._toggle_indexing)
        account_row.addWidget(self.indexing_check)
        # 목록 상태 - 알약 (언제 것 · 몇 개 · 크기, 일부, 모으는 중).
        self.list_chip = Chip("", "soft")
        self.partial_chip = Chip(i18n.t("search.chip.partial"), "stale")
        self.partial_chip.setToolTip(i18n.t("search.chip.partial_tip"))
        self.busy_chip = Chip(i18n.t("search.chip.collecting"), "doing")
        self.busy_chip.setToolTip(i18n.t("search.chip.collecting_tip"))
        for chip in (self.list_chip, self.partial_chip, self.busy_chip):
            chip.setVisible(False)
            account_row.addWidget(chip)
        account_row.addStretch(1)
        root.addLayout(account_row)

        query_row = QHBoxLayout()
        query_row.setSpacing(8)
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(i18n.t("search.query_placeholder"))
        self.query_edit.setToolTip(i18n.t("search.query_tip"))
        self.query_edit.returnPressed.connect(self._run_search)
        self.scope = shell.Segmented([(SCOPE_NAME, i18n.t("search.scope.name")),
                                      (SCOPE_PATH, i18n.t("search.scope.path"))])
        self.scope.setToolTip(i18n.t("search.scope_tip"))
        self.search_btn = QPushButton(i18n.t("search.btn.run"))
        self.search_btn.setObjectName("primary")
        self.search_btn.clicked.connect(self._run_search)
        query_row.addWidget(self.query_edit, 1)
        query_row.addWidget(self.scope)
        query_row.addWidget(self.search_btn)
        root.addLayout(query_row)

        # 이 화면의 피드백 통로 - 무엇을 눌렀든 여기에 무슨 일이 있었는지 남는다.
        self.status_label = QLabel("")
        self.status_label.setObjectName("muted")
        self.more_chip = Chip(i18n.t("search.chip.more"), "stale")
        self.more_chip.setToolTip(i18n.t("search.chip.more_tip"))
        self.more_chip.setVisible(False)

        # 경로 표다 - 뒤를 자르면 정작 다른 부분이 사라진다 (`read_only_table`).
        # 남는 폭은 위치(폴더 경로)가 갖는다 - 이름은 내용대로.
        self.results = widgets.read_only_table(
            headers=[i18n.t(key) for key in COLUMN_KEYS], row_height=32, stretch_column=COL_FOLDER)
        self.paths = path_actions.PathTable(
            self.results, COL_NAME, COL_OWNER, title=lambda: i18n.t("search.list_title"),
            file_stem=lambda: "smvwp_search", age_column=COL_AGE)
        bar = self.paths.bar(self.status_label)
        bar.insertWidget(1, self.more_chip)
        root.addWidget(bar)
        root.addWidget(self.results, 1)
        self._say(i18n.t("search.empty_query"))

        close_btn = QPushButton(i18n.t("common.close"))
        close_btn.setProperty("role", "quiet")
        close_btn.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(close_btn)
        root.addLayout(bottom)

    # -- 고른 계정 -----------------------------------------------------
    def _selected_account(self):
        account_id = self.account_combo.currentData()
        return config_module.find_account(self._config, account_id) if account_id else None

    def _scope_accounts(self) -> list:
        """찾을 계정 - 하나를 골랐으면 그것, '모든 계정' 이면 이름 목록을 켠 계정들."""

        account = self._selected_account()
        if account is not None:
            return [account]
        return [item for item in self._config.accounts if item.search_indexing]

    def _account_name(self, account_id: str) -> str:
        account = config_module.find_account(self._config, account_id)
        return account.name if account is not None else account_id

    # -- 일 (작업 스레드) -----------------------------------------------
    def _submit(self, kind: str, fn) -> None:
        self._queue.append((kind, fn))
        self._next_task()

    def _next_task(self) -> None:
        if self._queue and not self._task.is_running():
            kind, fn = self._queue.popleft()
            self._task.start(kind, fn)

    def _on_done(self, outcome) -> None:
        kind, value = outcome
        try:
            if kind == "state":
                self._show_state(*value)
            elif kind == "search":
                self._show_hits(*value)
            elif kind == "clear":
                self._refresh_state()
        finally:
            self._next_task()

    def _on_failed(self, message: str) -> None:
        self._say(i18n.t("search.read_failed", message=message))
        self._next_task()

    # -- 상태 ---------------------------------------------------------
    def _refresh_state(self) -> None:
        account = self._selected_account()
        self.indexing_check.blockSignals(True)
        self.indexing_check.setVisible(account is not None)
        self.indexing_check.setChecked(bool(account and account.search_indexing))
        self.indexing_check.blockSignals(False)
        data_dir = self._data_dir
        if account is None:
            on = [item.account_id for item in self._scope_accounts()]
            self._submit("state", lambda: (ALL_ACCOUNTS, [
                search_index.manifest(data_dir, account_id) for account_id in on], False))
            return
        account_id = account.account_id
        self._submit("state", lambda: (
            account_id, [search_index.manifest(data_dir, account_id)],
            search_index.collecting(data_dir, account_id)))

    def _show_state(self, account_id: str, heads: list, busy: bool) -> None:
        if (self.account_combo.currentData() or ALL_ACCOUNTS) != account_id:
            return   # 그사이 다른 계정을 골랐다 - 그쪽 결과가 곧 온다
        account = self._selected_account()
        ready = [head for head in heads if head]
        self.partial_chip.setVisible(any(head.get("partial") for head in ready))
        self.busy_chip.setVisible(bool(busy and account is not None and account.search_indexing))
        if account is not None and not account.search_indexing:
            self.list_chip.setText(i18n.t("search.chip.off"))
            self.list_chip.set_kind("unseen")
            self.list_chip.setToolTip(i18n.t("search.enable_tip"))
        elif not ready:
            self.list_chip.setText(i18n.t("search.chip.none"))
            self.list_chip.set_kind("unseen")
            self.list_chip.setToolTip(i18n.t("search.chip.none_tip"))
        else:
            lines = sum(int(head.get("lines") or 0) for head in ready)
            size = sum(int(head.get("bytes") or 0) for head in ready)
            if account is not None:
                text = i18n.t("search.chip.list", count=f"{lines:,}",
                              when=search_index.local_time(ready[0].get("finished_at")),
                              size=formatting.format_bytes(size))
            else:
                text = i18n.t("search.chip.lists", accounts=len(ready), total=len(heads),
                              count=f"{lines:,}", size=formatting.format_bytes(size))
            self.list_chip.setText(text)
            self.list_chip.set_kind("done")
            self.list_chip.setToolTip(i18n.t("search.chip.list_tip"))
        self.list_chip.setVisible(True)
        if not self.status_label.text():
            self._say(i18n.t("search.empty_query"))

    def _toggle_indexing(self) -> None:
        account = self._selected_account()
        if account is None:
            return
        account.search_indexing = self.indexing_check.isChecked()
        try:
            config_module.save_config(self._data_dir, self._config)
        except config_module.ConfigError as exc:
            QMessageBox.critical(self, i18n.t("accounts.save_failed"), str(exc))
            return
        if account.search_indexing:
            # 따로 훑지 않는다 - 다음 밤 크기 순회가 이 계정을 끝까지 재면 목록이 생긴다.
            self._say(i18n.t("search.enabled", account=account.name))
            self._refresh_state()
            return
        # 끄면 그 계정의 목록을 지운다 (이 도구가 만든 `names/` 안의 것만).
        self._say(i18n.t("search.disabled", account=account.name))
        data_dir = self._data_dir
        keep = [item.account_id for item in self._config.accounts if item.search_indexing]
        self._submit("clear", lambda: search_index.prune(data_dir, keep))

    # -- 찾기 ---------------------------------------------------------
    def _run_search(self) -> None:
        """찾는다. 어떤 길로 끝나든 **상태 줄에 무슨 일이 있었는지 남긴다** - 아무 반응이
        없으면 멈춘 것인지, 없는 것인지, 누르기는 한 것인지 가릴 수 없다."""

        accounts = self._scope_accounts()
        self.more_chip.setVisible(False)
        if not self._config.accounts:
            self._clear_results()
            self._say(i18n.t("search.no_account"))
            return
        if not accounts or not any(account.search_indexing for account in accounts):
            self._clear_results()
            self._say(i18n.t("search.not_indexed_hint"))
            return
        query = self.query_edit.text().strip()
        if not query:
            self._clear_results()
            self._say(i18n.t("search.empty_query"))
            return

        self._say(i18n.t("search.searching"))
        limit = self._config.settings.search_result_limit
        whole_path = self.scope.current() == SCOPE_PATH
        data_dir = self._data_dir
        ids = [account.account_id for account in accounts]

        def find():
            return query, search_index.search(
                data_dir, ids, query, limit=limit, whole_path=whole_path,
                should_stop=lambda: self._stopping)

        self._submit("search", find)

    def _say(self, text: str) -> None:
        """무슨 일이 있었는지 - 결과가 있으면 표 위 한 줄, 없으면 빈 표의 한가운데 (표만 비어 있으면 고장과 같다)."""

        bare = not self.results.rowCount()
        self.status_label.setText(text)
        self.status_label.setVisible(not bare)
        self.paths.say_empty(text if bare else "")

    def _clear_results(self) -> None:
        self.results.setRowCount(0)

    def _show_hits(self, query: str, found: search_index.Found) -> None:
        table = self.results
        table.setSortingEnabled(False)
        table.setRowCount(len(found.hits))
        for row, hit in enumerate(found.hits):
            name = hit.name + ("/" if hit.is_dir else "")
            table.setItem(row, COL_NAME, path_actions.path_item(name, hit.path, not hit.is_dir))
            folder = path_actions.path_item(self._short(hit), hit.folder)
            folder.setToolTip(hit.folder)
            folder.setData(widgets.CellDelegate.PATH_ROLE, True)   # 폴더 조각 단위로 줄임
            table.setItem(row, COL_FOLDER, folder)
            table.setItem(row, COL_ACCOUNT, path_actions.path_item(
                self._account_name(hit.account_id), hit.path))
        table.setSortingEnabled(True)
        # 주인 · 마지막 수정은 지금 lstat 으로 본다 - 목록은 며칠 묵었을 수 있어 없어진 것은
        # 주인 칸이 '없음' 이다.
        self.paths.start_owners()
        self.more_chip.setVisible(found.truncated)
        self._say(self._result_text(query, found))

    def _short(self, hit: search_index.Hit) -> str:
        """위치 칸 - 계정 경로를 뺀 나머지 (계정 칸이 따로 있다)."""

        account = config_module.find_account(self._config, hit.account_id)
        folder = hit.folder
        root = search_index.slashed(account.path).rstrip("/") if account is not None else ""
        if root and (folder == root or folder.startswith(root + "/")):
            rest = folder[len(root):].lstrip("/")
            return rest or "."
        return folder

    def _result_text(self, query: str, found: search_index.Found) -> str:
        missing = [self._account_name(account_id) for account_id in found.missing]
        if not found.searched:
            return i18n.t("search.no_lists")
        if found.hits:
            text = i18n.t("search.result_count", count=len(found.hits),
                          seconds=f"{found.seconds:.1f}", lines=f"{found.lines:,}")
        else:
            text = i18n.t("search.no_results", query=query, lines=f"{found.lines:,}")
        if found.stopped:
            text += "  ·  " + i18n.t("search.stopped")
        if missing:
            text += "  ·  " + i18n.t("search.missing", names=", ".join(missing))
        return text

    def _change_pin(self) -> None:
        dialog = PinChangeDialog(self._data_dir, self._config, parent=self)
        if dialogs.run(dialog):
            self.pin_warning.setVisible(
                admin_auth.is_using_default(self._config.settings.admin_pin_hash))

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stopping = True
        super().closeEvent(event)

    def done(self, result) -> None:  # noqa: D401 - Qt 이름
        self._stopping = True
        super().done(result)

