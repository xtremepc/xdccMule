"""One download from several bots at once, in pieces (no Qt).

The source chosen by the user (the *primary*) starts exactly as a single-source download,
writing ``<name>.part`` from 0. Meanwhile other bots offering the same file are searched.
When one is free and the true size is known, the piece with most bytes missing is split:
the new source takes its second half, resuming (DCC RESUME) from the start of the piece
into ``<name>.part.<n>``, and closes the transfer once it holds ``OVERLAP`` bytes past the
end of its piece. Those extra bytes are compared with the start of the following piece;
a source whose bytes disagree is dropped and its pieces downloaded again by the others.
A source that finishes takes half of the largest piece left; when every piece is done
and checked they are joined into the ``.part``, which is then finished as usual.
"""
from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from xdccmule.core.search import Pack
from xdccmule.core.segments import (
    OVERLAP, Segment, join_in_place, overlap_matches, segment_path, split_for_new_source, stop_point,
)
from xdccmule.core.sources import find_sources, group_of, place_of, rank_sources

if TYPE_CHECKING:
    from xdccmule.core.dcc import Progress
    from xdccmule.core.downloads import DownloadManager, _Run
    from xdccmule.core.models import Network

log = logging.getLogger(__name__)

ERR_MISMATCH = "contenuto diverso dalla fonte principale"
ERR_OTHER_SIZE = "dimensione diversa dalla fonte principale"
ERR_SIZE_CHANGED = "il bot offre il file con una dimensione diversa da quella dei pezzi"
ERR_NO_SOURCE = "nessuna fonte disponibile per i pezzi mancanti"
ERR_JOIN = "unione dei pezzi non riuscita"
ERR_PRIMARY_CONFLICT = ("la fonte principale manda contenuti diversi per lo stesso file: "
                        "download interrotto")
PRIMARY_REDOWNLOADS = 2          # pieces of the primary alone that disagree: re-downloads allowed


def source_key(pack: Pack) -> str:
    return f"{pack.network}/{pack.bot}/#{pack.number}"


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def needed(seg: Segment, total: int) -> int:
    """Bytes the piece's file must hold: up to its end plus the overlap (or the file end)."""
    return stop_point(seg, total) - seg.start


def complete(seg: Segment, total: int) -> bool:
    return seg.received >= needed(seg, total)


def useful_bytes(segments: list[Segment]) -> int:
    return sum(min(max(s.received, 0), s.end - s.start) for s in segments)


def clamp_to_files(segments: list[Segment], part0: Path, total: int) -> None:
    """After a restart: every piece continues from its own file size (never beyond)."""
    for s in segments:
        s.received = min(_size(segment_path(part0, s.index)), needed(s, total))
        s.state = "done" if complete(s, total) else "pending"


def writers_of(seg: Segment) -> list[tuple[str, int]]:
    """Who wrote the piece's file and from where (older queues only know the last one)."""
    if seg.writers:
        return [(k, int(at)) for k, at in seg.writers]
    return [(seg.source, seg.start)] if seg.source else []


def note_writer(seg: Segment, key: str, at: int) -> None:
    """``key`` writes the piece's file from absolute position ``at`` (the file is cut there:
    whoever started at or after ``at`` no longer owns any byte)."""
    kept = [(k, s) for k, s in writers_of(seg) if s < at]
    if not kept or kept[-1][0] != key:
        kept.append((key, at))
    seg.writers = kept


def blame(seg: Segment, lo: int, hi: int) -> set[str]:
    """Sources that wrote bytes of ``[lo, hi)`` into the piece's file."""
    w = writers_of(seg)
    found = set()
    for i, (key, at) in enumerate(w):
        until = w[i + 1][1] if i + 1 < len(w) else seg.start + max(seg.received, 0)
        if at < hi and until > lo:
            found.add(key)
    return found or {k for k, _ in w}


def _zone(next_: Segment) -> tuple[int, int]:
    """The bytes two neighbouring pieces must agree on: the overlap after ``prev.end``."""
    return next_.start, next_.start + OVERLAP


def mismatch_victim(prev: Segment, next_: Segment, primary: str) -> Segment:
    """The piece to throw away when two pieces disagree: the following one, unless only
    the primary source wrote its compared bytes (the primary is never dropped for this)."""
    lo, hi = _zone(next_)
    if blame(next_, lo, hi) == {primary} and blame(prev, lo, hi) != {primary}:
        return prev
    return next_


