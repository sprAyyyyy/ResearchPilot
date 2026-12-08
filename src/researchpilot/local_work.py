"""Keep native index operations within the lifetime of an owned application store."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar, copy_context
from functools import partial
from threading import Lock

_executor: ContextVar[ThreadPoolExecutor | None] = ContextVar("local_index_executor", default=None)


@asynccontextmanager
async def local_work_scope():
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="researchpilot-index")
    token = _executor.set(executor)
    try:
        yield
    finally:
        _executor.reset(token)
        # Cancelling an asyncio future cannot interrupt a running native call.
        # Keep the join alive through repeated cancellation before its owner closes the index.
        shutdown = asyncio.create_task(asyncio.to_thread(executor.shutdown, cancel_futures=True))
        cancellation = None
        while not shutdown.done():
            try:
                await asyncio.shield(shutdown)
            except asyncio.CancelledError as exc:
                cancellation = exc
        shutdown.result()
        if cancellation is not None:
            raise cancellation


class _OwnedWork:
    def __init__(self, executor, release):
        self.executor = executor
        self.release = release
        self.lock = Lock()
        self.pending = 0
        self.closed = False

    def submit(self, operation):
        with self.lock:
            if self.closed:
                raise RuntimeError("The index worker scope has closed")
            future = self.executor.submit(copy_context().run, operation)
            self.pending += 1
        future.add_done_callback(self.finished)
        return future

    def finished(self, _future):
        with self.lock:
            self.pending -= 1
            release = self.closed and self.pending == 0
        if release:
            self.release()

    def close(self):
        with self.lock:
            self.closed = True
            release = self.pending == 0
        if release:
            self.release()


_owned_work: ContextVar[_OwnedWork | None] = ContextVar("owned_index_work", default=None)


@contextmanager
def owned_index_work(release):
    """Transfer release to native completion if a graph exits with work in flight."""
    existing = _executor.get()
    executor = existing or ThreadPoolExecutor(max_workers=1, thread_name_prefix="researchpilot-owned-index")
    work = _OwnedWork(executor, release)
    token = _owned_work.set(work)
    try:
        yield
    finally:
        _owned_work.reset(token)
        work.close()
        if existing is None:
            executor.shutdown(wait=False, cancel_futures=True)


async def local_work(operation, *args, **kwargs):
    work = _owned_work.get()
    if work is not None:
        return await asyncio.wrap_future(work.submit(partial(operation, *args, **kwargs)))
    executor = _executor.get()
    if executor is None:
        return await asyncio.to_thread(operation, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(executor, partial(operation, *args, **kwargs))
