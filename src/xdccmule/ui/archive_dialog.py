"""Channel archive editor."""
from __future__ import annotations

import asyncio
import copy
import logging
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout,
)

from xdccmule.core.archive import merge_networks, parse_database_db, read_text_tolerant
from xdccmule.core.models import Channel, Network
from xdccmule.core.search import check_list

log = logging.getLogger(__name__)

_GREEN = QBrush(QColor("#1e8e3e"))
_RED = QBrush(QColor("#c0392b"))
_VERIFY_CONCURRENCY = 10


class _Form(QDialog):
    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.form = QFormLayout()
        self.error = QLabel("")
        self.error.setStyleSheet("color: #c0392b")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("OK")
        buttons.button(QDialogButtonBox.Cancel).setText("Annulla")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(self.form)
        lay.addWidget(self.error)
        lay.addWidget(buttons)

    def _validate(self) -> str:
        return ""

    def accept(self) -> None:
        msg = self._validate()
        self.error.setText(msg)
        if not msg:
            super().accept()


class NetworkForm(_Form):
    def __init__(self, network: Network | None = None, parent=None) -> None:
        super().__init__("Rete", parent)
        self._orig = network
        self.name = QLineEdit(network.name if network else "")
        self.server = QLineEdit(network.server if network else "")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(network.port if network else 6667)
        self.ssl = QCheckBox("Connessione SSL")
        self.ssl.setChecked(network.ssl if network else False)
        self.password = QLineEdit(network.nickserv_password if network else "")
        self.password.setEchoMode(QLineEdit.Password)
        self.form.addRow("Nome", self.name)
        self.form.addRow("Server", self.server)
        self.form.addRow("Porta", self.port)
        self.form.addRow("", self.ssl)
        self.form.addRow("Password NickServ", self.password)

    def _validate(self) -> str:
        if not self.name.text().strip():
            return "Il nome è obbligatorio."
        if not self.server.text().strip():
            return "Il server è obbligatorio."
        return ""

    def network(self) -> Network:
        o = self._orig
        return Network(
            name=self.name.text().strip(), server=self.server.text().strip(),
            port=self.port.value(), ssl=self.ssl.isChecked(),
            site=o.site if o else "", nickserv_password=self.password.text(),
            channels=o.channels if o else [])


class ChannelForm(_Form):
    def __init__(self, channel: Channel | None = None, parent=None) -> None:
        super().__init__("Canale", parent)
        self._orig = channel
        self.name = QLineEdit(channel.name if channel else "#")
        self.url = QLineEdit(channel.list_url if channel else "")
        self.category = QLineEdit(channel.category if channel else "")
        self.restricted = QCheckBox("Riservato")
        self.restricted.setChecked(channel.restricted if channel else False)
        self.form.addRow("Nome", self.name)
        self.form.addRow("Lista web", self.url)
        self.form.addRow("Categoria", self.category)
        self.form.addRow("", self.restricted)

    def _validate(self) -> str:
        name = self.name.text().strip()
        if not name.startswith("#") or len(name) < 2 or " " in name:
            return "Il nome del canale deve iniziare con # (senza spazi)."
        url = self.url.text().strip()
        if not url.startswith(("http://", "https://")):
            return "La lista web deve iniziare con http:// o https://."
        return ""

    def channel(self) -> Channel:
        o = self._orig
        return Channel(
            name=self.name.text().strip(), list_url=self.url.text().strip(),
            category=self.category.text().strip(), restricted=self.restricted.isChecked(),
            enabled=o.enabled if o else True,
            last_check=o.last_check if o else None, last_ok=o.last_ok if o else None)


def _fmt_check(ch: Channel) -> str:
    if not ch.last_check or ch.last_ok is None:
        return "—"
    try:
        when = datetime.fromisoformat(ch.last_check).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        when = ch.last_check
    return f"{when} {'✓' if ch.last_ok else '✗'}"


