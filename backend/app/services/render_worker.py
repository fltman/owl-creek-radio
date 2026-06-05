"""Background render worker — the never-gap buffer-ahead loop (docs/03 §5).

A single asyncio task started on app startup (when ``RENDER_WORKER_ENABLED``).
Each iteration (``_tick_once``):

  (a) **plan ahead** — invoke the Director so ``SCHEDULE_PLAN_AHEAD`` ``planned``
      slots always sit at the tail (injection always has fresh slots to mutate);
  (b) **render ahead** — while the READY buffer *ahead of the playhead* is below
      ``RENDER_BUFFER_SECONDS`` of audio, render the oldest ``planned`` slot
      ``planned → rendering → ready``;
  (c) **retry/cap** — a transient render failure is requeued (``failed →
      planned``) with a small backoff and ``render_attempts`` incremented; after
      ``MAX_RENDER_ATTEMPTS`` the slot is left ``failed`` and the loop moves on,
      so one poison slot never wedges the queue;
  (d) **concurrency** — up to ``RENDER_CONCURRENCY`` slots render in parallel
      (each in its own thread + sqlite connection);
  (e) **idle** — when the buffer is full or there's nothing to do, sleep on the
      stop-event (no hot spin);
  (f) **lifecycle** — started on boot, cancels cleanly on shutdown.

Cancelable and safe: exceptions are caught and surfaced via ``last_error``; the
loop never dies on a single bad slot.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from typing import Optional

from ..config import settings
from ..db import connect
from . import director, night_phase, playout, renderer

# After this many attempts a slot is abandoned as ``failed`` (no more requeue).
MAX_RENDER_ATTEMPTS = 3
# Small backoff (seconds) between requeue attempts of a transiently-failing slot.
RETRY_BACKOFF_SECONDS = 2.0


class RenderWorker:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self.running: bool = False
        self.current_slot_id: Optional[int] = None
        self.last_error: Optional[str] = None
        self._idle_seconds: float = 3.0
        # short pause after a failure-requeue so we don't tight-loop a bad slot
        self._backoff_until: float = 0.0

    # -- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self.running = True
        self._task = asyncio.create_task(self._run(), name="render-worker")

    async def stop(self) -> None:
        self.running = False
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None

    # -- main loop --------------------------------------------------------

    async def _run(self) -> None:
        try:
            while not self._stop.is_set():
                did_work = await asyncio.to_thread(self._tick_once)
                if not did_work:
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=self._idle_seconds)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:  # pragma: no cover
            pass
        finally:
            self.running = False
            self.current_slot_id = None

    def _tick_once(self) -> bool:
        """One synchronous iteration (runs in a worker thread). Returns did_work.

        Honors ``RENDER_CONCURRENCY``: when > 1 it renders a small batch of the
        oldest planned slots in parallel threads this tick; when == 1 it renders
        one slot inline (the common single-user case).
        """
        # Respect a post-failure backoff window without busy-waiting.
        if time.monotonic() < self._backoff_until:
            return False

        conn = connect()
        try:
            # A. keep the plan deep enough (Director tops up to SCHEDULE_PLAN_AHEAD),
            #    pacing the batch to the real time of night (arc-of-the-night).
            director.plan(conn, phase=night_phase.current_phase())

            # B. render only while the READY buffer ahead of the playhead is thin.
            if not self._buffer_below_target(conn):
                return False

            batch = self._next_planned_batch(conn, max(1, settings.RENDER_CONCURRENCY))
            if not batch:
                return False
        finally:
            conn.close()

        if len(batch) == 1:
            self._render_one(batch[0])
        else:
            self._render_parallel(batch)
        return True

    # -- buffer math ------------------------------------------------------

    @staticmethod
    def _buffer_below_target(conn: sqlite3.Connection) -> bool:
        """True when ready audio ahead of the playhead is under the target.

        Uses BOTH the seconds target and a count floor: even if a few long ready
        slots already cover the seconds target, we want at least one ready slot
        queued ahead so the very next ``/player/next`` never gaps.
        """
        state = playout.get_playout_state(conn)
        cur_seq = state.get("current_seq")
        ready_secs = playout.ready_ahead_seconds(conn, cur_seq)
        ready_count = playout.ready_ahead_count(conn, cur_seq)
        if ready_count == 0:
            return True
        return ready_secs < settings.RENDER_BUFFER_SECONDS

    @staticmethod
    def _next_planned_batch(conn: sqlite3.Connection, n: int) -> list[int]:
        rows = conn.execute(
            "SELECT id FROM schedule_slots WHERE status='planned' ORDER BY seq LIMIT ?",
            (n,),
        ).fetchall()
        return [int(r["id"]) for r in rows]

    # -- rendering with retry/cap ----------------------------------------

    def _render_one(self, slot_id: int) -> None:
        """Render one slot inline (own connection). Applies the retry/cap policy."""
        conn = connect()
        self.current_slot_id = slot_id
        try:
            renderer.render_slot_sync(conn, slot_id)
            self.last_error = None
        except Exception as exc:  # noqa: BLE001 — slot already marked failed by renderer
            self.last_error = str(exc)[:500]
            self._apply_retry_policy(conn, slot_id)
        finally:
            self.current_slot_id = None
            conn.close()

    def _render_parallel(self, slot_ids: list[int]) -> None:
        """Render a batch concurrently in threads (each its own connection)."""
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(slot_ids)) as pool:
            futures = {pool.submit(self._render_one, sid): sid for sid in slot_ids}
            for fut in concurrent.futures.as_completed(futures):
                try:
                    fut.result()
                except Exception as exc:  # noqa: BLE001 — already recorded per slot
                    self.last_error = str(exc)[:500]

    def _apply_retry_policy(self, conn: sqlite3.Connection, slot_id: int) -> None:
        """After a failed render: requeue under the cap, else leave it failed.

        ``render_slot_sync`` already set status=failed and incremented
        ``render_attempts``. If we're still under the cap we flip it back to
        ``planned`` (so the loop retries it) and arm a short backoff so we don't
        hammer a transiently-failing slot. At/over the cap we leave it ``failed``
        and move on — the queue never wedges on one poison slot.
        """
        row = conn.execute(
            "SELECT render_attempts FROM schedule_slots WHERE id=?", (slot_id,)
        ).fetchone()
        attempts = int(row["render_attempts"]) if row else MAX_RENDER_ATTEMPTS
        if attempts < MAX_RENDER_ATTEMPTS:
            conn.execute(
                "UPDATE schedule_slots SET status='planned' WHERE id=? AND status='failed'",
                (slot_id,),
            )
            self._backoff_until = time.monotonic() + RETRY_BACKOFF_SECONDS
        # else: stays 'failed', oldest_planned() skips it, loop proceeds.


# Process-wide singleton (started/stopped by the FastAPI lifespan).
worker = RenderWorker()
