"""Asynchronous non-blocking map recorder for background SQLite persistence."""
from __future__ import annotations

import queue
import threading
import time
from typing import Any, List, Optional

from app.logger import get_logger
from core.interfaces import StorageProtocol
from core.models import RecorderStats, Tile

logger = get_logger(__name__)


class MapRecorder:
    """Buffers discovered tiles in a thread-safe queue and commits them periodically or when batch size is met."""

    def __init__(
        self,
        storage: StorageProtocol,
        batch_size: int = 50,
        flush_interval_seconds: float = 5.0,
    ) -> None:
        self._storage = storage
        self._batch_size = batch_size
        self._flush_interval_seconds = flush_interval_seconds

        self._queue: queue.Queue[Tile] = queue.Queue()
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        self._start_time: float = 0.0
        self._tiles_recorded_count = 0
        self._flushes_completed_count = 0
        self._errors_count = 0
        self._lock = threading.Lock()

    def start(self) -> None:
        """Start the background persistence worker thread."""
        if self._worker_thread and self._worker_thread.is_alive():
            return

        self._start_time = time.time()
        self._stop_event.clear()
        self._worker_thread = threading.Thread(
            target=self._run_worker,
            name="MapRecorderWorker",
            daemon=True,
        )
        self._worker_thread.start()
        logger.info("MapRecorder background worker started.")

    def stop(self) -> None:
        """Signal worker to stop, wait for termination, and flush remaining items."""
        if not self._worker_thread or not self._worker_thread.is_alive():
            return

        self._stop_event.set()
        self._worker_thread.join(timeout=10.0)
        if self._worker_thread.is_alive():
            # Never write concurrently with the worker: that races SQLite
            # file access (WinError 32 on Windows teardown).
            logger.error("MapRecorder worker did not stop within 10s; "
                         "skipping final flush.")
            return
        # Drain any remaining tiles
        self._flush_all_queued()
        logger.info("MapRecorder background worker stopped.")

    def record_tile(self, tile: Tile) -> None:
        """Non-blocking enqueue of a single discovered tile."""
        self._queue.put_nowait(tile)
        with self._lock:
            self._tiles_recorded_count += 1

    def record_tiles(self, tiles: List[Tile]) -> None:
        """Non-blocking enqueue of multiple tiles."""
        for t in tiles:
            self._queue.put_nowait(t)
        with self._lock:
            self._tiles_recorded_count += len(tiles)

    def get_session_stats(self) -> RecorderStats:
        """Retrieve telemetry snapshot of recording session."""
        with self._lock:
            runtime = time.time() - self._start_time if self._start_time > 0 else 0.0
            return RecorderStats(
                tiles_recorded=self._tiles_recorded_count,
                flushes_completed=self._flushes_completed_count,
                runtime_seconds=round(runtime, 2),
                queue_size=self._queue.qsize(),
                errors_count=self._errors_count,
            )

    def _run_worker(self) -> None:
        """Worker thread loop monitoring batch threshold and periodic timer."""
        buffer: List[Tile] = []
        last_flush_time = time.time()

        while not self._stop_event.is_set():
            try:
                # Wait for next item with short timeout
                try:
                    tile = self._queue.get(timeout=0.05)
                    buffer.append(tile)
                except queue.Empty:
                    pass

                now = time.time()
                should_flush = (
                    len(buffer) >= self._batch_size
                    or (buffer and (now - last_flush_time >= self._flush_interval_seconds))
                )

                if should_flush:
                    self._commit_batch(buffer)
                    buffer.clear()
                    last_flush_time = now

            except Exception as exc:
                logger.error("Error in MapRecorder worker loop: %s", exc)
                with self._lock:
                    self._errors_count += 1

        # Drain buffer on loop exit
        if buffer:
            self._commit_batch(buffer)
            buffer.clear()

    def _commit_batch(self, batch: List[Tile]) -> None:
        """Write batch of tiles to storage and increment flushes counter."""
        if not batch:
            return
        try:
            self._storage.save_tiles_batch(batch)
            with self._lock:
                self._flushes_completed_count += 1
        except Exception as exc:
            logger.error("Failed to commit tile batch to storage: %s", exc)
            with self._lock:
                self._errors_count += 1

    def _flush_all_queued(self) -> None:
        """Drain all remaining items in the queue and commit them."""
        drain_batch: List[Tile] = []
        while not self._queue.empty():
            try:
                drain_batch.append(self._queue.get_nowait())
            except queue.Empty:
                break

        if drain_batch:
            self._commit_batch(drain_batch)
