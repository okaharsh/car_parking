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


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a real number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite")
    return num


def _validate_geodetic_range(lat_deg: float, lon_deg: float, alt_km: float, *, lat_name: str = "lat_deg", lon_name: str = "lon_deg", alt_name: str = "alt_km") -> tuple[float, float, float]:
    lat = _finite_number(lat_deg, lat_name)
    lon = _finite_number(lon_deg, lon_name)
    alt = _finite_number(alt_km, alt_name)
    if not (-90.0 <= lat <= 90.0):
        raise ValueError(f"{lat_name} must be within [-90, 90] deg")
    if not (-180.0 <= lon <= 360.0):
        raise ValueError(f"{lon_name} must be within [-180, 360] deg")
    return lat, lon, alt


def _parse_positive_int(value: Any, name: str = "norad_id") -> int:
    if isinstance(value, (bool, float)):
        raise ValueError(f"{name} must be a positive integer")
    if isinstance(value, int):
        if value <= 0:
            raise ValueError(f"{name} must be a positive integer")
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped.isdigit() or int(stripped) <= 0:
            raise ValueError(f"{name} must be a positive integer")
        return int(stripped)
    raise ValueError(f"{name} must be a positive integer")


def geodetic_to_ecef_km(lat_deg: float, lon_deg: float, alt_km: float) -> tuple[float, float, float]:
    """Convert WGS84 geodetic coordinates to Earth-fixed ECEF (km) for SGP4 comparison."""
    lat_v, lon_v, alt = _validate_geodetic_range(lat_deg, lon_deg, alt_km)
    lat = math.radians(lat_v)
    lon = math.radians(lon_v)
    sin_lat = math.sin(lat)
    cos_lat = math.cos(lat)
    n = WGS84_A_KM / math.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (n + alt) * cos_lat * math.cos(lon)
    y = (n + alt) * cos_lat * math.sin(lon)
    z = (n * (1.0 - WGS84_E2) + alt) * sin_lat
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
        try:
            clean_norad = _parse_positive_int(norad_id, "norad_id")
            obs_lat, obs_lng, _ = _validate_geodetic_range(
                observer_lat,
                observer_lng,
                0.0,
                lat_name="observer_lat",
                lon_name="observer_lng",
                alt_name="observer_alt_m",
            )
            # N2YO REST v1 /positions path expects observer_alt in metres above sea level.
            obs_alt_m = _finite_number(observer_alt_m, "observer_alt_m")
        except (TypeError, ValueError) as exc:
            self.last_error = str(exc)
            return {"available": False, "source": "n2yo", "reason": self.last_error}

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

        # N2YO v1 URL takes integer/float metres directly as path segment 4; sataltitude in response is km.
        url = f"{N2YO_BASE_URL}/{clean_norad}/{obs_lat}/{obs_lng}/{obs_alt_m}/1"
        try:
            response = self.session.get(url, params={"apiKey": api_key}, timeout=15)
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            self.last_error = str(exc)
            return {"available": False, "source": "n2yo", "reason": self.last_error}
        except (TypeError, ValueError):
            self.last_error = "invalid JSON from N2YO"
            return {"available": False, "source": "n2yo", "reason": self.last_error}

        if not isinstance(payload, dict):
            self.last_error = "invalid payload object from N2YO"
            return {"available": False, "source": "n2yo", "reason": self.last_error}

        info = payload.get("info") or {}
        positions = payload.get("positions") or []
        if not isinstance(positions, list) or not positions or not isinstance(positions[0], dict):
            return {"available": False, "source": "n2yo", "reason": "no positions returned"}

        if isinstance(info, dict) and isinstance(info.get("transactionscount"), int) and not isinstance(info.get("transactionscount"), bool):
            self.hourly_transactions = info["transactionscount"]
        else:
            self.hourly_transactions += 1

        pt = positions[0]
        try:
            sat_lat = _finite_number(pt["satlatitude"], "satlatitude")
            sat_lon = _finite_number(pt["satlongitude"], "satlongitude")
            sat_alt = _finite_number(pt["sataltitude"], "sataltitude")
            if sat_alt < -100.0:
                raise ValueError("sataltitude must be >= -100.0 km")
            ts_val = _finite_number(pt["timestamp"], "timestamp")
            if ts_val <= 0.0:
                raise ValueError("timestamp must be positive")
            ecef = geodetic_to_ecef_km(sat_lat, sat_lon, sat_alt)
            timestamp_iso = datetime.fromtimestamp(ts_val, timezone.utc).isoformat().replace("+00:00", "Z")
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
            self.last_error = f"malformed N2YO position payload: {exc}"
            return {"available": False, "source": "n2yo", "reason": self.last_error}

        self.last_error = None
        return {
            "available": True,
            "source": "n2yo",
            "norad_cat_id": clean_norad,
            "timestamp_utc": timestamp_iso,
            "geodetic": {
                "lat_deg": sat_lat,
                "lon_deg": sat_lon,
                "alt_km": sat_alt,
            },
            "ecef_km": {"x": ecef[0], "y": ecef[1], "z": ecef[2]},
        }