class ArchiveDialog(QDialog):
    def __init__(self, bridge, parent=None, *, check_fn=check_list) -> None:
        super().__init__(parent)
        self.bridge = bridge
        self._check_fn = check_fn
        self._verify_task: asyncio.Future | None = None
        self.networks: list[Network] = copy.deepcopy(bridge.archive.load())
        self.setWindowTitle("Archivio canali")
        self.resize(900, 560)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["Nome", "Lista web", "Categoria", "Riservato", "Ultima verifica"])
        self.tree.setColumnWidth(0, 240)
        self.tree.setColumnWidth(1, 300)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.status = QLabel("")

        def btn(text, slot):
            b = QPushButton(text)
            b.clicked.connect(slot)
            return b
        self.add_net_btn = btn("Aggiungi rete", self.add_network)
        self.add_ch_btn = btn("Aggiungi canale", self.add_channel)
        self.edit_btn = btn("Modifica", self.edit_selected)
        self.remove_btn = btn("Rimuovi", self.remove_selected)
        self.import_btn = btn("Importa DataBase.db…", self.import_db)
        self.verify_btn = btn("Verifica liste", self.verify)
        self.deactivate_btn = btn("Disattiva quelle che non rispondono", self.deactivate_failing)
        bar = QHBoxLayout()
        for b in (self.add_net_btn, self.add_ch_btn, self.edit_btn, self.remove_btn,
                  self.import_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        bar2 = QHBoxLayout()
        bar2.addWidget(self.verify_btn)
        bar2.addWidget(self.deactivate_btn)
        bar2.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("OK")
        buttons.button(QDialogButtonBox.Cancel).setText("Annulla")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(bar)
        lay.addWidget(self.tree, 1)
        lay.addLayout(bar2)
        lay.addWidget(self.status)
        lay.addWidget(buttons)
        self._rebuild()

    # ------------------------------------------------------------------ tree
    def _rebuild(self) -> None:
        expanded = {self.tree.topLevelItem(i).text(0)
                    for i in range(self.tree.topLevelItemCount())
                    if self.tree.topLevelItem(i).isExpanded()}
        first = self.tree.topLevelItemCount() == 0
        self.tree.blockSignals(True)
        self.tree.clear()
        for ni, net in enumerate(self.networks):
            top = QTreeWidgetItem([net.name, f"{net.server}:{net.port}" + (" (SSL)" if net.ssl else "")])
            top.setData(0, Qt.UserRole, (ni, None))
            self.tree.addTopLevelItem(top)
            for ci, ch in enumerate(net.channels):
                it = QTreeWidgetItem([ch.name, ch.list_url, ch.category,
                                      "Sì" if ch.restricted else "", _fmt_check(ch)])
                it.setData(0, Qt.UserRole, (ni, ci))
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked if ch.enabled else Qt.Unchecked)
                if ch.last_ok is not None and ch.last_check:
                    it.setForeground(4, _GREEN if ch.last_ok else _RED)
                top.addChild(it)
            top.setExpanded(first or net.name in expanded)
        self.tree.blockSignals(False)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        ni, ci = item.data(0, Qt.UserRole)
        if ci is not None and column == 0:
            self.networks[ni].channels[ci].enabled = item.checkState(0) == Qt.Checked

    def _selected(self) -> tuple[int, int | None] | None:
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    # --------------------------------------------------------------- editing
    def add_network(self) -> None:
        f = NetworkForm(parent=self)
        if f.exec() == QDialog.Accepted:
            self.networks.append(f.network())
            self._rebuild()

    def add_channel(self) -> None:
        sel = self._selected()
        if sel is None:
            self.status.setText("Seleziona prima una rete.")
            return
        f = ChannelForm(parent=self)
        if f.exec() == QDialog.Accepted:
            self.networks[sel[0]].channels.append(f.channel())
            self._rebuild()

    def edit_selected(self) -> None:
        sel = self._selected()
        if sel is None:
            return
        ni, ci = sel
        if ci is None:
            f = NetworkForm(self.networks[ni], self)
            if f.exec() == QDialog.Accepted:
                self.networks[ni] = f.network()
        else:
            f = ChannelForm(self.networks[ni].channels[ci], self)
            if f.exec() == QDialog.Accepted:
                self.networks[ni].channels[ci] = f.channel()
        self._rebuild()

    def remove_selected(self) -> None:
        sel = self._selected()
        if sel is None:
            return
        ni, ci = sel
        if ci is None:
            self.networks.pop(ni)
        else:
            self.networks[ni].channels.pop(ci)
        self._rebuild()

    def import_db(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Importa DataBase.db", "", "DataBase (*.db);;Tutti i file (*)")
        if not path:
            return
        try:
            with open(path, "rb") as fh:
                text = read_text_tolerant(fh.read())
        except OSError as e:
            self.status.setText(f"Impossibile leggere il file: {e}")
            return
        added = merge_networks(self.networks, parse_database_db(text))
        self._rebuild()
        self.status.setText(f"Aggiunti {added} canali")

    # ---------------------------------------------------------- verification
    def verify(self) -> None:
        if self._verify_task is not None and not self._verify_task.done():
            return
        self.verify_btn.setEnabled(False)
        self._verify_task = asyncio.ensure_future(self._verify())

    async def _verify(self) -> None:
        channels = [c for n in self.networks for c in n.channels]
        total, done = len(channels), 0
        sem = asyncio.Semaphore(_VERIFY_CONCURRENCY)
        timeout = self.bridge.settings.search_timeout
        self.status.setText(f"Verificate 0 di {total}")

        async def one(ch: Channel) -> None:
            nonlocal done
            async with sem:
                try:
                    ok = bool(await self._check_fn(ch, timeout))
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("verifica di %s fallita: %s", ch.name, exc, exc_info=True)
                    self.bridge.emit_log(f"[Archivio] verifica di {ch.name} fallita: {exc}")
                    ok = False
            ch.last_ok = ok
            ch.last_check = datetime.now().isoformat(timespec="seconds")
            done += 1
            self.status.setText(f"Verificate {done} di {total}")

        # On cancellation (dialog closed) CancelledError propagates and no widget is touched.
        await asyncio.gather(*(one(c) for c in channels))
        self._rebuild()
        bad = sum(1 for c in channels if c.last_ok is False)
        self.status.setText(f"Verificate {total} di {total}: {bad} non rispondono")
        signal = getattr(self.bridge, "lists_verified", None)
        if signal is not None:
            signal.emit(total - bad, total)
        self.verify_btn.setEnabled(True)

    def _cancel_verify(self) -> None:
        task, self._verify_task = self._verify_task, None
        if task is not None and not task.done():
            task.cancel()

    def deactivate_failing(self) -> None:
        n = 0
        for net in self.networks:
            for ch in net.channels:
                if ch.last_ok is False and ch.enabled:
                    ch.enabled = False
                    n += 1
        self._rebuild()
        self.status.setText(f"Disattivati {n} canali")

    # ------------------------------------------------------------- lifecycle
    def accept(self) -> None:
        self._cancel_verify()
        try:
            self.bridge.archive.save(self.networks)
        except OSError as e:
            box = QMessageBox(QMessageBox.Warning, "Archivio",
                              f"Impossibile salvare l'archivio: {e}", QMessageBox.NoButton, self)
            box.addButton("OK", QMessageBox.AcceptRole)
            box.exec()
            return
        super().accept()

    def done(self, result: int) -> None:
        self._cancel_verify()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._cancel_verify()
        super().closeEvent(event)
