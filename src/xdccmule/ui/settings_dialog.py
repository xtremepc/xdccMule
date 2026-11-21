"""Settings dialog."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout,
)


class SettingsDialog(QDialog):
    def __init__(self, bridge, parent=None) -> None:
        super().__init__(parent)
        self.bridge = bridge
        s = bridge.settings
        self.setWindowTitle("Impostazioni")
        self.setModal(True)
        self.folder = QLineEdit(s.download_dir)
        choose = QPushButton("Scegli…")
        choose.clicked.connect(self._choose)
        row = QHBoxLayout()
        row.addWidget(self.folder)
        row.addWidget(choose)
        self.nick = QLineEdit(s.nick)
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 10)
        self.parallel.setValue(min(max(s.max_parallel, 1), 10))
        self.timeout = QSpinBox()
        self.timeout.setRange(2, 30)
        self.timeout.setSuffix(" s")
        self.timeout.setValue(min(max(int(s.search_timeout), 2), 30))
        self.autostart = QCheckBox("Riprendi la coda all'avvio")
        self.autostart.setChecked(s.autostart_queue)
        self.error = QLabel("")
        self.error.setStyleSheet("color: #c0392b")
        form = QFormLayout()
        form.addRow("Cartella di destinazione", row)
        form.addRow("Nick", self.nick)
        form.addRow("Download contemporanei", self.parallel)
        form.addRow("Timeout ricerca", self.timeout)
        form.addRow("", self.autostart)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.error)
        lay.addWidget(buttons)

    def _choose(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Cartella di destinazione", self.folder.text())
        if d:
            self.folder.setText(d)

    def accept(self) -> None:
        nick = self.nick.text().strip()
        folder = self.folder.text().strip()
        if not nick or any(c.isspace() for c in nick):
            self.error.setText("Il nick non può essere vuoto né contenere spazi.")
            return
        if not folder:
            self.error.setText("Scegli una cartella di destinazione.")
            return
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.error.setText(f"Impossibile creare la cartella: {e}")
            return
        s = self.bridge.settings
        s.download_dir, s.nick = folder, nick
        s.max_parallel = self.parallel.value()
        s.search_timeout = float(self.timeout.value())
        s.autostart_queue = self.autostart.isChecked()
        try:
            self.bridge.save_settings()
        except OSError as e:
            self.error.setText(f"Impossibile salvare le impostazioni: {e}")
            return
        self.bridge.manager.schedule()
        super().accept()
