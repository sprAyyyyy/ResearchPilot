"""Keep native index operations within the lifetime of an owned application store."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import partial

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


async def local_work(operation, *args, **kwargs):
    executor = _executor.get()
    if executor is None:
        return await asyncio.to_thread(operation, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(executor, partial(operation, *args, **kwargs))
