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
        name: str,
        check: Callable[[], Awaitable[None]],
        mac: str | None,
        broadcast_address: str = DEFAULT_BROADCAST_ADDRESS,
        timeout: float = 300,
        interval: float = 5,
        resend_after: float = 60,
    ) -> None:
        """Initialize the waker.

        Args:
            name: Identifies the host in the log.
            check: Raises CannotConnect or PathNotFound while the share is not ready.
            mac: MAC address of the host, None disables Wake-on-LAN.
            broadcast_address: Where the magic packet is sent.
            timeout: Seconds to wait for the share before giving up.
            interval: Seconds between two checks.
            resend_after: Seconds until the magic packet is sent again.
        """
        self._name = name
        self._check = check
        self._mac = mac
        self._broadcast_address = broadcast_address
        self._timeout = timeout
        self._interval = interval
        self._resend_after = resend_after
        self._lock = asyncio.Lock()
        self._waking = False

    async def async_ensure_ready(
        self, on_wake: Callable[[], Awaitable[None]] | None = None
    ) -> None:
        """Wake the host if necessary and wait until the share is available.

        Args:
            on_wake: Called before the host is woken, but not if it is already running.
        """
        async with self._lock:
            try:
                await self._check()
            except CannotConnect as exc:
                if self._mac is None:
                    raise CannotConnect(f"{exc} (no MAC address to wake it)") from exc
                LOGGER.info("%s: Host is not reachable, waking it: %s", self._name, exc)
                reason = str(exc)
            else:
                LOGGER.debug("%s: Host is already available", self._name)
                return

            if on_wake is not None:
                await on_wake()
            await self._async_wake(self._mac, reason)

    async def async_needs_wake(self) -> bool:
        """Return whether the host is off and can be woken, without waking it."""
        if self._mac is None:
            return False

        if self._waking:
            return True

        try:
            await self._check()
        except CannotConnect:
            return True
        return False

    async def _async_wake(self, mac: str, reason: str) -> None:
        """Send magic packets until the check succeeds.

        The last reason why the host is not ready is part of the timeout error.
        """
        started = time.monotonic()
        try:
            self._waking = True
            last_sent: float | None = None
            async with asyncio.timeout(self._timeout):
                while True:
                    now = time.monotonic()
                    if last_sent is None or now - last_sent >= self._resend_after:
                        await asyncio.to_thread(
                            send_magic_packet, mac, self._broadcast_address
                        )
                        last_sent = now
                        LOGGER.debug(
                            "%s: Magic packet sent to %s",
                            self._name,
                            self._broadcast_address,
                        )
                    await asyncio.sleep(self._interval)
                    try:
                        await self._check()
                    except (CannotConnect, PathNotFound) as exc:
                        reason = str(exc)
                        LOGGER.debug(
                            "%s: Host is not ready after %.0f s: %s",
                            self._name,
                            time.monotonic() - started,
                            reason,
                        )
                        continue
                    LOGGER.info(
                        "%s: Host is ready after %.0f s",
                        self._name,
                        time.monotonic() - started,
                    )
                    return
        except TimeoutError as exc:
            raise CannotConnect(f"Not ready in time after waking it: {reason}") from exc
        except OSError as exc:
            raise CannotConnect(f"Could not send the magic packet: {exc}") from exc
        finally:
            self._waking = False
