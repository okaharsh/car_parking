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
from typing import Any

import requests

from backend.ingestion.fetch_omm import validate_records


logger = logging.getLogger(__name__)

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


class SpaceTrackClient:
    """Optional Space-Track GP/SATCAT client with rate-limit and error handling."""

    def __init__(self, session: requests.Session | Any | None = None) -> None:
        self.session = session or requests.Session()
        self.last_gp_fetch_utc: datetime | None = None
        self.last_error: str | None = None
        self.authenticated = False

    @staticmethod
    def is_configured() -> bool:
        identity, password = get_credentials()
        return bool(identity and password)

    def status_summary(self) -> dict[str, Any]:
        return {
            "source": "space-track",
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

    def fetch_gp_omm(
        self,
        norad_ids: list[int] | None = None,
        now_utc: datetime | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        if not self.is_configured():
            return [], {
                "source": "space-track",
                "configured": False,
                "status": "not_configured",
                "records": 0,
            }

        if (
            self.last_gp_fetch_utc is not None
            and (now - self.last_gp_fetch_utc).total_seconds() < MIN_GP_REFRESH_SECONDS
        ):
            return [], {
                "source": "space-track",
                "configured": True,
                "status": "throttled",
                "error": "Space-Track GP refresh throttled (1-hour minimum interval)",
                "records": 0,
            }

        if not self.authenticated and not self.authenticate():
            return [], {
                "source": "space-track",
                "configured": True,
                "status": "auth_error",
                "error": self.last_error,
                "records": 0,
            }

        url = GP_ACTIVE_URL
        if norad_ids:
            ids_csv = ",".join(str(int(n)) for n in norad_ids[:100])
            url = (
                "https://www.space-track.org/basicspacedata/query/class/gp/"
                f"NORAD_CAT_ID/{ids_csv}/orderby/NORAD_CAT_ID%20asc/format/json"
            )

        try:
            response = self.session.get(url, timeout=30)
            code = getattr(response, "status_code", 200)
            if code == 429:
                self.last_error = "Space-Track rate limit exceeded (HTTP 429)"
                return [], {
                    "source": "space-track",
                    "configured": True,
                    "status": "throttled",
                    "http_status": 429,
                    "error": self.last_error,
                    "records": 0,
                }
            if code in (401, 403):
                self.authenticated = False
                self.last_error = f"Space-Track access denied (HTTP {code})"
                return [], {
                    "source": "space-track",
                    "configured": True,
                    "status": "auth_error",
                    "http_status": code,
                    "error": self.last_error,
                    "records": 0,
                }
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list) or not payload:
                return [], {
                    "source": "space-track",
                    "configured": True,
                    "status": "empty",
                    "records": 0,
                }
            valid, invalid = validate_records(payload)
            self.last_gp_fetch_utc = now
            self.last_error = None
            return valid, {
                "source": "space-track",
                "configured": True,
                "status": "ok",
                "retrieval_timestamp": now.isoformat().replace("+00:00", "Z"),
                "valid": len(valid),
                "invalid": invalid,
            }
        except requests.RequestException as exc:
            self.last_error = f"Space-Track request error: {exc}"
            logger.warning("%s", self.last_error)
            return [], {
                "source": "space-track",
                "configured": True,
                "status": "error",
                "error": self.last_error,
                "records": 0,
            }
