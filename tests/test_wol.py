"""Tests for Wake-on-LAN."""

import asyncio
import logging
import socket
from collections.abc import Generator
from itertools import chain, repeat
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.smb_backup.client import (
    CannotConnect,
    InvalidAuth,
    PathNotFound,
)
from custom_components.smb_backup.wol import (
    WOL_PORT,
    HostWaker,
    build_magic_packet,
    send_magic_packet,
)

MAC = "aa:bb:cc:dd:ee:ff"


@pytest.fixture
def mock_send() -> Generator[MagicMock]:
    """Do not send real magic packets."""
    with patch("custom_components.smb_backup.wol.send_magic_packet") as send:
        yield send


def test_build_magic_packet() -> None:
    """The packet is 6 times FF followed by 16 times the MAC address."""
    packet = build_magic_packet(MAC)

    assert len(packet) == 102
    assert packet.hex() == "ff" * 6 + "aabbccddeeff" * 16


@pytest.mark.usefixtures("socket_enabled")
def test_send_magic_packet() -> None:
    """The packet arrives at the given address."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(2)
        port = receiver.getsockname()[1]

        with patch("custom_components.smb_backup.wol.WOL_PORT", port):
            send_magic_packet(MAC, "127.0.0.1")

        assert receiver.recv(1024) == build_magic_packet(MAC)


def test_send_magic_packet_uses_broadcast_by_default() -> None:
    """Without an address the whole local network is addressed."""
    with patch("custom_components.smb_backup.wol.socket.socket") as socket_class:
        send_magic_packet(MAC)

    sock = socket_class.return_value.__enter__.return_value
    sock.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.sendto.assert_called_once_with(
        build_magic_packet(MAC), ("255.255.255.255", WOL_PORT)
    )


async def test_running_host_is_not_woken(mock_send: MagicMock) -> None:
    """Nothing is sent or announced if the host is already ready."""
    waker = HostWaker("NAS", AsyncMock(), MAC)
    on_wake = AsyncMock()

    await waker.async_ensure_ready(on_wake)

    mock_send.assert_not_called()
    on_wake.assert_not_called()


@pytest.mark.usefixtures("mock_send")
async def test_wake_is_logged_without_mac(caplog: pytest.LogCaptureFixture) -> None:
    """The log shows the progress, but never the MAC address."""
    caplog.set_level(logging.DEBUG)
    check = AsyncMock(side_effect=[CannotConnect("Off"), PathNotFound("Booting"), None])

    await HostWaker("NAS", check, MAC, interval=0).async_ensure_ready()

    assert "Off" in caplog.text
    assert "Booting" in caplog.text
    assert MAC not in caplog.text


async def test_wake_waits_until_share_is_available(mock_send: MagicMock) -> None:
    """A reachable host without the share is not ready yet."""
    check = AsyncMock(side_effect=[CannotConnect, CannotConnect, PathNotFound, None])
    waker = HostWaker("NAS", check, MAC, "192.0.2.255", interval=0)

    await waker.async_ensure_ready()

    assert check.await_count == 4
    mock_send.assert_called_once_with(MAC, "192.0.2.255")


async def test_on_wake_is_called_before_the_host_is_woken(
    mock_send: MagicMock,
) -> None:
    """The caller can tell the user about it before the long wait starts."""
    calls = MagicMock()
    mock_send.side_effect = calls.send
    check = AsyncMock(side_effect=[CannotConnect, CannotConnect, None])
    waker = HostWaker("NAS", check, MAC, interval=0)

    await waker.async_ensure_ready(AsyncMock(side_effect=calls.on_wake))

    assert [name for name, _, _ in calls.mock_calls] == ["on_wake", "send"]


async def test_packet_is_sent_again_after_a_while(mock_send: MagicMock) -> None:
    """A lost packet does not mean waiting in vain."""
    check = AsyncMock(side_effect=[CannotConnect, CannotConnect, CannotConnect, None])
    waker = HostWaker("NAS", check, MAC, interval=0, resend_after=0)

    await waker.async_ensure_ready()

    assert mock_send.call_count == 3


async def test_without_mac_the_error_is_reported(mock_send: MagicMock) -> None:
    """Without a MAC address the host is never woken, the reason is reported."""
    check = AsyncMock(side_effect=CannotConnect("Connection refused"))
    waker = HostWaker("NAS", check, None)
    on_wake = AsyncMock()

    with pytest.raises(CannotConnect, match="Connection refused"):
        await waker.async_ensure_ready(on_wake)

    check.assert_awaited_once()
    mock_send.assert_not_called()
    on_wake.assert_not_called()


@pytest.mark.usefixtures("mock_send")
async def test_timeout() -> None:
    """Waiting ends with an error that contains the last problem."""
    check = AsyncMock(
        side_effect=chain([CannotConnect("Off")], repeat(PathNotFound("No share")))
    )
    waker = HostWaker("NAS", check, MAC, timeout=0.05, interval=0.01)

    with pytest.raises(CannotConnect, match=r"in time .*: No share"):
        await waker.async_ensure_ready()


@pytest.mark.usefixtures("mock_send")
@pytest.mark.parametrize(
    "results", [[InvalidAuth], [CannotConnect, InvalidAuth]], ids=["running", "woken"]
)
async def test_invalid_auth_is_reported_immediately(
    results: list[type[Exception]],
) -> None:
    """Waiting does not help against a wrong password."""
    check = AsyncMock(side_effect=results)
    waker = HostWaker("NAS", check, MAC, interval=0)

    with pytest.raises(InvalidAuth):
        await waker.async_ensure_ready()

    assert check.await_count == len(results)


async def test_network_error_is_translated(mock_send: MagicMock) -> None:
    """Only client errors are raised, even if the packet cannot be sent."""
    mock_send.side_effect = OSError("Network is unreachable")
    waker = HostWaker("NAS", AsyncMock(side_effect=CannotConnect), MAC, interval=0)

    with pytest.raises(CannotConnect, match="Network is unreachable"):
        await waker.async_ensure_ready()


async def test_concurrent_calls_wake_only_once(mock_send: MagicMock) -> None:
    """The second and third call wait for the first one."""
    check = AsyncMock(side_effect=[CannotConnect, None, None, None])
    waker = HostWaker("NAS", check, MAC, interval=0.01)

    await asyncio.gather(*(waker.async_ensure_ready() for _ in range(3)))

    mock_send.assert_called_once()
    assert check.await_count == 4


@pytest.mark.parametrize(
    ("mac", "error", "expected"),
    [
        (MAC, None, False),
        (MAC, CannotConnect("Off"), True),
        # The host cannot be woken without a MAC address
        (None, CannotConnect("Off"), False),
    ],
)
async def test_needs_wake(
    mock_send: MagicMock, mac: str | None, error: Exception | None, expected: bool
) -> None:
    """The host is only checked, not woken."""
    waker = HostWaker("NAS", AsyncMock(side_effect=error), mac)

    assert await waker.async_needs_wake() is expected

    mock_send.assert_not_called()


@pytest.mark.usefixtures("mock_send")
async def test_needs_wake_reports_other_errors() -> None:
    """Waking the host does not help against a wrong password."""
    waker = HostWaker("NAS", AsyncMock(side_effect=InvalidAuth), MAC)

    with pytest.raises(InvalidAuth):
        await waker.async_needs_wake()


async def test_needs_wake_does_not_wait_for_a_running_wake(
    mock_send: MagicMock,
) -> None:
    """The answer is already known while the host is being woken."""
    check = AsyncMock(side_effect=CannotConnect("Off"))
    waker = HostWaker("NAS", check, MAC, interval=60)
    loop = asyncio.get_running_loop()
    sent = asyncio.Event()
    # The packet is sent in a worker thread
    mock_send.side_effect = lambda *_: loop.call_soon_threadsafe(sent.set)
    wake = asyncio.create_task(waker.async_ensure_ready())
    async with asyncio.timeout(5):
        await sent.wait()
    check.reset_mock()

    assert await waker.async_needs_wake()

    check.assert_not_called()
    wake.cancel()


async def test_needs_wake_ignores_a_check_of_a_running_host(
    mock_send: MagicMock,
) -> None:
    """A parallel action that only checks the host does not mean it is off."""
    release = asyncio.Event()
    checking = asyncio.Event()

    async def check() -> None:
        """Block the first check, let the second one succeed."""
        if not checking.is_set():
            checking.set()
            await release.wait()

    waker = HostWaker("NAS", check, MAC)
    ready = asyncio.create_task(waker.async_ensure_ready())
    await checking.wait()

    assert not await waker.async_needs_wake()

    release.set()
    await ready
    mock_send.assert_not_called()
