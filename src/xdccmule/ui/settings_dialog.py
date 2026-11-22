"""Settings dialog (tabs: Download, Al termine, Rete, Aspetto)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QTabWidget,
    QVBoxLayout, QWidget,
)

from xdccmule.core.settings import NEWS_URL_DEFAULT
from xdccmule.ui.results_model import COLUMNS as RESULT_COLUMNS
from xdccmule.ui.theme import apply_theme

THEMES = (("Come il sistema", "system"), ("Chiaro", "light"), ("Scuro", "dark"))


class SettingsDialog(QDialog):
    def __init__(self, bridge, parent=None) -> None:
        super().__init__(parent)
        self.bridge = bridge
        s = bridge.settings
        self.setWindowTitle("Impostazioni")
        self.setModal(True)

        # --- Download
        self.folder = QLineEdit(s.download_dir)
        choose = QPushButton("Scegli…")
        choose.clicked.connect(self._choose)
        self.open_btn = QPushButton("Apri")
        self.open_btn.clicked.connect(self._open_folder)
        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        row.addWidget(choose)
        row.addWidget(self.open_btn)
        self.ask_each_time = QCheckBox("Chiedi la cartella a ogni download")
        self.ask_each_time.setChecked(s.ask_each_time)
        self.category_subfolders = QCheckBox("Una sottocartella per categoria")
        self.category_subfolders.setChecked(s.category_subfolders)
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 10)
        self.parallel.setValue(min(max(s.max_parallel, 1), 10))
        self.speed = QSpinBox()
        self.speed.setRange(0, 100000)
        self.speed.setSuffix(" KB/s")
        self.speed.setSpecialValueText("Nessun limite")
        self.speed.setValue(min(max(int(s.speed_limit_kbps), 0), 100000))
        self.autostart = QCheckBox("Riprendi la coda all'avvio")
        self.autostart.setChecked(s.autostart_queue)
        self.auto_retry = QCheckBox("Riprova automaticamente dopo un errore")
        self.auto_retry.setChecked(s.auto_retry)
        self.multi_source = QCheckBox("Scarica da più fonti")
        self.multi_source.setChecked(s.multi_source)
        self.max_sources = QSpinBox()
        self.max_sources.setRange(1, 5)
        self.max_sources.setValue(min(max(s.max_sources, 1), 5))
        self.max_sources.setEnabled(s.multi_source)
        self.multi_source.toggled.connect(self.max_sources.setEnabled)
        download = QFormLayout()
        download.addRow("Cartella di destinazione", row)
        download.addRow("", self.ask_each_time)
        download.addRow("Download contemporanei", self.parallel)
        download.addRow("Limite di velocità", self.speed)
        download.addRow("", self.autostart)
        download.addRow("", self.auto_retry)
        download.addRow("", self.multi_source)
        download.addRow("Fonti per download", self.max_sources)

        # --- Al termine
        self.notify_done = QCheckBox("Mostra una notifica a download completato")
        self.notify_done.setChecked(s.notify_done)
        self.sound_done = QCheckBox("Emetti un suono a download completato")
        self.sound_done.setChecked(s.sound_done)
        done = QVBoxLayout()
        done.addWidget(self.notify_done)
        done.addWidget(self.sound_done)
        done.addWidget(self.category_subfolders)
        done.addStretch(1)

        # --- Rete
        self.nick = QLineEdit(s.nick)
        self.timeout = QSpinBox()
        self.timeout.setRange(2, 30)
        self.timeout.setSuffix(" s")
        self.timeout.setValue(min(max(int(s.search_timeout), 2), 30))
        self.offer_timeout = QSpinBox()
        self.offer_timeout.setRange(30, 600)
        self.offer_timeout.setSuffix(" s")
        self.offer_timeout.setValue(min(max(int(s.offer_timeout), 30), 600))
        self.news_url = QLineEdit(s.news_url)
        network = QFormLayout()
        network.addRow("Nick", self.nick)
        network.addRow("Timeout ricerca", self.timeout)
        network.addRow("Attesa del bot", self.offer_timeout)
        network.addRow("Indirizzo delle novità", self.news_url)

        # --- Aspetto
        self.theme = QComboBox()
        for label, value in THEMES:
            self.theme.addItem(label, value)
        self.theme.setCurrentIndex(max(0, self.theme.findData(s.theme)))
        self.column_boxes: dict[str, QCheckBox] = {}
        looks = QVBoxLayout()
        theme_row = QFormLayout()
        theme_row.addRow("Tema", self.theme)
        looks.addLayout(theme_row)
        looks.addWidget(QLabel("Colonne dei risultati"))
        for name in RESULT_COLUMNS:
            box = QCheckBox(name)
            box.setChecked(name == "File" or name not in s.hidden_columns)
            box.setEnabled(name != "File")
            self.column_boxes[name] = box
            looks.addWidget(box)
        looks.addStretch(1)

        self.tabs = QTabWidget()
        for title, layout in (("Download", download), ("Al termine", done),
                              ("Rete", network), ("Aspetto", looks)):
            page = QWidget()
            page.setLayout(layout)
            self.tabs.addTab(page, title)

        self.error = QLabel("")
        self.error.setStyleSheet("color: #c0392b")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("OK")
        buttons.button(QDialogButtonBox.Cancel).setText("Annulla")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(self.tabs)
        lay.addWidget(self.error)
        lay.addWidget(buttons)

    def _choose(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Cartella di destinazione", self.folder.text())
        if d:
            self.folder.setText(d)

    def _open_folder(self) -> None:
        folder = self.folder.text().strip()
        if not folder:
            return
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.error.setText(f"Impossibile creare la cartella: {e}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))

    def accept(self) -> None:
        nick = self.nick.text().strip()
        folder = self.folder.text().strip()
        if not nick or any(c.isspace() for c in nick):
            self.tabs.setCurrentIndex(2)
            self.error.setText("Il nick non può essere vuoto né contenere spazi.")
            return
        news_url = self.news_url.text().strip()
        if not news_url:
            news_url = NEWS_URL_DEFAULT
        if not news_url.lower().startswith(("http://", "https://")) or " " in news_url:
            self.tabs.setCurrentIndex(2)
            self.error.setText("L'indirizzo delle novità deve iniziare con http:// o https://.")
            return
        if not folder:
            self.tabs.setCurrentIndex(0)
            self.error.setText("Scegli una cartella di destinazione.")
            return
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.tabs.setCurrentIndex(0)
            self.error.setText(f"Impossibile creare la cartella: {e}")
            return
        s = self.bridge.settings          # modified in place: the manager holds a reference
        s.download_dir, s.nick = folder, nick
        s.max_parallel = self.parallel.value()
        s.search_timeout = float(self.timeout.value())
        s.autostart_queue = self.autostart.isChecked()
        s.ask_each_time = self.ask_each_time.isChecked()
        s.category_subfolders = self.category_subfolders.isChecked()
        s.speed_limit_kbps = self.speed.value()
        s.auto_retry = self.auto_retry.isChecked()
        s.multi_source = self.multi_source.isChecked()
        s.max_sources = self.max_sources.value()
        s.notify_done = self.notify_done.isChecked()
        s.sound_done = self.sound_done.isChecked()
        s.offer_timeout = self.offer_timeout.value()
        s.news_url = news_url
        s.theme = self.theme.currentData()
        s.hidden_columns = [n for n, b in self.column_boxes.items()
                            if n != "File" and not b.isChecked()]
        try:
            self.bridge.save_settings()
        except OSError as e:
            self.error.setText(f"Impossibile salvare le impostazioni: {e}")
            return
        self.bridge.manager.schedule()
        app = QApplication.instance()
        if app is not None:
            apply_theme(app, s.theme)
        apply_columns = getattr(self.parent(), "apply_columns", None)
        if apply_columns is not None:
            apply_columns(s.hidden_columns)
        super().accept()
