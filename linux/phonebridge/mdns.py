"""Advertises the control channel as `_phonebridge._tcp` over Avahi (mDNS / DNS-SD) so the
phone can find this PC without a remembered IP. Best effort: no Avahi, no advertisement,
and the UDP broadcast discovery in transport.py keeps working either way.

The TXT record carries only the first 16 hex chars of the (public) TLS certificate
fingerprint, so a phone can skip other PhoneBridge PCs on the same network. That prefix is a stable identifier that
follows this PC across networks: it is not secret and proves nothing. The TLS pin and the session key authenticate.

Left to itself Avahi would point the service at `<host name>.local`. So address records are published under a random
name, made anew at each start, and the service points at that. Addresses are checked again every REFRESH_SECONDS.
(The avahi-daemon itself may still answer for the machine's host name; that is the system's setting, not ours.)
"""
from __future__ import annotations

import logging
import secrets
import socket
import threading
import time

log = logging.getLogger("phonebridge.mdns")

SERVICE_TYPE = "_phonebridge._tcp"

REFRESH_SECONDS = 15
_AVAHI = "org.freedesktop.Avahi"
_GROUP = "org.freedesktop.Avahi.EntryGroup"
_INET = 0              # AVAHI_PROTO_INET: the PC listens on IPv4 only
_NO_REVERSE = 16       # AVAHI_PUBLISH_NO_REVERSE: the reverse record of our address belongs to the system

_keepalive: list = []  # the bus connection and entry group must outlive start()


def interface_addresses() -> list[tuple[int, str]]:
    """(interface index, IPv4 address) of every real network interface."""
    from .wifi_pairing import lan_interfaces

    found = []
    for name, address in lan_interfaces():
        try:
            found.append((socket.if_nametoindex(name), address))
        except OSError:
            continue
    return found


def _publish(bus, group: str, host: str, port: int, txt: list, addresses: list) -> None:
    from gi.repository import Gio, GLib

    def call(method, params=None):
        bus.call_sync(_AVAHI, group, _GROUP, method, params, None, Gio.DBusCallFlags.NONE, 2000, None)

    call("Reset")
    for index, address in addresses:
        call("AddAddress", GLib.Variant("(iiuss)", (index, _INET, _NO_REVERSE, host, address)))
        # No host name on the network: a generic service name (with a random tail: nothing renames a duplicate for
        # us here) and our random target.
        call("AddService", GLib.Variant("(iiussssqaay)",
                                        (index, _INET, 0, f"PhoneBridge-{host[3:7]}", SERVICE_TYPE, "", host, port, txt)))
    if addresses:
        call("Commit")


def advertise(port: int, cert_fingerprint: str) -> bool:
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        reply = bus.call_sync(_AVAHI, "/", "org.freedesktop.Avahi.Server", "EntryGroupNew",
                              None, GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, 2000, None)
        group = reply.unpack()[0]
        txt = [list(f"cert={cert_fingerprint[:16]}".encode()), list(b"v=2")]
        host = f"pb-{secrets.token_hex(6)}.local"
        published: list = [None]

        def refresh() -> None:
            addresses = interface_addresses()
            if addresses != published[0]:
                try:
                    _publish(bus, group, host, port, txt, addresses)
                    published[0] = addresses
                except Exception as exc:  # noqa: BLE001 - tried again next time
                    log.info("mDNS addresses not updated (%s)", type(exc).__name__)

        def keep_current() -> None:   # its own thread: `ip` and D-Bus may take seconds
            while group in _keepalive:
                time.sleep(REFRESH_SECONDS)
                refresh()

        _keepalive.extend([bus, group])
        refresh()
        threading.Thread(target=keep_current, name="mdns-refresh", daemon=True).start()
        log.info("advertising %s on :%d over mDNS", SERVICE_TYPE, port)
        return True
    except Exception as exc:  # noqa: BLE001 - no GI, no Avahi, no system bus
        log.info("mDNS advertisement unavailable (%s); UDP discovery still works", exc)
        return False