def _reason_of(e: BaseException) -> str:
    reason = getattr(e, "reason", None)
    if isinstance(reason, str) and reason:
        return reason
    if isinstance(e, OSError):
        return f"errore di scrittura: {e.strerror or e}"
    return f"errore imprevisto: {e}"


class MultiSource:
    """Pieces and extra sources of one item while its run is active."""

    def __init__(self, mgr: DownloadManager, run: _Run, targets: list) -> None:
        self.mgr = mgr
        self.run = run
        self.item = run.item
        self.primary = source_key(run.item.pack)
        self.part0: Path | None = None
        self.total = 0                       # true size, known once a transfer starts
        self.workers: dict[str, asyncio.Task] = {}
        self.runs: dict[str, _Run] = {}       # extra source key → its run
        self.current: dict[str, Segment] = {}  # source key → piece it is serving
        self.speeds: dict[str, float] = {}
        # a source that sent other bytes is never asked again for this item
        self.dropped: set[str] = {f.rsplit(": ", 1)[0] for f in run.item.failed_sources
                                  if f.endswith(ERR_MISMATCH)}
        self.primary_pos = 0
        self.closed = False
        self.conflicts = 0             # re-downloads after two primary-only pieces disagreed
        self.fatal = ""                # set: the item fails with this reason
        self._event = asyncio.Event()
        self._discovery: asyncio.Task | None = None
        if targets:
            self._discovery = asyncio.create_task(self._discover(targets))

    # ------------------------------------------------------------------ hooks for the manager
    def primary_receiving(self, part: Path, total: int, offset: int) -> None:
        """The primary starts its classic transfer of piece 0 into ``part`` from ``offset``."""
        self.part0, self.total, self.primary_pos = part, total, offset
        self.try_add()

    def primary_stop(self, pos: int) -> int:
        """Stop point of the primary's classic transfer (moves when piece 0 is split)."""
        self.primary_pos = pos
        if not self.item.segments:
            return self.total
        seg0 = self._seg(0)
        if seg0.source == self.primary and self.current.get(self.primary) is seg0:
            seg0.received = pos
        return stop_point(seg0, self.total)

    def primary_progress(self, p: Progress) -> bool:
        if not self.item.segments:
            return False
        self.speeds[self.primary] = p.speed
        self._update()
        return True

    async def finish(self, run: _Run, network: Network, error: Exception | None) -> Path:
        """The primary's classic transfer of piece 0 ended (``error`` if it failed)."""
        seg0 = self._seg(0)
        self.current.pop(self.primary, None)
        self.speeds[self.primary] = 0
        run.report = False                    # the item stays "in download" from now on
        self._release(seg0)
        if error is not None:
            self._source_failed(self.primary, _reason_of(error))
        else:
            self._check(seg0)
        return await self._primary_loop(run, network, error)

    async def resume(self, run: _Run, network: Network) -> Path:
        """Continue an item that already has pieces (restart, retry)."""
        item = self.item
        self.part0, self.total = Path(item.part_file), item.total
        clamp_to_files(item.segments, self.part0, self.total)
        self._update()
        self.try_add()
        return await self._primary_loop(run, network, None)

    async def close(self) -> None:
        self.closed = True
        tasks = [t for t in [self._discovery, *self.workers.values()] if t is not None]
        for srun in list(self.runs.values()):
            if srun.asking and srun.conn is not None:
                self.mgr._spawn(self.mgr._send_remove(srun.conn, srun.pack))
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.speeds.clear()

    # ------------------------------------------------------------------ sources
    async def _discover(self, targets: list) -> None:
        item = self.item
        try:
            found = await find_sources(item.pack, targets, self.mgr._search_fn,
                                       timeout=self.mgr._settings.search_timeout)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("ricerca delle fonti non riuscita: %s", e)
            return
        known = {source_key(p): p for p in item.sources if source_key(p) != self.primary}
        for p in rank_sources(item.pack, found, {group_of(item.pack)}):
            known.setdefault(source_key(p), p)
        item.sources = [item.pack, *known.values()]
        if found:
            self.mgr._log(f"altre fonti per {item.pack.filename}: {len(found)}")
        self.mgr._changed(item)
        self.try_add()

    def try_add(self) -> None:
        """Start extra sources while there is room (max_sources, primary included), a free
        bot and a piece to give them."""
        if self.closed or self.mgr._shutting_down or not self.total or self.part0 is None:
            return
        if not self.mgr._settings.multi_source or not self.item.sources:
            return
        active = len(self.workers) + (0 if self.primary in self.dropped else 1)
        candidates = [p for p in self.item.sources
                      if source_key(p) not in self.dropped and source_key(p) not in self.workers
                      and source_key(p) != self.primary]
        used = {group_of(self.item.pack)} | {group_of(r.pack) for r in self.runs.values()}
        places = {place_of(r.pack) for r in self.runs.values()}
        for pack in rank_sources(self.item.pack, candidates, used, places):
            if active >= max(1, self.mgr._settings.max_sources) or not self._has_work():
                return
            if self.mgr._bot_busy(pack):
                continue                         # busy with another of our downloads: later
            if self.mgr.network_cooling(pack.network):
                continue                         # session limit on that network: after the wait
            self._start_worker(pack)
            active += 1

    def _start_worker(self, pack: Pack) -> None:
        from xdccmule.core.downloads import _Run
        key = source_key(pack)
        srun = _Run(item=self.item, network=pack.network.lower(), pack=pack, report=False)
        self.runs[key] = srun
        self.mgr._extra[(pack.network.lower(), pack.bot.lower())] = srun
        srun.task = self.workers[key] = asyncio.create_task(self._worker(key, srun))
        self.mgr._log(f"fonte aggiunta per {self.item.pack.filename}: {pack.bot} su {pack.network}")

    async def _worker(self, key: str, srun: _Run) -> None:
        from xdccmule.core.downloads import _Fail
        mgr, reason, acquired = self.mgr, "", False
        try:
            network = mgr._network(srun.pack.network)
            mgr._pool.acquire(network.name)
            acquired = True
            while not self.closed:
                got = await self._request_while_needed(srun, network)
                if got is None:
                    break
                conn, offer = got
                if offer.size != self.total:
                    raise _Fail(ERR_OTHER_SIZE)
                seg = self._take(key)
                if seg is None:
                    self._decline(conn, srun.pack)
                    break
                await self._serve(srun, conn, offer, seg, key)
        except asyncio.CancelledError:
            if not srun.fail_reason:
                raise
            reason = srun.fail_reason
        except Exception as e:
            if not isinstance(e, (_Fail, OSError)) and not hasattr(e, "reason"):
                log.exception("fonte %s", key)
            reason = _reason_of(e)
        finally:
            seg = self.current.pop(key, None)
            if seg is not None:
                self._release(seg)
            self.speeds.pop(key, None)
            self.workers.pop(key, None)
            self.runs.pop(key, None)
            bot = (srun.pack.network.lower(), srun.pack.bot.lower())
            if mgr._extra.get(bot) is srun:
                del mgr._extra[bot]
            if acquired:
                mgr._pool.release(srun.pack.network)
            if reason:
                self._source_failed(key, reason)
            self._update()
            self._notify()
            mgr.schedule()           # its bot is free again for other downloads

    async def _request_while_needed(self, run: _Run, network: Network):
        """``mgr._request`` that gives up (and leaves the bot queue) once nothing is left to
        give this source; ``None`` then."""
        if not self._has_work():
            return None
        run.req = asyncio.create_task(self.mgr._request(run, network))
        try:
            while not run.req.done():
                if not self._has_work():
                    if run.asking and run.conn is not None:
                        self.mgr._spawn(self.mgr._send_remove(run.conn, run.pack))
                    run.req.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await run.req
                    return None
                waiter = asyncio.ensure_future(self._event.wait())
                try:
                    await asyncio.wait({run.req, waiter}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    waiter.cancel()
            if run.req.cancelled() and run.fail_reason:
                from xdccmule.core.downloads import _Fail
                raise _Fail(run.fail_reason, temporary=run.fail_temporary)
            return run.req.result()
        except asyncio.CancelledError:
            run.req.cancel()
            raise
        finally:
            run.req = None

    def _decline(self, conn, pack: Pack) -> None:
        """An offer arrived but there is no piece left for it: tell the bot to drop us."""
        self.mgr._spawn(self.mgr._send_remove(conn, pack))

    def _source_failed(self, key: str, reason: str) -> None:
        self.dropped.add(key)
        entry = f"{key}: {reason}"
        if entry not in self.item.failed_sources:
            self.item.failed_sources.append(entry)
        self.mgr._log(f"fonte tolta da {self.item.pack.filename}: {key} ({reason})")

    def _drop_source(self, key: str, reason: str) -> None:
        """A source sent wrong bytes: forget everything it wrote."""
        self._source_failed(key, reason)
        task = self.workers.get(key)
        if task is not None:
            task.cancel()
        for s in self.item.segments:
            if any(k == key for k, _ in writers_of(s)):
                self._reset(s)

    # ------------------------------------------------------------------ pieces
    def _seg(self, index: int) -> Segment:
        return next(s for s in self.item.segments if s.index == index)

    def _file(self, seg: Segment) -> Path:
        assert self.part0 is not None
        return segment_path(self.part0, seg.index)

    def _view(self) -> list[Segment]:
        """The pieces, or the one piece the primary is downloading before any split."""
        if self.item.segments:
            return self.item.segments
        return [Segment(0, 0, self.total, received=self.primary_pos, source=self.primary,
                        state="active", writers=[(self.primary, 0)])]

    def _has_work(self) -> bool:
        if self.closed or self.fatal or not self.total:
            return False
        segs = self._view()
        if any(s.state == "pending" for s in segs):
            return True
        return split_for_new_source([dataclasses.replace(s) for s in segs],
                                    self.mgr._min_split) is not None

    def _take(self, key: str) -> Segment | None:
        """A piece for ``key``: a pending one, else half of the piece with most missing."""
        if self.closed:
            return None
        segs = self.item.segments
        for s in sorted(segs, key=lambda s: s.start):
            if s.state == "pending":
                self._assign(s, key)
                return s
        if not segs:                     # first split: piece 0 is the primary's .part
            seg0 = self._view()[0]
            new = split_for_new_source([seg0], self.mgr._min_split)
            if new is None:
                return None
            self.item.segments = [seg0, new]
            self.current[self.primary] = seg0
        else:
            new = split_for_new_source(segs, self.mgr._min_split)
            if new is None:
                return None
            segs.append(new)
        self._assign(new, key)
        self.mgr._log(f"{self.item.pack.filename}: nuovo pezzo {new.start}–{new.end}")
        return new

    def _assign(self, seg: Segment, key: str) -> None:
        seg.state, seg.source = "active", key
        self.current[key] = seg

    def _release(self, seg: Segment) -> None:
        """A piece no source is working on: done if its file is complete, else pending."""
        if seg.state != "active":
            return
        seg.received = min(_size(self._file(seg)), needed(seg, self.total))
        seg.state = "done" if complete(seg, self.total) else "pending"

    def _reset(self, seg: Segment) -> None:
        # unlink, never truncate: a cancelled receiver may still flush into the old file
        with contextlib.suppress(OSError):
            self._file(seg).unlink(missing_ok=True)
        seg.received, seg.state, seg.source, seg.writers = 0, "pending", "", []
        for k, s in list(self.current.items()):
            if s is seg:
                del self.current[k]

    def _neighbours(self, seg: Segment) -> list[tuple[Segment, Segment]]:
        pairs = []
        for s in self.item.segments:
            if s.end == seg.start:
                pairs.append((s, seg))
            elif s.start == seg.end:
                pairs.append((seg, s))
        return pairs

    def _matches(self, a: Segment, b: Segment) -> bool:
        return overlap_matches(self._file(a), a, self._file(b), b)

    def _check(self, seg: Segment) -> None:
        """Right after a piece is done: compare its boundaries with done neighbours when
        one side is the primary (the others are compared in file order at the end)."""
        for a, b in self._neighbours(seg):
            if a.state != "done" or b.state != "done":
                continue
            lo, hi = _zone(b)
            if {self.primary} not in (blame(a, lo, hi), blame(b, lo, hi)) or self._matches(a, b):
                continue
            self._mismatch(a, b)

    def _mismatch(self, a: Segment, b: Segment) -> None:
        """Throw the victim piece away and drop every non-primary source that wrote into it
        (with several writers nobody knows which one was wrong: none of them is trusted)."""
        victim = mismatch_victim(a, b, self.primary)
        guilty = blame(victim, *_zone(b)) - {self.primary}
        self.mgr._log(f"{self.item.pack.filename}: i pezzi {a.start}–{a.end} e {b.start}–{b.end} "
                      "non coincidono")
        if not guilty:                  # the primary disagrees with itself
            if self.conflicts >= PRIMARY_REDOWNLOADS:
                self.fatal = ERR_PRIMARY_CONFLICT
                self._notify()
                return
            self.conflicts += 1
        for key in sorted(guilty):
            self._drop_source(key, ERR_MISMATCH)
        self._reset(victim)
        self._notify()

    def _verify_all(self) -> bool:
        ordered = sorted(self.item.segments, key=lambda s: s.start)
        for a, b in zip(ordered, ordered[1:]):
            if not self._matches(a, b):
                self._mismatch(a, b)
                return False
        return True

    def _all_done(self) -> bool:
        return bool(self.item.segments) and all(s.state == "done" for s in self.item.segments)

    async def _serve(self, run: _Run, conn, offer, seg: Segment, key: str) -> None:
        """Download one piece from one source (the request was already answered)."""
        total, path = self.total, self._file(seg)
        have = min(_size(path), needed(seg, total))          # the file is the truth
        seg.received = have
        if have >= needed(seg, total):
            self._finish_piece(seg, key)
            return
        offset = seg.start + have
        if offset > 0:
            await self.mgr._ask_resume(run, conn, offer, offset, path.name)
        note_writer(seg, key, offset)
        from xdccmule.core.downloads import State
        if self.item.state != State.DOWNLOADING:
            self.run.report = False
            self.mgr._set(self.item, State.DOWNLOADING, queue_position=None, error="")

        def stop_at(pos: int) -> int:
            if self.current.get(key) is seg:
                seg.received = pos - seg.start
            return stop_point(seg, total)

        def on_progress(p: Progress) -> None:
            self.speeds[key] = p.speed
            self._update()

        try:
            await self.mgr._receive(run, conn, offer, path, offset, on_progress,
                                    stop_at=stop_at, base=seg.start)
        finally:
            self.speeds[key] = 0
        self._finish_piece(seg, key)

    def _finish_piece(self, seg: Segment, key: str) -> None:
        if self.current.get(key) is seg:
            del self.current[key]
            self._release(seg)
        if seg.state == "done":
            self._check(seg)
        self._update()
        self._notify()

    # ------------------------------------------------------------------ the primary
    async def _primary_loop(self, run: _Run, network: Network, error: Exception | None) -> Path:
        """The primary serves pieces too (pending ones, or half of the largest left) until
        every piece is done and checked; then the pieces are joined into the .part."""
        from xdccmule.core.downloads import _Fail
        while True:
            if self.fatal:
                raise _Fail(self.fatal)
            if self._all_done():
                if self._verify_all():
                    break
                continue
            if error is None and self._has_work():
                try:
                    got = await self._request_while_needed(run, network)
                    if got is not None:
                        conn, offer = got
                        if offer.size != self.total:
                            raise _Fail(ERR_SIZE_CHANGED)
                        seg = self._take(self.primary)
                        if seg is None:
                            self._decline(conn, run.pack)
                        else:
                            try:
                                await self._serve(run, conn, offer, seg, self.primary)
                            finally:
                                cur = self.current.pop(self.primary, None)
                                if cur is not None:
                                    self._release(cur)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    error = e
                    self._source_failed(self.primary, _reason_of(e))
                continue
            if not self.workers:
                self.try_add()
            if not self.workers:
                if error is None and self._has_work():
                    continue
                raise error if error is not None else _Fail(ERR_NO_SOURCE)
            await self._event.wait()
        return await self._join()

    async def _join(self) -> Path:
        """Join the pieces into the .part in a thread (a big file would freeze the window).
        A cancellation waits for the thread: nobody may delete or reuse the files while it
        writes them."""
        from xdccmule.core.downloads import _Fail
        assert self.part0 is not None
        segs = [dataclasses.replace(s) for s in self.item.segments]
        job = asyncio.ensure_future(asyncio.to_thread(join_in_place, self.part0, segs, self.total))
        try:
            await asyncio.shield(job)
        except asyncio.CancelledError:
            while not job.done():
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.wait({job})
            if not job.cancelled() and job.exception() is None:
                self._joined()                  # the .part is whole: keep it that way
            raise
        except (OSError, ValueError) as e:
            raise _Fail(f"{ERR_JOIN}: {e}") from e
        self.mgr._log(f"{self.item.pack.filename}: {len(self.item.segments)} pezzi uniti")
        return self.part0

    def _joined(self) -> None:
        """The pieces are gone, the .part holds the whole file: one finished piece."""
        self.item.segments = [Segment(0, 0, self.total, received=self.total, source=self.primary,
                                      state="done", writers=[(self.primary, 0)])]
        self.current.clear()
        self.mgr._changed(self.item, save=True)

    # ------------------------------------------------------------------ state
    def _notify(self) -> None:
        self._event.set()
        self._event = asyncio.Event()

    def _update(self) -> None:
        item = self.item
        if item.segments:
            item.received = useful_bytes(item.segments)
        item.speed = sum(self.speeds.values())
        for seg in item.segments:
            seg.speed = 0
        for key, seg in self.current.items():
            seg.speed = self.speeds.get(key, 0)
        self.mgr._changed(item)


__all__ = ["MultiSource", "OVERLAP", "clamp_to_files", "complete", "mismatch_victim",
           "needed", "source_key", "useful_bytes"]
