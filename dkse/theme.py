"""Minimal Archive palette ported from the v0.1 XAML resources."""
STYLE = """
QWidget { background: #0D1117; color: #C9D4DF; font-family: "Microsoft YaHei UI"; font-size: 13px; }
QLabel { background: transparent; }
QStatusBar { background: #0F141A; color: #7C8A99; border-top: 1px solid #1F2730; }
QFrame#sidebar { background: #0F141A; border-right: 1px solid #1F2730; }
QFrame#panel { background: #11161D; border: 1px solid #1F2730; border-radius: 10px; }
QFrame#panel QLabel { background: transparent; border: none; }
QFrame#scanTip { background: #102235; border: 1px solid #264864; border-radius: 8px; }
QFrame#scanTip QLabel { color: #C5DFF4; }
QFrame#scanTip QLabel#tipIcon { color: #88BEEC; border: 1px solid #639DCD; border-radius: 9px; font: bold 13px "Segoe UI"; }
QFrame#scanTip QPushButton { background: #183752; color: #D4EBFF; border-color: #345D80; padding: 4px 12px; }
QFrame#scanTip QPushButton:hover { background: #234A6A; }
QFrame#scanTip QPushButton:focus { border-color: #89C6FF; }
QLabel#brand { font-size: 30px; font-weight: 700; color: #C9D4DF; }
QLabel#title { font-size: 24px; font-weight: 600; }
QLabel#section { font-size: 15px; font-weight: 600; }
QLabel#muted { color: #7C8A99; font-size: 12px; }
QLabel#metric { font-family: "Segoe UI"; font-size: 26px; font-weight: 600; }
QLabel#compactMetric { font-family: "Segoe UI"; font-size: 21px; font-weight: 600; }
QLabel#warning { color: #D98A4A; }
QLabel#badge { color: #3B82C4; border: 1px solid #1F2730; border-radius: 6px; padding: 5px 9px; }
QPushButton { background: #161D26; border: 1px solid #2A3742; border-radius: 7px; padding: 8px 13px; }
QPushButton:hover { background: #1E2935; border-color: #3B82C4; }
QPushButton:focus { border-color: #3B82C4; }
QPushButton:disabled { color: #5A6675; border-color: #1F2730; background: #11161D; }
QPushButton#primary { background: #235A87; border-color: #3B82C4; color: #F1F6FB; font-weight: 600; }
QPushButton#primary:hover { background: #2B6A9D; }
QPushButton#primary:disabled { background: #11161D; border-color: #1F2730; color: #5A6675; }
QPushButton#nav { text-align: left; background: transparent; border: none; padding: 12px; }
QPushButton#nav:checked { background: #16222E; border-left: 3px solid #3B82C4; color: #C9D4DF; }
QComboBox { background: #161D26; border: 1px solid #2A3742; border-radius: 6px; padding: 7px 10px; }
QComboBox:focus { border-color: #3B82C4; }
QLineEdit { background: #0F141A; border: 1px solid #2A3742; border-radius: 7px; padding: 9px; selection-background-color: #16314A; }
QLineEdit:focus { border-color: #3B82C4; }
QLineEdit:disabled { color: #7C8A99; }
QTableView { background: #11161D; alternate-background-color: #0F141A; border: none; selection-background-color: #16314A; selection-color: #C9D4DF; gridline-color: #1F2730; }
QTableView::item { padding: 5px; border-bottom: 1px solid #1F2730; }
QHeaderView::section { background: #11161D; color: #7C8A99; padding: 8px 5px; border: none; border-bottom: 1px solid #1F2730; }
QProgressBar { background: #0F141A; border: none; border-radius: 2px; max-height: 5px; }
QProgressBar::chunk { background: #3B82C4; border-radius: 2px; }
QScrollArea { border: none; }
QScrollBar:vertical { background: #0F141A; width: 9px; margin: 0; }
QScrollBar::handle:vertical { background: #263545; border-radius: 4px; min-height: 24px; }
QScrollBar:horizontal { background: #0F141A; height: 9px; margin: 0; }
QScrollBar::handle:horizontal { background: #263545; border-radius: 4px; min-width: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QSplitter::handle { background: #0D1117; }
QSplitter::handle:hover { background: #263545; }
QMenu { background: #11161D; border: 1px solid #2A3742; padding: 4px; }
QMenu::item { padding: 7px 20px; }
QMenu::item:selected { background: #16314A; }
QMenu::item:disabled { color: #5A6675; }
QToolTip { background: #161D26; color: #C9D4DF; border: 1px solid #2A3742; padding: 6px; }
"""
