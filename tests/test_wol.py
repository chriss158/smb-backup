"""Tests for Wake-on-LAN."""

import socket
from unittest.mock import patch

from custom_components.smb_storage.wol import (
    WOL_PORT,
    build_magic_packet,
    send_magic_packet,
)

MAC = "aa:bb:cc:dd:ee:ff"


def test_build_magic_packet() -> None:
    """The packet is 6 times FF followed by 16 times the MAC address."""
    packet = build_magic_packet(MAC)

    assert len(packet) == 102
    assert packet.hex() == "ff" * 6 + "aabbccddeeff" * 16


def test_send_magic_packet(socket_enabled: None) -> None:
    """The packet arrives at the given address."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(2)
        port = receiver.getsockname()[1]

        with patch("custom_components.smb_storage.wol.WOL_PORT", port):
            send_magic_packet(MAC, "127.0.0.1")

        assert receiver.recv(1024) == build_magic_packet(MAC)


def test_send_magic_packet_uses_broadcast_by_default() -> None:
    """Without an address the whole local network is addressed."""
    with patch("custom_components.smb_storage.wol.socket.socket") as socket_class:
        send_magic_packet(MAC)

    sock = socket_class.return_value.__enter__.return_value
    sock.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.sendto.assert_called_once_with(
        build_magic_packet(MAC), ("255.255.255.255", WOL_PORT)
    )
