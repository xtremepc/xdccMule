"""Novità page: categories on the left, titles of the selected one on the right."""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSplitter, QVBoxLayout,
    QWidget,
)

from xdccmule.core.news import News, query_from_title

LOADING = "Caricamento novità…"


class NewsPage(QWidget):
    search_requested = Signal(str)          # query to search

    def __init__(self, bridge, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("newsPage")
        self.bridge = bridge
        self._news = News()
        self.refresh_button = QPushButton("Aggiorna")
        self.search_button = QPushButton("Cerca")
        self.search_button.setEnabled(False)
        self.status_label = QLabel(LOADING)
        self.error_label = QLabel("")
        self.error_label.setStyleSheet("color: #c0392b")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self.categories = QListWidget()
        self.titles = QListWidget()
        self.titles.setUniformItemSizes(True)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.categories)
        split.addWidget(self.titles)
        split.setStretchFactor(1, 1)
        split.setSizes([220, 700])
        top = QHBoxLayout()
        top.addWidget(self.refresh_button)
        top.addWidget(self.status_label, 1)
        top.addWidget(self.search_button)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.error_label)
        lay.addWidget(split, 1)

        self.refresh_button.clicked.connect(self.refresh)
        self.search_button.clicked.connect(self._search_current)
        self.categories.currentRowChanged.connect(self._show_titles)
        self.titles.currentRowChanged.connect(
            lambda row: self.search_button.setEnabled(row >= 0))
        self.titles.itemDoubleClicked.connect(self._search_item)
        self.titles.installEventFilter(self)       # Enter / Return (not "activate" on macOS)
        bridge.news_ready.connect(self._on_ready)
        bridge.news_failed.connect(self._on_failed)
        self._set_loading()          # the app asks for the list right at startup

    def eventFilter(self, obj, event) -> bool:
        if (obj is self.titles and event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Return, Qt.Key_Enter)):
            self._search_current()
            return True
        return super().eventFilter(obj, event)

    def _set_loading(self) -> None:
        self.refresh_button.setEnabled(False)
        self.status_label.setText(LOADING)

    def refresh(self) -> None:
        self._set_loading()
        self.bridge.refresh_news()

    def _on_ready(self, news: News) -> None:
        self._news = news
        keep = self._current_category()
        self.categories.blockSignals(True)
        self.categories.clear()
        for name, items in news.categories:
            self.categories.addItem(f"{name} ({len(items)})")
        self.categories.blockSignals(False)
        names = [n for n, _ in news.categories]
        row = names.index(keep) if keep in names else (0 if names else -1)
        self.categories.setCurrentRow(row)
        self._show_titles(row)
        self.error_label.hide()
        self.refresh_button.setEnabled(True)
        self.status_label.setText(f"Aggiornate alle {time.strftime('%H:%M')}")

    def _on_failed(self, reason: str) -> None:
        self.error_label.setText(f"Novità non disponibili: {reason}")
        self.error_label.show()
        self.refresh_button.setEnabled(True)
        self.status_label.setText("")

    def _current_category(self) -> str | None:
        row = self.categories.currentRow()
        cats = self._news.categories
        return cats[row][0] if 0 <= row < len(cats) else None

    def _show_titles(self, row: int) -> None:
        self.titles.clear()
        self.search_button.setEnabled(False)
        if not 0 <= row < len(self._news.categories):
            return
        name, items = self._news.categories[row]
        for it in items:
            item = QListWidgetItem(it.title)
            item.setToolTip(query_from_title(it.title, name))
            item.setData(Qt.UserRole, name)
            self.titles.addItem(item)

    def _search_item(self, item: QListWidgetItem) -> None:
        self.search_requested.emit(query_from_title(item.text(), item.data(Qt.UserRole) or ""))

    def _search_current(self) -> None:
        item = self.titles.currentItem()
        if item is not None:
            self._search_item(item)
