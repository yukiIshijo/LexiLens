from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..dictionaries import DictionaryImportError, DictionaryRepository
from ..languages import language_label
from ..models import DictionaryData, Entry
from ..textnorm import derive_brief, normalize_key


def button(text: str, kind: str = "secondary", *, compact: bool = False) -> QPushButton:
    widget = QPushButton(text)
    widget.setProperty("kind", kind)
    widget.setCursor(Qt.PointingHandCursor)
    if compact:
        widget.setProperty("compact", "true")
    return widget


def confirm_dialog(parent: QWidget, title: str, text: str, ok_text: str = "确定") -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle(title)
    box.setText(text)
    yes = box.addButton(ok_text, QMessageBox.YesRole)
    box.addButton("取消", QMessageBox.NoRole)
    box.setDefaultButton(yes)
    box.exec()
    return box.clickedButton() is yes


class EntryDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, entry: Entry | None = None, language: str = "en") -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑词条" if entry else "添加词条")
        self.setModal(True)
        self.setMinimumWidth(570)
        self._original = entry
        self.entry: Entry | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 26, 28, 24)
        root.setSpacing(14)
        title = QLabel("编辑词条" if entry else "添加新词条")
        title.setObjectName("SectionTitle")
        root.addWidget(title)
        subtitle = QLabel(f"词条会加入当前自定义词典。原文语言：{language_label(language)}")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignTop)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        self.source = QLineEdit(entry.source if entry else "")
        self.source.setPlaceholderText("例如：안녕하세요")
        form.addRow("原文 *", self.source)
        self.translation = QPlainTextEdit(entry.translation if entry else "")
        self.translation.setPlaceholderText("填写完整的中文释义，可分行输入多个义项。")
        self.translation.setMinimumHeight(112)
        form.addRow("中文释义 *", self.translation)
        self.brief = QLineEdit(entry.brief if entry else "")
        self.brief.setPlaceholderText("译文卡片和逐词对照中使用的简短释义；留空自动生成")
        form.addRow("简短释义", self.brief)
        self.phonetic = QLineEdit(entry.phonetic if entry else "")
        self.phonetic.setPlaceholderText("音标、假名或其他读音")
        form.addRow("读音 / 音标", self.phonetic)
        self.pos = QLineEdit(entry.pos if entry else "")
        self.pos.setPlaceholderText("可选，例如：名词、感叹词")
        form.addRow("词性", self.pos)
        root.addLayout(form)
        self.error = QLabel("")
        self.error.setProperty("badge", "error")
        self.error.setWordWrap(True)
        self.error.hide()
        root.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = button("取消", "secondary")
        cancel.clicked.connect(self.reject)
        save = button("保存词条", "primary")
        save.clicked.connect(self._save)
        actions.addWidget(cancel)
        actions.addWidget(save)
        root.addLayout(actions)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._save)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._save)
        self.source.setFocus()

    def _save(self) -> None:
        source = self.source.text().strip()
        translation = self.translation.toPlainText().strip()
        if not source:
            self._show_error("请填写原文。")
            self.source.setFocus()
            return
        if not translation:
            self._show_error("请填写中文释义。")
            self.translation.setFocus()
            return
        self.entry = Entry(
            source=source,
            translation=translation,
            brief=self.brief.text().strip() or derive_brief(translation, source),
            phonetic=self.phonetic.text().strip(),
            reading="",
            pos=self.pos.text().strip(),
        )
        self.accept()

    def _show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.show()


