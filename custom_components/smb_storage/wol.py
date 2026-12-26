"""Wake-on-LAN, does not depend on Home Assistant."""

import socket

DEFAULT_BROADCAST_ADDRESS = "255.255.255.255"
WOL_PORT = 9


def build_magic_packet(mac: str) -> bytes:
    """Return the magic packet for a MAC address like aa:bb:cc:dd:ee:ff."""
    mac_bytes = bytes.fromhex(mac.replace(":", ""))
    return b"\xff" * 6 + mac_bytes * 16


def send_magic_packet(
    mac: str, broadcast_address: str = DEFAULT_BROADCAST_ADDRESS
) -> None:
    """Send the magic packet to all devices in the local network."""
    packet = build_magic_packet(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(packet, (broadcast_address, WOL_PORT))
