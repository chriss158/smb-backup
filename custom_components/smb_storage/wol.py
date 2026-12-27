"""Wake-on-LAN, does not depend on Home Assistant."""

import asyncio
import logging
import socket
import time
from collections.abc import Awaitable, Callable

from .client import CannotConnect, PathNotFound

LOGGER = logging.getLogger(__name__)

DEFAULT_BROADCAST_ADDRESS = "255.255.255.255"
WOL_PORT = 9


def build_magic_packet(mac: str) -> bytes:
    """Return the magic packet for a MAC address like aa:bb:cc:dd:ee:ff."""
    mac_bytes = bytes.fromhex(mac.replace(":", ""))
    return b"\xff" * 6 + mac_bytes * 16


def send_magic_packet(
    mac: str, broadcast_address: str = DEFAULT_BROADCAST_ADDRESS
) -> None:
    """Send the magic packet to the host via the broadcast address."""
    packet = build_magic_packet(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast_address, WOL_PORT))


class HostWaker:
    """Make sure the host is reachable and ready before it is used."""

    def __init__(
        self,
        check: Callable[[], Awaitable[None]],
        mac: str | None,
        broadcast_address: str = DEFAULT_BROADCAST_ADDRESS,
        timeout: float = 300,
        interval: float = 5,
        resend_after: float = 60,
    ) -> None:
        """Initialize the waker.

        Args:
            check: Raises CannotConnect or PathNotFound while the share is not ready.
            mac: MAC address of the host, None disables Wake-on-LAN.
            broadcast_address: Where the magic packet is sent.
            timeout: Seconds to wait for the share before giving up.
            interval: Seconds between two checks.
            resend_after: Seconds until the magic packet is sent again.
        """
        self._check = check
        self._mac = mac
        self._broadcast_address = broadcast_address
        self._timeout = timeout
        self._interval = interval
        self._resend_after = resend_after
        self._lock = asyncio.Lock()
        self.woken_by_us = False

    async def async_ensure_ready(self) -> None:
        """Wake the host if necessary and wait until the share is available."""
        async with self._lock:
            try:
                await self._check()
            except CannotConnect as exc:
                if self._mac is None:
                    raise CannotConnect(
                        "The host is not reachable and no MAC address was provided"
                    ) from exc
                LOGGER.info("Host is not reachable, waking it: %s", exc)
            else:
                LOGGER.debug("Host is already available")
                return

            await self._async_wake(self._mac)

    async def _async_wake(self, mac: str) -> None:
        """Send magic packets until the check succeeds."""
        started = time.monotonic()
        try:
            last_sent: float | None = None

            async with asyncio.timeout(self._timeout):
                while True:
                    now = time.monotonic()
                    if last_sent is None or now - last_sent >= self._resend_after:
                        await asyncio.to_thread(
                            send_magic_packet, mac, self._broadcast_address
                        )
                        last_sent = now
                        LOGGER.debug("Magic packet sent to %s", self._broadcast_address)
                    await asyncio.sleep(self._interval)
                    try:
                        await self._check()
                    except (CannotConnect, PathNotFound) as exc:
                        LOGGER.debug(
                            "Host is not ready after %.0f s: %s",
                            time.monotonic() - started,
                            exc,
                        )
                        continue
                    self.woken_by_us = True
                    LOGGER.info(
                        "Host is ready after %.0f s", time.monotonic() - started
                    )
                    return
        except TimeoutError as exc:
            raise CannotConnect("The host did not become ready in time") from exc
        except OSError as exc:
            raise CannotConnect(f"Could not send the magic packet: {exc}") from exc
