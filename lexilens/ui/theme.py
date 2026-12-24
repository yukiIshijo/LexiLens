from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from ..paths import resources_dir

COLORS = {
    "paper": "#F3F0E8",
    "surface": "#FFFFFF",
    "soft": "#F8F5EE",
    "ink": "#173038",
    "muted": "#6E7F82",
    "border": "#DFDAD0",
    "accent": "#147D73",
    "accent_dark": "#0F665E",
    "accent_soft": "#DEF1ED",
    "coral": "#E87355",
    "coral_soft": "#FFF0E9",
    "nav": "#122C33",
    "nav_light": "#1B4048",
    "danger": "#BF4B3E",
    "danger_soft": "#FBEAE7",
    "success": "#187A5B",
    "success_soft": "#E4F4EC",
    "warn": "#A86716",
    "warn_soft": "#FFF2DD",
}

APP_QSS = """
* { outline: none; }
QWidget {
    color: #173038;
    font-family: "Segoe UI", "Microsoft YaHei UI", "Yu Gothic UI";
    font-size: 14px;
}
QMainWindow, QDialog, QWidget#AppRoot, QWidget#ContentRoot { background: #F3F0E8; }
QWidget#Sidebar { background: #122C33; }
QWidget#Sidebar QLabel { color: #BFD6D8; }
QLabel#BrandTitle { color: #FBF5E8; font-size: 25px; font-weight: 700; }
QLabel#BrandSub { color: #90AFB4; font-size: 10px; font-weight: 600; letter-spacing: 2px; }
QLabel#SidebarSection { color: #789BA1; font-size: 10px; font-weight: 700; letter-spacing: 1px; }
QLabel#NavFooter { color: #83A3A8; font-size: 11px; }
QLabel#NavFooterStrong { color: #D3E3E2; font-size: 12px; font-weight: 600; }
QPushButton#Nav {
    background: transparent; color: #C6D9DB; border: none; border-radius: 11px;
    text-align: left; padding: 12px 14px; font-size: 14px; font-weight: 500;
}
QPushButton#Nav:hover { background: #1B3D45; color: #FFFFFF; }
QPushButton#Nav:checked {
    background: #204750; color: #FFF8EE; font-weight: 600;
    border-left: 3px solid #F08A6C; padding-left: 11px;
}
QLabel#PageTitle { font-size: 27px; font-weight: 700; color: #142D34; }
QLabel#PageSubtitle { font-size: 13px; color: #708083; }
QLabel#SectionTitle { font-size: 19px; font-weight: 700; color: #173038; }
QLabel#CardTitle { font-size: 17px; font-weight: 700; color: #173038; }
QLabel#Muted { color: #718286; font-size: 12px; }
QLabel#TinyMuted { color: #879598; font-size: 11px; }
QLabel[role="eyebrow"] { color: #7D8C8F; font-size: 10px; font-weight: 700; letter-spacing: 1px; }
QLabel[role="emptyTitle"] { font-size: 21px; font-weight: 700; color: #28434A; }
QLabel[role="emptyBody"] { font-size: 13px; color: #7B8B8E; }
QLabel[role="result"] { background: transparent; border: none; color: #162F36; font-size: 21px; font-weight: 500; }
QFrame#Card { background: #FFFFFF; border: 1px solid #E2DDD3; border-radius: 18px; }
QFrame#SoftCard { background: #F8F5EE; border: 1px solid #ECE6DA; border-radius: 14px; }
QFrame#TintCard { background: #E8F4F1; border: 1px solid #D0E9E3; border-radius: 14px; }
QFrame#WarnCard { background: #FFF4E1; border: 1px solid #F1DAB7; border-radius: 12px; }
QFrame#ErrorCard { background: #FCEDE9; border: 1px solid #F0D2CB; border-radius: 12px; }
QFrame#StatTile { background: #F8F5EE; border: 1px solid #EAE4D8; border-radius: 14px; }
QFrame#Toast { background: #17363E; border: 1px solid #2B555E; border-radius: 12px; }
QLabel#ToastText { color: #FFF8EC; font-size: 13px; font-weight: 600; }
QFrame#NavDivider { background: #24444B; max-height: 1px; }
QFrame#SidebarInfo { background: #1A3B43; border: 1px solid #294C54; border-radius: 13px; }
QFrame#LivePanel { background: #0C2228; border: 1px solid #3F656C; border-radius: 14px; }
QTextBrowser#liveResult {
    background: transparent; border: none; padding: 0px; color: #FFF7E8;
    font-family: "Segoe UI", "Microsoft YaHei UI", "Yu Gothic UI"; font-size: 26px; font-weight: 600;
    selection-background-color: #4E9D91; selection-color: #FFFFFF;
}
QLabel#LiveIndex {
    background: #D9684C; color: #FFF8EC; border: 1px solid rgba(255, 245, 230, 70);
    border-radius: 11px; font-size: 11px; font-weight: 700;
}
QLabel#LiveIndex[liveState="paused"] { background: #B78335; }
QLabel#LiveIndex[liveState="changed"] { background: #B78335; }
QLabel#LiveIndex[liveState="working"] { background: #347B95; }
QLabel#LiveIndex[liveState="error"] { background: #B24237; }
QLabel#LiveIndex[liveState="flash"] { background: #218D71; }
QPushButton[kind="liveIcon"], QPushButton[kind="liveClose"] {
    background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 0px;
}
QPushButton[kind="liveIcon"]:hover { background: #234851; }
QPushButton[kind="liveIcon"]:pressed { background: #2B5660; }
QPushButton[kind="liveIcon"]:checked { background: #254A53; border: 1px solid #F1B55F; }
QPushButton[kind="liveIcon"]:disabled { background: transparent; }
QPushButton[kind="liveClose"]:hover { background: #B54539; }
QPushButton[kind="liveClose"]:pressed { background: #963A31; }
QPushButton[kind="toggle"] {
    background: #F1EFE8; color: #697B7F; border: 1px solid #DFDACF; border-radius: 10px;
    padding: 4px 11px; font-size: 11px; font-weight: 700; min-height: 17px;
}
QPushButton[kind="toggle"]:hover { border-color: #B6CFC9; }
QPushButton[kind="toggle"]:checked { background: #DFF2ED; color: #0E6B61; border: 1px solid #BBDDD6; }
QPushButton { font-size: 13px; }
QPushButton[kind="primary"] {
    background: #147D73; color: #FFFFFF; border: none; border-radius: 11px;
    padding: 10px 20px; font-weight: 700; font-size: 14px; min-height: 22px;
}
QPushButton[kind="primary"]:hover { background: #0F6E65; }
QPushButton[kind="primary"]:pressed { background: #0C5A53; }
QPushButton[kind="primary"]:disabled { background: #A9C8C3; color: #F3FAF8; }
QPushButton[kind="coral"] {
    background: #E87355; color: #FFFFFF; border: none; border-radius: 11px;
    padding: 10px 20px; font-weight: 700; font-size: 14px; min-height: 22px;
}
QPushButton[kind="coral"]:hover { background: #D96549; }
QPushButton[kind="coral"]:pressed { background: #C4583D; }
QPushButton[kind="secondary"] {
    background: #FFFFFF; color: #214148; border: 1px solid #D8D2C6;
    border-radius: 10px; padding: 8px 15px; font-weight: 600; min-height: 20px;
}
QPushButton[kind="secondary"]:hover { border-color: #9CBDB8; background: #F7FBFA; }
QPushButton[kind="secondary"]:pressed { background: #EDF4F2; }
QPushButton[kind="secondary"]:disabled { color: #9BA7A8; background: #F4F2ED; }
QPushButton[kind="soft"] {
    background: #F1EEE6; color: #294148; border: none; border-radius: 9px;
    padding: 7px 12px; font-weight: 600;
}
QPushButton[kind="soft"]:hover { background: #E6E1D6; }
QPushButton[kind="ghost"] {
    background: transparent; color: #147D73; border: none; border-radius: 8px;
    padding: 6px 8px; font-weight: 600;
}
QPushButton[kind="ghost"]:hover { background: #E3F2EE; }
QPushButton[kind="dangerGhost"] {
    background: transparent; color: #BF4B3E; border: none; border-radius: 8px;
    padding: 6px 8px; font-weight: 600;
}
QPushButton[kind="dangerGhost"]:hover { background: #FBEAE7; }
QPushButton[kind="link"] {
    background: transparent; color: #147D73; border: none; padding: 1px 2px;
    font-size: 12px; font-weight: 600; text-align: left;
}
QPushButton[kind="link"]:hover { color: #0F665E; text-decoration: underline; }
QPushButton[role="quick"] {
    background: #F8F5EE; color: #526C71; border: 1px solid #EAE4D8; border-radius: 11px;
    padding: 4px 10px; font-size: 12px;
}
QPushButton[role="quick"]:hover { border-color: #9AC9C2; color: #0F6E65; background: #F1F9F7; }
QPushButton[kind="primary"][compact="true"], QPushButton[kind="secondary"][compact="true"],
QPushButton[kind="soft"][compact="true"], QPushButton[kind="coral"][compact="true"] {
    padding: 5px 11px; font-size: 12px; border-radius: 8px; min-height: 17px;
}
QPushButton[role="segment"] {
    background: transparent; color: #6F7F82; border: none; border-radius: 8px;
    padding: 7px 14px; font-weight: 600; font-size: 12px; min-height: 18px;
}
QPushButton[role="segment"]:hover { color: #24454D; }
QPushButton[role="segment"]:checked { background: #FFFFFF; color: #123E3B; border: 1px solid #D7DDD5; }
QFrame#Segmented { background: #EFEBE2; border: 1px solid #E8E2D7; border-radius: 11px; }
QLabel[badge] { border-radius: 9px; padding: 4px 10px; font-size: 11px; font-weight: 700; }
QLabel[badge="local"] { background: #E1F2EE; color: #0E6B61; }
QLabel[badge="deepseek"] { background: #E8EFFB; color: #345B9A; }
QLabel[badge="neutral"] { background: #F0EDE5; color: #637579; }
QLabel[badge="success"] { background: #E2F3EA; color: #176F53; }
QLabel[badge="warn"] { background: #FFF0D9; color: #9A5D10; }
QLabel[badge="error"] { background: #FBE7E3; color: #AA3E32; }
QLabel[badge="coral"] { background: #FFEDE6; color: #BB553B; }
QLabel[badge="blue"] { background: #E7EEFA; color: #3A5E9B; }
QComboBox {
    background: #F8F5EE; color: #213E45; border: 1px solid #DDD7CB;
    border-radius: 10px; padding: 7px 30px 7px 12px; min-height: 21px;
}
QComboBox:hover { border-color: #9CBDBA; }
QComboBox:focus { border-color: #147D73; }
QComboBox::drop-down { border: none; width: 28px; background: transparent; }
QComboBox::down-arrow { image: url(__ICONS__/chevron_down.png); width: 12px; height: 12px; }
QComboBox QAbstractItemView {
    background: #FFFFFF; color: #203B42; border: 1px solid #D9D4C9;
    border-radius: 8px; padding: 5px; selection-background-color: #DFF0EC;
    selection-color: #123E3B; outline: none;
}
QLineEdit, QPlainTextEdit, QTextEdit, QTextBrowser {
    background: #FCFAF6; color: #1B343B; border: 1px solid #E1DBD0;
    border-radius: 11px; padding: 9px 11px; selection-background-color: #A8DCD2;
    selection-color: #102F34;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus { border: 1px solid #4D9B92; background: #FFFFFF; }
QTextEdit#sourceEdit {
    background: #F9F6EF; border: 1px solid #E9E3D8; border-radius: 14px;
    padding: 14px; font-size: 18px; color: #17323A;
}
QTextEdit#sourceEdit:focus { border: 1px solid #8CC4BA; background: #FFFDF9; }
QPlainTextEdit#ocrEdit {
    background: #F9F6EF; border: 1px solid #E9E3D8; border-radius: 13px;
    padding: 12px; font-size: 15px; color: #17323A;
}
QPlainTextEdit#ocrEdit:focus { border: 1px solid #8CC4BA; background: #FFFDF9; }
QTextBrowser#resultBrowser {
    background: transparent; border: none; padding: 0px; color: #153039;
    font-family: "Segoe UI", "Microsoft YaHei UI", "Yu Gothic UI"; font-size: 21px;
}
QTextEdit#translationBrowser {
    background: #F8F5EE; border: 1px solid #EAE4D8; border-radius: 14px;
    padding: 14px; color: #173038; font-size: 17px;
}
QLineEdit#searchEdit { background: #F8F5EE; border: 1px solid #E1DBD0; border-radius: 11px; padding: 9px 12px; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: #CFC9BD; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #ACA69B; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; background: transparent; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 9px; margin: 2px; }
QScrollBar::handle:horizontal { background: #CFC9BD; border-radius: 4px; min-width: 30px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0px; background: transparent; }
QSplitter::handle { background: transparent; }
QTableWidget {
    background: #FFFFFF; alternate-background-color: #FAF8F3; border: 1px solid #E3DED3;
    border-radius: 11px; gridline-color: #EEE9E0; selection-background-color: #DFF1ED;
    selection-color: #143A3A; color: #203A41;
}
QTableWidget::item { padding: 7px 9px; }
QHeaderView::section {
    background: #F5F1E8; color: #64767A; border: none; border-bottom: 1px solid #E1DBCF;
    padding: 9px 10px; font-size: 12px; font-weight: 700;
}
QTableCornerButton::section { background: #F5F1E8; border: none; }
QListWidget { background: transparent; border: none; outline: none; color: #C4D8DA; }
QListWidget::item { border-radius: 10px; padding: 5px 3px; margin: 2px 0px; color: #C4D8DA; }
QListWidget::item:hover { background: #1B3D45; }
QListWidget::item:selected { background: #214850; color: #FFF8EE; }
QProgressBar { background: #ECE7DD; border: none; border-radius: 3px; height: 6px; text-align: center; color: transparent; }
QProgressBar::chunk { background: #32A192; border-radius: 3px; }
QToolTip { background: #17363E; color: #FFF8EC; border: 1px solid #315A62; padding: 6px 8px; border-radius: 4px; }
QMenuBar { background: #F3F0E8; color: #173038; border-bottom: 1px solid #E1DBD0; padding: 2px 8px; font-size: 13px; }
QMenuBar::item { background: transparent; padding: 5px 11px; border-radius: 6px; }
QMenuBar::item:selected { background: #E4F2EE; color: #0F665E; }
QMenuBar::item:pressed { background: #D7EDE8; }
QToolBar#MainToolBar {
    background: #F3F0E8; border: none; border-bottom: 1px solid #E1DBD0;
    spacing: 3px; padding: 4px 18px;
}
QToolBar#MainToolBar::separator { background: #DCD6CA; width: 1px; margin: 5px 8px; }
QToolBar#MainToolBar QToolButton {
    background: transparent; color: #214148; border: 1px solid transparent; border-radius: 8px;
    padding: 5px 10px; font-weight: 600; font-size: 12px;
}
QToolBar#MainToolBar QToolButton:hover { background: #EAF3F0; border-color: #C6DED9; color: #0F665E; }
QToolBar#MainToolBar QToolButton:pressed { background: #DFF0EC; }
QToolBar#MainToolBar QToolButton:disabled { color: #9BA7A8; }
QMenu { background: #FFFFFF; border: 1px solid #DCD6CA; padding: 5px; }
QMenu::item { padding: 7px 18px; border-radius: 5px; }
QMenu::item:selected { background: #E5F3F0; color: #0F665E; }
QMessageBox { background: #F4F1EA; }
QPushButton#OverlayHint { background: transparent; }
QFrame#AppearanceBar { background: #F7F4ED; border: 1px solid #E4DED2; border-radius: 12px; }
QTabBar#LivePages { background: transparent; }
QTabBar#LivePages::tab {
    background: #F1EEE6; color: #526A70; border: 1px solid #DCD6CA; border-radius: 8px;
    padding: 5px 12px; margin-right: 6px; min-width: 58px; font-size: 12px; font-weight: 600;
}
QTabBar#LivePages::tab:hover { background: #EAF3F0; color: #0F665E; }
QTabBar#LivePages::tab:selected { background: #173F46; color: #FFF8EC; border-color: #173F46; }
QSlider::groove:horizontal { height: 4px; background: #DAD5C9; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #D9684C; border-radius: 2px; }
QSlider::handle:horizontal {
    background: #FFF8EC; border: 2px solid #D9684C; width: 14px; height: 14px;
    margin: -7px 0; border-radius: 8px;
}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    icon_dir = (resources_dir() / "icons").as_posix()
    app.setStyleSheet(APP_QSS.replace("__ICONS__", icon_dir))
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(COLORS["paper"]))
    palette.setColor(QPalette.WindowText, QColor(COLORS["ink"]))
    palette.setColor(QPalette.Base, QColor(COLORS["surface"]))
    palette.setColor(QPalette.AlternateBase, QColor(COLORS["soft"]))
    palette.setColor(QPalette.Text, QColor(COLORS["ink"]))
    palette.setColor(QPalette.Button, QColor(COLORS["surface"]))
    palette.setColor(QPalette.ButtonText, QColor(COLORS["ink"]))
    palette.setColor(QPalette.Highlight, QColor("#A8DCD2"))
    palette.setColor(QPalette.HighlightedText, QColor("#102F34"))
    app.setPalette(palette)
    font = QFont()
    font.setFamilies(["Segoe UI", "Microsoft YaHei UI", "Yu Gothic UI"])
    font.setPointSizeF(10.0)
    app.setFont(font)
