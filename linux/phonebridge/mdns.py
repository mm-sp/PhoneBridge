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


_COLLISION, _FAILURE = 3, 4   # AvahiEntryGroupState


class Publisher:
    """One advertisement, kept true: changed addresses, a name someone else holds and a restarted avahi-daemon."""

    def __init__(self, bus, port: int, cert_fingerprint: str) -> None:
        self.bus, self.port = bus, port
        self.txt = [list(f"cert={cert_fingerprint[:16]}".encode()), list(b"v=2")]
        self.group: str | None = None
        self.published: list | None = None
        self._rename()

    def _rename(self) -> None:
        self.host = f"pb-{secrets.token_hex(6)}.local"
        self.published = None

    def _call(self, path: str, interface: str, method: str, params=None, reply=None):
        from gi.repository import Gio

        return self.bus.call_sync(_AVAHI, path, interface, method, params, reply, Gio.DBusCallFlags.NONE, 2000, None)

    def _new_group(self) -> None:
        from gi.repository import GLib

        self.group = self._call("/", "org.freedesktop.Avahi.Server", "EntryGroupNew", None,
                                GLib.VariantType("(o)")).unpack()[0]
        self.published = None

    def _check_group(self) -> None:
        """A group that no longer answers belonged to a daemon that restarted; a refused name needs another."""
        if self.published is None:
            return
        try:
            state = self._call(self.group, _GROUP, "GetState").unpack()[0]
        except Exception:  # noqa: BLE001
            self.group = None
            self.published = None
            return
        if state in (_COLLISION, _FAILURE):
            log.info("mDNS name refused; advertising under another")
            self._rename()

    def refresh(self) -> None:
        """Publishes whatever is not (or no longer) published. Raises only while Avahi cannot be reached."""
        if self.group is None:
            self._new_group()
        self._check_group()
        if self.group is None:
            self._new_group()
        addresses = interface_addresses()
        if addresses != self.published:
            self._publish(addresses)

    def _publish(self, addresses: list) -> None:
        from gi.repository import GLib

        self._call(self.group, _GROUP, "Reset")
        added = 0
        for index, address in addresses:
            try:   # an interface Avahi will not take must not hide the others
                self._call(self.group, _GROUP, "AddAddress",
                           GLib.Variant("(iiuss)", (index, _INET, _NO_REVERSE, self.host, address)))
                # No host name on the network: a generic service name (with a random tail: nothing renames a
                # duplicate for us here) and our random target.
                self._call(self.group, _GROUP, "AddService", GLib.Variant(
                    "(iiussssqaay)", (index, _INET, 0, f"PhoneBridge-{self.host[3:7]}", SERVICE_TYPE, "",
                                      self.host, self.port, self.txt)))
                added += 1
            except Exception as exc:  # noqa: BLE001
                log.info("mDNS: one interface not advertised (%s)", type(exc).__name__)
        if added:
            self._call(self.group, _GROUP, "Commit")
        elif addresses:
            raise OSError("no interface could be advertised")
        self.published = addresses


def advertise(port: int, cert_fingerprint: str) -> bool:
    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio

        publisher = Publisher(Gio.bus_get_sync(Gio.BusType.SYSTEM, None), port, cert_fingerprint)
        publisher.refresh()

        def keep_current() -> None:   # its own thread: `ip` and D-Bus may take seconds
            while publisher in _keepalive:
                time.sleep(REFRESH_SECONDS)
                try:
                    publisher.refresh()
                except Exception as exc:  # noqa: BLE001 - tried again next time
                    log.info("mDNS advertisement not updated (%s)", type(exc).__name__)

        _keepalive.append(publisher)
        threading.Thread(target=keep_current, name="mdns-refresh", daemon=True).start()
        log.info("advertising %s on :%d over mDNS", SERVICE_TYPE, port)
        return True
    except Exception as exc:  # noqa: BLE001 - no GI, no Avahi, no system bus
        log.info("mDNS advertisement unavailable (%s); UDP discovery still works", exc)
        return False
