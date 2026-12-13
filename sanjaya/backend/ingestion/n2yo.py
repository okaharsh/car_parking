"""Optional N2YO REST API v1 client for independent position cross-checks.

Uses N2YO_API_KEY strictly on the backend (never exposed to browser).
Not a replacement for SANJAYA's SGP4 engine; strictly rate-limited per N2YO terms
(1,000 transactions/hour for /positions endpoint).
"""

from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from typing import Any

import requests


N2YO_BASE_URL = "https://api.n2yo.com/rest/v1/satellite/positions"
MAX_HOURLY_POSITIONS_TRANSACTIONS = 900  # Stay safely below N2YO's 1,000/hr cap
WGS84_A_KM = 6378.137
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)


def get_api_key() -> str | None:
    key = os.environ.get("N2YO_API_KEY")
    return key.strip() if key and key.strip() else None


def geodetic_to_ecef_km(lat_deg: float, lon_deg: float, alt_km: float) -> tuple[float, float, float]:
    """Convert WGS84 geodetic coordinates to Earth-fixed ECEF (km) for SGP4 comparison."""
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)
    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    n = WGS84_A_KM / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (n + alt_km) * cos_lat * math.cos(lon)
    y = (n + alt_km) * cos_lat * math.sin(lon)
    z = (n * (1.0 - WGS84_E2) + alt_km) * sin_lat
    return x, y, z


class N2YOComparator:
    """Backend-only optional position cross-check via N2YO API."""

    def __init__(self, session: requests.Session | Any | None = None) -> None:
        self.session = session or requests
        self.hourly_transactions = 0
        self.window_started_utc: datetime | None = None
        self.last_error: str | None = None

    @staticmethod
    def is_configured() -> bool:
        return bool(get_api_key())

    def status_summary(self) -> dict[str, Any]:
        return {
            "source": "n2yo",
            "configured": self.is_configured(),
            "hourly_transactions_recorded": self.hourly_transactions,
            "max_hourly_limit": MAX_HOURLY_POSITIONS_TRANSACTIONS,
            "last_error": self.last_error,
        }

    def fetch_position(
        self,
        norad_id: int,
        observer_lat: float = 0.0,
        observer_lng: float = 0.0,
        observer_alt_m: float = 0.0,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        api_key = get_api_key()
        if not api_key:
            return {
                "available": False,
                "source": "n2yo",
                "reason": "N2YO_API_KEY not configured on backend",
            }

        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if self.window_started_utc is None or (now - self.window_started_utc).total_seconds() >= 3600:
            self.window_started_utc = now
            self.hourly_transactions = 0

        if self.hourly_transactions >= MAX_HOURLY_POSITIONS_TRANSACTIONS:
            return {
                "available": False,
                "source": "n2yo",
                "reason": "N2YO hourly safety budget reached",
            }

        url = (
            f"{N2YO_BASE_URL}/{int(norad_id)}/"
            f"{float(observer_lat)}/{float(observer_lng)}/{float(observer_alt_m)}/1"
        )
        try:
            response = self.session.get(url, params={"apiKey": api_key}, timeout=15)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            self.last_error = str(exc)
            return {"available": False, "source": "n2yo", "reason": self.last_error}
        except ValueError:
            self.last_error = "invalid JSON from N2YO"
            return {"available": False, "source": "n2yo", "reason": self.last_error}

        info = payload.get("info") or {}
        positions = payload.get("positions") or []
        if not positions:
            return {"available": False, "source": "n2yo", "reason": "no positions returned"}

        if isinstance(info.get("transactionscount"), int):
            self.hourly_transactions = info["transactionscount"]
        else:
            self.hourly_transactions += 1

        pt = positions[0]
        ecef = geodetic_to_ecef_km(pt["satlatitude"], pt["satlongitude"], pt["sataltitude"])
        self.last_error = None
        return {
            "available": True,
            "source": "n2yo",
            "norad_cat_id": int(norad_id),
            "timestamp_utc": datetime.fromtimestamp(pt["timestamp"], timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "geodetic": {
                "lat_deg": pt["satlatitude"],
                "lon_deg": pt["satlongitude"],
                "alt_km": pt["sataltitude"],
            },
            "ecef_km": {"x": ecef[0], "y": ecef[1], "z": ecef[2]},
        }
