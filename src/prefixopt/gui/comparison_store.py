"""Bounded-memory results with lazy, portable spill and idempotent cleanup.

A fixed-size record is its own disk index: seek(record_index * record_size).
Only ranges are stored; CIDRs are generated lazily by the page/export reader.
"""

import atexit
import tempfile
import threading
import weakref
from pathlib import Path
from typing import Iterator, List, Optional

from ..core.operations.coverage import Segment
from ..data.atomic_output import application_directory as application_directory
from ..data.storage import comparison_directory

MEMORY_SEGMENTS = 50_000
_live_stores = weakref.WeakSet()
_registry_lock = threading.Lock()


def local_tempfile(directory: Path):
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return tempfile.NamedTemporaryFile(
            mode="w+b",
            prefix=".prefixopt-intersect-",
            suffix=".tmp",
            dir=str(directory),
            delete=False,
        )
    except OSError as exc:
        raise OSError(
            f"Cannot create an Intersect temporary file in {directory}. "
            "Choose a writable PREFIXOPT_SPILL_DIRECTORY; system temp is not used."
        ) from exc


class SegmentStore:
    """Write once, then read concurrently using independent file handles."""

    def __init__(
        self,
        source_count: int,
        memory_limit: int = MEMORY_SEGMENTS,
        directory: Optional[Path] = None,
    ) -> None:
        if source_count < 1 or memory_limit < 0:
            raise ValueError("Invalid store limits")
        self.directory = (
            Path(directory) if directory is not None else comparison_directory(create=False)
        )
        self.source_count = source_count
        self._mask_bytes = (source_count + 7) // 8
        self._record_size = 33 + self._mask_bytes
        self._limit = memory_limit
        self._rows: List[Segment] = []
        self._writer = None
        self.path: Optional[Path] = None
        self.count = 0
        self.closed = False
        self._finished = False
        self._owned_directory = None
        with _registry_lock:
            _live_stores.add(self)

    def export_state(self):
        """Transport state of a finished store; ownership stays with sender."""
        if self.closed or not self._finished:
            raise ValueError("Only a finished live store can be transferred")
        return (self.source_count, self.directory, self.path, self.count,
                self._rows, self._limit)

    @classmethod
    def adopt_state(cls, state):
        sources, directory, path, count, rows, limit = state
        store = cls(sources, memory_limit=limit, directory=directory)
        store.path, store.count, store._rows = path, count, rows
        store._finished = True
        return store

    def release_ownership(self):
        """Called only after the receiver acknowledged adoption."""
        self.path = None
        self._rows = []
        self.closed = True

    def own_directory(self, directory):
        """Parent-created task directory, removed after the last spill closes."""
        self._owned_directory = Path(directory)

    def _encode(self, row: Segment) -> bytes:
        version, start, end, mask = row
        return (
            bytes([version])
            + start.to_bytes(16, "big")
            + end.to_bytes(16, "big")
            + mask.to_bytes(self._mask_bytes, "big")
        )

    def _decode(self, data: bytes) -> Segment:
        if len(data) != self._record_size:
            raise OSError("Incomplete Intersect temporary record")
        return (
            data[0],
            int.from_bytes(data[1:17], "big"),
            int.from_bytes(data[17:33], "big"),
            int.from_bytes(data[33:], "big"),
        )

    def append(self, row: Segment) -> None:
        if self.closed or self._finished:
            raise ValueError("The comparison store is not writable")
        if self._writer is None and len(self._rows) >= self._limit:
            self._writer = local_tempfile(self.directory)
            self.path = Path(self._writer.name)
            for existing in self._rows:
                self._writer.write(self._encode(existing))
            self._rows.clear()
        if self._writer is not None:
            self._writer.write(self._encode(row))
        else:
            self._rows.append(row)
        self.count += 1

    def finish(self) -> None:
        if self._writer is not None:
            self._writer.close()
            self._writer = None
        self._finished = True

    def iter_from(self, index: int = 0) -> Iterator[Segment]:
        if self.closed or not self._finished:
            raise ValueError("The comparison store is not readable")
        if index < 0:
            raise ValueError("Invalid record index")
        if self.path is None:
            for i in range(index, len(self._rows)):
                yield self._rows[i]
        else:
            with self.path.open("rb") as stream:
                stream.seek(index * self._record_size)
                while True:
                    data = stream.read(self._record_size)
                    if not data:
                        break
                    yield self._decode(data)

    def close(self) -> None:
        if self.closed:
            return
        writer, self._writer = self._writer, None
        try:
            if writer is not None:
                writer.close()
        finally:
            # A failed flush (e.g. disk full) must not leave a spill behind.
            if self.path is not None:
                self.path.unlink(missing_ok=True)
            self._rows.clear()
            if self._owned_directory is not None:
                try:
                    self._owned_directory.rmdir()
                except (FileNotFoundError, NotADirectoryError):
                    pass
                self._owned_directory = None
        self.closed = True

    def __del__(self):
        try:
            if not getattr(self, "closed", True):
                self.close()
        except OSError:
            pass


def cleanup_stores() -> None:
    """Called after workers stop at normal GUI exit, with an atexit fallback."""
    with _registry_lock:
        stores = list(_live_stores)
    for store in stores:
        try:
            store.close()
        except OSError:
            # Other stores still need cleanup; a destructor can retry this one.
            pass


atexit.register(cleanup_stores)
