"""Sculpted Ceramic White 2026 theme (Tesla Daylight / Linear / macOS inspired).

Uses a cool pearl-gray canvas (#eceff4) so pure white (#ffffff) floating cards
and the hovering bottom capsule dock pop with tangible depth, heavier 700/800
typography, tactile subtle gradients, and razor-sharp jet-black ink (#0c0e12).
"""

from PyQt6.QtGui import QColor, QPalette

# Ceramic White 2026 Design Tokens --------------------------------------------
BG = '#eceff4'           # cool pearl canvas (makes pure white cards POP)
SURFACE = '#ffffff'      # pure sculpted ceramic white
SURFACE_2 = '#f3f5f8'    # soft tactile input/tile surface
SURFACE_3 = '#e6eaf0'    # hover / pressed surface
BORDER = '#dde2ea'       # crisp architectural hairline
BORDER_STRONG = '#c7ceda'
TEXT = '#0c0e12'         # deep jet-black ink
TEXT_MUTED = '#5e6675'   # refined graphite
TEXT_DISABLED = '#9aa2b1'
ACCENT = '#111318'       # bold matte obsidian primary CTA
ACCENT_HOVER = '#252932'
ACCENT_SOFT = '#e8ecf5'
BLUE = '#2f65f5'         # crisp electric cobalt accent
INFO = '#2563eb'
SUCCESS = '#0b9e63'      # vivid emerald live/battery
WARNING = '#b46900'
DANGER = '#d92632'       # crisp crimson stop


def build_palette():
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: BG,
        QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: SURFACE,
        QPalette.ColorRole.AlternateBase: '#f8f9fb',
        QPalette.ColorRole.ToolTipBase: '#111318',
        QPalette.ColorRole.ToolTipText: '#ffffff',
        QPalette.ColorRole.Text: TEXT,
        QPalette.ColorRole.Button: SURFACE,
        QPalette.ColorRole.ButtonText: TEXT,
        QPalette.ColorRole.BrightText: '#000000',
        QPalette.ColorRole.Highlight: BLUE,
        QPalette.ColorRole.HighlightedText: '#ffffff',
        QPalette.ColorRole.Link: INFO,
        QPalette.ColorRole.LinkVisited: INFO,
        QPalette.ColorRole.Light: '#ffffff',
        QPalette.ColorRole.Midlight: SURFACE_2,
        QPalette.ColorRole.Mid: BORDER,
        QPalette.ColorRole.Dark: BORDER_STRONG,
        QPalette.ColorRole.Shadow: '#c3cbd8',
    }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    placeholder = getattr(QPalette, 'PlaceholderText', None)
    if placeholder is not None:
        palette.setColor(placeholder, QColor(TEXT_MUTED))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(TEXT_DISABLED))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, QColor(SURFACE_2))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor(BORDER_STRONG))
    return palette


