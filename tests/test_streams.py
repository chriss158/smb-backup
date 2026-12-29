"""Tests for the streams between Home Assistant and the client."""

import asyncio
import io
from unittest.mock import MagicMock, call

from custom_components.smb_backup.streams import ProgressReader


async def test_progress_is_a_running_total() -> None:
    """Each block is passed on unchanged and reported in the event loop."""
    on_progress = MagicMock()
    reader = ProgressReader(
        io.BytesIO(b"12345"), asyncio.get_running_loop(), on_progress
    )

    blocks = [await asyncio.to_thread(reader.read, 3) for _ in range(2)]
    await asyncio.sleep(0)

    assert blocks == [b"123", b"45"]
    assert on_progress.call_args_list == [
        call(bytes_uploaded=3),
        call(bytes_uploaded=5),
    ]
