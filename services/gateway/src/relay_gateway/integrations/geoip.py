"""Where an IP address is, looked up in a database file on this server.

Set ``RELAY_GEOIP_DB`` to a city database in MaxMind format (``.mmdb``: DB-IP City Lite or
GeoLite2 City). Without it, no location is recorded. Addresses are never sent to another service.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from typing import Any

log = logging.getLogger(__name__)


class GeoIP:
    def __init__(self, reader: Any | None = None) -> None:
        self._reader = reader

    def lookup(self, ip: str | None) -> dict[str, str]:
        """``country``, ``region`` and ``city`` where known; ``{}`` for private or unknown addresses."""
        if self._reader is None or not ip:
            return {}
        try:
            if not ipaddress.ip_address(ip).is_global:
                return {}
            record = self._reader.get(ip) or {}
            subdivisions = record.get("subdivisions") or [{}]
            found = {
                "country": _name(record.get("country")),
                "region": _name(subdivisions[0]),
                "city": _name(record.get("city")),
            }
        except Exception:  # a damaged database must never stop a session from starting
            log.warning("geoip lookup failed", exc_info=True)
            return {}
        return {k: v[:100] for k, v in found.items() if v}


def _name(entry: Any) -> str | None:
    return (entry.get("names") or {}).get("en") if isinstance(entry, dict) else None


def geoip_from_env() -> GeoIP:
    path = os.environ.get("RELAY_GEOIP_DB", "").strip()
    if not path:
        return GeoIP()
    try:
        import maxminddb

        return GeoIP(maxminddb.open_database(path))
    except Exception as exc:
        log.warning("RELAY_GEOIP_DB could not be opened, locations are off: %s", exc)
        return GeoIP()