class NewDictionaryDialog(QDialog):
    def __init__(self, repo: DictionaryRepository, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.repo = repo
        self.created: DictionaryData | None = None
        self.setWindowTitle("新建词典")
        self.setModal(True)
        self.setMinimumWidth(590)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 26, 28, 24)
        root.setSpacing(13)
        title = QLabel("新建自定义词典")
        title.setObjectName("SectionTitle")
        root.addWidget(title)
        subtitle = QLabel("可以为任何语言建立 → 中文词典；创建后即可添加词条，或继续导入 CSV / JSON。")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如：韩汉常用词典")
        form.addRow("词典名称 *", self.name)
        self.source = QLineEdit()
        self.source.setPlaceholderText("例如：ko、fr、de、pt-br")
        form.addRow("源语言代码 *", self.source)
        self.label = QLineEdit()
        self.label.setPlaceholderText("例如：韩语 / 한국어；留空将使用默认语言名")
        form.addRow("源语言名称", self.label)
        self.description = QLineEdit()
        self.description.setPlaceholderText("可选，说明词库来源或适用范围")
        form.addRow("简介", self.description)
        root.addLayout(form)
        hint = QLabel("目标语言固定为简体中文。源语言代码用于与主界面的语言选择对应。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        root.addWidget(hint)
        self.error = QLabel("")
        self.error.setProperty("badge", "error")
        self.error.setWordWrap(True)
        self.error.hide()
        root.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = button("取消", "secondary")
        cancel.clicked.connect(self.reject)
        create = button("创建并添加词条", "primary")
        create.clicked.connect(self._create)
        actions.addWidget(cancel)
        actions.addWidget(create)
        root.addLayout(actions)
        self.name.setFocus()

    def _create(self) -> None:
        name = self.name.text().strip()
        source = self.source.text().strip().lower()
        if not name:
            self._show_error("请填写词典名称。")
            return
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,15}", source):
            self._show_error("源语言代码应为 1–16 位小写字母、数字、短横线或下划线，例如 ko 或 pt-br。")
            return
        if source == "zh":
            self._show_error("目标语言为中文，源语言不能是 zh。")
            return
        try:
            self.created = self.repo.create_dictionary(
                name=name,
                source=source,
                source_label=self.label.text().strip() or language_label(source),
                entries=[],
                description=self.description.text().strip(),
            )
        except Exception as exc:
            self._show_error(str(exc))
            return
        self.accept()

    def _show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.show()


class ImportDialog(QDialog):
    def __init__(self, repo: DictionaryRepository, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.repo = repo
        self.imported: DictionaryData | None = None
        self.setWindowTitle("导入词典")
        self.setModal(True)
        self.setMinimumWidth(640)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 26, 28, 24)
        root.setSpacing(12)
        title = QLabel("导入词典文件")
        title.setObjectName("SectionTitle")
        root.addWidget(title)
        subtitle = QLabel("支持 JSON、CSV、TSV、TXT。最简单的表格只需两列：source（原文）与 translation（中文释义）。")
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        root.addWidget(subtitle)

        file_row = QHBoxLayout()
        self.file_edit = QLineEdit()
        self.file_edit.setPlaceholderText("选择 .json / .csv / .tsv / .txt 文件")
        browse = button("浏览…", "secondary")
        browse.clicked.connect(self._browse)
        file_row.addWidget(self.file_edit, 1)
        file_row.addWidget(browse)
        root.addWidget(QLabel("词典文件 *"))
        root.addLayout(file_row)
        self.preview = QLabel("尚未选择文件。")
        self.preview.setObjectName("Muted")
        self.preview.setWordWrap(True)
        root.addWidget(self.preview)

        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        self.name = QLineEdit()
        self.name.setPlaceholderText("会优先使用文件里的名称")
        form.addRow("词典名称", self.name)
        self.source = QLineEdit()
        self.source.setPlaceholderText("例如：ko")
        form.addRow("源语言代码 *", self.source)
        self.label = QLineEdit()
        self.label.setPlaceholderText("例如：韩语")
        form.addRow("源语言名称", self.label)
        self.description = QLineEdit()
        self.description.setPlaceholderText("可选")
        form.addRow("简介", self.description)
        root.addLayout(form)

        self.error = QLabel("")
        self.error.setProperty("badge", "error")
        self.error.setWordWrap(True)
        self.error.hide()
        root.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = button("取消", "secondary")
        cancel.clicked.connect(self.reject)
        run_import = button("导入词典", "primary")
        run_import.clicked.connect(self._import)
        actions.addWidget(cancel)
        actions.addWidget(run_import)
        root.addLayout(actions)

    def _browse(self) -> None:
        start = str(Path.home())
        path, _ = QFileDialog.getOpenFileName(
            self, "选择词典文件", start, "词典文件 (*.json *.csv *.tsv *.txt);;所有文件 (*.*)"
        )
        if path:
            self.file_edit.setText(path)
            self._inspect(path)

    def _inspect(self, path: str) -> None:
        try:
            parsed = self.repo.parse_import_file(Path(path))
        except Exception as exc:
            self.preview.setText(f"无法预览：{exc}")
            self.preview.setProperty("badge", "warn")
            self._restyle(self.preview)
            return
        count = len(parsed["entries"])
        self.preview.setText(
            f"预览：可读取 {count:,} 条词条"
            + (f" · 文件内名称：{parsed.get('name')}" if parsed.get("name") else "")
            + (f" · 检测到源语言：{parsed.get('source')}" if parsed.get("source") else "")
        )
        self.preview.setStyleSheet("color:#176F53; font-size:12px;")
        if not self.name.text().strip() and parsed.get("name"):
            self.name.setText(str(parsed["name"]))
        if not self.source.text().strip() and parsed.get("source"):
            self.source.setText(str(parsed["source"]))
        if not self.label.text().strip() and parsed.get("source_label"):
            self.label.setText(str(parsed["source_label"]))

    @staticmethod
    def _restyle(widget: QWidget) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _import(self) -> None:
        path = self.file_edit.text().strip()
        if not path:
            self._show_error("请先选择要导入的词典文件。")
            return
        source = self.source.text().strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,15}", source):
            self._show_error("请填写源语言代码（1–16 位小写字母、数字、短横线或下划线），例如 ko 或 fr。")
            return
        if source == "zh":
            self._show_error("目标语言为中文，源语言不能是 zh。")
            return
        try:
            self.imported = self.repo.import_file(
                Path(path),
                name=self.name.text().strip(),
                source=source,
                source_label=self.label.text().strip(),
                description=self.description.text().strip(),
            )
        except Exception as exc:
            self._show_error(str(exc))
            return
        self.accept()

    def _show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.show()


