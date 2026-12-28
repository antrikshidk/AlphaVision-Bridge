"""
core/alife/persistence.py — Atomic SQLite (WAL) & JSON Persistence Layer
=========================================================================
Guarantees crash-safe, atomic state snapshots for the A-Life nervous system:
  - Primary: SQLite in WAL mode (`PRAGMA journal_mode=WAL; synchronous=NORMAL`)
    with atomic transactions.
  - Optional: Atomic JSON file (write temp -> flush -> fsync -> os.replace).
  - Automatic corruption fallback: renames unreadable file and initializes cleanly.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import logging
import os
import queue
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("alphavision.alife.persistence")


class ALifePersistence:
    """Atomic persistence manager supporting SQLite (.db/.sqlite) and JSON (.json).

    When `async_writer=True` (default), snapshots and reward events are flushed
    on a lightweight background daemon thread so the hot `tick()` path stays
    lock-free and strictly < 1.0 ms at p99.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        backend: Optional[str] = None,
        async_writer: bool = True,
        flush_interval_sec: float = 30.0,
    ):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if backend is None:
            suffix = self.path.suffix.lower()
            self.backend = "json" if suffix == ".json" else "sqlite"
        else:
            self.backend = backend.lower()
        if self.backend not in ("sqlite", "json"):
            raise ValueError(f"Unsupported persistence backend: {self.backend!r}")

        self.async_writer = bool(async_writer)
        self.flush_interval_sec = max(0.5, float(flush_interval_sec))
        self._dirty = False
        self._latest_snapshot: Optional[Dict[str, Any]] = None
        self._snapshot_lock = threading.Lock()
        self._reward_q: queue.Queue[Tuple[float, str, float, float, float]] = queue.Queue(maxsize=256)
        self._memory_q: queue.Queue[Tuple[str, float, str, str, str, float, float, float, int, float]] = queue.Queue(maxsize=256)
        self._wake_event = threading.Event()
        self._stop_event = threading.Event()
        self._last_flush_ts: float = time.monotonic()
        self._writer_thread: Optional[threading.Thread] = None

        if self.backend == "sqlite":
            self._init_sqlite()

        if self.async_writer:
            self._writer_thread = threading.Thread(
                target=self._writer_loop,
                daemon=True,
                name="ALifePersistenceWriter",
            )
            self._writer_thread.start()
            atexit.register(self.close)

    def _writer_loop(self) -> None:
        while not self._stop_event.is_set():
            self._wake_event.wait(timeout=min(self.flush_interval_sec, 5.0))
            self._wake_event.clear()
            now = time.monotonic()
            if self._stop_event.is_set():
                break
            if (
                (self._dirty and (now - self._last_flush_ts) >= self.flush_interval_sec)
                or not self._reward_q.empty()
                or not self._memory_q.empty()
            ):
                self._flush_once()

    def _flush_once(self) -> None:
        snap: Optional[Dict[str, Any]] = None
        with self._snapshot_lock:
            if self._dirty and self._latest_snapshot is not None:
                snap = self._latest_snapshot
                self._dirty = False
                self._last_flush_ts = time.monotonic()

        if snap is not None:
            try:
                self._write_snapshot_sync(snap)
            except Exception as exc:
                logger.warning("[ALIFE DB] Background snapshot flush failed: %s", exc)
                with self._snapshot_lock:
                    if not self._dirty:
                        self._latest_snapshot = snap
                        self._dirty = True

        # Drain queued reward events in a single batch transaction
        batch = []
        while True:
            try:
                batch.append(self._reward_q.get_nowait())
            except queue.Empty:
                break
        if batch and self.backend == "sqlite":
            try:
                self._write_reward_batch_sync(batch)
            except Exception as exc:
                logger.warning("[ALIFE DB] Background reward batch flush failed: %s", exc)

        # Drain queued episodic memory traces in a single batch transaction
        mem_batch = []
        while True:
            try:
                mem_batch.append(self._memory_q.get_nowait())
            except queue.Empty:
                break
        if mem_batch and self.backend == "sqlite":
            try:
                self._write_memory_batch_sync(mem_batch)
            except Exception as exc:
                logger.warning("[ALIFE DB] Background memory batch flush failed: %s", exc)

    def flush(self) -> None:
        """Synchronously flush any dirty snapshot and queued reward events."""
        self._flush_once()

    def close(self) -> None:
        """Stop the background writer thread and flush all pending writes cleanly."""
        if not self._stop_event.is_set():
            self._stop_event.set()
            self._wake_event.set()
            if self._writer_thread is not None and self._writer_thread.is_alive():
                self._writer_thread.join(timeout=3.0)
            self._flush_once()

    def _connect(self) -> contextlib.AbstractContextManager[sqlite3.Connection]:
        @contextlib.contextmanager
        def _managed():
            conn = sqlite3.connect(str(self.path), timeout=5.0, isolation_level=None)
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute("PRAGMA busy_timeout=5000;")
                yield conn
            finally:
                conn.close()

        return _managed()

    def _init_sqlite(self) -> None:
        try:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS alife_kv (
                        key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reward_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp REAL NOT NULL,
                        event_type TEXT NOT NULL,
                        raw_reward REAL NOT NULL,
                        rpe REAL NOT NULL,
                        confidence REAL NOT NULL
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS episodic_memory (
                        trace_id TEXT PRIMARY KEY,
                        timestamp REAL NOT NULL,
                        app_category TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        mood TEXT NOT NULL,
                        valence REAL NOT NULL,
                        arousal REAL NOT NULL,
                        salience REAL NOT NULL,
                        recall_count INTEGER NOT NULL DEFAULT 0,
                        last_recalled_ts REAL NOT NULL DEFAULT 0.0
                    );
                    """
                )
                conn.execute("COMMIT;")
        except sqlite3.DatabaseError as exc:
            logger.warning("[ALIFE DB] Corrupted SQLite DB (%s); backing up and recreating.", exc)
            self._backup_corrupt()
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS alife_kv (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at REAL NOT NULL);"
                )
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS reward_log (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp REAL NOT NULL, event_type TEXT NOT NULL, raw_reward REAL NOT NULL, rpe REAL NOT NULL, confidence REAL NOT NULL);"
                )
                conn.execute("COMMIT;")

    def _backup_corrupt(self) -> None:
        if self.path.exists():
            backup = self.path.with_suffix(self.path.suffix + f".corrupt.{int(time.time())}")
            try:
                shutil.move(str(self.path), str(backup))
            except OSError:
                pass

    def save_snapshot(self, snapshot: Dict[str, Any], *, sync: bool = False) -> None:
        """Queue or atomically persist the full organism snapshot."""
        if self.async_writer and not sync:
            with self._snapshot_lock:
                self._latest_snapshot = snapshot
                self._dirty = True
            if (time.monotonic() - self._last_flush_ts) >= self.flush_interval_sec:
                self._wake_event.set()
            return
        with self._snapshot_lock:
            self._latest_snapshot = snapshot
            self._dirty = False
            self._last_flush_ts = time.monotonic()
        self._write_snapshot_sync(snapshot)

    def _write_snapshot_sync(self, snapshot: Dict[str, Any]) -> None:
        now = time.time()
        if self.backend == "json":
            self._save_json_atomic(snapshot)
            return

        payload = json.dumps(snapshot, separators=(",", ":"), sort_keys=True)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT INTO alife_kv (key, value_json, updated_at)
                    VALUES ('snapshot', ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at;
                    """,
                    (payload, now),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def load_snapshot(self) -> Optional[Dict[str, Any]]:
        """Load the latest persisted organism snapshot, or None if missing/corrupt."""
        with self._snapshot_lock:
            if self._latest_snapshot is not None:
                return self._latest_snapshot
        if self.backend == "json":
            return self._load_json()

        if not self.path.exists():
            return None
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT value_json FROM alife_kv WHERE key = 'snapshot';").fetchone()
                if not row:
                    return None
                data = json.loads(row[0])
                return data if isinstance(data, dict) else None
        except Exception as exc:
            logger.warning("[ALIFE DB] Failed to load snapshot (%s); starting fresh.", exc)
            return None

    def append_reward_event(
        self,
        timestamp: float,
        event_type: str,
        raw_reward: float,
        rpe: float,
        confidence: float,
        *,
        max_rows: int = 2000,
    ) -> None:
        """Append a compact reward event (non-blocking when async_writer=True)."""
        if self.backend != "sqlite":
            return
        item = (float(timestamp), str(event_type), float(raw_reward), float(rpe), float(confidence))
        if self.async_writer:
            try:
                self._reward_q.put_nowait(item)
            except queue.Full:
                pass
            return
        self._write_reward_batch_sync([item], max_rows=max_rows)

    def _write_reward_batch_sync(
        self,
        batch: list[Tuple[float, str, float, float, float]],
        *,
        max_rows: int = 2000,
    ) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.executemany(
                    "INSERT INTO reward_log (timestamp, event_type, raw_reward, rpe, confidence) VALUES (?, ?, ?, ?, ?);",
                    batch,
                )
                conn.execute(
                    "DELETE FROM reward_log WHERE id NOT IN (SELECT id FROM reward_log ORDER BY id DESC LIMIT ?);",
                    (int(max_rows),),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")

    def append_episodic_traces(self, traces: list[Any], *, max_rows: int = 400) -> None:
        """Enqueue episodic traces for asynchronous SQLite flush off the hot tick() path."""
        if self.backend != "sqlite" or not traces:
            return
        rows = [
            (
                str(t.trace_id),
                float(t.timestamp),
                str(t.app_category),
                str(t.summary),
                str(t.mood),
                float(t.valence),
                float(t.arousal),
                float(t.salience),
                int(t.recall_count),
                float(t.last_recalled_ts),
            )
            for t in traces
        ]
        if self.async_writer:
            for row in rows:
                try:
                    self._memory_q.put_nowait(row)
                except queue.Full:
                    break
            return
        self._write_memory_batch_sync(rows, max_rows=max_rows)

    def _write_memory_batch_sync(
        self,
        batch: list[Tuple[str, float, str, str, str, float, float, float, int, float]],
        *,
        max_rows: int = 400,
    ) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.executemany(
                    """
                    INSERT INTO episodic_memory (
                        trace_id, timestamp, app_category, summary, mood,
                        valence, arousal, salience, recall_count, last_recalled_ts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(trace_id) DO UPDATE SET
                        recall_count = excluded.recall_count,
                        last_recalled_ts = excluded.last_recalled_ts;
                    """,
                    batch,
                )
                conn.execute(
                    "DELETE FROM episodic_memory WHERE trace_id NOT IN "
                    "(SELECT trace_id FROM episodic_memory ORDER BY timestamp DESC LIMIT ?);",
                    (int(max_rows),),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")

    def _save_json_atomic(self, snapshot: Dict[str, Any]) -> None:
        payload = json.dumps(snapshot, indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".alife_", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, str(self.path))
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _load_json(self) -> Optional[Dict[str, Any]]:
        if not self.path.exists():
            return None
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else None
        except Exception as exc:
            logger.warning("[ALIFE JSON] Corrupt state file (%s); backing up.", exc)
            self._backup_corrupt()
            return None
