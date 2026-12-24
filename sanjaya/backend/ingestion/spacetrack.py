"""Optional Space-Track.org secondary OMM/SATCAT ingestion client.

Reads credentials strictly from environment variables (SPACETRACK_IDENTITY or
SPACETRACK_USER / SPACETRACK_USERNAME and SPACETRACK_PASSWORD). Never exposes
credentials to the browser and never acts as a mandatory dependency.

CDM ingestion is intentionally not implemented until account permissions and
the exact CDM response schema are verified against an authorized account.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Iterable

import requests

from backend.ingestion.fetch_omm import validate_records


logger = logging.getLogger(__name__)

SOURCE = "space-track"
LOGIN_URL = "https://www.space-track.org/ajaxauth/login"
GP_ACTIVE_URL = (
    "https://www.space-track.org/basicspacedata/query/class/gp/"
    "decay_date/null-val/epoch/%3Enow-10/orderby/NORAD_CAT_ID%20asc/format/json"
)
SATCAT_URL = (
    "https://www.space-track.org/basicspacedata/query/class/satcat/"
    "decay/null-val/orderby/NORAD_CAT_ID%20asc/format/json"
)

MIN_GP_REFRESH_SECONDS = 3600  # Space-Track GP query guidance: max ~1 request/hour
MAX_NORAD_FILTER_IDS = 100


def get_credentials() -> tuple[str | None, str | None]:
    identity = (
        os.environ.get("SPACETRACK_IDENTITY")
        or os.environ.get("SPACETRACK_USER")
        or os.environ.get("SPACETRACK_USERNAME")
    )
    password = os.environ.get("SPACETRACK_PASSWORD")
    if identity and password:
        return identity.strip(), password
    return None, None


def _parse_positive_norad_id(raw_id: Any) -> int | None:
    if isinstance(raw_id, (bool, float)):
        return None
    if isinstance(raw_id, int):
        return raw_id if raw_id > 0 else None
    if isinstance(raw_id, str):
        stripped = raw_id.strip()
        if stripped.isdigit():
            nid = int(stripped)
            return nid if nid > 0 else None
    return None


def _build_norad_filter(norad_ids: Iterable[Any] | None) -> str | None:
    """Validate up to 100 positive integral NORAD IDs and return comma-separated filter."""
    if norad_ids is None:
        return None
    if isinstance(norad_ids, (str, bytes)) or not isinstance(norad_ids, Iterable):
        raise ValueError("norad_ids must be an iterable of positive integers")
    ids_slice = list(norad_ids)[:MAX_NORAD_FILTER_IDS]
    clean_ids: list[str] = []
    for raw_id in ids_slice:
        nid = _parse_positive_norad_id(raw_id)
        if nid is None:
            raise ValueError("norad_ids must contain positive integers")
        clean_ids.append(str(nid))
    return ",".join(clean_ids) if clean_ids else None


def _clean_optional_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _normalize_satcat_records(payload: list[Any]) -> tuple[list[dict[str, Any]], int]:
    valid: list[dict[str, Any]] = []
    invalid = 0
    for item in payload:
        if not isinstance(item, dict):
            invalid += 1
            continue
        norad_id = _parse_positive_norad_id(item.get("NORAD_CAT_ID"))
        if norad_id is None:
            invalid += 1
            continue
        valid.append({
            "NORAD_CAT_ID": norad_id,
            "SATNAME": _clean_optional_str(item.get("SATNAME")),
            "OBJECT_TYPE": _clean_optional_str(item.get("OBJECT_TYPE")) or "UNKNOWN",
            "COUNTRY": _clean_optional_str(item.get("COUNTRY")),
            "LAUNCH": _clean_optional_str(item.get("LAUNCH")),
            "DECAY": _clean_optional_str(item.get("DECAY")),
            "SOURCE": SOURCE,
        })
    return valid, invalid


class SpaceTrackClient:
    """Optional Space-Track GP/SATCAT client with rate-limit and error handling."""

    def __init__(self, session: requests.Session | Any | None = None) -> None:
        self.session = session or requests.Session()
        self.last_gp_fetch_utc: datetime | None = None
        self.last_satcat_fetch_utc: datetime | None = None
        self.last_error: str | None = None
        self.authenticated = False

    @staticmethod
    def is_configured() -> bool:
        identity, password = get_credentials()
        return bool(identity and password)

    def status_summary(self) -> dict[str, Any]:
        return {
            "source": SOURCE,
            "configured": self.is_configured(),
            "authenticated": self.authenticated,
            "cdm_ingestion": "disabled_pending_account_schema_verification",
            "last_gp_fetch_utc": (
                self.last_gp_fetch_utc.isoformat().replace("+00:00", "Z")
                if self.last_gp_fetch_utc
                else None
            ),
            "last_error": self.last_error,
        }

    def authenticate(self) -> bool:
        identity, password = get_credentials()
        if not identity or not password:
            self.last_error = "Space-Track credentials not configured in environment"
            self.authenticated = False
            return False

        try:
            response = self.session.post(
                LOGIN_URL,
                data={"identity": identity, "password": password},
                timeout=30,
            )
            if getattr(response, "status_code", 200) in (401, 403):
                self.last_error = f"authentication rejected (HTTP {response.status_code})"
                self.authenticated = False
                return False
            if getattr(response, "status_code", 200) == 429:
                self.last_error = "Space-Track rate limit exceeded (HTTP 429)"
                self.authenticated = False
                return False
            response.raise_for_status()
            self.authenticated = True
            self.last_error = None
            return True
        except requests.RequestException as exc:
            self.last_error = f"Space-Track authentication error: {exc}"
            self.authenticated = False
            logger.warning("%s", self.last_error)
            return False

    def _fetch_json_list(
        self,
        *,
        base_url: str,
        query_class: str,
        norad_ids: Iterable[Any] | None,
        last_fetch_utc: datetime | None,
        now_utc: datetime | None,
        throttle_error: str,
    ) -> tuple[list[Any] | None, dict[str, Any], datetime]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if not self.is_configured():
            return None, {
                "source": SOURCE,
                "configured": False,
                "status": "not_configured",
                "records": 0,
            }, now

        if (
            last_fetch_utc is not None
            and (now - last_fetch_utc).total_seconds() < MIN_GP_REFRESH_SECONDS
        ):
            return None, {
                "source": SOURCE,
                "configured": True,
                "status": "throttled",
                "error": throttle_error,
                "records": 0,
            }, now

        try:
            ids_csv = _build_norad_filter(norad_ids)
        except ValueError as exc:
            return None, {
                "source": SOURCE,
                "configured": True,
                "status": "error",
                "error": str(exc),
                "records": 0,
            }, now

        if not self.authenticated and not self.authenticate():
            return None, {
                "source": SOURCE,
                "configured": True,
                "status": "auth_error",
                "error": self.last_error,
                "records": 0,
            }, now

        url = base_url
        if ids_csv:
            url = (
                f"https://www.space-track.org/basicspacedata/query/class/{query_class}/"
                f"NORAD_CAT_ID/{ids_csv}/orderby/NORAD_CAT_ID%20asc/format/json"
            )

        try:
            response = self.session.get(url, timeout=30)
            code = getattr(response, "status_code", 200)
            if code == 429:
                self.last_error = "Space-Track rate limit exceeded (HTTP 429)"
                return None, {
                    "source": SOURCE,
                    "configured": True,
                    "status": "throttled",
                    "http_status": 429,
                    "error": self.last_error,
                    "records": 0,
                }, now
            if code in (401, 403):
                self.authenticated = False
                self.last_error = f"Space-Track access denied (HTTP {code})"
                return None, {
                    "source": SOURCE,
                    "configured": True,
                    "status": "auth_error",
                    "http_status": code,
                    "error": self.last_error,
                    "records": 0,
                }, now
            response.raise_for_status()
            payload = response.json()
        except (ValueError, TypeError) as exc:
            self.last_error = f"Space-Track invalid JSON payload: {exc}"
            logger.warning("%s", self.last_error)
            return None, {
                "source": SOURCE,
                "configured": True,
                "status": "error",
                "error": self.last_error,
                "records": 0,
            }, now
        except requests.RequestException as exc:
            self.last_error = f"Space-Track request error: {exc}"
            logger.warning("%s", self.last_error)
            return None, {
                "source": SOURCE,
                "configured": True,
                "status": "error",
                "error": self.last_error,
                "records": 0,
            }, now

        if not isinstance(payload, list) or not payload:
            return None, {
                "source": SOURCE,
                "configured": True,
                "status": "empty",
                "records": 0,
            }, now

        return payload, {}, now

    def fetch_gp_omm(
        self,
        norad_ids: list[int] | None = None,
        now_utc: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        payload, error_status, now = self._fetch_json_list(
            base_url=GP_ACTIVE_URL,
            query_class="gp",
            norad_ids=norad_ids,
            last_fetch_utc=self.last_gp_fetch_utc,
            now_utc=now_utc,
            throttle_error="Space-Track GP refresh throttled (1-hour minimum interval)",
        )
        if payload is None:
            return [], error_status

        valid, invalid = validate_records(payload)
        self.last_gp_fetch_utc = now
        self.last_error = None
        return valid, {
            "source": SOURCE,
            "configured": True,
            "status": "ok",
            "retrieval_timestamp": now.isoformat().replace("+00:00", "Z"),
            "valid": len(valid),
            "invalid": invalid,
        }

    def fetch_satcat_metadata(
        self,
        norad_ids: list[int] | None = None,
        now_utc: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        payload, error_status, now = self._fetch_json_list(
            base_url=SATCAT_URL,
            query_class="satcat",
            norad_ids=norad_ids,
            last_fetch_utc=self.last_satcat_fetch_utc,
            now_utc=now_utc,
            throttle_error="Space-Track SATCAT refresh throttled (1-hour minimum interval)",
        )
        if payload is None:
            return [], error_status

        valid, invalid = _normalize_satcat_records(payload)
        if not valid:
            return [], {
                "source": SOURCE,
                "configured": True,
                "status": "empty",
                "records": 0,
                "valid": 0,
                "invalid": invalid,
            }
        self.last_satcat_fetch_utc = now
        self.last_error = None
        return valid, {
            "source": SOURCE,
            "configured": True,
            "status": "ok",
            "retrieval_timestamp": now.isoformat().replace("+00:00", "Z"),
            "valid": len(valid),
            "invalid": invalid,
        }
