"""Keep native index operations within the lifetime of an owned application store."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial

_executor: ContextVar[ThreadPoolExecutor | None] = ContextVar("local_index_executor", default=None)


@contextmanager
def local_work_scope():
    # A cancelled asyncio future cannot interrupt an already-running native call.
    # Join that call before the enclosing owner closes and removes its index.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="researchpilot-index") as executor:
        token = _executor.set(executor)
        try:
            yield
        finally:
            _executor.reset(token)


async def local_work(operation, *args, **kwargs):
    executor = _executor.get()
    if executor is None:
        return await asyncio.to_thread(operation, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(executor, partial(operation, *args, **kwargs))