APP_QSS = """
/* ---------------------------------------------------------------- base */
QWidget {
    color: %(TEXT)s;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 10pt;
}
QMainWindow, QWidget#AppRoot, QWidget#ContentArea, QStackedWidget,
QWidget#PageHost, QDialog, QMessageBox, QInputDialog, QFileDialog {
    background: %(BG)s;
}
QLabel {
    background: transparent;
    color: %(TEXT)s;
}
QToolTip {
    background: #111318;
    border: 0;
    border-radius: 8px;
    color: #ffffff;
    font-weight: 600;
    padding: 6px 10px;
}

/* ----------------------------------------------------- tesla top bar */
QFrame#TopBar {
    background: %(SURFACE)s;
    border-bottom: 1px solid %(BORDER)s;
}
QLabel#TeslaClock {
    color: %(TEXT)s;
    font-size: 11.5pt;
    font-weight: 800;
}
QLabel#TopTitle {
    color: %(TEXT)s;
    font-size: 12.5pt;
    font-weight: 800;
}
QLabel#RegionPill {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER)s;
    border-radius: 11px;
    color: #464e5c;
    font-size: 8pt;
    font-weight: 800;
    padding: 2px 10px;
}
QLabel#ConnectionBadge {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER_STRONG)s;
    border-radius: 12px;
    color: %(TEXT_MUTED)s;
    font-size: 8pt;
    font-weight: 800;
    min-height: 24px;
    padding: 0 12px;
}
QLabel#ConnectionBadge[connected="true"] {
    background: #e3f7ee;
    border-color: #8adbb8;
    color: #087246;
}
QPushButton#TopAccountButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffffff, stop:1 #f2f4f8);
    border: 1px solid %(BORDER_STRONG)s;
    border-radius: 15px;
    color: %(TEXT)s;
    min-height: 30px;
    padding: 0 14px;
    font-size: 9pt;
    font-weight: 700;
}
QPushButton#TopAccountButton:hover {
    background: #eef1f6;
    border-color: #a9b3c4;
}
QComboBox#LanguageSelector {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffffff, stop:1 #f4f6fa);
    border: 1px solid %(BORDER_STRONG)s;
    border-radius: 15px;
    color: %(TEXT)s;
    min-height: 28px;
    padding: 2px 26px 2px 14px;
    font-weight: 700;
    font-size: 9pt;
}
QComboBox#LanguageSelector:hover {
    border-color: #111318;
    background: #ffffff;
}
QComboBox#LanguageSelector::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    padding-right: 4px;
}
QComboBox#LanguageSelector QAbstractItemView {
    background: #ffffff;
    border: 1px solid %(BORDER_STRONG)s;
    border-radius: 12px;
    padding: 4px;
    selection-background-color: #111318;
    selection-color: #ffffff;
    outline: 0;
}

/* ------------------------------------------- tesla left telemetry pane */
QFrame#TelemetryPanel {
    background: %(BG)s;
    border-right: 1px solid %(BORDER)s;
}
QFrame#TelemetryCard {
    background: %(SURFACE)s;
    border: 1px solid %(BORDER)s;
    border-radius: 20px;
}
QLabel#BrandSubTitle {
    color: %(TEXT_MUTED)s;
    font-size: 8pt;
    font-weight: 800;
}
QLabel#MutedLabel {
    color: %(TEXT_MUTED)s;
    font-weight: 500;
}
QLabel#TelemetryEyebrow {
    color: %(TEXT_MUTED)s;
    font-size: 8pt;
    font-weight: 800;
}
QLabel#TelemetryPlayer {
    color: %(TEXT)s;
    font-size: 13.5pt;
    font-weight: 800;
}
QLabel#TelemetrySpeed {
    color: %(TEXT)s;
    font-size: 31pt;
    font-weight: 800;
}
QLabel#TelemetryUnit {
    color: %(TEXT_MUTED)s;
    font-size: 8pt;
    font-weight: 800;
}
QLabel#TelemetrySubValue {
    color: #363d4a;
    font-size: 9.5pt;
    font-weight: 700;
}
QProgressBar#StaminaGauge {
    background: #e2e7f0;
    border: 0;
    border-radius: 5px;
    min-height: 10px;
    max-height: 10px;
    color: transparent;
}
QProgressBar#StaminaGauge::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0b9e63, stop:1 #18c982);
    border-radius: 5px;
}
QPushButton#AutopilotButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffffff, stop:1 #f2f4f8);
    border: 1px solid %(BORDER_STRONG)s;
    border-radius: 13px;
    color: %(TEXT)s;
    font-weight: 700;
    min-height: 40px;
    padding: 0 14px;
}
QPushButton#AutopilotButton:hover {
    background: #eef1f6;
    border-color: #a9b3c4;
}
QPushButton#AutopilotButton[accent="true"] {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #232730, stop:1 #0c0e12);
    border: 1px solid #0c0e12;
    color: #ffffff;
}
QPushButton#AutopilotButton[accent="true"]:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #323744, stop:1 #161920);
}
QPushButton#AutopilotButton[danger="true"] {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #fff0f1, stop:1 #fde2e5);
    border: 1px solid #f0a7ae;
    color: %(DANGER)s;
}
QPushButton#AutopilotButton[danger="true"]:hover {
    background: #fbd5d9;
}
QPushButton#AutopilotButton:disabled {
    background: #e7ebf1;
    border-color: #dce1ea;
    color: %(TEXT_DISABLED)s;
}

/* ------------------------------------------- floating tesla bottom dock */
QWidget#DockHost {
    background: %(BG)s;
}
QFrame#TeslaDock {
    background: %(SURFACE)s;
    border: 1px solid %(BORDER)s;
    border-radius: 22px;
}
QLabel#DockBrand {
    color: %(TEXT_MUTED)s;
    font-size: 8.5pt;
    font-weight: 800;
}
QPushButton#NavButton {
    background: transparent;
    border: 0;
    border-radius: 14px;
    color: %(TEXT_MUTED)s;
    font-size: 9.5pt;
    font-weight: 700;
    min-height: 42px;
    padding: 0 15px;
}
QPushButton#NavButton:hover {
    background: %(SURFACE_2)s;
    color: %(TEXT)s;
}
QPushButton#NavButton:checked {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #232730, stop:1 #0c0e12);
    color: #ffffff;
    font-weight: 700;
}
QPushButton#DockToggleButton {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER)s;
    border-radius: 14px;
    color: #464e5c;
    font-size: 8.5pt;
    font-weight: 700;
    min-height: 32px;
    padding: 0 13px;
}
QPushButton#DockToggleButton:hover {
    background: %(SURFACE_3)s;
    color: %(TEXT)s;
}

/* --------------------------------------------------------------- pages */
QLabel#PageSubtitle {
    color: %(TEXT_MUTED)s;
    font-size: 10pt;
}
QLabel#SectionTitle {
    color: %(TEXT)s;
    font-size: 14pt;
    font-weight: 800;
}
QFrame#HeroCard {
    background: %(SURFACE)s;
    border: 1px solid %(BORDER)s;
    border-radius: 20px;
}
QLabel#HeroTitle {
    color: %(TEXT_MUTED)s;
    font-size: 9pt;
    font-weight: 800;
}
QLabel#HeroPlayer {
    color: %(TEXT)s;
    font-size: 17pt;
    font-weight: 800;
}
QLabel#HeroText {
    color: %(TEXT_MUTED)s;
}
QLabel#WarningBanner {
    background: #fff6e5;
    border: 1px solid #f0c980;
    border-radius: 12px;
    color: #8f5300;
    font-weight: 700;
    padding: 10px 14px;
}
QLabel#StatusNote {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER)s;
    border-radius: 12px;
    color: #2f3541;
    font-weight: 600;
    padding: 9px 12px;
}
QLabel#StatusNote[empty="true"] {
    background: transparent;
    border: 0;
    padding: 0;
}

/* ---------------------------------------------------- cards and groups */
QFrame#Card {
    background: %(SURFACE)s;
    border: 1px solid %(BORDER)s;
    border-radius: 18px;
}
QFrame#MetricTile {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER)s;
    border-radius: 14px;
}
QGroupBox {
    background: %(SURFACE)s;
    border: 1px solid %(BORDER)s;
    border-radius: 18px;
    color: %(TEXT)s;
    font-size: 11.5pt;
    font-weight: 800;
    margin-top: 28px;
    padding: 16px 16px 16px 16px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 6px;
    top: 0px;
    padding: 0 2px 6px 2px;
    background: transparent;
    color: %(TEXT)s;
}
QGroupBox QLabel {
    font-size: 10pt;
    font-weight: 500;
}
QLabel#MetricValue {
    color: %(TEXT)s;
    font-size: 16pt;
    font-weight: 800;
}
QLabel#MetricName {
    color: %(TEXT_MUTED)s;
    font-size: 9pt;
    font-weight: 700;
}

/* ------------------------------------------------------------- buttons */
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffffff, stop:1 #f1f3f7);
    border: 1px solid %(BORDER_STRONG)s;
    border-radius: 11px;
    color: %(TEXT)s;
    font-weight: 700;
    min-height: 38px;
    padding: 0 16px;
}
QPushButton:hover {
    background: #eaedf3;
    border-color: #a9b3c4;
}
QPushButton:pressed {
    background: #dde2eb;
}
QPushButton:focus {
    outline: none;
}
QPushButton:disabled {
    background: #eceff4;
    border-color: #dfe4ec;
    color: %(TEXT_DISABLED)s;
}
QPushButton[accent="true"] {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #232730, stop:1 #0c0e12);
    border: 1px solid #0c0e12;
    color: #ffffff;
}
QPushButton[accent="true"]:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #323744, stop:1 #161920);
}
QPushButton[accent="true"]:pressed {
    background: #000000;
}
QPushButton[accent="true"]:disabled {
    background: #dce1ea;
    border-color: #dce1ea;
    color: %(TEXT_DISABLED)s;
}
QPushButton[danger="true"] {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #fff0f1, stop:1 #fde2e5);
    border: 1px solid #f0a7ae;
    color: %(DANGER)s;
}
QPushButton[danger="true"]:hover {
    background: #fbd5d9;
}
QPushButton[danger="true"]:disabled {
    background: #eceff4;
    border-color: #dfe4ec;
    color: %(TEXT_DISABLED)s;
}
QPushButton[tile="true"] {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ffffff, stop:1 #f6f7fa);
    border: 1px solid %(BORDER)s;
    color: %(TEXT)s;
    min-height: 48px;
    font-size: 10pt;
    font-weight: 700;
    text-align: left;
    padding: 0 18px;
}
QPushButton[tile="true"]:hover {
    background: #eef1f6;
    border-color: %(BORDER_STRONG)s;
}
QPushButton[tile="true"][accent="true"] {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #232730, stop:1 #0c0e12);
    border: 1px solid #0c0e12;
    color: #ffffff;
}
QPushButton[tile="true"][accent="true"]:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #323744, stop:1 #161920);
    border-color: #161920;
}
QPushButton[tile="true"][accent="true"]:pressed {
    background: #000000;
}
QPushButton[tile="true"][accent="true"]:disabled {
    background: #dce1ea;
    border-color: #dce1ea;
    color: %(TEXT_DISABLED)s;
}
QPushButton#SmallButton {
    min-height: 26px;
    padding: 0 12px;
    font-size: 9pt;
}

/* -------------------------------------------------------------- inputs */
QLineEdit, QSpinBox, QComboBox {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER_STRONG)s;
    border-radius: 10px;
    color: %(TEXT)s;
    font-weight: 600;
    min-height: 36px;
    padding: 0 12px;
    selection-background-color: %(BLUE)s;
    selection-color: #ffffff;
}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover {
    background: #ffffff;
    border-color: #9ba5b8;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    background: #ffffff;
    border: 1.5px solid %(TEXT)s;
}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {
    background: #eef1f5;
    color: %(TEXT_DISABLED)s;
    border-color: %(BORDER)s;
}
QComboBox {
    padding-right: 26px;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: center right;
    border: 0;
    width: 24px;
}
QComboBox QAbstractItemView {
    background: %(SURFACE)s;
    border: 1px solid %(BORDER_STRONG)s;
    color: %(TEXT)s;
    outline: 0;
    padding: 4px;
    selection-background-color: %(SURFACE_2)s;
    selection-color: %(TEXT)s;
}
QSpinBox {
    padding-right: 22px;
}
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border;
    width: 20px;
    border: 0;
    background: transparent;
}
QSpinBox::up-button {
    subcontrol-position: top right;
}
QSpinBox::down-button {
    subcontrol-position: bottom right;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background: %(SURFACE_3)s;
}
QCheckBox {
    color: %(TEXT)s;
    font-weight: 600;
    spacing: 10px;
    min-height: 26px;
}
QCheckBox::indicator {
    width: 19px;
    height: 19px;
    border-radius: 6px;
}
QCheckBox::indicator:unchecked {
    background: %(SURFACE)s;
    border: 1.5px solid #aeb6c4;
}
QCheckBox::indicator:unchecked:hover {
    border-color: %(TEXT)s;
}
QCheckBox::indicator:checked {
    background: %(ACCENT)s;
    border: 1.5px solid %(ACCENT)s;
}

/* ---------------------------------------------------------- item views */
QListWidget, QTableWidget, QPlainTextEdit {
    background: %(SURFACE)s;
    alternate-background-color: #f8f9fc;
    border: 1px solid %(BORDER)s;
    border-radius: 14px;
    color: %(TEXT)s;
    outline: 0;
}
QListWidget::item {
    border-radius: 8px;
    padding: 7px;
}
QListWidget::item:hover {
    background: %(SURFACE_2)s;
}
QListWidget::item:selected, QTableWidget::item:selected {
    background: #e6edfc;
    color: %(TEXT)s;
}
QTableWidget {
    gridline-color: %(BORDER)s;
}
QTableWidget::item {
    padding: 6px 8px;
}
QHeaderView, QHeaderView::section {
    background: %(SURFACE_2)s;
}
QHeaderView::section {
    border: 0;
    border-bottom: 1px solid %(BORDER)s;
    color: %(TEXT_MUTED)s;
    font-weight: 800;
    padding: 9px;
}
QTableCornerButton::section {
    background: %(SURFACE_2)s;
    border: 0;
}
QListWidget#FarmDrops::item {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER)s;
    border-radius: 10px;
    padding: 4px;
}
QListWidget#CharacterBox::item, QListWidget#SelectedCharacterCards::item {
    padding: 4px;
}
QListWidget#CharacterBox::item:selected, QListWidget#SelectedCharacterCards::item:selected {
    background: #e6edfc;
    border: 1.5px solid %(BLUE)s;
}

/* -------------------------------------------------------------- scroll */
QScrollArea#PageScroll, QScrollArea#PageScroll > QWidget > QWidget {
    background: %(BG)s;
    border: 0;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #c5ccd8;
    border-radius: 4px;
    min-height: 30px;
}
QScrollBar:horizontal {
    background: transparent;
    height: 8px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #c5ccd8;
    border-radius: 4px;
    min-width: 30px;
}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {
    background: #8e98aa;
}
QScrollBar::add-line, QScrollBar::sub-line {
    width: 0;
    height: 0;
}
QScrollBar::add-page, QScrollBar::sub-page {
    background: transparent;
}

/* ------------------------------------------------------------ progress */
QProgressBar {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER)s;
    border-radius: 9px;
    color: %(TEXT)s;
    font-weight: 700;
    min-height: 28px;
    text-align: center;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #111318, stop:1 #2f65f5);
    border-radius: 8px;
}

/* ------------------------------------------------------------ splitter */
QSplitter::handle:vertical {
    background: %(BG)s;
    height: 6px;
}
QSplitter::handle:vertical:hover {
    background: %(BORDER_STRONG)s;
}

/* ----------------------------------------------------- farm monitor */
QFrame#FarmMonitor {
    background: %(SURFACE)s;
    border: 1px solid %(BORDER)s;
    border-radius: 18px;
}
QLabel#FarmMonitorEyebrow {
    color: %(BLUE)s;
    font-size: 8pt;
    font-weight: 800;
}
QLabel#FarmMonitorTitle {
    color: %(TEXT)s;
    font-size: 16pt;
    font-weight: 800;
}
QLabel#FarmElapsed {
    color: %(TEXT_MUTED)s;
    font-weight: 700;
}
QLabel#FarmStatusBadge {
    background: %(SURFACE_2)s;
    border: 1px solid %(BORDER_STRONG)s;
    border-radius: 10px;
    color: %(TEXT_MUTED)s;
    font-size: 9pt;
    font-weight: 800;
    min-width: 120px;
    padding: 6px 10px;
}
QLabel#FarmStatusBadge[state="running"] {
    background: #e6edfc;
    border-color: #9cb9f7;
    color: #1d4ed8;
}
QLabel#FarmStatusBadge[state="success"] {
    background: #e3f7ee;
    border-color: #8adbb8;
    color: #087246;
}
QLabel#FarmStatusBadge[state="warning"] {
    background: #fff6e5;
    border-color: #f0c980;
    color: #8f5300;
}
QLabel#FarmStatusBadge[state="error"] {
    background: #fdecee;
    border-color: #f0a7ae;
    color: %(DANGER)s;
}

/* ---------------------------------------------------------------- log */
QFrame#LogPanel {
    background: %(SURFACE)s;
    border-top: 1px solid %(BORDER)s;
}
QLabel#LogTitle {
    color: %(TEXT_MUTED)s;
    font-size: 8pt;
    font-weight: 800;
}
QPlainTextEdit#ActivityLog {
    background: #f8f9fc;
    color: %(TEXT)s;
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 9pt;
    padding: 6px;
}

/* ------------------------------------------------------------ dialogs */
QDialog QLabel#DialogKey {
    color: %(TEXT_MUTED)s;
    font-weight: 600;
}
QDialog QLabel#DialogValue {
    color: %(TEXT)s;
    font-weight: 700;
}
QMenu {
    background: %(SURFACE)s;
    border: 1px solid %(BORDER_STRONG)s;
    color: %(TEXT)s;
}
QMenu::item:selected {
    background: %(SURFACE_2)s;
    color: %(TEXT)s;
}
""" % {
    'BG': BG, 'SURFACE': SURFACE, 'SURFACE_2': SURFACE_2, 'SURFACE_3': SURFACE_3,
    'BORDER': BORDER, 'BORDER_STRONG': BORDER_STRONG, 'TEXT': TEXT,
    'TEXT_MUTED': TEXT_MUTED, 'TEXT_DISABLED': TEXT_DISABLED, 'ACCENT': ACCENT,
    'ACCENT_HOVER': ACCENT_HOVER, 'ACCENT_SOFT': ACCENT_SOFT, 'BLUE': BLUE,
    'INFO': INFO, 'SUCCESS': SUCCESS, 'WARNING': WARNING, 'DANGER': DANGER,
}


def _arrow_qss():
    """Arrow images need absolute paths, so they are resolved at runtime."""
    try:
        from .resources import ICON_ROOT
    except ImportError:
        return ''
    down = (ICON_ROOT / 'ui_chevron_down.svg')
    up = (ICON_ROOT / 'ui_chevron_up.svg')
    if not (down.is_file() and up.is_file()):
        return ''
    down_url = down.as_posix()
    up_url = up.as_posix()
    return """
QComboBox::down-arrow, QSpinBox::down-arrow {
    image: url("%s");
    width: 11px;
    height: 11px;
}
QSpinBox::up-arrow {
    image: url("%s");
    width: 11px;
    height: 11px;
}
QComboBox::down-arrow:disabled, QSpinBox::up-arrow:disabled, QSpinBox::down-arrow:disabled {
    image: none;
}
""" % (down_url, up_url)


def apply_theme(app):
    """Install Fusion + Ceramic White 2026 palette + stylesheet on ``app``."""
    app.setStyle('Fusion')
    app.setPalette(build_palette())
    app.setStyleSheet(APP_QSS + _arrow_qss())
