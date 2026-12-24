from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QTimer, QUrl, Qt
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
    QStackedWidget, QTextBrowser, QTextEdit, QVBoxLayout, QWidget,
)

from . import __version__
from .config import ConfigStore
from .deepseek import MAX_DEEPSEEK_CHARS
from .errors import DeepSeekError
from .history import HistoryItem, HistoryStore
from .languages import language_label
from .local_engine import MAX_LOCAL_CHARS
from .modes import normalize_translate_mode
from .models import DictionaryData, Segment, TranslationHit, TranslationResult
from .paths import app_home, ensure_home
from .service import TranslationService
from .ui.dictionary_dialogs import (
    DictionaryDialog, ImportDialog, NewDictionaryDialog, button, confirm_dialog,
)
from .ui.widgets import (
    Card, FlowLayout, SegmentedControl, Toast, app_icon, clear_layout, logo_pixmap,
)
from .workers import DeepSeekTestWorker, TranslateWorker

PAGE_TRANSLATE, PAGE_DICTIONARIES, PAGE_HISTORY, PAGE_SETTINGS = range(4)


class TranslatorWindow(QMainWindow):
    def __init__(self, service: TranslationService | None = None) -> None:
        super().__init__()
        self.config: ConfigStore = service.config if service else ConfigStore()
        self.service = service or TranslationService(self.config)
        self.repo = self.service.repo
        self.history = HistoryStore()
        self._threads: set = set()
        self._translate_seq = 0
        self._current_result: TranslationResult | None = None
        self._export_source_labels: dict[str, str] = {}
        self.setWindowTitle("译镜 LexiLens · 词典翻译")
        self.setWindowIcon(app_icon("translator"))
        self.setMinimumSize(1080, 720)
        self.resize(1250, 820)
        self._build_ui()
        self._restore_geometry()
        self._refresh_language_combo()
        self._refresh_meta()
        self._refresh_history()
        self._refresh_key_banner()
        self._load_settings_fields()
        self._reload_dictionaries_page()

    # ------------------------------------------------------------------ layout

    def _build_ui(self) -> None:
        root_widget = QWidget()
        root_widget.setObjectName("AppRoot")
        self.setCentralWidget(root_widget)
        root = QHBoxLayout(root_widget)
        self._root_layout = root
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._sidebar = self._build_sidebar()
        root.addWidget(self._sidebar)

        content = QWidget()
        content.setObjectName("ContentRoot")
        self._content_widget = content
        content_layout = QVBoxLayout(content)
        self._content_layout = content_layout
        content_layout.setContentsMargins(32, 25, 32, 24)
        content_layout.setSpacing(0)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_translate_page())
        self.stack.addWidget(self._build_dictionaries_page())
        self.stack.addWidget(self._build_history_page())
        self.stack.addWidget(self._build_settings_page())
        self.stack.currentChanged.connect(self._on_page_changed)
        content_layout.addWidget(self.stack)
        root.addWidget(content, 1)
        self.toast = Toast(self)
        self._nav_buttons[PAGE_TRANSLATE].setChecked(True)
        self._build_menus()

    # ------------------------------------------------------------ menus

    def _make_action(
        self,
        text: str,
        slot=None,
        *,
        shortcut: str | None = None,
        checkable: bool = False,
        checked: bool = False,
        tip: str = "",
    ) -> QAction:
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if checkable:
            action.setCheckable(True)
            action.setChecked(checked)
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)
        if slot is not None:
            if checkable:
                action.triggered.connect(slot)
            else:
                action.triggered.connect(lambda checked=False, fn=slot: fn())
        return action

    def _build_menus(self) -> None:
        bar = self.menuBar()
        bar.setObjectName("MainMenuBar")

        file_menu = bar.addMenu("文件")
        self.action_open_data_dir = self._make_action("打开数据目录", self._open_data_dir)
        self.action_quit = self._make_action("退出", self.close, shortcut="Ctrl+Q")
        file_menu.addAction(self.action_open_data_dir)
        file_menu.addSeparator()
        file_menu.addAction(self.action_quit)

        edit_menu = bar.addMenu("编辑")
        self.action_clear_input = self._make_action("清空原文", self._clear_input)
        self.action_copy_result = self._make_action("复制译文", self._copy_result, shortcut="Ctrl+Shift+C")
        self.action_copy_result.setEnabled(False)
        edit_menu.addAction(self.action_clear_input)
        edit_menu.addAction(self.action_copy_result)

        translate_menu = bar.addMenu("翻译")
        self.action_translate = self._make_action(
            "开始翻译", self._translate_clicked, tip="翻译工作台中的原文；也可在输入框按 Ctrl + Enter。"
        )
        translate_menu.addAction(self.action_translate)
        translate_menu.addSeparator()
        mode_menu = translate_menu.addMenu("翻译模式")
        self._mode_group = QActionGroup(self)
        self._mode_group.setExclusive(True)
        current_mode = normalize_translate_mode(self.config.get("translate_mode"))
        self.mode_actions: dict[str, QAction] = {}
        for key, label in (
            ("smart", "智能（推荐）"),
            ("neural", "本地神经"),
            ("dictionary", "本地词典"),
            ("deepseek", "DeepSeek"),
        ):
            action = self._make_action(
                label,
                lambda checked=False, mode=key: self._select_mode_from_menu(mode),
                checkable=True,
                checked=key == current_mode,
            )
            self._mode_group.addAction(action)
            self.mode_actions[key] = action
            mode_menu.addAction(action)

        dictionary_menu = bar.addMenu("词典")
        self.action_page_dictionaries = self._make_action(
            "我的词典", lambda: self._go_to_page(PAGE_DICTIONARIES)
        )
        self.action_new_dictionary = self._make_action("新建词典…", self._new_dictionary)
        self.action_import_dictionary = self._make_action("导入词典…", self._import_dictionary)
        self.action_download_template = self._make_action("下载 CSV 模板", self._download_template)
        dictionary_menu.addAction(self.action_page_dictionaries)
        dictionary_menu.addSeparator()
        dictionary_menu.addAction(self.action_new_dictionary)
        dictionary_menu.addAction(self.action_import_dictionary)
        dictionary_menu.addAction(self.action_download_template)

        history_menu = bar.addMenu("记录")
        self.action_page_history = self._make_action("翻译记录", lambda: self._go_to_page(PAGE_HISTORY))
        self.action_clear_history = self._make_action("清空翻译记录", self._clear_history)
        history_menu.addAction(self.action_page_history)
        history_menu.addSeparator()
        history_menu.addAction(self.action_clear_history)

        view_menu = bar.addMenu("视图")
        self.action_page_translate = self._make_action(
            "翻译工作台", lambda: self._go_to_page(PAGE_TRANSLATE), shortcut="Ctrl+1"
        )
        self.action_page_dictionaries.setShortcut(QKeySequence("Ctrl+2"))
        self.action_page_history.setShortcut(QKeySequence("Ctrl+3"))
        self.action_page_settings = self._make_action(
            "设置", lambda: self._go_to_page(PAGE_SETTINGS), shortcut="Ctrl+4"
        )
        view_menu.addAction(self.action_page_translate)
        view_menu.addAction(self.action_page_dictionaries)
        view_menu.addAction(self.action_page_history)
        view_menu.addAction(self.action_page_settings)

        settings_menu = bar.addMenu("设置")
        self.action_settings = self._make_action("打开设置", lambda: self._go_to_page(PAGE_SETTINGS))
        self.action_test_connection = self._make_action("测试 DeepSeek 连接", self._test_connection)
        settings_menu.addAction(self.action_settings)
        settings_menu.addAction(self.action_test_connection)

        help_menu = bar.addMenu("帮助")
        self.action_about = self._make_action("关于译镜", self._show_about)
        help_menu.addAction(self.action_about)

    def _select_mode_from_menu(self, mode: str) -> None:
        self.mode_switch.set_value(mode)
        self._on_mode_changed(mode)

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "关于译镜 LexiLens",
            f"<b>译镜 LexiLens</b> {__version__}<br>"
            "本地优先的桌面翻译工作台：OPUS-MT 本地神经整句翻译、本地词典查词与可选 DeepSeek。",
        )

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(232)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(20, 26, 20, 22)
        layout.setSpacing(8)
        brand = QHBoxLayout()
        brand.setSpacing(11)
        logo = QLabel()
        logo.setPixmap(logo_pixmap("translator", 48))
        logo.setFixedSize(48, 48)
        brand.addWidget(logo)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        brand_title = QLabel("译镜")
        brand_title.setObjectName("BrandTitle")
        brand_sub = QLabel("LEXILENS")
        brand_sub.setObjectName("BrandSub")
        brand_text.addWidget(brand_title)
        brand_text.addWidget(brand_sub)
        brand.addLayout(brand_text)
        brand.addStretch(1)
        layout.addLayout(brand)
        layout.addSpacing(32)
        section = QLabel("工作区")
        section.setObjectName("SidebarSection")
        layout.addWidget(section)
        layout.addSpacing(2)
        self._nav_group = []
        self._nav_buttons: list[QPushButton] = []
        for index, (icon_text, label) in enumerate(
            (("文", "翻译工作台"), ("典", "我的词典"), ("录", "翻译记录"), ("设", "设置"))
        ):
            nav = QPushButton(f" {icon_text}    {label}")
            nav.setObjectName("Nav")
            nav.setCheckable(True)
            nav.setCursor(Qt.PointingHandCursor)
            nav.clicked.connect(lambda checked=False, i=index: self._go_to_page(i))
            self._nav_buttons.append(nav)
            self._nav_group.append(nav)
            layout.addWidget(nav)
        layout.addStretch(1)

        info = QFrame()
        info.setObjectName("SidebarInfo")
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(14, 13, 14, 13)
        info_layout.setSpacing(5)
        info_title = QLabel("本地优先")
        info_title.setObjectName("NavFooterStrong")
        info_layout.addWidget(info_title)
        self.sidebar_dict_label = QLabel("")
        self.sidebar_dict_label.setObjectName("NavFooter")
        self.sidebar_dict_label.setWordWrap(True)
        info_layout.addWidget(self.sidebar_dict_label)
        layout.addWidget(info)
        layout.addSpacing(10)
        footer = QLabel(f"译镜 LexiLens  v{__version__}\n本地神经 · 可选 DeepSeek")
        footer.setObjectName("NavFooter")
        layout.addWidget(footer)
        return sidebar

    def _page_head(self, title_text: str, subtitle_text: str) -> tuple[QHBoxLayout, QHBoxLayout]:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        text_col = QVBoxLayout()
        text_col.setSpacing(4)
        title = QLabel(title_text)
        title.setObjectName("PageTitle")
        subtitle = QLabel(subtitle_text)
        subtitle.setObjectName("PageSubtitle")
        text_col.addWidget(title)
        text_col.addWidget(subtitle)
        row.addLayout(text_col)
        row.addStretch(1)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        row.addLayout(actions)
        return row, actions

    # ----------------------------------------------------------- translation

    def _build_translate_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        head, actions = self._page_head("翻译工作台", "查词、整句翻译，都从这里开始。")
        self.dict_chip = QLabel("")
        self.dict_chip.setProperty("badge", "local")
        self.ai_chip = QLabel("")
        self.ai_chip.setProperty("badge", "neutral")
        actions.addWidget(self.dict_chip)
        actions.addWidget(self.ai_chip)
        layout.addLayout(head)

        workspace = QHBoxLayout()
        self._workspace_layout = workspace
        workspace.setSpacing(18)
        self._input_card = self._build_input_card()
        self._result_card = self._build_result_card()
        workspace.addWidget(self._input_card, 1)
        workspace.addWidget(self._result_card, 1)
        layout.addLayout(workspace, 1)
        return page

    def _build_input_card(self) -> QWidget:
        card = Card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 19, 22, 19)
        layout.setSpacing(11)
        top = QHBoxLayout()
        top.setSpacing(8)
        label = QLabel("原文")
        label.setObjectName("CardTitle")
        top.addWidget(label)
        top.addStretch(1)
        self.source_combo = QComboBox()
        self.source_combo.setMinimumWidth(134)
        self.source_combo.setToolTip("选择原文语言；自动识别会依据假名、汉字与字母判断。")
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        top.addWidget(self.source_combo)
        initial_mode = normalize_translate_mode(self.config.get("translate_mode"))
        self.mode_switch = SegmentedControl(
            [("smart", "智能"), ("neural", "神经"), ("dictionary", "词典"), ("deepseek", "DeepSeek")],
            value=initial_mode,
        )
        self.mode_switch.button("smart").setToolTip(
            "智能翻译：已配置 DeepSeek Key 时用 DeepSeek，否则用本地神经整句翻译（英文/日文 → 中文）"
        )
        self.mode_switch.button("neural").setToolTip("本地神经整句翻译：随包 OPUS-MT，离线、不上传原文")
        self.mode_switch.button("dictionary").setToolTip("本地词典：查词、词形与逐词对照")
        self.mode_switch.changed.connect(self._on_mode_changed)
        top.addWidget(self.mode_switch)
        layout.addLayout(top)

        self.key_banner = QFrame()
        self.key_banner.setObjectName("WarnCard")
        banner_layout = QHBoxLayout(self.key_banner)
        banner_layout.setContentsMargins(12, 8, 10, 8)
        banner_layout.setSpacing(8)
        banner_text = QLabel("尚未配置 DeepSeek API Key，翻译前请先完成设置。")
        banner_text.setStyleSheet("color:#8D5714; font-size:12px;")
        banner_text.setWordWrap(True)
        banner_layout.addWidget(banner_text, 1)
        banner_button = button("去设置", "link")
        banner_button.clicked.connect(lambda: self._go_to_page(PAGE_SETTINGS))
        banner_layout.addWidget(banner_button)
        layout.addWidget(self.key_banner)

        self.source_edit = QTextEdit()
        self.source_edit.setObjectName("sourceEdit")
        self.source_edit.setAcceptRichText(False)
        self.source_edit.setPlaceholderText("输入或粘贴日语、英语……\n\n例如：I love programming.\n或：彼女は毎日日本語を勉強しています。")
        self.source_edit.setMinimumHeight(200)
        self.source_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.source_edit.setTabChangesFocus(True)
        self.source_edit.textChanged.connect(self._on_source_text_changed)
        layout.addWidget(self.source_edit, 1)

        info = QHBoxLayout()
        info.setSpacing(8)
        self.char_count = QLabel("0 个字符")
        self.char_count.setObjectName("TinyMuted")
        info.addWidget(self.char_count)
        info.addStretch(1)
        clear_button = button("清空", "ghost")
        clear_button.setProperty("compact", "true")
        clear_button.clicked.connect(self._clear_input)
        info.addWidget(clear_button)
        layout.addLayout(info)

        quick = QHBoxLayout()
        quick.setSpacing(6)
        quick_label = QLabel("快速试试")
        quick_label.setObjectName("TinyMuted")
        quick.addWidget(quick_label)
        for sample, lang in (("こんにちは", "ja"), ("ありがとう", "ja"), ("Hello", "en"), ("How are you?", "en")):
            quick_button = QPushButton(sample)
            quick_button.setProperty("role", "quick")
            quick_button.setCursor(Qt.PointingHandCursor)
            quick_button.clicked.connect(lambda checked=False, text=sample, code=lang: self._use_example(text, code))
            quick.addWidget(quick_button)
        quick.addStretch(1)
        layout.addLayout(quick)

        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        hint = QLabel("Ctrl + Enter 快速翻译")
        hint.setObjectName("TinyMuted")
        bottom.addWidget(hint)
        bottom.addStretch(1)
        self.translate_btn = button("翻译  →", "primary")
        self.translate_btn.setMinimumWidth(132)
        self.translate_btn.clicked.connect(self._translate_clicked)
        bottom.addWidget(self.translate_btn)
        layout.addLayout(bottom)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._translate_clicked)
        return card

    def _build_result_card(self) -> QWidget:
        card = Card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 19, 22, 19)
        layout.setSpacing(11)
        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel("译文")
        title.setObjectName("CardTitle")
        top.addWidget(title)
        self.result_source_badge = QLabel("等待输入")
        self.result_source_badge.setProperty("badge", "neutral")
        top.addWidget(self.result_source_badge)
        self.result_mode_badge = QLabel("—")
        self.result_mode_badge.setProperty("badge", "neutral")
        top.addWidget(self.result_mode_badge)
        top.addStretch(1)
        self.copy_btn = button("复制", "secondary", compact=True)
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy_result)
        top.addWidget(self.copy_btn)
        layout.addLayout(top)

        self.result_stack = QStackedWidget()
        self.result_stack.addWidget(self._build_empty_result())
        self.result_stack.addWidget(self._build_loading_result())
        self.result_stack.addWidget(self._build_text_result())
        self.result_stack.addWidget(self._build_error_result())
        layout.addWidget(self.result_stack, 1)

        self.detail_container = QWidget()
        detail_layout = QVBoxLayout(self.detail_container)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(6)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background:#ECE7DD; border:none;")
        detail_layout.addWidget(divider)
        detail_title_row = QHBoxLayout()
        detail_title_row.setSpacing(8)
        self.detail_title = QLabel("词典释义")
        self.detail_title.setObjectName("CardTitle")
        self.detail_sub = QLabel("")
        self.detail_sub.setObjectName("TinyMuted")
        detail_title_row.addWidget(self.detail_title)
        detail_title_row.addWidget(self.detail_sub)
        detail_title_row.addStretch(1)
        detail_layout.addLayout(detail_title_row)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.NoFrame)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.detail_scroll.setFixedHeight(212)
        self.detail_content = QWidget()
        self.detail_layout = QVBoxLayout(self.detail_content)
        self.detail_layout.setContentsMargins(0, 0, 5, 0)
        self.detail_layout.setSpacing(8)
        self.detail_scroll.setWidget(self.detail_content)
        detail_layout.addWidget(self.detail_scroll)
        self.detail_container.hide()
        layout.addWidget(self.detail_container)
        return card

    @staticmethod
    def _centered_page() -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(10)
        layout.addStretch(1)
        return page, layout

    def _build_empty_result(self) -> QWidget:
        page, layout = self._centered_page()
        badge = QLabel("译")
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(74, 74)
        badge.setStyleSheet(
            "background:#E1F2EE; color:#147D73; border-radius:37px; font-size:33px; font-weight:700;"
        )
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(badge)
        row.addStretch(1)
        layout.addLayout(row)
        title = QLabel("译文会出现在这里")
        title.setProperty("role", "emptyTitle")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        body = QLabel("智能翻译会给出自然的整句译文：\n已配置 DeepSeek 时用 DeepSeek，否则用本地神经模型。\n本地词典适合查词与逐词对照。")
        body.setProperty("role", "emptyBody")
        body.setAlignment(Qt.AlignCenter)
        body.setWordWrap(True)
        layout.addWidget(body)
        layout.addStretch(1)
        return page

    def _build_loading_result(self) -> QWidget:
        page, layout = self._centered_page()
        self.loading_title = QLabel("正在翻译…")
        self.loading_title.setProperty("role", "emptyTitle")
        self.loading_title.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.loading_title)
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setFixedWidth(190)
        bar.setFixedHeight(6)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(bar)
        row.addStretch(1)
        layout.addLayout(row)
        self.loading_sub = QLabel("DeepSeek 正在推敲语气与表达，请稍候。")
        self.loading_sub.setProperty("role", "emptyBody")
        self.loading_sub.setAlignment(Qt.AlignCenter)
        self.loading_sub.setWordWrap(True)
        layout.addWidget(self.loading_sub)
        layout.addStretch(1)
        return page

    def _build_text_result(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 2)
        self.result_text = QTextBrowser()
        self.result_text.setObjectName("resultBrowser")
        self.result_text.setOpenExternalLinks(False)
        self.result_text.setFrameShape(QFrame.NoFrame)
        self.result_text.setPlaceholderText("译文")
        layout.addWidget(self.result_text)
        return page

    def _build_error_result(self) -> QWidget:
        page, layout = self._centered_page()
        mark = QLabel("!")
        mark.setAlignment(Qt.AlignCenter)
        mark.setFixedSize(56, 56)
        mark.setStyleSheet("background:#FBEAE7; color:#BF4B3E; border-radius:28px; font-size:27px; font-weight:700;")
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(mark)
        row.addStretch(1)
        layout.addLayout(row)
        title = QLabel("这次没有翻译成功")
        title.setProperty("role", "emptyTitle")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        self.error_message = QLabel("")
        self.error_message.setProperty("role", "emptyBody")
        self.error_message.setAlignment(Qt.AlignCenter)
        self.error_message.setWordWrap(True)
        layout.addWidget(self.error_message)
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.error_settings_btn = button("检查 DeepSeek 设置", "secondary")
        self.error_settings_btn.clicked.connect(lambda: self._go_to_page(PAGE_SETTINGS))
        button_row.addWidget(self.error_settings_btn)
        button_row.addStretch(1)
        layout.addLayout(button_row)
        layout.addStretch(1)
        return page

    # ----------------------------------------------------------- dictionaries

    def _build_dictionaries_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        head, actions = self._page_head("我的词典", "内置日汉、英汉词典，也可以把任何语言的词典加进来。")
        template_button = button("下载 CSV 模板", "ghost")
        template_button.clicked.connect(self._download_template)
        actions.addWidget(template_button)
        import_button = button("导入词典", "secondary")
        import_button.clicked.connect(self._import_dictionary)
        actions.addWidget(import_button)
        new_button = button("＋ 新建词典", "primary")
        new_button.clicked.connect(self._new_dictionary)
        actions.addWidget(new_button)
        layout.addLayout(head)

        stats = QHBoxLayout()
        stats.setSpacing(12)
        self.stat_dicts, self.stat_dicts_value = self._make_stat_tile("已启用词典")
        self.stat_entries, self.stat_entries_value = self._make_stat_tile("可用本地词条")
        self.stat_languages, self.stat_languages_value = self._make_stat_tile("源语言")
        stats.addWidget(self.stat_dicts)
        stats.addWidget(self.stat_entries)
        stats.addWidget(self.stat_languages)
        layout.addLayout(stats)

        body = QHBoxLayout()
        body.setSpacing(16)
        self.dict_scroll = QScrollArea()
        self.dict_scroll.setWidgetResizable(True)
        self.dict_scroll.setFrameShape(QFrame.NoFrame)
        self.dict_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.dict_list_widget = QWidget()
        self.dict_list_layout = QVBoxLayout(self.dict_list_widget)
        self.dict_list_layout.setContentsMargins(0, 0, 6, 4)
        self.dict_list_layout.setSpacing(11)
        self.dict_scroll.setWidget(self.dict_list_widget)
        body.addWidget(self.dict_scroll, 1)
        body.addWidget(self._build_lookup_panel())
        layout.addLayout(body, 1)
        self._lookup_timer = QTimer(self)
        self._lookup_timer.setSingleShot(True)
        self._lookup_timer.setInterval(180)
        self._lookup_timer.timeout.connect(self._run_lookup)
        return page

    @staticmethod
    def _make_stat_tile(caption: str) -> tuple[QFrame, QLabel]:
        tile = QFrame()
        tile.setObjectName("StatTile")
        layout = QVBoxLayout(tile)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(1)
        value = QLabel("0")
        value.setStyleSheet("font-size:23px; font-weight:700; color:#16353B;")
        label = QLabel(caption)
        label.setObjectName("Muted")
        layout.addWidget(value)
        layout.addWidget(label)
        return tile, value

    def _build_lookup_panel(self) -> QWidget:
        card = Card()
        card.setFixedWidth(326)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 17, 18, 16)
        layout.setSpacing(9)
        title = QLabel("快速查词")
        title.setObjectName("CardTitle")
        layout.addWidget(title)
        hint = QLabel("在已启用的词典中同时查找原文与中文释义。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.lookup_edit = QLineEdit()
        self.lookup_edit.setObjectName("searchEdit")
        self.lookup_edit.setPlaceholderText("输入单词或中文关键词…")
        self.lookup_edit.setClearButtonEnabled(True)
        self.lookup_edit.textChanged.connect(lambda _text: self._lookup_timer.start())
        layout.addWidget(self.lookup_edit)
        self.lookup_count = QLabel("")
        self.lookup_count.setObjectName("TinyMuted")
        layout.addWidget(self.lookup_count)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        container = QWidget()
        self.lookup_layout = QVBoxLayout(container)
        self.lookup_layout.setContentsMargins(0, 0, 4, 0)
        self.lookup_layout.setSpacing(8)
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        return card

    def _reload_dictionaries_page(self) -> None:
        dictionaries = self.repo.all_dictionaries()
        clear_layout(self.dict_list_layout)
        for dictionary in dictionaries:
            self.dict_list_layout.addWidget(self._make_dictionary_card(dictionary))
        if not dictionaries:
            empty = QLabel("还没有词典。点击右上角「新建词典」或「导入词典」开始添加。")
            empty.setObjectName("Muted")
            empty.setWordWrap(True)
            empty.setAlignment(Qt.AlignCenter)
            self.dict_list_layout.addWidget(empty)
        self.dict_list_layout.addStretch(1)

        enabled = self.repo.enabled_dictionaries()
        total_entries = sum(item.count for item in enabled)
        languages = sorted({item.source for item in enabled})
        self.stat_dicts_value.setText(str(len(enabled)))
        self.stat_entries_value.setText(f"{total_entries:,}")
        self.stat_languages_value.setText(str(len(languages)))
        self._run_lookup()

    def _make_dictionary_card(self, dictionary: DictionaryData) -> QWidget:
        card = Card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 15, 18, 14)
        layout.setSpacing(7)
        top = QHBoxLayout()
        top.setSpacing(7)
        name = QLabel(dictionary.name)
        name.setObjectName("CardTitle")
        top.addWidget(name)
        kind_badge = QLabel("内置" if dictionary.builtin else "自定义")
        kind_badge.setProperty("badge", "local" if dictionary.builtin else "coral")
        top.addWidget(kind_badge)
        if not dictionary.enabled:
            disabled_badge = QLabel("已停用")
            disabled_badge.setProperty("badge", "neutral")
            top.addWidget(disabled_badge)
        top.addStretch(1)
        toggle = QPushButton("已启用" if dictionary.enabled else "已停用")
        toggle.setProperty("kind", "toggle")
        toggle.setCheckable(True)
        toggle.setChecked(dictionary.enabled)
        toggle.setCursor(Qt.PointingHandCursor)
        toggle.setToolTip("点击启用或停用这部词典；停用后本地翻译不再使用它。")
        toggle.clicked.connect(
            lambda checked, did=dictionary.id: self._toggle_dictionary(did, checked)
        )
        top.addWidget(toggle)
        layout.addLayout(top)

        description = dictionary.description or "暂无简介。"
        desc = QLabel(description)
        desc.setObjectName("Muted")
        desc.setWordWrap(True)
        desc.setMaximumHeight(38)
        layout.addWidget(desc)

        summary = QLabel(
            f"{language_label(dictionary.source)} → 中文  ·  {dictionary.count:,} 条词条"
            + (f"  ·  {dictionary.license}" if dictionary.license else "")
        )
        summary.setObjectName("TinyMuted")
        layout.addWidget(summary)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        view = button("编辑词典" if not dictionary.builtin else "查看词典", "secondary", compact=True)
        view.clicked.connect(lambda checked=False, did=dictionary.id: self._open_dictionary(did))
        tools.addWidget(view)
        export = button("导出", "ghost", compact=True)
        export.clicked.connect(lambda checked=False, did=dictionary.id: self._export_dictionary(did))
        tools.addWidget(export)
        tools.addStretch(1)
        if not dictionary.builtin:
            delete = button("删除", "dangerGhost", compact=True)
            delete.clicked.connect(lambda checked=False, did=dictionary.id: self._delete_dictionary(did))
            tools.addWidget(delete)
        layout.addLayout(tools)
        return card

    def _toggle_dictionary(self, dictionary_id: str, enabled: bool) -> None:
        self.repo.set_enabled(dictionary_id, enabled)
        dictionary = self.repo.get(dictionary_id)
        if dictionary:
            self.toast.show_message(f"已{'启用' if enabled else '停用'}「{dictionary.name}」")
        self._refresh_language_combo()
        self._refresh_meta()
        self._reload_dictionaries_page()
        self._refresh_key_banner()

    def _new_dictionary(self) -> None:
        dialog = NewDictionaryDialog(self.repo, self)
        if dialog.exec() == dialog.Accepted and dialog.created is not None:
            self._refresh_after_dictionary_change()
            editor = DictionaryDialog(self.repo, dialog.created, self)
            editor.exec()
            self._refresh_after_dictionary_change()
            self.toast.show_message(f"词典「{dialog.created.name}」已创建")

    def _import_dictionary(self) -> None:
        dialog = ImportDialog(self.repo, self)
        if dialog.exec() == dialog.Accepted and dialog.imported is not None:
            self._refresh_after_dictionary_change()
            self.toast.show_message(f"已导入「{dialog.imported.name}」，共 {dialog.imported.count:,} 条词条")

    def _open_dictionary(self, dictionary_id: str) -> None:
        dictionary = self.repo.get(dictionary_id)
        if not dictionary:
            return
        dialog = DictionaryDialog(self.repo, dictionary, self)
        if dialog.exec() == dialog.Accepted:
            self._refresh_after_dictionary_change()
            self.toast.show_message(f"词典「{dialog.dictionary.name}」已保存")

    def _delete_dictionary(self, dictionary_id: str) -> None:
        dictionary = self.repo.get(dictionary_id)
        if not dictionary or dictionary.builtin:
            return
        if not confirm_dialog(self, "删除词典", f"确定删除自定义词典「{dictionary.name}」吗？\n其中的 {dictionary.count:,} 条词条也会一并删除，且无法恢复。", "删除词典"):
            return
        try:
            self.repo.delete_user_dictionary(dictionary_id)
        except Exception as exc:
            QMessageBox.warning(self, "无法删除", str(exc))
            return
        self._refresh_after_dictionary_change()
        self.toast.show_message(f"已删除「{dictionary.name}」")

    def _export_dictionary(self, dictionary_id: str) -> None:
        dictionary = self.repo.get(dictionary_id)
        if not dictionary:
            return
        safe = re.sub(r'[\\/:*?"<>|]+', "_", dictionary.name)
        path, selected_filter = QFileDialog.getSaveFileName(
            self, "导出词典", str(Path.home() / f"{safe}.json"),
            "LexiLens JSON 词典 (*.json);;CSV 表格 (*.csv)",
        )
        if not path:
            return
        if selected_filter.startswith("CSV") and not path.lower().endswith(".csv"):
            path += ".csv"
        elif selected_filter.startswith("LexiLens") and not path.lower().endswith(".json"):
            path += ".json"
        try:
            self.repo.export_dictionary(dictionary_id, path)
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.toast.show_message(f"已导出到 {Path(path).name}")

    def _download_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "保存 CSV 词典模板", str(Path.home() / "LexiLens_词典模板.csv"), "CSV 表格 (*.csv)"
        )
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            self.repo.write_template_csv(path)
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.toast.show_message(f"模板已保存到 {Path(path).name}")

    def _refresh_after_dictionary_change(self) -> None:
        self._refresh_language_combo()
        self._reload_dictionaries_page()
        self._refresh_meta()
        self._refresh_key_banner()

    def _run_lookup(self) -> None:
        if not hasattr(self, "lookup_layout"):
            return
        needle = self.lookup_edit.text().strip()
        clear_layout(self.lookup_layout)
        if not needle:
            self.lookup_count.setText("")
            hint = QLabel("输入英文、日文或中文，例如 love、勉強、谢谢。")
            hint.setObjectName("Muted")
            hint.setWordWrap(True)
            self.lookup_layout.addWidget(hint)
            self.lookup_layout.addStretch(1)
            return
        results = self.repo.search(needle, limit=80)
        if not results:
            self.lookup_count.setText("0 条结果")
            hint = QLabel("没有找到匹配词条。可以检查词典是否已启用，或导入包含这个词的词典。")
            hint.setObjectName("Muted")
            hint.setWordWrap(True)
            self.lookup_layout.addWidget(hint)
            self.lookup_layout.addStretch(1)
            return
        self.lookup_count.setText(f"找到 {len(results)} 条（最多显示 80 条）")
        for entry, dictionary in results[:80]:
            row = QFrame()
            row.setObjectName("SoftCard")
            row_layout = QVBoxLayout(row)
            row_layout.setContentsMargins(11, 8, 11, 8)
            row_layout.setSpacing(2)
            top = QHBoxLayout()
            top.setSpacing(6)
            term = QLabel(entry.source)
            term.setStyleSheet("font-size:14px; font-weight:700; color:#173038;")
            top.addWidget(term)
            pronunciation = entry.phonetic or entry.reading
            if pronunciation:
                pron = QLabel(pronunciation)
                pron.setObjectName("TinyMuted")
                top.addWidget(pron)
            top.addStretch(1)
            row_layout.addLayout(top)
            gloss = QLabel(entry.gloss)
            gloss.setWordWrap(True)
            gloss.setStyleSheet("font-size:13px; color:#1F4247;")
            row_layout.addWidget(gloss)
            source_label = QLabel(dictionary.name)
            source_label.setObjectName("TinyMuted")
            row_layout.addWidget(source_label)
            self.lookup_layout.addWidget(row)
        self.lookup_layout.addStretch(1)

    # ---------------------------------------------------------------- history

    def _build_history_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        head, actions = self._page_head("翻译记录", "最近 120 条翻译保存在本机，截屏工具的记录也会出现在这里。")
        self.history_filter = QComboBox()
        self.history_filter.addItem("全部来源", "all")
        self.history_filter.addItem("翻译工作台", "translator")
        self.history_filter.addItem("截屏取词", "ocr")
        self.history_filter.currentIndexChanged.connect(self._refresh_history)
        actions.addWidget(self.history_filter)
        clear_button = button("清空记录", "dangerGhost")
        clear_button.clicked.connect(self._clear_history)
        actions.addWidget(clear_button)
        layout.addLayout(head)
        self.history_scroll = QScrollArea()
        self.history_scroll.setWidgetResizable(True)
        self.history_scroll.setFrameShape(QFrame.NoFrame)
        self.history_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history_container = QWidget()
        self.history_layout = QVBoxLayout(self.history_container)
        self.history_layout.setContentsMargins(0, 0, 6, 4)
        self.history_layout.setSpacing(11)
        self.history_scroll.setWidget(self.history_container)
        layout.addWidget(self.history_scroll, 1)
        return page

    def _refresh_history(self) -> None:
        if not hasattr(self, "history_layout"):
            return
        selected = self.history_filter.currentData() or "all"
        items = [item for item in self.history.items() if selected == "all" or item.origin == selected]
        clear_layout(self.history_layout)
        if not items:
            empty = Card()
            empty_layout = QVBoxLayout(empty)
            empty_layout.setContentsMargins(28, 42, 28, 42)
            empty_layout.setSpacing(7)
            title = QLabel("还没有翻译记录")
            title.setProperty("role", "emptyTitle")
            title.setAlignment(Qt.AlignCenter)
            empty_layout.addWidget(title)
            hint = QLabel("在翻译工作台完成一次翻译，或用截屏取词工具识别一段文字，记录就会出现在这里。")
            hint.setProperty("role", "emptyBody")
            hint.setAlignment(Qt.AlignCenter)
            hint.setWordWrap(True)
            empty_layout.addWidget(hint)
            self.history_layout.addWidget(empty)
            self.history_layout.addStretch(1)
            return
        for item in items:
            self.history_layout.addWidget(self._make_history_card(item))
        self.history_layout.addStretch(1)

    def _make_history_card(self, item: HistoryItem) -> QWidget:
        card = Card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 13, 18, 13)
        layout.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(6)
        origin_badge = QLabel("截屏取词" if item.origin == "ocr" else "翻译工作台")
        origin_badge.setProperty("badge", "coral" if item.origin == "ocr" else "local")
        top.addWidget(origin_badge)
        mode_badge = QLabel(
            "DeepSeek" if item.mode == "deepseek"
            else "本地神经" if item.mode == "neural"
            else "本地词典"
        )
        mode_badge.setProperty("badge", "deepseek" if item.mode == "deepseek" else "neutral")
        top.addWidget(mode_badge)
        lang_badge = QLabel(f"{language_label(item.source_lang)} → 中文")
        lang_badge.setProperty("badge", "neutral")
        top.addWidget(lang_badge)
        time_label = QLabel(item.display_time())
        time_label.setObjectName("TinyMuted")
        top.addWidget(time_label)
        top.addStretch(1)
        reuse = button("重新使用", "ghost", compact=True)
        reuse.clicked.connect(lambda checked=False, record=item: self._reuse_history(record))
        top.addWidget(reuse)
        copy = button("复制", "ghost", compact=True)
        copy.clicked.connect(lambda checked=False, record=item: self._copy_history(record))
        top.addWidget(copy)
        delete = button("删除", "dangerGhost", compact=True)
        delete.clicked.connect(lambda checked=False, record=item: self._delete_history(record))
        top.addWidget(delete)
        layout.addLayout(top)

        source = QLabel(item.source_text.replace("\n", "  ") or "（无原文）")
        source.setStyleSheet("font-size:13px; color:#65787B;")
        source.setWordWrap(True)
        source.setMaximumHeight(44)
        layout.addWidget(source)
        translated = QLabel(item.translated_text.replace("\n", "  ") or "（尚未翻译）")
        translated.setStyleSheet("font-size:16px; color:#173038; font-weight:500;")
        translated.setWordWrap(True)
        translated.setMaximumHeight(70)
        layout.addWidget(translated)
        return card

    def _reuse_history(self, item: HistoryItem) -> None:
        self.source_edit.setPlainText(item.source_text)
        index = self.source_combo.findData(item.source_lang)
        if index >= 0:
            self.source_combo.setCurrentIndex(index)
        self.mode_switch.set_value(item.mode if item.mode in {"local", "deepseek"} else "local")
        self._on_mode_changed(self.mode_switch.value())
        self._go_to_page(PAGE_TRANSLATE)
        self.source_edit.setFocus()
        self.toast.show_message("已载入原文，可修改后再次翻译")

    def _copy_history(self, item: HistoryItem) -> None:
        QApplication.clipboard().setText(item.translated_text or item.source_text)
        self.toast.show_message("已复制译文" if item.translated_text else "已复制原文")

    def _delete_history(self, item: HistoryItem) -> None:
        self.history.delete(item.id)
        self._refresh_history()
        self.toast.show_message("已删除这条记录")

    def _clear_history(self) -> None:
        filter_key = self.history_filter.currentData() or "all"
        scope = None if filter_key == "all" else filter_key
        if not self.history.items():
            self.toast.show_message("目前没有翻译记录")
            return
        text = "确定清空全部翻译记录吗？此操作无法撤销。" if scope is None else "确定清空当前来源的翻译记录吗？此操作无法撤销。"
        if not confirm_dialog(self, "清空翻译记录", text, "清空记录"):
            return
        self.history.clear(scope)
        self._refresh_history()
        self.toast.show_message("翻译记录已清空")

    # --------------------------------------------------------------- settings

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(14)
        head, _ = self._page_head("设置", "配置 DeepSeek 翻译，管理密钥与本地数据。")
        page_layout.addLayout(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        container = QWidget()
        scroll.setWidget(container)
        outer = QHBoxLayout(container)
        outer.setContentsMargins(0, 0, 6, 4)
        outer.setSpacing(0)
        column = QWidget()
        column.setMaximumWidth(900)
        column.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        outer.addWidget(column, 1)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(13)

        deepseek_card = Card()
        dlay = QVBoxLayout(deepseek_card)
        dlay.setContentsMargins(22, 19, 22, 20)
        dlay.setSpacing(10)
        title_row = QHBoxLayout()
        ds_title = QLabel("DeepSeek 翻译")
        ds_title.setObjectName("SectionTitle")
        title_row.addWidget(ds_title)
        title_row.addStretch(1)
        self.key_status_badge = QLabel("")
        title_row.addWidget(self.key_status_badge)
        dlay.addLayout(title_row)
        desc = QLabel("本地神经翻译与本地词典完全离线；只有在选择 DeepSeek（或智能翻译且已配置 Key）时，原文才会通过 HTTPS 发送到所配置的 API 地址。")
        desc.setObjectName("Muted")
        desc.setWordWrap(True)
        dlay.addWidget(desc)

        key_label = QLabel("API Key")
        key_label.setProperty("role", "eyebrow")
        dlay.addWidget(key_label)
        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("sk-…（粘贴你的 DeepSeek API Key）")
        key_row.addWidget(self.key_edit, 1)
        self.show_key_btn = button("显示", "soft", compact=True)
        self.show_key_btn.setCheckable(True)
        self.show_key_btn.toggled.connect(self._toggle_key_visibility)
        key_row.addWidget(self.show_key_btn)
        self.clear_key_btn = button("清除已保存 Key", "dangerGhost", compact=True)
        self.clear_key_btn.clicked.connect(self._clear_saved_key)
        key_row.addWidget(self.clear_key_btn)
        dlay.addLayout(key_row)
        self.key_help = QLabel("")
        self.key_help.setObjectName("TinyMuted")
        self.key_help.setWordWrap(True)
        dlay.addWidget(self.key_help)

        fields = QHBoxLayout()
        fields.setSpacing(12)
        url_col = QVBoxLayout()
        url_col.setSpacing(5)
        url_label = QLabel("API 地址")
        url_label.setProperty("role", "eyebrow")
        self.base_url_edit = QLineEdit()
        self.base_url_edit.setPlaceholderText("https://api.deepseek.com")
        url_col.addWidget(url_label)
        url_col.addWidget(self.base_url_edit)
        fields.addLayout(url_col, 3)
        model_col = QVBoxLayout()
        model_col.setSpacing(5)
        model_label = QLabel("模型")
        model_label.setProperty("role", "eyebrow")
        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("deepseek-chat")
        model_col.addWidget(model_label)
        model_col.addWidget(self.model_edit)
        fields.addLayout(model_col, 2)
        dlay.addLayout(fields)

        links = QLabel(
            '在 <a href="https://platform.deepseek.com/api_keys" style="color:#147D73;">DeepSeek 开放平台</a> 创建 API Key。'
            '  地址可填写官方地址或兼容的 OpenAI Chat Completions 网关。'
        )
        links.setObjectName("Muted")
        links.setOpenExternalLinks(True)
        links.setWordWrap(True)
        dlay.addWidget(links)
        actions = QHBoxLayout()
        actions.setSpacing(9)
        save_button = button("保存设置", "primary")
        save_button.clicked.connect(self._save_settings)
        actions.addWidget(save_button)
        self.test_button = button("测试连接", "secondary")
        self.test_button.clicked.connect(self._test_connection)
        actions.addWidget(self.test_button)
        self.test_result = QLabel("")
        self.test_result.setObjectName("Muted")
        self.test_result.setWordWrap(True)
        actions.addWidget(self.test_result, 1)
        dlay.addLayout(actions)
        layout.addWidget(deepseek_card)

        privacy_card = Card()
        playout = QVBoxLayout(privacy_card)
        playout.setContentsMargins(22, 18, 22, 19)
        playout.setSpacing(9)
        p_title = QLabel("数据与隐私")
        p_title.setObjectName("SectionTitle")
        playout.addWidget(p_title)
        p_text = QLabel(
            "• API Key 由 Windows DPAPI 以当前用户身份加密后保存，不会写进日志或配置明文。\n"
            "• 本地神经翻译、本地词典、截屏与文字识别都在本机完成，不消耗网络流量。\n"
            "• 翻译记录、截图和自建词典保存在下面的数据目录；可在「翻译记录」中逐条删除或清空。\n"
            "• 若设置了环境变量 DEEPSEEK_API_KEY，它的优先级高于这里保存的 Key。"
        )
        p_text.setObjectName("Muted")
        p_text.setWordWrap(True)
        p_text.setStyleSheet("line-height: 1.5;")
        playout.addWidget(p_text)
        path_label = QLabel("数据目录")
        path_label.setProperty("role", "eyebrow")
        playout.addWidget(path_label)
        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        self.data_path_edit = QLineEdit(str(ensure_home()))
        self.data_path_edit.setReadOnly(True)
        path_row.addWidget(self.data_path_edit, 1)
        open_button = button("打开数据目录", "secondary")
        open_button.clicked.connect(self._open_data_dir)
        path_row.addWidget(open_button)
        playout.addLayout(path_row)
        layout.addWidget(privacy_card)
        about = QLabel(f"译镜 LexiLens {__version__}  ·  本地神经整句翻译 + 可选 DeepSeek + 实时选区翻译")
        about.setObjectName("TinyMuted")
        about.setAlignment(Qt.AlignCenter)
        layout.addWidget(about)
        layout.addStretch(1)
        page_layout.addWidget(scroll, 1)
        return page

    def _load_settings_fields(self) -> None:
        self.base_url_edit.setText(str(self.config.get("deepseek_base_url") or "https://api.deepseek.com"))
        self.model_edit.setText(str(self.config.get("deepseek_model") or "deepseek-chat"))
        self.key_edit.clear()
        self._update_key_status()

    def _update_key_status(self) -> None:
        if not hasattr(self, "key_status_badge"):
            return
        source = self.config.api_key_source()
        if source == "env":
            self.key_status_badge.setText("来自环境变量 DEEPSEEK_API_KEY")
            self.key_status_badge.setProperty("badge", "blue")
            self.key_help.setText("当前使用环境变量中的 Key，它的优先级高于本页保存的 Key。")
            self.key_edit.setPlaceholderText("（可选）在这里保存另一个 Key 备用")
            self.clear_key_btn.setVisible(bool(str(self.config.get("deepseek_api_key_enc") or "")))
        elif source == "saved":
            self.key_status_badge.setText("已安全保存")
            self.key_status_badge.setProperty("badge", "success")
            self.key_help.setText("已用 Windows DPAPI 加密保存。留空 Key 输入框并保存，会保留现有 Key；填写新值则替换。")
            self.key_edit.setPlaceholderText("已保存，留空保持不变；输入新 Key 可替换")
            self.clear_key_btn.show()
        else:
            self.key_status_badge.setText("尚未配置")
            self.key_status_badge.setProperty("badge", "warn")
            self.key_help.setText("API Key 只保存在本机，并用 Windows DPAPI 加密。DeepSeek 模式需要它；本地词典不需要。")
            self.key_edit.setPlaceholderText("sk-…（粘贴你的 DeepSeek API Key）")
            self.clear_key_btn.hide()
        self._repolish(self.key_status_badge)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()

    def _toggle_key_visibility(self, visible: bool) -> None:
        self.key_edit.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password)
        self.show_key_btn.setText("隐藏" if visible else "显示")

    def _save_settings(self) -> None:
        base_url = self.base_url_edit.text().strip() or "https://api.deepseek.com"
        model = self.model_edit.text().strip() or "deepseek-chat"
        if not re.match(r"^https?://", base_url, re.I):
            self._set_test_result("API 地址必须以 http:// 或 https:// 开头。", "error")
            self.base_url_edit.setFocus()
            return
        new_key = self.key_edit.text().strip()
        try:
            if new_key:
                self.config.set_api_key(new_key)
            self.config.update({"deepseek_base_url": base_url, "deepseek_model": model})
        except Exception as exc:
            self._set_test_result(f"保存失败：{exc}", "error")
            return
        self.key_edit.clear()
        self.show_key_btn.setChecked(False)
        self._update_key_status()
        self._refresh_key_banner()
        self._refresh_meta()
        self._set_test_result("设置已保存。", "success")
        self.toast.show_message("设置已保存")

    def _test_connection(self) -> None:
        base_url = self.base_url_edit.text().strip() or "https://api.deepseek.com"
        model = self.model_edit.text().strip() or "deepseek-chat"
        if not re.match(r"^https?://", base_url, re.I):
            self._set_test_result("API 地址必须以 http:// 或 https:// 开头。", "error")
            return
        key = self.key_edit.text().strip() or self.config.api_key()
        if not key:
            self._set_test_result("请先填写并保存 API Key，再测试连接。", "error")
            self.key_edit.setFocus()
            return
        self.test_button.setEnabled(False)
        self._set_test_result("正在连接 DeepSeek…", "neutral")
        worker = DeepSeekTestWorker(self.service, key, base_url, model, self)
        self._threads.add(worker)
        worker.done.connect(self._on_test_done)
        worker.failed.connect(self._on_test_failed)
        worker.finished.connect(lambda w=worker: self._thread_finished(w))
        worker.start()

    def _on_test_done(self, text: str, elapsed: int) -> None:
        self.test_button.setEnabled(True)
        self._set_test_result(f"连接成功 · {elapsed} ms · “{text[:40]}”", "success")

    def _on_test_failed(self, message: str) -> None:
        self.test_button.setEnabled(True)
        self._set_test_result(message, "error")

    def _set_test_result(self, text: str, kind: str) -> None:
        colors = {"success": "#187A5B", "error": "#BF4B3E", "neutral": "#6E7F82"}
        self.test_result.setStyleSheet(f"color:{colors.get(kind, colors['neutral'])}; font-size:12px;")
        self.test_result.setText(text)

    def _clear_saved_key(self) -> None:
        if not confirm_dialog(self, "清除已保存的 API Key", "确定清除本机保存的 DeepSeek API Key 吗？环境变量不受影响。", "清除 Key"):
            return
        try:
            self.config.set_api_key("")
        except Exception as exc:
            self._set_test_result(f"清除失败：{exc}", "error")
            return
        self.key_edit.clear()
        self._update_key_status()
        self._refresh_key_banner()
        self._refresh_meta()
        self._set_test_result("已清除本机保存的 API Key。", "success")
        self.toast.show_message("已清除保存的 API Key")

    def _open_data_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(ensure_home())))

    # ------------------------------------------------------------- translate UI

    def _refresh_language_combo(self) -> None:
        if not hasattr(self, "source_combo"):
            return
        current = self.source_combo.currentData() if self.source_combo.count() else self.config.get("source_lang", "auto")
        labels: dict[str, str] = {}
        for dictionary in self.repo.all_dictionaries():
            if dictionary.source not in labels:
                labels[dictionary.source] = language_label(dictionary.source)
                if dictionary.source not in {"en", "ja"} and dictionary.source_label:
                    labels[dictionary.source] = dictionary.source_label
        codes = self.repo.source_codes()
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        self.source_combo.addItem("自动识别", "auto")
        for code in codes:
            self.source_combo.addItem(labels.get(code, language_label(code)), code)
        if current is None:
            current = "auto"
        index = self.source_combo.findData(current)
        if index < 0:
            config_source = str(self.config.get("source_lang") or "auto")
            index = self.source_combo.findData(config_source)
        self.source_combo.setCurrentIndex(index if index >= 0 else 0)
        self.source_combo.blockSignals(False)
        if self.source_combo.currentData() != self.config.get("source_lang"):
            self.config.set("source_lang", self.source_combo.currentData() or "auto")

    def _refresh_meta(self) -> None:
        enabled = self.repo.enabled_dictionaries()
        entries = sum(item.count for item in enabled)
        self.dict_chip.setText(f"本地词典 · {len(enabled)} 部 / {entries:,} 词条")
        self.dict_chip.setProperty("badge", "local" if enabled else "warn")
        self._repolish(self.dict_chip)
        has_ai = self.config.has_api_key()
        self.ai_chip.setText("DeepSeek 已配置" if has_ai else "DeepSeek 未配置")
        self.ai_chip.setProperty("badge", "blue" if has_ai else "neutral")
        self._repolish(self.ai_chip)
        self.sidebar_dict_label.setText(
            f"{len(enabled)} 部词典已启用\n{entries:,} 条词条可离线查询\nDeepSeek：{'已就绪' if has_ai else '尚未配置'}"
        )

    def _refresh_key_banner(self) -> None:
        if not hasattr(self, "key_banner"):
            return
        needs_key = self.mode_switch.value() == "deepseek" and not self.config.has_api_key()
        self.key_banner.setVisible(needs_key)

    def _on_source_changed(self, _index: int) -> None:
        code = self.source_combo.currentData() or "auto"
        if code != self.config.get("source_lang"):
            self.config.set("source_lang", code)

    def _on_mode_changed(self, mode: str) -> None:
        if mode != self.config.get("translate_mode"):
            self.config.set("translate_mode", mode)
        if hasattr(self, "mode_actions"):
            action = self.mode_actions.get(mode)
            if action is not None:
                action.setChecked(True)
        self._refresh_key_banner()
        if mode == "deepseek" and self.mode_switch.value() == "deepseek" and not self.config.has_api_key():
            self.toast.show_message("DeepSeek 尚未配置 API Key，可以在「设置」中填写")
        elif mode == "smart" and not self.config.has_api_key():
            self.toast.show_message("未配置 DeepSeek：智能翻译会使用本地神经整句翻译（英语/日语 → 中文）")

    def _on_source_text_changed(self) -> None:
        count = len(self.source_edit.toPlainText())
        limit = MAX_DEEPSEEK_CHARS if self.mode_switch.value() == "deepseek" else MAX_LOCAL_CHARS
        self.char_count.setText(f"{count:,} 个字符  ·  上限 {limit:,}")

    def _clear_input(self) -> None:
        self.source_edit.clear()
        self.source_edit.setFocus()

    def _use_example(self, text: str, language: str) -> None:
        self.source_edit.setPlainText(text)
        index = self.source_combo.findData(language)
        if index < 0:
            index = self.source_combo.findData("auto")
        if index >= 0:
            self.source_combo.setCurrentIndex(index)
        self._translate_clicked()

    def _translate_clicked(self) -> None:
        text = self.source_edit.toPlainText().strip()
        if not text:
            self.toast.show_message("请先输入要翻译的文字")
            self.source_edit.setFocus()
            return
        if self.mode_switch.value() == "deepseek" and not self.config.has_api_key():
            self._show_error("尚未配置 DeepSeek API Key。请到「设置」填写并保存，或切换到智能翻译 / 本地神经。", show_settings=True)
            self.toast.show_message("请先在「设置」中配置 DeepSeek API Key")
            return
        self._translate_seq += 1
        seq = self._translate_seq
        mode = self.mode_switch.value()
        source = self.source_combo.currentData() or "auto"
        self._set_busy(True)
        if mode == "deepseek":
            self.loading_title.setText("DeepSeek 正在翻译…")
            self.loading_sub.setText("正在推敲语气与表达，请稍候。")
        elif mode == "neural":
            self.loading_title.setText("本地神经模型正在整句翻译…")
            self.loading_sub.setText("使用随包 OPUS-MT 模型在本机推理，不消耗 DeepSeek 额度。")
        elif mode == "dictionary":
            self.loading_title.setText("正在查词典并逐词对照…")
            self.loading_sub.setText("本地词典适合查词、词形与逐词释义。")
        else:
            self.loading_title.setText("正在整句翻译…")
            self.loading_sub.setText("智能翻译：DeepSeek 可用时优先用它，否则使用本地神经模型。")
        self.result_stack.setCurrentIndex(1)
        self.copy_btn.setEnabled(False)
        if hasattr(self, "action_copy_result"):
            self.action_copy_result.setEnabled(False)
        self.detail_container.hide()
        self.result_source_badge.setText("处理中")
        self.result_source_badge.setProperty("badge", "neutral")
        self._repolish(self.result_source_badge)
        worker = TranslateWorker(self.service, text, mode, source, self)
        self._threads.add(worker)
        worker.done.connect(lambda result, request_id=seq: self._translation_done(request_id, result))
        worker.failed.connect(lambda message, request_id=seq: self._translation_failed(request_id, message))
        worker.finished.connect(lambda w=worker: self._thread_finished(w))
        worker.start()

    def _set_busy(self, busy: bool) -> None:
        self.translate_btn.setEnabled(not busy)
        self.translate_btn.setText("翻译中…" if busy else "翻译  →")
        if hasattr(self, "action_translate"):
            self.action_translate.setEnabled(not busy)
            self.action_translate.setText("翻译中…" if busy else "开始翻译")
        self.source_combo.setEnabled(not busy)
        self.source_edit.setReadOnly(busy)
        self.mode_switch.setEnabled(not busy)
        if busy:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        else:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()

    def _thread_finished(self, worker) -> None:
        self._threads.discard(worker)
        worker.deleteLater()

    def _translation_done(self, seq: int, result: TranslationResult) -> None:
        if seq != self._translate_seq:
            return
        self._set_busy(False)
        self._current_result = result
        self.result_text.setPlainText(result.text)
        self.result_stack.setCurrentIndex(2)
        self.copy_btn.setEnabled(True)
        if hasattr(self, "action_copy_result"):
            self.action_copy_result.setEnabled(True)
        self._set_badge(self.result_source_badge, f"{result.source_display} → 中文", "neutral")
        if result.mode == "deepseek":
            self._set_badge(self.result_mode_badge, f"DeepSeek · {result.model}", "deepseek")
        elif result.mode == "neural":
            self._set_badge(self.result_mode_badge, "本地神经", "local")
        else:
            self._set_badge(self.result_mode_badge, "本地词典", "local")
        self._render_details(result)
        self.history.append(
            source_text=result.source_text,
            translated_text=result.text,
            source_lang=result.source_lang,
            mode=result.mode,
            origin="translator",
            model=result.model,
        )
        self._refresh_history()
        self._on_source_text_changed()

    def _translation_failed(self, seq: int, message: str) -> None:
        if seq != self._translate_seq:
            return
        self._set_busy(False)
        self._show_error(message, show_settings=("API Key" in message or "设置" in message))

    def _show_error(self, message: str, *, show_settings: bool = False) -> None:
        self._current_result = None
        self._set_busy(False)
        self.result_stack.setCurrentIndex(3)
        self.error_message.setText(message)
        self.error_settings_btn.setVisible(show_settings)
        self.copy_btn.setEnabled(False)
        if hasattr(self, "action_copy_result"):
            self.action_copy_result.setEnabled(False)
        self.detail_container.hide()
        self.result_source_badge.setText("未完成")
        self.result_source_badge.setProperty("badge", "error")
        self._repolish(self.result_source_badge)
        self.result_mode_badge.setText("—")
        self.result_mode_badge.setProperty("badge", "neutral")
        self._repolish(self.result_mode_badge)

    def _copy_result(self) -> None:
        if self._current_result:
            QApplication.clipboard().setText(self._current_result.text)
            self.toast.show_message("译文已复制到剪贴板")

    @staticmethod
    def _set_badge(label: QLabel, text: str, kind: str) -> None:
        label.setText(text)
        label.setProperty("badge", kind)
        label.style().unpolish(label)
        label.style().polish(label)

    # -------------------------------------------------------------- details

    def _clear_details(self) -> None:
        clear_layout(self.detail_layout)

    def _render_details(self, result: TranslationResult) -> None:
        self._clear_details()
        if result.mode in {"neural", "deepseek"} and not result.segments and not result.hits:
            self.detail_title.setText("翻译说明")
            self.detail_sub.setText(result.model or ("DeepSeek" if result.mode == "deepseek" else "本地神经模型"))
            note = QLabel("  ".join(result.notes) if result.notes else "整句翻译结果。")
            note.setObjectName("Muted")
            note.setWordWrap(True)
            note.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.detail_layout.addWidget(note)
            self.detail_layout.addStretch(1)
            self.detail_container.show()
            return
        if result.exact and result.hits:
            self.detail_title.setText("词典释义")
            self.detail_sub.setText(f"精确命中 {len(result.hits)} 部词典")
            for hit in result.hits:
                self.detail_layout.addWidget(self._make_hit_card(hit))
        else:
            self.detail_title.setText("逐词对照")
            visible = [seg for seg in result.segments if seg.kind not in {"space", "break"}]
            matched = sum(1 for seg in visible if seg.matched and seg.kind not in {"punctuation"})
            self.detail_sub.setText(f"匹配 {matched} 个词条" + (f" · {result.untranslated} 处未收录" if result.untranslated else ""))
            if visible:
                flow_host = QWidget()
                flow = FlowLayout(flow_host, margin=0, spacing=7)
                for segment in visible[:160]:
                    if segment.kind == "punctuation":
                        continue
                    flow.addWidget(self._make_chip(segment))
                self.detail_layout.addWidget(flow_host)
                if len(visible) > 160:
                    more = QLabel(f"仅显示前 160 个片段（共 {len(visible)} 个）。")
                    more.setObjectName("TinyMuted")
                    self.detail_layout.addWidget(more)
            else:
                no_segments = QLabel("没有可展示的逐词对照。")
                no_segments.setObjectName("Muted")
                self.detail_layout.addWidget(no_segments)
        if result.notes:
            notes = QLabel("  ".join(result.notes))
            notes.setObjectName("Muted")
            notes.setWordWrap(True)
            notes.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.detail_layout.addWidget(notes)
        self.detail_layout.addStretch(1)
        self.detail_container.show()

    @staticmethod
    def _make_hit_card(hit: TranslationHit) -> QWidget:
        card = QFrame()
        card.setObjectName("SoftCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 11)
        layout.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(8)
        name = QLabel(hit.dictionary_name)
        name.setStyleSheet("font-size:11px; font-weight:700; color:#147D73;")
        top.addWidget(name)
        top.addStretch(1)
        entry = hit.entry
        if entry.phonetic or entry.reading:
            pron = QLabel(" / ".join(value for value in (entry.phonetic, entry.reading) if value))
            pron.setObjectName("TinyMuted")
            top.addWidget(pron)
        layout.addLayout(top)
        source = QLabel(entry.source)
        source.setStyleSheet("font-size:17px; font-weight:700; color:#18343B;")
        source.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(source)
        translation = QLabel(entry.translation)
        translation.setStyleSheet("font-size:14px; color:#244247; line-height: 1.5;")
        translation.setWordWrap(True)
        translation.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(translation)
        return card

    @staticmethod
    def _make_chip(segment: Segment) -> QWidget:
        if segment.kind == "unknown":
            background, border, source_color, trans_color = "#FFF1EB", "#F4D3C7", "#B24E37", "#B24E37"
            translation = "未收录"
        elif segment.kind == "particle":
            background, border, source_color, trans_color = "#F4F1EA", "#E8E2D7", "#61767A", "#61767A"
            translation = segment.translation
        else:
            background, border, source_color, trans_color = "#F8F5EE", "#EAE4D8", "#6A7E82", "#143E3D"
            translation = segment.translation
        chip = QFrame()
        chip.setStyleSheet(
            f"QFrame {{ background:{background}; border:1px solid {border}; border-radius:9px; }}"
        )
        chip.setToolTip(
            f"{segment.source} → {segment.translation or '未收录'}"
            + (f"\n词形还原：{segment.base}" if segment.base and segment.base != segment.source else "")
            + (f"\n词典：{segment.dict_name}" if segment.dict_name else "")
        )
        layout = QVBoxLayout(chip)
        layout.setContentsMargins(9, 5, 9, 6)
        layout.setSpacing(1)
        source = QLabel(segment.source)
        source.setStyleSheet(f"font-size:10px; color:{source_color}; border:none; background:transparent;")
        source.setMaximumWidth(190)
        layout.addWidget(source)
        translated = QLabel(translation or segment.translation or "—")
        translated.setStyleSheet(f"font-size:13px; font-weight:600; color:{trans_color}; border:none; background:transparent;")
        translated.setMaximumWidth(210)
        layout.addWidget(translated)
        return chip

    # ------------------------------------------------------------------ nav

    def _go_to_page(self, index: int) -> None:
        if index < 0 or index >= self.stack.count():
            return
        if self.stack.currentIndex() == index:
            self._on_page_changed(index)
        else:
            self.stack.setCurrentIndex(index)

    def _on_page_changed(self, index: int) -> None:
        for i, nav in enumerate(self._nav_buttons):
            nav.setChecked(i == index)
        if index == PAGE_TRANSLATE:
            self._refresh_key_banner()
        elif index == PAGE_DICTIONARIES:
            self._reload_dictionaries_page()
        elif index == PAGE_HISTORY:
            self._refresh_history()
        elif index == PAGE_SETTINGS:
            self._load_settings_fields()
            self._update_key_status()

    # ----------------------------------------------------------- window state

    def _restore_geometry(self) -> None:
        encoded = str(self.config.get("translator_geometry") or "")
        if encoded:
            try:
                self.restoreGeometry(QByteArray.fromBase64(encoded.encode("ascii")))
            except Exception:
                pass

    def _save_geometry(self) -> None:
        try:
            self.config.set(
                "translator_geometry",
                bytes(self.saveGeometry().toBase64()).decode("ascii"),
            )
        except Exception:
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "toast"):
            self.toast.reposition()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() and hasattr(self, "history"):
            try:
                self.config.load()
                self.history.load()
                self.repo.reload()
            except Exception:
                return
            self._refresh_language_combo()
            self._refresh_meta()
            self._refresh_key_banner()
            self._refresh_history()
            self._update_key_status()
            if self.stack.currentIndex() == PAGE_DICTIONARIES:
                self._reload_dictionaries_page()

    def closeEvent(self, event) -> None:  # noqa: N802
        if any(thread.isRunning() for thread in self._threads):
            event.ignore()
            self.toast.show_message("请求尚未完成，请稍候再关闭窗口")
            return
        self._save_geometry()
        event.accept()
