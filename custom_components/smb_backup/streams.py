"""Streams between Home Assistant and the client."""

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import suppress
from functools import partial

from homeassistant.components.backup import OnProgressCallback
from homeassistant.core import HomeAssistant
from homeassistant.util.async_iterator import Abort, AsyncIteratorWriter

from .client import Readable, Writable


async def async_stream_from_thread(
    hass: HomeAssistant, write_to: Callable[[Writable], None]
) -> AsyncGenerator[bytes]:
    """Yield everything that a blocking function writes in a worker thread."""
    writer = AsyncIteratorWriter(hass.loop)

    def run() -> None:
        """Run in the worker thread, an empty block marks the end."""
        with suppress(Abort):
            try:
                write_to(writer)
            finally:
                writer.write(b"")

    job = hass.async_add_executor_job(run)
    try:
        async for chunk in writer:
            yield chunk

        await job
    finally:
        writer.abort()


class ProgressReader:
    """Report the number of bytes read so far."""

    def __init__(
        self,
        source: Readable,
        loop: asyncio.AbstractEventLoop,
        on_progress: OnProgressCallback,
    ) -> None:
        """Wrap a source."""
        self._source = source
        self._loop = loop
        self._on_progress = on_progress
        self._total = 0

    def read(self, n: int = -1, /) -> bytes:
        """Read a block in the worker thread, report it in the event loop."""
        data = self._source.read(n)
        self._total += len(data)
        self._loop.call_soon_threadsafe(
            partial(self._on_progress, bytes_uploaded=self._total)
        )
        return data
