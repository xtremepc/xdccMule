"""Non-modal log window: timestamped read-only lines, capped at 5000."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

MAX_LINES = 5000


class LogWindow(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent, Qt.Window)    # own window, but owned (and destroyed) by its parent
        self.setWindowTitle("Registro")
        self.resize(760, 420)
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setMaximumBlockCount(MAX_LINES)
        self.copy_button = QPushButton("Copia")
        self.clear_button = QPushButton("Svuota")
        self.copy_button.clicked.connect(
            lambda: QApplication.clipboard().setText(self.text.toPlainText()))
        self.clear_button.clicked.connect(self.text.clear)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.copy_button); buttons.addWidget(self.clear_button)
        lay = QVBoxLayout(self)
        lay.addWidget(self.text, 1); lay.addLayout(buttons)

    def append(self, line: str) -> None:
        self.text.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {line}")
