import asyncio
import contextvars
import logging
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import Context
from typing import Any, Callable, TypeVar

T = TypeVar("T")

logger = logging.getLogger(__name__)


class BlockingTaskPoolError(RuntimeError):
    """Base class of thread pool error"""


class PoolClosedError(BlockingTaskPoolError):
    """pool already cut down, not accept new task anymore"""


class PoolBusyError(BlockingTaskPoolError):
    """runing task over limits, can't accept new task"""


class BlockingTaskPool:
    """A synchronous task pool with bounded admission.

    - Accepts only regular synchronous functions, not coroutines.
    - Inflight slots are released when the underlying
      concurrent.futures.Future reaches a terminal state,
      regardless of whether the coroutine awaiting it is cancelled.
    """

    def __init__(
        self, *, max_workers: int, max_inflight: int, name: str = "blocking"
    ) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        if max_inflight < max_workers:
            raise ValueError("max_inflight must be >= max_workers")

        self._loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
        self._executor: ThreadPoolExecutor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix=f"td-{name}",
        )
        self._max_inflight: int = max_inflight
        self._inflight: int = 0
        self._closed: bool = False
        self._futures: set[Future[Any]] = set()
        self._idle: asyncio.Event = asyncio.Event()
        self._idle.set()

    @property
    def inflight(self) -> int:
        """the num of tasks submitted"""
        return self._inflight

    async def run(self, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
        """execute sync function in sepecific function and await async result"""

        # 1. Admission: no await in this code block, so other coroutines cannot interleave
        #    between the check and slot reservation
        if self._closed:
            raise PoolClosedError("blocking pool is closed")
        if self._inflight >= self._max_inflight:
            raise PoolBusyError(
                f"blocking pool is full ({self._inflight}/{self._max_inflight})"
            )

        self._inflight += 1
        if self._inflight == 1:
            self._idle.clear()

        # 2. Submit: copy context, so worker thread can read ContextVar
        ctx: Context = contextvars.copy_context()
        try:
            cf: Future[T] = self._executor.submit(ctx.run, fn, *args, **kwargs)
        except BaseException:
            self._release_slot()
            raise

        self._futures.add(cf)
        cf.add_done_callback(self._on_done)

    def _on_done(self, cf: Future[Any]) -> None:
        """"""
        try:
            self._loop.call_soon_threadsafe(self._finish, cf)
        except RuntimeError:
            

    def _release_slot(self) -> None:
        self._inflight -= 1
        if self._inflight == 0:
            self._idle.set()

    def _finish(self, cf: Future[Any]) -> None:
        self._futures.discard(cf)
        self._release_slot()
