"""Screen-region OCR companion for LexiLens.

The companion reuses the exact ``TranslationService`` and dictionaries owned
by the translator, persists captures/history in the same data directory, and
can launch the translator window for DeepSeek configuration.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import hashlib
import io
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (
    QAbstractNativeEventFilter, QByteArray, QBuffer, QEvent, QIODevice, QProcess, QRect, QSize, QTimer, QUrl, Qt,
)
from PySide6.QtGui import (
    QAction, QActionGroup, QColor, QDesktopServices, QFont, QGuiApplication, QImage, QKeySequence, QPixmap, QShortcut,
)
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QComboBox, QDialog, QFileDialog, QFontComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider,
    QSpinBox, QStackedWidget, QTabBar, QTextBrowser, QVBoxLayout, QWidget,
)

from . import APP_NAME, __version__
from .config import DEFAULT_CONFIG, ConfigStore
from .floating_ball import FloatingBall
from .history import HistoryItem, HistoryStore
from .languages import detect_language, language_label
from .live_panel import LiveTranslationPanel, _luminance, choose_panel_position
from .live_session import LiveSession, grab_live_region
from .modes import engine_label, normalize_ocr_mode
from .ocr_engine import OCR_LANGUAGE_IDS, OCR_LANGUAGE_LABELS, OcrRecognizer, ocr_language_label
from .overlay import RegionSelector
from .paths import captures_dir, ensure_home, is_frozen
from .region_frame import exclude_from_capture
from .service import TranslationService
from .ui.dictionary_dialogs import button, confirm_dialog
from .ui.icons import status_dot
from .ui.recent_lookups import RecentLookupsDialog
from .ui.theme import COLORS
from .ui.widgets import Card, Toast, app_icon, clear_layout, logo_pixmap
from .workers import OcrWorker, TranslateWorker

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
IMAGE_FILTER = "图片 (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff);;所有文件 (*.*)"


def qimage_to_pil(image: QImage):
    from PIL import Image

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return Image.open(io.BytesIO(bytes(data))).convert("RGB").copy()


class GlobalHotkeyFilter(QAbstractNativeEventFilter):
    """Receive WM_HOTKEY for Ctrl+Shift+A even while another app is active."""

    WM_HOTKEY = 0x0312
    HOTKEY_ID = 0x4C4C

    def __init__(self, callback) -> None:
        super().__init__()
        self.callback = callback
        self.registered = False
        self.hwnd: int | None = None
        self.hotkey_name = ""

    def register(self, hwnd: int) -> bool:
        if sys.platform != "win32":
            return False
        user32 = ctypes.windll.user32
        user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        user32.RegisterHotKey.restype = ctypes.c_bool
        user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.UnregisterHotKey.restype = ctypes.c_bool
        self.hwnd = int(hwnd)
        # Ctrl+Shift+A is the advertised shortcut, but it is also very common
        # for screenshot tools and IMEs.  Fall back automatically so the
        # global capture shortcut still works on a busy desktop.
        candidates = [
            (0x0002 | 0x0004 | 0x4000, 0x41, "Ctrl + Shift + A"),
            (0x0002 | 0x0004 | 0x4000, 0x51, "Ctrl + Shift + Q"),
            (0x0004 | 0x0001 | 0x4000, 0x41, "Alt + Shift + A"),
            (0x0002 | 0x0001 | 0x4000, 0x53, "Ctrl + Alt + S"),
        ]
        for modifiers, virtual_key, label in candidates:
            if user32.RegisterHotKey(self.hwnd, self.HOTKEY_ID, modifiers, virtual_key):
                self.registered = True
                self.hotkey_name = label
                break
        return self.registered

    def unregister(self) -> None:
        if self.registered and sys.platform == "win32" and self.hwnd is not None:
            try:
                ctypes.windll.user32.UnregisterHotKey(self.hwnd, self.HOTKEY_ID)
            except Exception:
                pass
        self.registered = False
        self.hwnd = None

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if self.registered and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == self.WM_HOTKEY and int(msg.wParam) == self.HOTKEY_ID:
                    QTimer.singleShot(0, self.callback)
                    return True, 0
            except Exception:
                pass
        return False, 0


class OcrWindow(QMainWindow):
    def __init__(self, service: TranslationService | None = None) -> None:
        super().__init__()
        self.config: ConfigStore = service.config if service else ConfigStore()
        self.service = service or TranslationService(self.config)
        self.repo = self.service.repo
        self.history = HistoryStore()
        self.recognizer = OcrRecognizer(str(self.config.get("ocr_lang") or "auto"))
        self.selector = RegionSelector(self)
        self.selector.selected.connect(self._on_region_selected)
        self.selector.multipleSelected.connect(self._on_multiple_regions_selected)
        self.selector.cancelled.connect(self._on_region_cancelled)
        self._threads: set = set()
        self._preview_pixmap: QPixmap | None = None
        self._pil_image = None
        self._capture_path = ""
        self._current_history_id: str | None = None
        self._current_result = None
        self._ocr_busy = False
        self._translate_busy = False
        self._capture_pending = False
        self._capture_mode = "single"
        self._close_pending = False
        self._active_live_id: int | None = None
        self._rebuilding_pages = False
        self.recent_dialog: RecentLookupsDialog | None = None
        self._translate_seq = 0
        self._hotkey_filter: GlobalHotkeyFilter | None = None
        self._hotkey_attempted = False
        # Every monitored rectangle is an independent LiveSession (one page)
        # with its own OCR/translation worker pipeline and history row.  The
        # main OCR window's tabs and the single shared subtitle window both
        # show the same page numbers as the on-screen frame badges.
        self._live_sessions: list[LiveSession] = []
        self._next_live_id = 0
        self._next_live_sequence = 0
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(self.LIVE_POLL_MS)
        self._live_timer.timeout.connect(self._live_tick)
        self.setWindowTitle("译镜 LexiLens · 实时选区翻译")
        self.setWindowIcon(app_icon("ocr"))
        self.setMinimumSize(1120, 740)
        self.resize(1320, 850)
        self.setAcceptDrops(True)
        self._build_ui()
        self.floating_ball = FloatingBall(self)
        self._floating_ball_placed = False
        self._restore_geometry()
        self._refresh_history_list()
        self._refresh_key_banner()
        self._apply_appearance_settings()
        self._update_hotkey_hint(False, attempted=False)
        QShortcut(QKeySequence("Ctrl+Shift+A"), self, activated=self.start_live_capture)
        QShortcut(QKeySequence("Ctrl+Shift+Q"), self, activated=self.start_live_capture)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._translate_current)

    LIVE_POLL_MS = 500
    LIVE_STABLE_FRAMES = 2

    # ------------------------------------------------------------------ layout

    def _build_ui(self) -> None:
        root_widget = QWidget()
        root_widget.setObjectName("AppRoot")
        self.setCentralWidget(root_widget)
        root = QHBoxLayout(root_widget)
        self._root_layout = root
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        # Restored 1.4.0-style left sidebar.  The block between "截图录屏保护"
        # and the bottom "实时监听" footer (recent lookups and the open-translator
        # button) stays removed; recent lookups remain in the View menu dialog.
        self._sidebar = self._build_sidebar()
        root.addWidget(self._sidebar)

        content = QWidget()
        content.setObjectName("ContentRoot")
        # Keep Python references to the top-level content and its layout for
        # the lifetime of the window.  Without them PySide may collect the
        # wrappers at the end of this method and tear down the whole page.
        self._content_widget = content
        layout = QVBoxLayout(content)
        self._content_layout = layout
        layout.setContentsMargins(28, 24, 28, 23)
        layout.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        title = QLabel("实时选区翻译")
        title.setObjectName("PageTitle")
        subtitle = QLabel("每个选区是一个页面；同一软件内用页签切换，每个页面保留自己独立的可拖动、可固定字幕窗。")
        subtitle.setObjectName("PageSubtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        head.addLayout(titles)
        head.addStretch(1)
        head_hint = QLabel("翻译引擎：菜单「实时翻译 → 翻译引擎」")
        head_hint.setObjectName("TinyMuted")
        head.addWidget(head_hint)
        layout.addLayout(head)

        self.key_banner = QFrame()
        self.key_banner.setObjectName("WarnCard")
        banner_layout = QHBoxLayout(self.key_banner)
        banner_layout.setContentsMargins(12, 8, 10, 8)
        banner_layout.setSpacing(8)
        banner_text = QLabel("DeepSeek 尚未配置 API Key。请打开翻译器，在「设置」中保存 Key 后再使用 DeepSeek 模式。")
        banner_text.setStyleSheet("color:#8D5714; font-size:12px;")
        banner_text.setWordWrap(True)
        banner_layout.addWidget(banner_text, 1)
        banner_button = button("打开翻译器", "link")
        banner_button.clicked.connect(lambda: self._open_translator(settings=True))
        banner_layout.addWidget(banner_button)
        layout.addWidget(self.key_banner)

        layout.addLayout(self._build_page_strip())
        layout.addWidget(self._build_appearance_bar())
        self.font_dialog = self._build_font_dialog()

        body = QHBoxLayout()
        self._body_layout = body
        body.setSpacing(16)
        self._left_card = self._build_left_card()
        self._right_card = self._build_right_card()
        body.addWidget(self._left_card, 1)
        body.addWidget(self._right_card, 1)
        layout.addLayout(body, 1)
        self.toast = Toast(self)
        root.addWidget(content, 1)
        self._build_menus()

    # ------------------------------------------------------------ menus/toolbar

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
        self.action_open_image = self._make_action("打开图片…", self._choose_image_file, shortcut="Ctrl+O")
        self.action_capture = self._make_action("单次截屏", self.start_capture, tip="只识别一次当前选区，不启动持续监听。")
        self.action_data_dir = self._make_action("打开数据目录", self._open_data_dir)
        self.action_open_translator = self._make_action(
            "打开翻译器", lambda: self._open_translator(settings=False)
        )
        self.action_quit = self._make_action("退出", self.close, shortcut="Ctrl+Q")
        file_menu.addAction(self.action_open_image)
        file_menu.addAction(self.action_capture)
        file_menu.addSeparator()
        file_menu.addAction(self.action_data_dir)
        file_menu.addAction(self.action_open_translator)
        file_menu.addSeparator()
        file_menu.addAction(self.action_quit)

        live_menu = bar.addMenu("实时翻译")
        self.action_live = self._make_action(
            "实时选区翻译", self.start_live_capture, tip="框选后持续监听该区域；文字稳定变化时自动重新 OCR 和翻译。"
        )
        self.action_multi = self._make_action(
            "多框翻译", self.start_multi_capture, tip="依次拖出多个区域，按 Enter 同时开始监听和翻译。"
        )
        self.action_refresh_page = self._make_action(
            "刷新当前页面", self._refresh_current_live_page, shortcut="F5"
        )
        self.action_stop_all = self._make_action("停止全部页面", self._stop_all_live_pages_from_menu)
        live_menu.addAction(self.action_live)
        live_menu.addAction(self.action_multi)
        live_menu.addSeparator()
        live_menu.addAction(self.action_refresh_page)
        live_menu.addAction(self.action_stop_all)
        live_menu.addSeparator()

        engine_menu = live_menu.addMenu("翻译引擎")
        self._engine_group = QActionGroup(self)
        self._engine_group.setExclusive(True)
        current_mode = normalize_ocr_mode(self.config.get("ocr_mode"))
        self.engine_actions: dict[str, QAction] = {}
        for key, label in (("smart", "智能"), ("neural", "本地神经"), ("deepseek", "DeepSeek")):
            action = self._make_action(
                label,
                lambda checked=False, mode=key: self._select_engine_from_menu(mode),
                checkable=True,
                checked=key == current_mode,
            )
            self._engine_group.addAction(action)
            self.engine_actions[key] = action
            engine_menu.addAction(action)

        language_menu = live_menu.addMenu("识别语言")
        self._language_group = QActionGroup(self)
        self._language_group.setExclusive(True)
        current_language = str(self.config.get("ocr_lang") or "auto")
        self.language_actions: dict[str, QAction] = {}
        for code in OCR_LANGUAGE_IDS:
            action = self._make_action(
                OCR_LANGUAGE_LABELS[code],
                lambda checked=False, value=code: self._select_language_from_menu(value),
                checkable=True,
                checked=code == current_language,
            )
            self._language_group.addAction(action)
            self.language_actions[code] = action
            language_menu.addAction(action)

        self.action_auto_translate = self._make_action(
            "识别后自动翻译",
            self._on_auto_translate_toggled,
            checkable=True,
            checked=bool(self.config.get("ocr_auto_translate", True)),
        )
        live_menu.addAction(self.action_auto_translate)

        appearance_menu = bar.addMenu("外观")
        self.action_reset_appearance = self._make_action("恢复默认外观", self._reset_appearance)
        appearance_menu.addAction(self.action_reset_appearance)

        view_menu = bar.addMenu("视图")
        self.action_recent = self._make_action("最近取词…", self._open_recent_dialog, shortcut="Ctrl+H")
        view_menu.addAction(self.action_recent)

        settings_menu = bar.addMenu("设置")
        self.action_font_dialog = self._make_action("字幕字体…", self._open_font_dialog)
        self.action_font_larger = self._make_action(
            "增大字幕字号", lambda: self._change_font_size(2), shortcut="Ctrl+="
        )
        self.action_font_smaller = self._make_action(
            "减小字幕字号", lambda: self._change_font_size(-2), shortcut="Ctrl+-"
        )
        self.action_capture_protection = self._make_action(
            "截图录屏保护",
            self._on_capture_protection_toggled,
            checkable=True,
            checked=bool(self.config.get("capture_protection", True)),
            tip="开启时 OCR 主窗口和选区框架不出现在支持的截图/录屏中。",
        )
        self.action_translator_settings = self._make_action(
            "翻译器设置…", lambda: self._open_translator(settings=True)
        )
        settings_menu.addAction(self.action_font_dialog)
        settings_menu.addAction(self.action_font_larger)
        settings_menu.addAction(self.action_font_smaller)
        settings_menu.addSeparator()
        settings_menu.addAction(self.action_capture_protection)
        settings_menu.addAction(self.action_translator_settings)

        help_menu = bar.addMenu("帮助")
        self.action_shortcuts = self._make_action("快捷键说明", self._show_shortcuts_help)
        self.action_about = self._make_action("关于译镜", self._show_about)
        help_menu.addAction(self.action_shortcuts)
        help_menu.addAction(self.action_about)

    def _ocr_mode(self) -> str:
        """Current engine key; the menu's engine actions are the only switch."""
        return normalize_ocr_mode(self.config.get("ocr_mode"))

    def _select_engine_from_menu(self, mode: str) -> None:
        self._on_mode_changed(mode)

    def _select_language_from_menu(self, code: str) -> None:
        code = str(code or "auto")
        if self._ocr_busy:
            # Revert the check mark and combo while a recognition is running.
            current = str(self.config.get("ocr_lang") or "auto")
            action = self.language_actions.get(current)
            if action is not None:
                action.setChecked(True)
            if hasattr(self, "lang_combo"):
                index = self.lang_combo.findData(current)
                if index >= 0:
                    self.lang_combo.blockSignals(True)
                    self.lang_combo.setCurrentIndex(index)
                    self.lang_combo.blockSignals(False)
            return
        if hasattr(self, "lang_combo"):
            index = self.lang_combo.findData(code)
            if index >= 0 and self.lang_combo.currentIndex() != index:
                self.lang_combo.blockSignals(True)
                self.lang_combo.setCurrentIndex(index)
                self.lang_combo.blockSignals(False)
        self._apply_ocr_language(code)

    def _refresh_current_live_page(self) -> None:
        session = self._active_live_session()
        if session is None:
            self.toast.show_message("当前没有正在监听的页面")
            return
        session.force_refresh()

    def _stop_all_live_pages_from_menu(self) -> None:
        if not self._live_sessions:
            self.toast.show_message("当前没有正在监听的页面")
            return
        self._stop_all_live_sessions(restore_focus=True)
        self.toast.show_message("已停止全部实时页面")

    def _open_data_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(ensure_home())))

    def _show_shortcuts_help(self) -> None:
        QMessageBox.information(
            self,
            "快捷键说明",
            "Ctrl + Shift + A（窗口内也可用 Ctrl + Shift + Q）：开始实时选区框选\n"
            "多框选区浮层：依次拖动多个矩形后按 Enter 确认，Esc 或右键取消\n"
            "F5：刷新当前实时页面\n"
            "Ctrl + Enter：翻译单次截屏/图片识别后的文字\n"
            "Ctrl + H：打开最近取词\n"
            "Ctrl + O：打开图片\n"
            "Ctrl + = / Ctrl + -：增大 / 减小字幕字号（也可在菜单「设置 → 字幕字体…」中调整字体型号、字号和颜色）\n"
            "字幕窗：拖动顶部移动；拖动边缘或四角调整大小；拖动后位置与大小不再被自动摆放覆盖",
        )

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "关于译镜 LexiLens",
            f"<b>译镜 LexiLens</b> {__version__}<br>"
            "本地优先的桌面翻译与实时选区 OCR 工具。<br>"
            "本地神经整句翻译（OPUS-MT）+ 本地词典 + 可选 DeepSeek。",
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
        logo.setPixmap(logo_pixmap("ocr", 48))
        logo.setFixedSize(48, 48)
        brand.addWidget(logo)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        brand_title = QLabel("译镜实时翻译")
        brand_title.setStyleSheet("color:#FBF5E8; font-size:21px; font-weight:700;")
        brand_sub = QLabel("REALTIME OCR")
        brand_sub.setObjectName("BrandSub")
        brand_text.addWidget(brand_title)
        brand_text.addWidget(brand_sub)
        brand.addLayout(brand_text)
        brand.addStretch(1)
        layout.addLayout(brand)
        layout.addSpacing(22)

        self.live_btn = button("实时选区翻译", "coral")
        self.live_btn.setMinimumHeight(46)
        self.live_btn.setStyleSheet("font-size:16px; padding: 10px 20px;")
        self.live_btn.setToolTip("框选后持续监听该区域；文字稳定变化时自动重新 OCR 和翻译。")
        self.live_btn.clicked.connect(self.start_live_capture)
        layout.addWidget(self.live_btn)
        self.hotkey_hint = QLabel("Ctrl + Shift + A  ·  全局唤起")
        self.hotkey_hint.setObjectName("NavFooter")
        self.hotkey_hint.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.hotkey_hint)
        secondary_row = QHBoxLayout()
        secondary_row.setSpacing(6)
        self.multi_btn = button("多框翻译", "secondary", compact=True)
        self.multi_btn.setToolTip("在选区浮层里依次拖出多个区域，按 Enter 同时开始监听和翻译。")
        self.multi_btn.clicked.connect(self.start_multi_capture)
        secondary_row.addWidget(self.multi_btn, 1)
        self.capture_btn = button("单次截屏", "secondary", compact=True)
        self.capture_btn.setToolTip("只识别一次当前选区，不启动持续监听。")
        self.capture_btn.clicked.connect(self.start_capture)
        secondary_row.addWidget(self.capture_btn, 1)
        layout.addLayout(secondary_row)
        self.open_image_btn = button("打开图片…", "secondary", compact=True)
        self.open_image_btn.clicked.connect(self._choose_image_file)
        layout.addWidget(self.open_image_btn)
        layout.addSpacing(12)

        lang_label = QLabel("识别语言")
        lang_label.setObjectName("SidebarSection")
        layout.addWidget(lang_label)
        self.lang_combo = QComboBox()
        for code in OCR_LANGUAGE_IDS:
            self.lang_combo.addItem(OCR_LANGUAGE_LABELS[code], code)
        lang_index = self.lang_combo.findData(str(self.config.get("ocr_lang") or "auto"))
        self.lang_combo.setCurrentIndex(lang_index if lang_index >= 0 else 0)
        self.lang_combo.currentIndexChanged.connect(self._on_ocr_language_changed)
        layout.addWidget(self.lang_combo)
        self.auto_button = QPushButton("")
        self.auto_button.setProperty("kind", "toggle")
        self.auto_button.setCheckable(True)
        self.auto_button.setChecked(bool(self.config.get("ocr_auto_translate", True)))
        self.auto_button.setCursor(Qt.PointingHandCursor)
        self.auto_button.toggled.connect(self._on_auto_translate_toggled)
        self._update_auto_button_text()
        layout.addWidget(self.auto_button)
        self.capture_protection_btn = QPushButton("")
        self.capture_protection_btn.setProperty("kind", "toggle")
        self.capture_protection_btn.setCheckable(True)
        self.capture_protection_btn.setChecked(bool(self.config.get("capture_protection", True)))
        self.capture_protection_btn.setCursor(Qt.PointingHandCursor)
        self.capture_protection_btn.setToolTip(
            "开（默认）：OCR 主窗口和选区框架在支持 Windows 捕获保护的截图/录屏中不出现，避免实时翻译识别到自己。\n"
            "关：允许截图和录屏捕获本软件；程序内部抓取时仍会短暂隐藏与选区重叠的字幕/框架，避免自识别。\n"
            "设置立即生效并自动保存。"
        )
        self._update_capture_protection_text()
        self.capture_protection_btn.toggled.connect(self._on_capture_protection_toggled)
        layout.addWidget(self.capture_protection_btn)
        layout.addStretch(1)

        # Removed per request: the block between "截图录屏保护" and this
        # bottom status label (recent lookups list and open-translator button).
        footer = QLabel("实时监听 · 本地 OCR 离线\nDeepSeek Key 在翻译器中设置")
        footer.setObjectName("NavFooter")
        footer.setAlignment(Qt.AlignCenter)
        layout.addWidget(footer)
        return sidebar

    def _build_page_strip(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        label = QLabel("页面")
        label.setObjectName("SidebarSection")
        row.addWidget(label)
        self.page_tabs = QTabBar()
        self.page_tabs.setObjectName("LivePages")
        self.page_tabs.setDrawBase(False)
        self.page_tabs.setExpanding(False)
        self.page_tabs.setElideMode(Qt.ElideNone)
        self.page_tabs.setUsesScrollButtons(True)
        self.page_tabs.setFocusPolicy(Qt.NoFocus)
        self.page_tabs.setVisible(False)
        self.page_tabs.currentChanged.connect(self._on_page_tab_changed)
        row.addWidget(self.page_tabs, 0, Qt.AlignLeft)
        self.page_empty = QLabel("尚未创建页面 — 框选后，每个选区会成为同一软件里的一个页面")
        self.page_empty.setObjectName("TinyMuted")
        row.addWidget(self.page_empty)
        row.addStretch(1)
        self.page_hint = QLabel("框架号 = 字幕号 = 页面号")
        self.page_hint.setObjectName("TinyMuted")
        row.addWidget(self.page_hint)
        return row

    def _build_appearance_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("AppearanceBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 7, 12, 7)
        layout.setSpacing(7)
        title = QLabel("外观")
        title.setObjectName("CardTitle")
        layout.addWidget(title)
        layout.addSpacing(6)

        sub_label = QLabel("字幕背景")
        sub_label.setObjectName("Muted")
        layout.addWidget(sub_label)
        self.subtitle_color_btn = button("选择颜色", "secondary", compact=True)
        self.subtitle_color_btn.setToolTip("用系统颜色选择器设置字幕背景色，可随时恢复默认")
        self.subtitle_color_btn.clicked.connect(self._choose_subtitle_color)
        layout.addWidget(self.subtitle_color_btn)
        self.subtitle_color_swatch = QLabel()
        self.subtitle_color_swatch.setFixedSize(24, 20)
        layout.addWidget(self.subtitle_color_swatch)

        opacity_label = QLabel("不透明度")
        opacity_label.setObjectName("Muted")
        layout.addSpacing(4)
        layout.addWidget(opacity_label)
        self.subtitle_opacity_slider = QSlider(Qt.Horizontal)
        self.subtitle_opacity_slider.setRange(25, 100)
        self.subtitle_opacity_slider.setFixedWidth(105)
        self.subtitle_opacity_slider.setValue(self._subtitle_bg_opacity())
        self.subtitle_opacity_slider.setToolTip("25% 更透明，100% 完全不透明；拖动即时生效并保存")
        self.subtitle_opacity_slider.valueChanged.connect(self._on_subtitle_opacity_changed)
        layout.addWidget(self.subtitle_opacity_slider)
        self.subtitle_opacity_value = QLabel(f"{self._subtitle_bg_opacity()}%")
        self.subtitle_opacity_value.setFixedWidth(36)
        layout.addWidget(self.subtitle_opacity_value)

        frame_label = QLabel("选区框")
        frame_label.setObjectName("Muted")
        layout.addSpacing(6)
        layout.addWidget(frame_label)
        self.frame_color_btn = button("选择颜色", "secondary", compact=True)
        self.frame_color_btn.setToolTip("用系统颜色选择器设置屏幕上翻译选区框架的颜色，所有页面共用")
        self.frame_color_btn.clicked.connect(self._choose_frame_color)
        layout.addWidget(self.frame_color_btn)
        self.frame_color_swatch = QLabel()
        self.frame_color_swatch.setFixedSize(24, 20)
        layout.addWidget(self.frame_color_swatch)
        layout.addStretch(1)
        hint = QLabel("即时生效 · 自动保存")
        hint.setObjectName("TinyMuted")
        layout.addWidget(hint)
        return bar

    def _build_font_dialog(self) -> QDialog:
        """Font family / size / colour controls, opened from Settings → 字幕字体…."""
        dialog = QDialog(self)
        dialog.setObjectName("SubtitleFontDialog")
        dialog.setWindowTitle("译镜 · 字幕字体设置")
        dialog.setModal(False)
        dialog.resize(470, 250)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(11)
        title = QLabel("字幕字体设置")
        title.setObjectName("SectionTitle")
        layout.addWidget(title)
        hint = QLabel("设置字幕的字体型号、字号和字体颜色；修改会立即应用到所有字幕页并自动保存。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        font_row = QHBoxLayout()
        font_row.setSpacing(8)
        font_label = QLabel("字体型号")
        font_label.setObjectName("Muted")
        font_label.setFixedWidth(64)
        font_row.addWidget(font_label)
        self.subtitle_font_combo = QFontComboBox()
        self.subtitle_font_combo.setMinimumWidth(220)
        self.subtitle_font_combo.setToolTip("选择字幕的字体型号（字体家族），所有页面实时生效")
        self.subtitle_font_combo.currentFontChanged.connect(self._on_subtitle_font_family_changed)
        font_row.addWidget(self.subtitle_font_combo, 1)
        layout.addLayout(font_row)

        size_row = QHBoxLayout()
        size_row.setSpacing(8)
        size_label = QLabel("字号")
        size_label.setObjectName("Muted")
        size_label.setFixedWidth(64)
        size_row.addWidget(size_label)
        self.subtitle_font_size_spin = QSpinBox()
        self.subtitle_font_size_spin.setRange(12, 72)
        self.subtitle_font_size_spin.setSuffix(" px")
        self.subtitle_font_size_spin.setFixedWidth(96)
        self.subtitle_font_size_spin.setToolTip("设置字幕字号（12–72 像素），所有页面实时生效")
        self.subtitle_font_size_spin.valueChanged.connect(self._on_subtitle_font_size_changed)
        size_row.addWidget(self.subtitle_font_size_spin)
        size_row.addStretch(1)
        layout.addLayout(size_row)

        color_row = QHBoxLayout()
        color_row.setSpacing(8)
        text_color_label = QLabel("字体颜色")
        text_color_label.setObjectName("Muted")
        text_color_label.setFixedWidth(64)
        color_row.addWidget(text_color_label)
        self.subtitle_font_color_btn = button("选择颜色", "secondary", compact=True)
        self.subtitle_font_color_btn.setToolTip("选择字幕文字颜色；留空或点「自动」可恢复随背景自动调整的对比色")
        self.subtitle_font_color_btn.clicked.connect(self._choose_subtitle_font_color)
        color_row.addWidget(self.subtitle_font_color_btn)
        self.subtitle_font_color_swatch = QLabel()
        self.subtitle_font_color_swatch.setFixedSize(24, 20)
        color_row.addWidget(self.subtitle_font_color_swatch)
        self.subtitle_font_auto_btn = button("自动", "ghost", compact=True)
        self.subtitle_font_auto_btn.setToolTip("恢复随背景自动调整的字幕文字颜色")
        self.subtitle_font_auto_btn.clicked.connect(self._clear_subtitle_font_color)
        color_row.addWidget(self.subtitle_font_auto_btn)
        color_row.addStretch(1)
        layout.addLayout(color_row)

        layout.addStretch(1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close_button = button("关闭", "primary", compact=True)
        close_button.clicked.connect(dialog.close)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)
        return dialog

    def _open_font_dialog(self) -> None:
        self._apply_appearance_settings()
        self.font_dialog.show()
        self.font_dialog.raise_()
        self.font_dialog.activateWindow()

    def _build_left_card(self) -> QWidget:
        card = Card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 17, 20, 18)
        layout.setSpacing(9)
        top = QHBoxLayout()
        title = QLabel("屏幕选区")
        title.setObjectName("CardTitle")
        top.addWidget(title)
        self.preview_badge = QLabel("尚未选择")
        self.preview_badge.setProperty("badge", "neutral")
        top.addWidget(self.preview_badge)
        top.addStretch(1)
        self.recapture_btn = button("重新框选", "ghost", compact=True)
        self.recapture_btn.clicked.connect(self.start_capture)
        self.recapture_btn.hide()
        top.addWidget(self.recapture_btn)
        layout.addLayout(top)

        self.preview_label = QLabel("还没有页面\n\n点击左侧「实时选区翻译」或「多框翻译」\n每个选区会成为同一软件里的一个页面")
        self.preview_label.setObjectName("previewLabel")
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setWordWrap(True)
        self.preview_label.setMinimumHeight(205)
        self.preview_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.preview_label.setStyleSheet(
            "background:#F5F1E8; border:1px dashed #D5CFC3; border-radius:13px; "
            "color:#819093; font-size:13px; padding:8px;"
        )
        layout.addWidget(self.preview_label, 5)
        self.image_meta = QLabel("实时监听时本窗口保持可见，可拖动标题栏和调整大小；会自动同步最新结果。")
        self.image_meta.setObjectName("TinyMuted")
        self.image_meta.setWordWrap(True)
        layout.addWidget(self.image_meta)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background:#ECE7DD; border:none;")
        layout.addWidget(divider)

        ocr_head = QHBoxLayout()
        ocr_title = QLabel("识别文字")
        ocr_title.setObjectName("CardTitle")
        ocr_head.addWidget(ocr_title)
        self.ocr_badge = QLabel("等待识别")
        self.ocr_badge.setProperty("badge", "neutral")
        ocr_head.addWidget(self.ocr_badge)
        ocr_head.addStretch(1)
        self.copy_ocr_btn = button("复制", "secondary", compact=True)
        self.copy_ocr_btn.setEnabled(False)
        self.copy_ocr_btn.clicked.connect(self._copy_ocr)
        ocr_head.addWidget(self.copy_ocr_btn)
        layout.addLayout(ocr_head)
        self.ocr_edit = QPlainTextEdit()
        self.ocr_edit.setObjectName("ocrEdit")
        self.ocr_edit.setPlaceholderText("单次截屏的识别结果会出现在这里；也可以直接修改文字，再翻译。")
        self.ocr_edit.setMinimumHeight(125)
        self.ocr_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.ocr_edit.setTabChangesFocus(True)
        self.ocr_edit.textChanged.connect(self._on_ocr_text_changed)
        layout.addWidget(self.ocr_edit, 4)
        self.ocr_progress = QProgressBar()
        self.ocr_progress.setRange(0, 0)
        self.ocr_progress.setTextVisible(False)
        self.ocr_progress.setFixedHeight(5)
        self.ocr_progress.hide()
        layout.addWidget(self.ocr_progress)
        self.ocr_status = QLabel("实时 OCR、本地神经整句翻译与本地词典都在本机完成；也可以单次截屏或打开图片。")
        self.ocr_status.setObjectName("Muted")
        self.ocr_status.setWordWrap(True)
        layout.addWidget(self.ocr_status)
        return card

    def _build_right_card(self) -> QWidget:
        card = Card()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 17, 20, 18)
        layout.setSpacing(9)
        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel("中文翻译")
        title.setObjectName("CardTitle")
        top.addWidget(title)
        self.translation_badge = QLabel("等待识别")
        self.translation_badge.setProperty("badge", "neutral")
        top.addWidget(self.translation_badge)
        top.addStretch(1)
        self.translate_btn = button("翻译", "primary", compact=True)
        self.translate_btn.setMinimumWidth(82)
        self.translate_btn.clicked.connect(self._translate_current)
        top.addWidget(self.translate_btn)
        layout.addLayout(top)

        self.translation_stack = QStackedWidget()
        self.translation_stack.addWidget(self._build_translation_empty())
        self.translation_stack.addWidget(self._build_translation_loading())
        self.translation_stack.addWidget(self._build_translation_result())
        self.translation_stack.addWidget(self._build_translation_error())
        layout.addWidget(self.translation_stack, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self.translation_notes = QLabel("智能翻译、本地神经与 DeepSeek 设置和翻译器共享。")
        self.translation_notes.setObjectName("Muted")
        self.translation_notes.setWordWrap(True)
        bottom.addWidget(self.translation_notes, 1)
        self.copy_translation_btn = button("复制译文", "secondary", compact=True)
        self.copy_translation_btn.setEnabled(False)
        self.copy_translation_btn.clicked.connect(self._copy_translation)
        bottom.addWidget(self.copy_translation_btn)
        layout.addLayout(bottom)
        return card

    def _build_translation_empty(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(10)
        layout.addStretch(1)
        marker = QLabel("译")
        marker.setAlignment(Qt.AlignCenter)
        marker.setFixedSize(64, 64)
        marker.setStyleSheet(
            "background:#E1F2EE; color:#147D73; border-radius:32px; font-size:29px; font-weight:700;"
        )
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(marker)
        row.addStretch(1)
        layout.addLayout(row)
        title = QLabel("译文会出现在这里")
        title.setProperty("role", "emptyTitle")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        self.translation_empty_body = QLabel("实时选区后，选区文字一旦稳定变化，\n当前页面会自动重译，主窗口也保持可见。")
        self.translation_empty_body.setProperty("role", "emptyBody")
        self.translation_empty_body.setAlignment(Qt.AlignCenter)
        self.translation_empty_body.setWordWrap(True)
        layout.addWidget(self.translation_empty_body)
        layout.addStretch(1)
        return page

    def _build_translation_loading(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(14)
        layout.addStretch(1)
        self.ocr_loading_title = QLabel("DeepSeek 正在翻译…")
        self.ocr_loading_title.setProperty("role", "emptyTitle")
        self.ocr_loading_title.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.ocr_loading_title)
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setFixedWidth(180)
        bar.setFixedHeight(6)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(bar)
        row.addStretch(1)
        layout.addLayout(row)
        sub = QLabel("识别已完成，正在把文字交给译镜的翻译引擎。")
        sub.setProperty("role", "emptyBody")
        sub.setAlignment(Qt.AlignCenter)
        sub.setWordWrap(True)
        layout.addWidget(sub)
        layout.addStretch(1)
        return page

    def _build_translation_result(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 2)
        self.translation_text = QTextBrowser()
        self.translation_text.setObjectName("resultBrowser")
        self.translation_text.setOpenExternalLinks(False)
        self.translation_text.setFrameShape(QFrame.NoFrame)
        layout.addWidget(self.translation_text)
        return page

    def _build_translation_error(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)
        layout.addStretch(1)
        mark = QLabel("!")
        mark.setAlignment(Qt.AlignCenter)
        mark.setFixedSize(52, 52)
        mark.setStyleSheet("background:#FBEAE7; color:#BF4B3E; border-radius:26px; font-size:25px; font-weight:700;")
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(mark)
        row.addStretch(1)
        layout.addLayout(row)
        title = QLabel("这次没有翻译成功")
        title.setProperty("role", "emptyTitle")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        self.translation_error_message = QLabel("")
        self.translation_error_message.setProperty("role", "emptyBody")
        self.translation_error_message.setAlignment(Qt.AlignCenter)
        self.translation_error_message.setWordWrap(True)
        layout.addWidget(self.translation_error_message)
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.translation_error_button = button("打开翻译器", "secondary")
        self.translation_error_button.clicked.connect(lambda: self._open_translator(settings=True))
        button_row.addWidget(self.translation_error_button)
        button_row.addStretch(1)
        layout.addLayout(button_row)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------- appearance

    def _subtitle_bg_color(self) -> QColor:
        color = QColor(str(self.config.get("subtitle_bg_color") or "#0C2228"))
        return color if color.isValid() else QColor("#0C2228")

    def _subtitle_bg_opacity(self) -> int:
        try:
            value = int(self.config.get("subtitle_bg_opacity") or 96)
        except (TypeError, ValueError):
            value = 96
        return max(25, min(100, value))

    def _frame_color(self) -> QColor:
        color = QColor(str(self.config.get("frame_color") or "#F08A6C"))
        return color if color.isValid() else QColor("#F08A6C")

    def _subtitle_font_size(self) -> int:
        try:
            value = int(self.config.get("subtitle_font_size") or 26)
        except (TypeError, ValueError):
            value = 26
        return max(12, min(72, value))

    def _subtitle_font_family_raw(self) -> str:
        return str(self.config.get("subtitle_font_family") or "").strip()

    def _subtitle_font_color_raw(self) -> str:
        return str(self.config.get("subtitle_font_color") or "").strip()

    def _subtitle_font_color(self) -> QColor | None:
        raw = self._subtitle_font_color_raw()
        if not raw:
            return None
        color = QColor(raw)
        return color if color.isValid() else None

    def _auto_subtitle_text_color(self) -> QColor:
        return QColor("#102D34") if _luminance(self._subtitle_bg_color()) > 0.55 else QColor("#FFF8EC")

    @staticmethod
    def _paint_swatch(label: QLabel, color: QColor, tooltip: str | None = None) -> None:
        label.setStyleSheet(
            f"background:{color.name()}; border:1px solid #BEB8AC; border-radius:5px;"
        )
        label.setToolTip(tooltip if tooltip is not None else color.name().upper())

    def _apply_appearance_settings(self) -> None:
        if not hasattr(self, "subtitle_color_swatch"):
            return
        bg = self._subtitle_bg_color()
        opacity = self._subtitle_bg_opacity()
        self._paint_swatch(self.subtitle_color_swatch, bg)
        self.subtitle_color_btn.setToolTip(
            f"选择字幕背景颜色（当前 {bg.name().upper()}）；支持任意颜色"
        )
        self.subtitle_opacity_slider.blockSignals(True)
        self.subtitle_opacity_slider.setValue(opacity)
        self.subtitle_opacity_slider.blockSignals(False)
        self.subtitle_opacity_value.setText(f"{opacity}%")
        frame = self._frame_color()
        self._paint_swatch(self.frame_color_swatch, frame)
        self.frame_color_btn.setToolTip(
            f"选择翻译选区框架的颜色（当前 {frame.name().upper()}）；支持任意颜色，所有页面共用"
        )

        font_size = self._subtitle_font_size()
        font_family = self._subtitle_font_family_raw()
        font_color_raw = self._subtitle_font_color_raw()
        custom_color = self._subtitle_font_color()
        text_color = custom_color or self._auto_subtitle_text_color()
        self.subtitle_font_combo.blockSignals(True)
        self.subtitle_font_combo.setCurrentFont(QFont(font_family or "Microsoft YaHei UI"))
        self.subtitle_font_combo.blockSignals(False)
        self.subtitle_font_size_spin.blockSignals(True)
        self.subtitle_font_size_spin.setValue(font_size)
        self.subtitle_font_size_spin.blockSignals(False)
        self._paint_swatch(
            self.subtitle_font_color_swatch,
            text_color,
            text_color.name().upper() if custom_color is not None else f"自动（{text_color.name().upper()}）",
        )
        if custom_color is not None:
            self.subtitle_font_color_btn.setToolTip(f"选择字幕文字颜色（当前 {custom_color.name().upper()}）")
        else:
            self.subtitle_font_color_btn.setToolTip("选择字幕文字颜色；当前为随背景自动调整的对比色")
        self.subtitle_font_auto_btn.setEnabled(custom_color is not None)

        for session in getattr(self, "_live_sessions", []):
            if session.panel is not None:
                session.panel.set_background(bg, opacity)
                session.panel.set_font(size=font_size, color=font_color_raw, family=font_family)
            if session.frame is not None:
                session.frame.set_color(frame)

    def _choose_subtitle_color(self) -> None:
        color = QColorDialog.getColor(self._subtitle_bg_color(), self, "选择字幕背景颜色")
        if not color.isValid():
            return
        self.config.set("subtitle_bg_color", color.name())
        self._apply_appearance_settings()
        self.toast.show_message(f"字幕背景色已更新为 {color.name().upper()}")

    def _on_subtitle_opacity_changed(self, value: int) -> None:
        value = max(25, min(100, int(value)))
        self.config.set("subtitle_bg_opacity", value)
        self.subtitle_opacity_value.setText(f"{value}%")
        for session in getattr(self, "_live_sessions", []):
            if session.panel is not None:
                session.panel.set_background(self._subtitle_bg_color(), value)
        self.toast.show_message(f"字幕不透明度：{value}%")

    def _choose_frame_color(self) -> None:
        color = QColorDialog.getColor(self._frame_color(), self, "选择翻译选区框架颜色")
        if not color.isValid():
            return
        self.config.set("frame_color", color.name())
        self._apply_appearance_settings()
        self.toast.show_message(f"选区框颜色已更新为 {color.name().upper()}")

    def _on_subtitle_font_size_changed(self, value: int) -> None:
        value = max(12, min(72, int(value)))
        if value == self._subtitle_font_size():
            return
        self.config.set("subtitle_font_size", value)
        self._apply_appearance_settings()
        self.toast.show_message(f"字幕字号：{value} px")

    def _on_subtitle_font_family_changed(self, font: QFont) -> None:
        family = font.family().strip()
        if family == self._subtitle_font_family_raw():
            return
        self.config.set("subtitle_font_family", family)
        self._apply_appearance_settings()
        self.toast.show_message(f"字幕字体已切换为 {family}")

    def _choose_subtitle_font_color(self) -> None:
        current = self._subtitle_font_color() or self._auto_subtitle_text_color()
        color = QColorDialog.getColor(current, self, "选择字幕字体颜色")
        if not color.isValid():
            return
        self.config.set("subtitle_font_color", color.name())
        self._apply_appearance_settings()
        self.toast.show_message(f"字幕字体颜色已更新为 {color.name().upper()}")

    def _clear_subtitle_font_color(self) -> None:
        if not self._subtitle_font_color_raw():
            return
        self.config.set("subtitle_font_color", "")
        self._apply_appearance_settings()
        self.toast.show_message("字幕字体颜色已恢复为自动对比色")

    def _change_font_size(self, delta: int) -> None:
        value = max(12, min(72, self._subtitle_font_size() + int(delta)))
        if value == self._subtitle_font_size():
            return
        self.config.set("subtitle_font_size", value)
        self._apply_appearance_settings()
        self.toast.show_message(f"字幕字号：{value} px")

    def _reset_appearance(self) -> None:
        keys = (
            "subtitle_bg_color", "subtitle_bg_opacity",
            "subtitle_font_size", "subtitle_font_color", "subtitle_font_family",
            "frame_color",
        )
        self.config.update({key: DEFAULT_CONFIG[key] for key in keys})
        self._apply_appearance_settings()
        self.toast.show_message("字幕与选区框外观已恢复默认")

    # ------------------------------------------------------- capture protection

    def _capture_protection_enabled(self) -> bool:
        return bool(self.config.get("capture_protection", True))

    def _update_capture_protection_text(self) -> None:
        checked = self.capture_protection_btn.isChecked()
        self.capture_protection_btn.setText("截图录屏保护：开" if checked else "截图录屏保护：关")

    def _apply_capture_protection(self) -> None:
        """Apply or remove Windows capture exclusion for main window and frames."""
        enabled = self._capture_protection_enabled()
        exclude_from_capture(self, enabled)
        ball = getattr(self, "floating_ball", None)
        if ball is not None:
            ball.set_capture_protection(enabled)
        for session in getattr(self, "_live_sessions", []):
            if session.frame is not None:
                session.frame.set_capture_protection(enabled)

    def _on_capture_protection_toggled(self, checked: bool) -> None:
        checked = bool(checked)
        if hasattr(self, "capture_protection_btn") and self.capture_protection_btn.isChecked() != checked:
            self.capture_protection_btn.blockSignals(True)
            self.capture_protection_btn.setChecked(checked)
            self.capture_protection_btn.blockSignals(False)
        self._update_capture_protection_text()
        self.config.set("capture_protection", checked)
        self._apply_capture_protection()
        if hasattr(self, "action_capture_protection"):
            self.action_capture_protection.setChecked(checked)
        if checked:
            self.toast.show_message("截图录屏保护已开启：OCR 主窗口和选区框架将从受支持的截图/录屏中隐藏")
        else:
            self.toast.show_message("截图录屏保护已关闭：现在可以截图或录屏捕获译镜；请尽量让字幕/框架避开选区")

    # ------------------------------------------------------------- sidebar/menu ops

    def _update_auto_button_text(self) -> None:
        self.auto_button.setText(
            "识别后自动翻译：开" if self.auto_button.isChecked() else "识别后自动翻译：关"
        )

    def _on_auto_translate_toggled(self, checked: bool) -> None:
        checked = bool(checked)
        if hasattr(self, "auto_button") and self.auto_button.isChecked() != checked:
            self.auto_button.blockSignals(True)
            self.auto_button.setChecked(checked)
            self.auto_button.blockSignals(False)
        self._update_auto_button_text()
        self.config.set("ocr_auto_translate", checked)
        if hasattr(self, "action_auto_translate"):
            self.action_auto_translate.setChecked(checked)
        self.toast.show_message("识别完成后会自动翻译" if checked else "识别后需要手动点击「翻译」")

    def _apply_ocr_language(self, code: str) -> None:
        code = str(code or "auto")
        self.config.set("ocr_lang", code)
        self.recognizer = OcrRecognizer(code)
        if hasattr(self, "language_actions"):
            action = self.language_actions.get(code)
            if action is not None:
                action.setChecked(True)
        suffix = "新添加的页面会使用这个语言，已有页面保持不变。" if self._live_sessions else "下次识别/框选时生效。"
        self.ocr_status.setText(
            f"OCR 语言已切换到「{OCR_LANGUAGE_LABELS.get(code, code)}」。{suffix}"
        )

    def _on_ocr_language_changed(self, _index: int) -> None:
        if self._ocr_busy:
            return
        code = self.lang_combo.currentData() or "auto"
        self._apply_ocr_language(code)

    def _on_mode_changed(self, mode: str) -> None:
        if mode != self.config.get("ocr_mode"):
            self.config.set("ocr_mode", mode)
        if hasattr(self, "engine_actions"):
            action = self.engine_actions.get(mode)
            if action is not None:
                action.setChecked(True)
        self._refresh_key_banner()
        # Existing subtitles keep the engine they were created with; the new
        # mode applies to selections added from now on.
        if self._current_result is not None and not self._live_sessions:
            self._update_translation_badges()
        if mode == "deepseek" and not self.config.has_api_key():
            self.toast.show_message("DeepSeek 尚未配置 API Key，可打开翻译器到「设置」中填写")
        elif mode == "smart" and not self.config.has_api_key():
            self.toast.show_message("未配置 DeepSeek：智能翻译将使用本地神经整句翻译（英语/日语 → 中文）")

    def _refresh_key_banner(self) -> None:
        if not hasattr(self, "key_banner"):
            return
        needs = self._ocr_mode() == "deepseek" and not self.config.has_api_key()
        self.key_banner.setVisible(needs)

    def _update_hotkey_hint(self, registered: bool, *, attempted: bool = True) -> None:
        if not hasattr(self, "hotkey_hint"):
            return
        if not attempted:
            self.hotkey_hint.setText("Ctrl + Shift + A  ·  全局唤起")
        elif registered:
            name = self._hotkey_filter.hotkey_name if self._hotkey_filter is not None else "Ctrl + Shift + A"
            self.hotkey_hint.setText(f"{name}  ·  全局唤起")
        else:
            self.hotkey_hint.setText("Ctrl + Shift + A / Q  ·  窗口内")

    # ------------------------------------------------------------------ capture

    def _begin_capture(self, mode: str) -> None:
        if self._capture_pending or self.selector.active or self._ocr_busy or self._translate_busy:
            return
        self._capture_mode = mode
        self._capture_pending = True
        # Subtitles and hollow region frames are capture-excluded on supported
        # Windows versions; hiding them as well keeps the frozen selection
        # backdrop clean while adding another box.
        for session in self._live_sessions:
            session.hide_chrome()
        ball = getattr(self, "floating_ball", None)
        if ball is not None:
            ball.hide()
        self.hide()
        QTimer.singleShot(230, self._show_region_selector)

    def start_capture(self) -> None:
        """One-shot screenshot OCR (kept as a secondary workflow)."""
        if self._live_sessions:
            self.toast.show_message("实时页面仍在监听；请先停止全部字幕页，再使用单次截屏")
            return
        self._begin_capture("single")

    def start_live_capture(self) -> None:
        """Primary workflow: select a region and keep translating its changes."""
        self._begin_capture("live")

    def start_multi_capture(self) -> None:
        """Select several rectangles in one overlay pass, then monitor all."""
        self._begin_capture("multi")

    def _show_region_selector(self) -> None:
        self._capture_pending = False
        if self._capture_mode == "multi":
            started = self.selector.start_multi(live=True)
        else:
            started = self.selector.start(live=self._capture_mode == "live")
        if not started:
            self._capture_mode = "single"
            self._restore_after_overlay()

    def _on_region_cancelled(self) -> None:
        self._capture_pending = False
        self._capture_mode = "single"
        self._restore_after_overlay()

    def _restore_after_overlay(self) -> None:
        for session in self._live_sessions:
            try:
                session.show_chrome()
            except RuntimeError:
                pass
        self.show()
        self.raise_()
        self.activateWindow()
        ball = getattr(self, "floating_ball", None)
        if ball is not None:
            if not getattr(self, "_floating_ball_placed", False):
                ball.dock_initially(self.screen() or QGuiApplication.primaryScreen())
                self._floating_ball_placed = True
            ball.show()
            ball.collapse()
            ball.raise_()

    def _show_main_window(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def _ensure_floating_ball(self) -> None:
        ball = getattr(self, "floating_ball", None)
        if ball is None:
            return
        if self.selector.active or self._capture_pending:
            return
        if not getattr(self, "_floating_ball_placed", False):
            ball.dock_initially(self.screen() or QGuiApplication.primaryScreen())
            self._floating_ball_placed = True
        ball.show()
        ball.raise_()

    def _on_region_selected(self, image, metadata) -> None:
        if image is None or image.isNull():
            self._capture_mode = "single"
            self._restore_after_overlay()
            return
        try:
            pil_image = qimage_to_pil(image)
        except Exception as exc:
            self._capture_mode = "single"
            self._restore_after_overlay()
            QMessageBox.warning(self, "无法读取截图", f"截图数据无法读取：{exc}")
            return
        if self._capture_mode == "live":
            self._capture_mode = "single"
            self._restore_after_overlay()
            self._add_live_session(pil_image, metadata)
            return
        self._restore_after_overlay()
        path = self._save_capture(pil_image)
        self._set_current_image(pil_image, path, metadata=metadata)
        QTimer.singleShot(60, self._run_ocr_on_current)

    def _on_multiple_regions_selected(self, items) -> None:
        self._capture_mode = "single"
        self._restore_after_overlay()
        added = 0
        errors: list[str] = []
        for image, metadata in items or []:
            if image is None or image.isNull():
                continue
            try:
                pil_image = qimage_to_pil(image)
                self._add_live_session(pil_image, metadata)
                added += 1
            except Exception as exc:
                errors.append(str(exc))
        if added:
            self.toast.show_message(
                f"已在本软件中新增 {added} 个页面；页面号、字幕编号与框架号一致，可在主窗口页签间切换"
            )
        if errors:
            QMessageBox.warning(self, "部分选区无法开始", "\n".join(errors[:4]))

    def _save_capture(self, image) -> str:
        directory = captures_dir()
        directory.mkdir(parents=True, exist_ok=True)
        filename = f"capture_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.png"
        path = directory / filename
        image.save(path, "PNG")
        return str(path)

    # ---------------------------------------------------------- live sessions

    def _capture_live_region(self, region: dict):
        """Capture helper kept on the window so tests can stub live frames."""
        # Subtitles are layered so their backgrounds can be translucent; unlike
        # shaped frames they cannot use WDA capture exclusion.  Auto-placement
        # keeps them clear of every region.  If the user drags any subtitle
        # panel over this grabbed region, hide just those panels for this grab.
        region_rect = QRect(*region.get("rect", [0, 0, 0, 0]))
        hidden_panels = []
        for session in self._live_sessions:
            panel = session.panel
            if (
                panel is not None
                and panel.isVisible()
                and panel.frameGeometry().intersects(region_rect)
            ):
                panel.hide()
                hidden_panels.append(panel)
        hidden_ball = None
        ball = getattr(self, "floating_ball", None)
        if (
            ball is not None
            and ball.isVisible()
            and ball.frameGeometry().intersects(region_rect)
        ):
            ball.hide()
            hidden_ball = ball
        hidden_frames = []
        if not self._capture_protection_enabled():
            # With capture protection off, frames are visible to screenshots
            # and recordings.  Still hide frames that overlap this internal
            # grab for a moment so the live OCR cannot read its own outlines.
            for session in self._live_sessions:
                frame = session.frame
                if frame is None or not frame.visual.isVisible():
                    continue
                region_rect_for_frame = QRect(*session.region.get("rect", [0, 0, 0, 0])).adjusted(-24, -24, 24, 24)
                if region_rect_for_frame.intersects(region_rect):
                    frame.visual.hide()
                    for handle in frame.handles.values():
                        handle.hide()
                    hidden_frames.append(frame)
        if hidden_panels or hidden_frames or hidden_ball is not None:
            QApplication.processEvents()
            if sys.platform == "win32":
                try:
                    ctypes.windll.dwmapi.DwmFlush()
                except Exception:
                    pass
        try:
            return grab_live_region(region)
        finally:
            for panel in hidden_panels:
                panel.show()
                panel.raise_()
            for frame in hidden_frames:
                frame.show()
            if hidden_ball is not None:
                hidden_ball.show()

    # ------------------------------------------------------------ pages helpers

    def _active_live_session(self) -> LiveSession | None:
        for session in self._live_sessions:
            if session.id == self._active_live_id:
                return session
        return None

    def _session_by_page(self, number: int) -> LiveSession | None:
        for session in self._live_sessions:
            if session.sequence == int(number):
                return session
        return None

    @staticmethod
    def _page_state_color(session: LiveSession) -> str:
        return {
            "listening": "#2EAA8D",
            "working": "#4B9DBB",
            "changed": "#D7A142",
            "paused": "#D7A142",
            "error": "#D4584C",
        }.get(session.status, "#7F9599")

    def _page_tab_tooltip(self, session: LiveSession) -> str:
        source = f" · {session.last_text[:50]}" if session.last_text else ""
        return f"页面 {session.sequence} · {session.mode_label} · {session.status_text}{source}"

    def _update_page_tab(self, index: int, session: LiveSession) -> None:
        if not hasattr(self, "page_tabs") or index < 0 or index >= self.page_tabs.count():
            return
        self.page_tabs.setTabText(index, f"页面 {session.sequence}")
        self.page_tabs.setTabData(index, session.id)
        self.page_tabs.setTabIcon(index, status_dot(self._page_state_color(session)))
        self.page_tabs.setTabToolTip(index, self._page_tab_tooltip(session))

    def _renumber_live_pages(self) -> None:
        for index, session in enumerate(self._live_sessions, start=0):
            if session.sequence != index:
                session.sequence = index
                if session.frame is not None:
                    session.frame.set_index(index)
            session.refresh_panel()

    def _rebuild_pages(self) -> None:
        if self._rebuilding_pages:
            return
        self._rebuilding_pages = True
        try:
            self.page_tabs.blockSignals(True)
            while self.page_tabs.count():
                self.page_tabs.removeTab(0)
            for index, session in enumerate(self._live_sessions):
                self.page_tabs.addTab(f"页面 {session.sequence}")
                self._update_page_tab(index, session)
            has_pages = bool(self._live_sessions)
            self.page_tabs.setVisible(has_pages)
            self.page_empty.setVisible(not has_pages)
            if has_pages:
                active = self._active_live_session() or self._live_sessions[0]
                self._active_live_id = active.id
                self.page_tabs.setCurrentIndex(self._live_sessions.index(active))
            else:
                self._active_live_id = None
            self.page_tabs.blockSignals(False)
        finally:
            self._rebuilding_pages = False
        for session in self._live_sessions:
            session.refresh_panel()

    def _activate_page(self, session: LiveSession) -> None:
        if session not in self._live_sessions:
            return
        self._active_live_id = session.id
        index = self._live_sessions.index(session)
        if self.page_tabs.currentIndex() != index:
            self.page_tabs.blockSignals(True)
            self.page_tabs.setCurrentIndex(index)
            self.page_tabs.blockSignals(False)
        self._mirror_live_session(session)
        self._place_live_panel(session)

    def _on_page_tab_changed(self, index: int) -> None:
        if self._rebuilding_pages or index < 0:
            return
        session_id = self.page_tabs.tabData(index)
        for session in self._live_sessions:
            if session.id == session_id:
                self._activate_page(session)
                return

    def _on_live_session_changed(self, session: LiveSession) -> None:
        if session not in self._live_sessions:
            return
        index = self._live_sessions.index(session)
        if hasattr(self, "page_tabs"):
            self._update_page_tab(index, session)
        session.refresh_panel()
        if session.id == self._active_live_id:
            self._mirror_live_session(session)

    def _on_live_session_copied(self, session: LiveSession) -> None:
        if session.panel is not None:
            session.panel.flash_status("已复制译文")
        self.toast.show_message("已复制译文")

    def _add_live_session(self, initial_image, metadata: dict) -> LiveSession:
        """Create one page (region, frame, own subtitle, workers, history) in this app."""
        self._next_live_id += 1
        self._next_live_sequence += 1
        session = LiveSession(
            self,
            self._next_live_id,
            len(self._live_sessions),
            dict(metadata),
            initial_image,
            self._ocr_mode(),
            self._source_for_translation(),
            self.recognizer,
        )
        self._live_sessions.append(session)
        if self._active_live_id is None:
            self._active_live_id = session.id
        self._renumber_live_pages()
        self._rebuild_pages()
        self._sync_live_ui()
        active = self._active_live_session() or session
        self._mirror_live_session(active)
        session.refresh_panel()
        if session.panel is not None:
            session.panel.show()
        self._place_live_panel(session)
        return session

    def _ensure_live_timer(self) -> None:
        if self._live_sessions and not self._live_timer.isActive():
            self._live_timer.start(self.LIVE_POLL_MS)
        elif not self._live_sessions and self._live_timer.isActive():
            self._live_timer.stop()

    def _live_tick(self) -> None:
        if self.selector.active or self._capture_pending:
            # Never OCR the dark selection overlay while the user is framing
            # another page; live pages resume as soon as selection ends.
            return
        for session in list(self._live_sessions):
            if not session.active:
                continue
            try:
                session.tick()
            except Exception as exc:
                session._capture_failed(f"监听选区时发生错误：{exc}")

    def _place_live_panel(self, session: LiveSession | None = None) -> None:
        target = session if session in self._live_sessions else self._active_live_session()
        if target is None:
            return
        panel = target.panel
        if (
            panel is None
            or not target.active
            or not panel.isVisible()
            or panel.pinned
            or getattr(panel, "user_resized", False)
        ):
            return
        # Never fight the user's own subtitle placement after they drag it.
        if panel.user_moved:
            return
        region_data = target.region or {}
        rect = QRect(*region_data.get("rect", [0, 0, 200, 80]))
        screen = QGuiApplication.screenAt(rect.center())
        if screen is None:
            screen = next(
                (item for item in QGuiApplication.screens() if (item.name() or "display") == region_data.get("screen")),
                QGuiApplication.primaryScreen(),
            )
        available = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        occupied: list[QRect] = []
        for other in self._live_sessions:
            if other is target or other.panel is None or not other.active:
                continue
            if other.panel.isVisible():
                occupied.append(QRect(other.panel.frameGeometry()))
        if self.isVisible() and not self.isMinimized():
            occupied.append(QRect(self.frameGeometry()))
        position = choose_panel_position(
            rect, available, panel.size(), gap=14, occupied=occupied
        )
        panel.move(position)
        panel.raise_()

    def _mirror_live_session(self, session: LiveSession) -> None:
        """Show the active page in the main OCR window (other pages keep running)."""
        if not session.active or session not in self._live_sessions:
            return
        if session.id != self._active_live_id:
            return
        self._ocr_busy = False
        if session.last_image is not None and session.capture_path and Path(session.capture_path).exists():
            self._set_current_image(session.last_image, session.capture_path, metadata=session.region)
            self._current_history_id = session.history_id
        self.ocr_edit.blockSignals(True)
        self.ocr_edit.setPlainText(session.last_text)
        self.ocr_edit.blockSignals(False)
        self.ocr_edit.setReadOnly(True)
        self.copy_ocr_btn.setEnabled(bool(session.last_text.strip()))
        self.ocr_progress.hide()
        self._set_badge(self.ocr_badge, f"页面 {session.sequence} · 实时", "success")
        self.ocr_status.setText(
            f"正在同一软件内监听 {len(self._live_sessions)} 个页面；当前显示页面 {session.sequence}，"
            "其余页面独立运行，可在主窗口页签间切换；每个页面保留自己的字幕窗。拖动或调整本窗口大小不影响监听。"
        )
        result = session.last_result
        if result is not None and session.last_text and session.placeholder is None:
            self._current_result = result
            self.translation_text.setPlainText(result.text)
            self.translation_stack.setCurrentIndex(2)
            self.copy_translation_btn.setEnabled(True)
            self._update_translation_badges()
            self.translation_notes.setText(" ".join(result.notes) if result.notes else "实时翻译已完成。")
        else:
            self._current_result = None
            is_error = session.status == "error"
            if session.placeholder:
                message = session.placeholder
            elif is_error:
                message = "这个页面的最新文字尚未翻译成功，请查看字幕页提示或点重试图标。"
            else:
                message = "正在翻译最新文字，字幕页会先显示结果…"
            self._show_translation_placeholder(message)
            self._set_badge(
                self.translation_badge,
                f"页面 {session.sequence} · {'失败' if is_error else '处理中'}",
                "error" if is_error else "neutral",
            )
            self.translation_notes.setText("同一软件内每个页面独立监听；任一页面文字变化只会更新该页。")

    def _sync_live_ui(self) -> None:
        active = bool(self._live_sessions)
        self.ocr_edit.setReadOnly(active or self._ocr_busy)
        self._update_busy_ui()
        self._refresh_history_list()
        if active:
            self._ensure_live_timer()
        else:
            self._live_timer.stop()

    def _track_worker(self, worker) -> None:
        self._threads.add(worker)
        worker.finished.connect(lambda w=worker: self._thread_finished(w))

    def _end_live_session(self, session: LiveSession, *, restore_focus: bool = True) -> None:
        if session not in self._live_sessions and not session.active:
            return
        was_active = self._active_live_id == session.id
        old_index = self._live_sessions.index(session) if session in self._live_sessions else -1
        session.stop()
        self._live_sessions = [item for item in self._live_sessions if item is not session]
        if not self._live_sessions:
            self._active_live_id = None
            self._live_timer.stop()
            self.ocr_edit.setReadOnly(False)
            self._set_badge(self.ocr_badge, "实时字幕已停止", "neutral")
            self.ocr_status.setText("全部实时页面已停止。当前显示的是最后一个页面的最近一帧，可继续编辑或单次识别。")
            self.translation_notes.setText("没有正在监听的页面。")
            self._rebuild_pages()
        else:
            if was_active:
                replacement = self._live_sessions[min(max(old_index, 0), len(self._live_sessions) - 1)]
                self._active_live_id = replacement.id
            self._renumber_live_pages()
            self._rebuild_pages()
            active = self._active_live_session() or self._live_sessions[0]
            self._mirror_live_session(active)
            self._place_live_panel(active)
        self._sync_live_ui()
        if restore_focus and not self._live_sessions:
            self.show()
            self.raise_()
            self.activateWindow()

    def _stop_all_live_sessions(self, *, restore_focus: bool) -> None:
        for session in list(self._live_sessions):
            self._end_live_session(session, restore_focus=False)
        if restore_focus:
            self.show()
            self.raise_()
            self.activateWindow()
    def _set_current_image(self, image, path: str, metadata: dict | None = None) -> None:
        self._pil_image = image
        self._capture_path = path
        pixmap = QPixmap(path)
        self._preview_pixmap = pixmap if not pixmap.isNull() else None
        self._preview_label_has_image = True
        self.preview_label.setStyleSheet(
            "background:#F5F1E8; border:1px solid #E0D9CD; border-radius:13px; padding:4px;"
        )
        self.preview_label.setText("")
        self._update_preview_pixmap()
        self.recapture_btn.show()
        self.preview_badge.setText("已选择")
        self._set_badge(self.preview_badge, "已选择", "coral")
        width, height = image.size
        if metadata:
            rect = metadata.get("rect") or [0, 0, width, height]
            self.image_meta.setText(
                f"选区 {width} × {height} px  ·  屏幕位置 ({rect[0]}, {rect[1]})  ·  缩放 {metadata.get('dpr', 1):g}×"
                + (f"  ·  显示器 {metadata.get('screen')}" if metadata.get("screen") else "")
            )
        else:
            self.image_meta.setText(f"图片 {width} × {height} px  ·  已载入 {Path(path).name}")
        QTimer.singleShot(40, self._update_preview_pixmap)

    def _update_preview_pixmap(self) -> None:
        if not self._preview_pixmap or self._preview_pixmap.isNull():
            return
        available = self.preview_label.size() - QSize(26, 18)
        if available.width() < 60 or available.height() < 40:
            return
        scaled = self._preview_pixmap.scaled(available, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.preview_label.setPixmap(scaled)

    def _choose_image_file(self) -> None:
        if self._live_sessions:
            self.toast.show_message("实时页面仍在监听；请先停止全部字幕页，再打开图片")
            return
        if self._ocr_busy or self._translate_busy:
            return
        path, _ = QFileDialog.getOpenFileName(self, "打开要识别的图片", str(Path.home()), IMAGE_FILTER)
        if path:
            self.load_image_file(path)

    def load_image_file(self, path: str) -> bool:
        if self._live_sessions:
            self.toast.show_message("实时页面仍在监听；请先停止全部字幕页，再打开图片")
            return False
        if self._ocr_busy or self._translate_busy:
            self.toast.show_message("当前任务还在进行，请稍候")
            return False
        try:
            from PIL import Image

            file_path = Path(path)
            if file_path.stat().st_size > 60 * 1024 * 1024:
                raise ValueError("图片超过 60 MB，请先缩小后再试。")
            with Image.open(file_path) as opened:
                image = opened.convert("RGB").copy()
        except Exception as exc:
            QMessageBox.warning(self, "无法打开图片", f"这个文件无法作为图片读取：\n{exc}")
            return False
        stored_path = self._save_capture(image)
        self._current_history_id = None
        self._set_current_image(image, stored_path, metadata=None)
        self.image_meta.setText(f"图片 {image.width} × {image.height} px  ·  文件 {Path(path).name}")
        QTimer.singleShot(60, self._run_ocr_on_current)
        return True

    def _run_ocr_on_current(self) -> None:
        if self._pil_image is None:
            self.toast.show_message("请先框选屏幕区域或打开图片")
            return
        if self._ocr_busy or self._translate_busy:
            return
        self._translate_seq += 1
        self._ocr_busy = True
        self._current_result = None
        self._current_history_id = None
        self.ocr_edit.blockSignals(True)
        self.ocr_edit.clear()
        self.ocr_edit.blockSignals(False)
        self.ocr_edit.setReadOnly(True)
        self.copy_ocr_btn.setEnabled(False)
        self.copy_translation_btn.setEnabled(False)
        self._set_badge(self.ocr_badge, "识别中…", "blue")
        self.ocr_progress.show()
        self.ocr_status.setText("正在准备本地 OCR 模型…")
        self._show_translation_placeholder("正在识别截图中的文字，完成后会自动翻译。")
        self._set_badge(self.translation_badge, "等待识别", "neutral")
        self.translation_notes.setText("图片只在本机处理，不会发送到网络。")
        self._update_busy_ui()
        worker = OcrWorker(self.recognizer, self._pil_image, self)
        self._threads.add(worker)
        worker.stage.connect(self._on_ocr_stage)
        worker.done.connect(self._on_ocr_done)
        worker.failed.connect(self._on_ocr_failed)
        worker.finished.connect(lambda w=worker: self._thread_finished(w))
        worker.start()

    def _on_ocr_stage(self, message: str) -> None:
        self.ocr_status.setText(message)

    def _on_ocr_done(self, result) -> None:
        self._ocr_busy = False
        self.ocr_edit.setReadOnly(False)
        self.ocr_progress.hide()
        self._update_busy_ui()
        self.ocr_edit.blockSignals(True)
        self.ocr_edit.setPlainText(result.text)
        self.ocr_edit.blockSignals(False)
        if not result.text.strip():
            self._set_badge(self.ocr_badge, "未识别到文字", "warn")
            self.ocr_status.setText("没有识别到文字。请尝试框选更清晰、更大的文字区域，或换一张图片。")
            self._show_translation_placeholder("没有识别到可翻译的文字。")
            self._set_badge(self.translation_badge, "等待识别", "neutral")
            self.translation_notes.setText("OCR 已在本机完成。")
            return
        self.copy_ocr_btn.setEnabled(True)
        self._set_badge(self.ocr_badge, f"已识别 {result.line_count} 行", "success")
        confidence = result.mean_score * 100 if result.mean_score else 0
        self.ocr_status.setText(
            f"识别完成 · {result.elapsed_ms} ms · 平均置信度 {confidence:.0f}% · {ocr_language_label(result.language)} · 本地 OCR"
        )
        self._current_history_id = None
        item = self.history.append(
            source_text=result.text,
            translated_text="",
            source_lang=self._source_for_translation(),
            mode=self._ocr_mode(),
            origin="ocr",
            capture_path=self._capture_path,
        )
        self._current_history_id = item.id
        self._refresh_history_list()
        if self.auto_button.isChecked():
            self._translate_current()
        else:
            self._show_translation_placeholder("识别完成。点击「翻译」或按 Ctrl+Enter 调用译镜翻译。")
            self._set_badge(self.translation_badge, "等待翻译", "neutral")
            self.translation_notes.setText(f"文字来自本地 OCR（{result.elapsed_ms} ms）；尚未翻译。")

    def _on_ocr_failed(self, message: str) -> None:
        self._ocr_busy = False
        self.ocr_edit.setReadOnly(False)
        self.ocr_progress.hide()
        self._update_busy_ui()
        self._set_badge(self.ocr_badge, "识别失败", "error")
        self.ocr_status.setText(message)
        self.toast.show_message("文字识别失败，请查看提示")
        self._show_translation_placeholder("文字识别没有成功，暂时无法翻译。")

    def _update_busy_ui(self) -> None:
        busy = self._ocr_busy or self._translate_busy
        live_running = bool(self._live_sessions)
        # Restored 1.4.0 sidebar controls plus their menu-action counterparts.
        self.live_btn.setEnabled(not busy)
        self.live_btn.setText("添加页面" if live_running else "实时选区翻译")
        self.multi_btn.setEnabled(not busy)
        self.multi_btn.setText("添加多框" if live_running else "多框翻译")
        self.capture_btn.setEnabled(not busy and not live_running)
        self.capture_btn.setText("处理中…" if (self._ocr_busy or self._translate_busy) else "单次截屏")
        self.open_image_btn.setEnabled(not busy and not live_running)
        self.recapture_btn.setEnabled(not busy and not live_running)
        self.translate_btn.setEnabled(not busy and not live_running)
        self.translate_btn.setText("翻译中…" if self._translate_busy else "翻译")
        self.lang_combo.setEnabled(not busy)
        self.auto_button.setEnabled(not busy)
        if hasattr(self, "action_live"):
            self.action_live.setText("添加页面" if live_running else "实时选区翻译")
            self.action_multi.setText("添加多框" if live_running else "多框翻译")
            self.action_live.setEnabled(not busy)
            self.action_multi.setEnabled(not busy)
            self.action_capture.setText("处理中…" if busy else "单次截屏")
            self.action_capture.setEnabled(not busy and not live_running)
            self.action_open_image.setEnabled(not busy and not live_running)
            self.action_refresh_page.setEnabled(live_running and not busy)
            self.action_stop_all.setEnabled(live_running)
            for action in getattr(self, "engine_actions", {}).values():
                action.setEnabled(not busy)
            for action in getattr(self, "language_actions", {}).values():
                action.setEnabled(not busy)
            self.action_auto_translate.setEnabled(not busy)
        if busy:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        else:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()

    # --------------------------------------------------------------- translate

    def _source_for_translation(self) -> str:
        code = str(self.config.get("ocr_lang") or "auto")
        return code if code in {"ja", "en", "zh"} else "auto"

    def _on_ocr_text_changed(self) -> None:
        has_text = bool(self.ocr_edit.toPlainText().strip())
        self.copy_ocr_btn.setEnabled(has_text and not self._ocr_busy)

    def _translate_current(self) -> None:
        if self._live_sessions:
            self.toast.show_message("实时页面仍在监听；请先停止全部字幕页，再编辑或手动翻译识别文字")
            return
        if self._ocr_busy or self._translate_busy:
            return
        text = self.ocr_edit.toPlainText().strip()
        if not text:
            self.toast.show_message("请先框选并识别文字")
            self.ocr_edit.setFocus()
            return
        mode = self._ocr_mode()
        if mode == "deepseek" and not self.config.has_api_key():
            self._show_translation_error(
                "尚未配置 DeepSeek API Key。请打开翻译器，在「设置」中填写并保存，然后回到这里重试；也可以切换到智能翻译或本地神经。",
                allow_settings=True,
            )
            self.toast.show_message("请先在翻译器中配置 DeepSeek API Key")
            return
        self._translate_seq += 1
        seq = self._translate_seq
        source = self._source_for_translation()
        self._translate_busy = True
        self._update_busy_ui()
        if mode == "deepseek":
            self.ocr_loading_title.setText("DeepSeek 正在翻译…")
            badge_kind = "deepseek"
            badge_text = "DeepSeek"
            notes = "正在通过 HTTPS 调用 DeepSeek；仅发送识别出的文字和翻译指令。"
        elif mode == "neural":
            self.ocr_loading_title.setText("本地神经模型正在整句翻译…")
            badge_kind = "local"
            badge_text = "本地神经"
            notes = "正在使用随包的 OPUS-MT 本地神经模型整句翻译；原文不会上传。"
        else:
            self.ocr_loading_title.setText("正在整句翻译…")
            badge_kind = "local"
            badge_text = "智能翻译"
            notes = "智能翻译：已配置 DeepSeek 时优先用 DeepSeek，否则用本地神经整句翻译。"
        self.translation_stack.setCurrentIndex(1)
        self._set_badge(self.translation_badge, f"{badge_text} · 翻译中…", badge_kind)
        self.copy_translation_btn.setEnabled(False)
        self.translation_notes.setText(notes)
        worker = TranslateWorker(self.service, text, mode, source, self)
        self._threads.add(worker)
        worker.done.connect(lambda result, request_id=seq: self._translation_done(request_id, result))
        worker.failed.connect(lambda message, request_id=seq: self._translation_failed(request_id, message))
        worker.finished.connect(lambda w=worker: self._thread_finished(w))
        worker.start()

    def _translation_done(self, seq: int, result) -> None:
        if seq != self._translate_seq:
            return
        self._translate_busy = False
        self._update_busy_ui()
        self._current_result = result
        self.translation_text.setPlainText(result.text)
        self.translation_stack.setCurrentIndex(2)
        self.copy_translation_btn.setEnabled(True)
        self._update_translation_badges()
        self.translation_notes.setText("  ".join(result.notes) if result.notes else "翻译完成。")
        text = self.ocr_edit.toPlainText().strip()
        if self._current_history_id:
            self.history.update(
                self._current_history_id,
                source_text=text,
                translated_text=result.text,
                source_lang=result.source_lang,
                mode=result.mode,
                model=result.model,
                capture_path=self._capture_path,
            )
        else:
            item = self.history.append(
                source_text=text,
                translated_text=result.text,
                source_lang=result.source_lang,
                mode=result.mode,
                origin="ocr",
                model=result.model,
                capture_path=self._capture_path,
            )
            self._current_history_id = item.id
        self._refresh_history_list()

    def _translation_failed(self, seq: int, message: str) -> None:
        if seq != self._translate_seq:
            return
        self._translate_busy = False
        self._update_busy_ui()
        self._show_translation_error(message, allow_settings=("API Key" in message or "设置" in message))

    def _update_translation_badges(self) -> None:
        if self._current_result is not None:
            result = self._current_result
            actual = (
                "DeepSeek" if result.mode == "deepseek"
                else "本地神经" if result.mode == "neural"
                else "本地词典"
            )
            self._set_badge(
                self.translation_badge, f"{result.source_display} → 中文 · {actual}",
                "deepseek" if result.mode == "deepseek" else "neutral",
            )
        else:
            mode = self._ocr_mode()
            if mode == "deepseek":
                self._set_badge(self.translation_badge, "DeepSeek", "deepseek")
            elif mode == "neural":
                self._set_badge(self.translation_badge, "本地神经", "local")
            else:
                self._set_badge(self.translation_badge, "智能翻译", "local")

    def _show_translation_placeholder(self, message: str) -> None:
        self._current_result = None
        self.copy_translation_btn.setEnabled(False)
        self.translation_stack.setCurrentIndex(0)
        self.translation_empty_body.setText(message)

    def _show_translation_error(self, message: str, *, allow_settings: bool = False) -> None:
        self._current_result = None
        self.copy_translation_btn.setEnabled(False)
        self.translation_error_message.setText(message)
        self.translation_error_button.setVisible(allow_settings)
        self.translation_stack.setCurrentIndex(3)
        self._set_badge(self.translation_badge, "未完成", "error")
        self.translation_notes.setText("可改用「智能翻译」或「本地神经」：无需 Key，整句翻译在本机完成。")

    # -------------------------------------------------------------- recent list

    def _recent_items(self) -> list[HistoryItem]:
        return [item for item in self.history.items() if item.origin == "ocr"]

    def _refresh_history_list(self) -> None:
        # The recent-lookup list no longer lives in the sidebar; update the
        # standalone dialog when it has been opened.
        dialog = getattr(self, "recent_dialog", None)
        if dialog is not None:
            dialog.set_items(self._recent_items())

    def _open_recent_dialog(self) -> None:
        if self.recent_dialog is None:
            dialog = RecentLookupsDialog(self)
            dialog.itemChosen.connect(self._load_recent_record)
            self.recent_dialog = dialog
        self.recent_dialog.set_items(self._recent_items())
        self.recent_dialog.show()
        self.recent_dialog.raise_()
        self.recent_dialog.activateWindow()

    def _on_recent_clicked(self, current) -> None:
        item_id = current.data(Qt.UserRole)
        if item_id:
            self._load_recent_record(str(item_id))

    def _load_recent_record(self, item_id: str) -> None:
        if self._live_sessions:
            self.toast.show_message("实时页面仍在监听；请先停止全部字幕页，再载入历史记录")
            return
        if self._ocr_busy or self._translate_busy:
            return
        record = next((item for item in self.history.items() if item.id == item_id), None)
        if record is None:
            return
        self._current_history_id = record.id
        self._translate_seq += 1
        self._current_result = None
        self.copy_translation_btn.setEnabled(False)
        self.ocr_edit.setPlainText(record.source_text)
        self.ocr_edit.setReadOnly(False)
        self.copy_ocr_btn.setEnabled(bool(record.source_text.strip()))
        self._set_badge(self.ocr_badge, "已载入记录", "neutral")
        self.ocr_status.setText(f"正在查看 {record.display_time()} 的取词记录，可直接修改文字后重新翻译。")
        path = Path(record.capture_path) if record.capture_path else None
        if path and path.exists():
            pixmap = QPixmap(str(path))
            if not pixmap.isNull():
                self._preview_pixmap = pixmap
                self._capture_path = str(path)
                self.preview_label.setStyleSheet(
                    "background:#F5F1E8; border:1px solid #E0D9CD; border-radius:13px; padding:4px;"
                )
                self.preview_label.setText("")
                self._update_preview_pixmap()
                QTimer.singleShot(30, self._update_preview_pixmap)
                self._set_badge(self.preview_badge, "历史截图", "neutral")
                self.recapture_btn.show()
                self.image_meta.setText(f"历史截图 · {record.display_time()}  ·  {path.name}")
            else:
                self._clear_preview("历史截图文件无法读取")
        else:
            self._capture_path = ""
            self._clear_preview("这条记录没有保存截图")
        if record.translated_text.strip():
            self.translation_text.setPlainText(record.translated_text)
            self.translation_stack.setCurrentIndex(2)
            self.copy_translation_btn.setEnabled(True)
            self._set_badge(
                self.translation_badge,
                (
                    "DeepSeek" if record.mode == "deepseek"
                    else "本地神经" if record.mode == "neural"
                    else "本地词典" if record.mode == "local"
                    else "智能翻译"
                ) + " · 已保存",
                "deepseek" if record.mode == "deepseek" else "local",
            )
            self.translation_notes.setText(f"历史译文 · {record.display_time()}")
        else:
            self._show_translation_placeholder("这条记录尚未翻译。点击「翻译」调用译镜翻译。")
            self._set_badge(self.translation_badge, "等待翻译", "neutral")
            self.translation_notes.setText(f"历史记录 · {record.display_time()}")
        # Changing the mode switch to the record's mode would not trigger an API
        # call; only the badge reflects how it was originally translated.
        if self.recent_dialog is not None and self.recent_dialog.isVisible():
            self.recent_dialog.hide()
        self.show()
        self.raise_()
        self.activateWindow()

    def _clear_preview(self, message: str) -> None:
        self._preview_pixmap = None
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setStyleSheet(
            "background:#F5F1E8; border:1px dashed #D5CFC3; border-radius:13px; "
            "color:#819093; font-size:13px; padding:8px;"
        )
        self.preview_label.setText(message)
        self.recapture_btn.hide()
        self._set_badge(self.preview_badge, "尚未选择", "neutral")
        self.image_meta.setText("点击「实时选区翻译」重新监听，或「单次截屏」/ 打开图片。")

    # ---------------------------------------------------------------- clipboard

    def _copy_ocr(self) -> None:
        text = self.ocr_edit.toPlainText()
        if text.strip():
            QApplication.clipboard().setText(text)
            self.toast.show_message("识别文字已复制")

    def _copy_translation(self) -> None:
        if self._current_result is not None:
            QApplication.clipboard().setText(self._current_result.text)
            self.toast.show_message("译文已复制")

    # ----------------------------------------------------------------- launching

    def _open_translator(self, *, settings: bool = False) -> None:
        args: list[str] = []
        if settings:
            args.append("--settings")
        if is_frozen():
            candidate = Path(sys.executable).with_name("LexiLens.exe")
            program = str(candidate) if candidate.exists() else sys.executable
            workdir = str(candidate.parent) if candidate.exists() else str(Path(sys.executable).parent)
        else:
            program = sys.executable
            args = ["-m", "lexilens.translator_app"] + args
            workdir = str(Path(__file__).resolve().parent.parent)
        started, _pid = QProcess.startDetached(program, args, workdir)
        if not started:
            self.toast.show_message("无法启动翻译器，请从开始菜单或启动脚本打开")

    # ------------------------------------------------------------- event hooks

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if hasattr(self, "action_capture_protection"):
            self._apply_capture_protection()
        self._ensure_floating_ball()
        if not self._hotkey_attempted and QGuiApplication.platformName() == "windows":
            self._hotkey_attempted = True
            try:
                self._hotkey_filter = GlobalHotkeyFilter(self.start_live_capture)
                app = QApplication.instance()
                if app is not None:
                    app.installNativeEventFilter(self._hotkey_filter)
                registered = self._hotkey_filter.register(int(self.winId()))
                self._update_hotkey_hint(registered)
            except Exception:
                self._update_hotkey_hint(False)
        QTimer.singleShot(0, self._update_preview_pixmap)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange and self.isActiveWindow() and not self._ocr_busy and not self._translate_busy:
            self._refresh_external_state()

    def _refresh_external_state(self) -> None:
        try:
            self.config.load()
            self.history.load()
            self.repo.reload()
        except Exception:
            return
        self._refresh_key_banner()
        self._refresh_history_list()
        self._apply_appearance_settings()
        if hasattr(self, "action_capture_protection"):
            enabled = self._capture_protection_enabled()
            if self.action_capture_protection.isChecked() != enabled:
                self.action_capture_protection.blockSignals(True)
                self.action_capture_protection.setChecked(enabled)
                self.action_capture_protection.blockSignals(False)
            if hasattr(self, "capture_protection_btn"):
                if self.capture_protection_btn.isChecked() != enabled:
                    self.capture_protection_btn.blockSignals(True)
                    self.capture_protection_btn.setChecked(enabled)
                    self.capture_protection_btn.blockSignals(False)
                self._update_capture_protection_text()
            self._apply_capture_protection()
        if hasattr(self, "engine_actions"):
            mode_action = self.engine_actions.get(self._ocr_mode())
            if mode_action is not None:
                mode_action.setChecked(True)
        if hasattr(self, "language_actions"):
            code = str(self.config.get("ocr_lang") or "auto")
            language_action = self.language_actions.get(code)
            if language_action is not None:
                language_action.setChecked(True)
            if hasattr(self, "lang_combo") and not self._ocr_busy:
                index = self.lang_combo.findData(code)
                if index >= 0 and self.lang_combo.currentIndex() != index:
                    self.lang_combo.blockSignals(True)
                    self.lang_combo.setCurrentIndex(index)
                    self.lang_combo.blockSignals(False)
                    self._apply_ocr_language(code)
        if hasattr(self, "action_auto_translate"):
            auto_enabled = bool(self.config.get("ocr_auto_translate", True))
            if self.action_auto_translate.isChecked() != auto_enabled:
                self.action_auto_translate.setChecked(auto_enabled)
            if hasattr(self, "auto_button"):
                if self.auto_button.isChecked() != auto_enabled:
                    self.auto_button.blockSignals(True)
                    self.auto_button.setChecked(auto_enabled)
                    self.auto_button.blockSignals(False)
                self._update_auto_button_text()
        if (
            self._current_result is None
            and not self._ocr_busy
            and not self._translate_busy
            and not self._live_sessions
        ):
            if self._ocr_mode() == "deepseek" and not self.config.has_api_key():
                self.translation_notes.setText("DeepSeek 的 API Key 可在翻译器的「设置」中配置。")
            else:
                self.translation_notes.setText("翻译会使用与翻译器相同的智能翻译/本地神经/DeepSeek 设置。")

    def _thread_finished(self, worker) -> None:
        self._threads.discard(worker)
        worker.deleteLater()
        if self._close_pending and not self._threads and not self._live_sessions and not self.selector.active:
            QTimer.singleShot(0, self.close)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "toast"):
            self.toast.reposition()
        self._update_preview_pixmap()

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls() and any(
            Path(url.toLocalFile()).suffix.lower() in IMAGE_SUFFIXES for url in event.mimeData().urls()
        ):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if Path(path).suffix.lower() in IMAGE_SUFFIXES:
                self.load_image_file(path)
                event.acceptProposedAction()
                return

    @staticmethod
    def _set_badge(label: QLabel, text: str, kind: str) -> None:
        label.setText(text)
        label.setProperty("badge", kind)
        label.style().unpolish(label)
        label.style().polish(label)

    # ----------------------------------------------------------- window state

    def _restore_geometry(self) -> None:
        encoded = str(self.config.get("ocr_geometry") or "")
        if encoded:
            try:
                self.restoreGeometry(QByteArray.fromBase64(encoded.encode("ascii")))
            except Exception:
                pass

    def _save_geometry(self) -> None:
        try:
            self.config.set("ocr_geometry", bytes(self.saveGeometry().toBase64()).decode("ascii"))
        except Exception:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._live_sessions:
            self._stop_all_live_sessions(restore_focus=False)
        if any(thread.isRunning() for thread in self._threads) or self.selector.active:
            self._close_pending = True
            event.ignore()
            self.toast.show_message("实时页面已停止，正在等待后台请求结束，随后会自动关闭…")
            return
        self._close_pending = False
        if self._hotkey_filter is not None:
            self._hotkey_filter.unregister()
            app = QApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self._hotkey_filter)
            self._hotkey_filter = None
        if self.recent_dialog is not None:
            self.recent_dialog.close()
            self.recent_dialog.deleteLater()
            self.recent_dialog = None
        if getattr(self, "font_dialog", None) is not None:
            self.font_dialog.close()
            self.font_dialog.deleteLater()
            self.font_dialog = None
        if getattr(self, "floating_ball", None) is not None:
            self.floating_ball.close()
            self.floating_ball.deleteLater()
            self.floating_ball = None
        self._save_geometry()
        event.accept()
