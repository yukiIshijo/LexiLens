"""Standalone dialog for recent OCR lookups.

The list used to live in the OCR window's sidebar.  It is kept here so the
main workspace stays clean; open it from the View/Recent lookups menu or the
toolbar.
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget,
)

from ..history import HistoryItem


class RecentLookupsDialog(QDialog):
    """Non-modal list of recent OCR captures; selecting one loads it."""

    itemChosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("译镜 · 最近取词")
        self.setModal(False)
        self.resize(460, 520)
        self.setMinimumSize(360, 320)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(9)
        title = QLabel("最近取词")
        title.setObjectName("SectionTitle")
        layout.addWidget(title)
        hint = QLabel("列出最近的截屏取词与实时字幕记录；点击任意一条即可载入主窗口查看或重新翻译。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.list_widget = QListWidget()
        self.list_widget.setObjectName("RecentLookupList")
        self.list_widget.setWordWrap(True)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_widget.setStyleSheet(
            "QListWidget { background:#FCFAF6; border:1px solid #E1DBD0; border-radius:11px;"
            " color:#1B343B; padding:5px; outline:none; }"
            "QListWidget::item { color:#1B343B; border-radius:9px; padding:8px 7px; margin:2px 0px; }"
            "QListWidget::item:hover { background:#EAF3F0; }"
            "QListWidget::item:selected { background:#DFF1ED; color:#143A3A; }"
        )
        self.list_widget.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self.list_widget, 1)
        footer = QLabel("最近取词不再占用左侧栏；历史记录仍保存在本机数据目录。")
        footer.setObjectName("TinyMuted")
        footer.setWordWrap(True)
        layout.addWidget(footer)

    # Keep the historical attribute name available for callers/tests.
    @property
    def recent_list(self) -> QListWidget:
        return self.list_widget

    def set_items(self, items: list[HistoryItem]) -> None:
        self.list_widget.clear()
        if not items:
            placeholder = QListWidgetItem("暂时没有截屏记录\n框选一段文字试试看")
            placeholder.setFlags(Qt.NoItemFlags)
            self.list_widget.addItem(placeholder)
            return
        for item in items[:50]:
            preview = item.source_preview.replace("\n", " ")[:34]
            status = "已翻译" if item.translated_text.strip() else "未翻译"
            row = QListWidgetItem(f"{preview}\n{item.display_time()}  ·  {status}")
            row.setData(Qt.UserRole, item.id)
            row.setSizeHint(QSize(180, 58))
            row.setToolTip(item.source_text[:300])
            self.list_widget.addItem(row)

    def _on_item_clicked(self, current: QListWidgetItem) -> None:
        item_id = current.data(Qt.UserRole)
        if item_id:
            self.itemChosen.emit(str(item_id))