class DictionaryDialog(QDialog):
    """View bundled dictionaries and add/edit/delete entries in user ones."""

    MAX_ROWS = 800

    def __init__(self, repo: DictionaryRepository, dictionary: DictionaryData, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.repo = repo
        self.dictionary = dictionary
        self.editable = not dictionary.builtin
        self.entries = [Entry(**entry.to_dict()) for entry in dictionary.entries]
        self._shown_indices: list[int] = []
        self.setWindowTitle(("编辑词典" if self.editable else "查看词典") + f" · {dictionary.name}")
        self.setModal(True)
        self.resize(980, 690)
        self.setMinimumSize(820, 580)

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 24, 26, 22)
        root.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel(dictionary.name)
        title.setObjectName("PageTitle")
        heading.addWidget(title)
        heading.addStretch(1)
        kind_badge = QLabel("内置词典 · 只读" if dictionary.builtin else "自定义词典 · 可编辑")
        kind_badge.setProperty("badge", "local" if dictionary.builtin else "coral")
        heading.addWidget(kind_badge)
        source_badge = QLabel(f"{language_label(dictionary.source)} → 中文")
        source_badge.setProperty("badge", "neutral")
        heading.addWidget(source_badge)
        root.addLayout(heading)
        if dictionary.builtin:
            attribution = dictionary.attribution or dictionary.license or "内置词典"
            info = QLabel(f"来源与许可：{attribution}")
        else:
            info = QLabel("修改会直接保存到用户词典目录。原文与中文释义为必填项；留空简短释义时会自动生成。")
        info.setObjectName("Muted")
        info.setWordWrap(True)
        root.addWidget(info)

        # Metadata row.
        meta = QHBoxLayout()
        meta.setSpacing(10)
        self.name_edit = QLineEdit(dictionary.name)
        self.name_edit.setPlaceholderText("词典名称")
        self.name_edit.setReadOnly(not self.editable)
        self.label_edit = QLineEdit(dictionary.source_label or language_label(dictionary.source))
        self.label_edit.setPlaceholderText("源语言名称")
        self.label_edit.setReadOnly(not self.editable)
        self.desc_edit = QLineEdit(dictionary.description)
        self.desc_edit.setPlaceholderText("词典简介")
        self.desc_edit.setReadOnly(not self.editable)
        meta.addWidget(self.name_edit, 2)
        meta.addWidget(self.label_edit, 1)
        meta.addWidget(self.desc_edit, 3)
        root.addLayout(meta)

        # Search and mutating actions.
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.search = QLineEdit()
        self.search.setObjectName("searchEdit")
        self.search.setPlaceholderText("筛选原文、中文释义、读音或简短释义…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._refresh_table)
        tools.addWidget(self.search, 1)
        if self.editable:
            add_button = button("＋ 添加词条", "primary", compact=True)
            add_button.clicked.connect(self._add_entry)
            edit_button = button("编辑选中", "secondary", compact=True)
            edit_button.clicked.connect(self._edit_entry)
            delete_button = button("删除选中", "dangerGhost", compact=True)
            delete_button.clicked.connect(self._delete_entry)
            tools.addWidget(add_button)
            tools.addWidget(edit_button)
            tools.addWidget(delete_button)
        root.addLayout(tools)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["原文", "中文释义", "读音 / 音标"])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Interactive)
        self.table.setColumnWidth(0, 205)
        self.table.setColumnWidth(2, 150)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.doubleClicked.connect(lambda _index: self._edit_entry())
        root.addWidget(self.table, 1)

        self.footer = QLabel("")
        self.footer.setObjectName("Muted")
        root.addWidget(self.footer)
        if self.editable:
            self.error = QLabel("")
            self.error.setProperty("badge", "error")
            self.error.setWordWrap(True)
            self.error.hide()
            root.addWidget(self.error)
        actions = QHBoxLayout()
        if self.editable:
            hint = QLabel("双击词条可快速编辑")
            hint.setObjectName("TinyMuted")
            actions.addWidget(hint)
        actions.addStretch(1)
        close_button = button("取消" if self.editable else "关闭", "secondary")
        close_button.clicked.connect(self.reject)
        actions.addWidget(close_button)
        if self.editable:
            save_button = button("保存词典", "primary")
            save_button.clicked.connect(self._save)
            actions.addWidget(save_button)
        root.addLayout(actions)
        self._refresh_table()

    def _refresh_table(self) -> None:
        needle = normalize_key(self.search.text())
        self._shown_indices = []
        for index, entry in enumerate(self.entries):
            if needle and not (
                needle in normalize_key(entry.source)
                or needle in entry.translation.casefold()
                or needle in entry.phonetic.casefold()
                or needle in entry.reading.casefold()
                or needle in entry.brief.casefold()
            ):
                continue
            self._shown_indices.append(index)
        total_matches = len(self._shown_indices)
        shown = self._shown_indices[: self.MAX_ROWS]
        self._shown_indices = self._shown_indices[: self.MAX_ROWS]
        self.table.setRowCount(len(shown))
        for row, index in enumerate(shown):
            entry = self.entries[index]
            source_item = QTableWidgetItem(entry.source)
            source_item.setData(Qt.UserRole, index)
            source_item.setToolTip(entry.source)
            translation_text = re.sub(r"\s*\n\s*", "  /  ", entry.translation).strip()
            if len(translation_text) > 150:
                translation_text = translation_text[:149] + "…"
            translation_item = QTableWidgetItem(translation_text)
            translation_item.setToolTip(entry.translation)
            pronunciation = entry.phonetic or entry.reading
            if entry.reading and entry.phonetic and entry.reading != entry.phonetic:
                pronunciation = f"{entry.phonetic} · {entry.reading}"
            pronunciation_item = QTableWidgetItem(pronunciation)
            pronunciation_item.setToolTip(pronunciation)
            self.table.setItem(row, 0, source_item)
            self.table.setItem(row, 1, translation_item)
            self.table.setItem(row, 2, pronunciation_item)
        base = f"共 {len(self.entries):,} 条词条"
        if needle:
            base = f"筛选到 {total_matches:,} 条（显示前 {len(shown):,} 条）"
        elif len(shown) < total_matches:
            base = f"共 {total_matches:,} 条词条（仅显示前 {len(shown):,} 条，可用筛选查找）"
        self.footer.setText(base)

    def _selected_index(self) -> int | None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._shown_indices):
            return None
        return self._shown_indices[row]

    def _add_entry(self) -> None:
        dialog = EntryDialog(self, None, self.dictionary.source)
        if dialog.exec() != QDialog.Accepted or dialog.entry is None:
            return
        new_entry = dialog.entry
        key = normalize_key(new_entry.source)
        for index, entry in enumerate(self.entries):
            if normalize_key(entry.source) == key:
                if not confirm_dialog(self, "替换已有词条", f"“{new_entry.source}”已存在，是否用新释义替换？", "替换"):
                    return
                self.entries[index] = new_entry
                break
        else:
            self.entries.insert(0, new_entry)
        self.search.clear()
        self._refresh_table()

    def _edit_entry(self) -> None:
        if not self.editable:
            return
        index = self._selected_index()
        if index is None:
            self.error.setText("请先选择一个要编辑的词条。")
            self.error.show()
            return
        dialog = EntryDialog(self, self.entries[index], self.dictionary.source)
        if dialog.exec() != QDialog.Accepted or dialog.entry is None:
            return
        self.entries[index] = dialog.entry
        self.error.hide()
        self._refresh_table()

    def _delete_entry(self) -> None:
        if not self.editable:
            return
        index = self._selected_index()
        if index is None:
            self.error.setText("请先选择要删除的词条。")
            self.error.show()
            return
        entry = self.entries[index]
        if not confirm_dialog(self, "删除词条", f"确定删除“{entry.source}”吗？保存词典后才会正式生效。", "删除"):
            return
        del self.entries[index]
        self.error.hide()
        self._refresh_table()

    def _save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            self.error.setText("词典名称不能为空。")
            self.error.show()
            return
        for entry in self.entries:
            if not entry.brief:
                entry.brief = derive_brief(entry.translation, entry.source)
        try:
            self.dictionary = self.repo.update_dictionary(
                self.dictionary.id,
                name=name,
                source_label=self.label_edit.text().strip(),
                description=self.desc_edit.text().strip(),
                entries=self.entries,
            )
        except Exception as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()
