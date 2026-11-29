"""App-scoped bounded admission for slow preparation; not a business queue or thread pool."""

import functools
import math
import threading
from dataclasses import dataclass

import anyio

from specflow.contract_review.common import ReviewError


@dataclass(frozen=True)
class PreparationLimits:
    max_running: int = 2
    max_waiting: int = 4
    queue_timeout_seconds: float = 2.0
    shutdown_grace_seconds: float = 30.0

    def __post_init__(self):
        if (
            type(self.max_running) is not int
            or self.max_running < 1
            or type(self.max_waiting) is not int
            or self.max_waiting < 0
            or not isinstance(self.queue_timeout_seconds, (int, float))
            or not isinstance(self.shutdown_grace_seconds, (int, float))
            or not math.isfinite(self.queue_timeout_seconds)
            or not math.isfinite(self.shutdown_grace_seconds)
            or self.queue_timeout_seconds <= 0
            or self.shutdown_grace_seconds < 0
        ):
            raise ValueError("Invalid bounded preparation limits")


@dataclass(eq=False)
class _Ticket:
    started: bool = False
    aborted: bool = False
    done: bool = False


class PreparationGate:
    def __init__(self, limits=None):
        self.limits = limits or PreparationLimits()
        self._condition = anyio.Condition()
        self._threads = anyio.CapacityLimiter(self.limits.max_running)
        self.running = self.waiting = 0
        self.accepting = True
        self.phase = "open"
        self._physical_lock = threading.Lock()
        self._physical = set()
        self.quiescent = threading.Event()
        self.quiescent.set()

    def snapshot(self):
        with self._physical_lock:
            physical = len(self._physical)
        return {
            "running": self.running,
            "waiting": self.waiting,
            "physical_active": physical,
            "accepting": self.accepting,
            "phase": self.phase,
        }

    def _finished(self, ticket):
        with self._physical_lock:
            if ticket not in self._physical:
                return False
            ticket.done = True
            self._physical.discard(ticket)
            self.running -= 1
            if not self._physical:
                self.quiescent.set()
            if not self.accepting and self.running == 0:
                self.phase = "quiesced"
            return True

    async def run(self, operation):
        ticket = _Ticket()
        async with self._condition:
            if not self.accepting:
                raise ReviewError("PREPARATION_CLOSED", "实例停止接纳资料准备。", 503)
            if self.running >= self.limits.max_running:
                if self.waiting >= self.limits.max_waiting:
                    raise ReviewError("PREPARATION_BUSY", "资料准备执行及等待配额已满。", 429)
                self.waiting += 1
                deadline = anyio.current_time() + self.limits.queue_timeout_seconds
                try:
                    while self.accepting and self.running >= self.limits.max_running:
                        remaining = deadline - anyio.current_time()
                        if remaining <= 0:
                            raise ReviewError(
                                "PREPARATION_QUEUE_TIMEOUT", "尚未开始的资料准备排队超时。", 503
                            )
                        # Physical completion never waits for the event loop.
                        # Observe its thread-safe state at most every 50 ms;
                        # shutdown still wakes pending admissions immediately.
                        with anyio.move_on_after(min(remaining, 0.05)):
                            await self._condition.wait()
                    if not self.accepting:
                        raise ReviewError("PREPARATION_CLOSED", "等待中的资料准备已停止接纳。", 503)
                    if anyio.current_time() >= deadline:
                        raise ReviewError(
                            "PREPARATION_QUEUE_TIMEOUT", "尚未开始的资料准备排队超时。", 503
                        )
                finally:
                    self.waiting -= 1
            with self._physical_lock:
                self.running += 1
                self._physical.add(ticket)
                self.quiescent.clear()

        def owned_operation():
            try:
                with self._physical_lock:
                    if ticket.aborted:
                        return None
                    ticket.started = True
                return operation()
            finally:
                self._finished(ticket)

        try:
            # AnyIO shields an already-started worker until its real completion.
            # A separate limiter here isolates capacity; it does not claim a new pool.
            return await anyio.to_thread.run_sync(
                owned_operation, limiter=self._threads, abandon_on_cancel=False
            )
        finally:
            # Native Task.cancel can bypass an AnyIO cancellation shield. Revoke
            # an unstarted wrapper atomically; a started wrapper owns its ticket
            # until its own finally confirms the real operation has ended.
            with self._physical_lock:
                unstarted = not ticket.started
                if unstarted:
                    ticket.aborted = True
            if unstarted:
                self._finished(ticket)

    async def close(self):
        with anyio.CancelScope(shield=True):
            async with self._condition:
                self.accepting = False
                self.phase = "draining"
                self._condition.notify_all()
                with anyio.move_on_after(self.limits.shutdown_grace_seconds):
                    while self.running:
                        with anyio.move_on_after(0.05):
                            await self._condition.wait()
                if self.running == 0 and self.quiescent.is_set():
                    self.phase = "quiesced"
                    return True
                return False


async def run_preparation(request, function, *args, **kwargs):
    gate = getattr(request.app.state, "preparations", None)
    if gate is None:
        raise ReviewError("DEPENDENCY_UNAVAILABLE", "资料准备准入尚未装配。", 503)
    return await gate.run(functools.partial(function, *args, **kwargs))
