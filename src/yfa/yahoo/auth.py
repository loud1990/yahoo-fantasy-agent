"""Yahoo OAuth2 handling using the out-of-band (OOB) flow.

This avoids needing to host a redirect server. On first run the user is shown a
URL, logs in, and pastes back a verifier code. The resulting token (including a
long-lived refresh token) is cached to ``oauth2.json`` and refreshed
automatically on subsequent runs.
"""

from __future__ import annotations

import json
from pathlib import Path

from yahoo_oauth import OAuth2

from yfa.config import Settings, get_settings


def _ensure_token_file(settings: Settings) -> Path:
    """Create the oauth2.json seed file from credentials if it does not exist."""
    settings.require_yahoo_creds()
    token_path = Path(settings.yahoo_token_file)
    token_path.parent.mkdir(parents=True, exist_ok=True)

    if not token_path.exists():
        seed = {
            "consumer_key": settings.yahoo_consumer_key,
            "consumer_secret": settings.yahoo_consumer_secret,
        }
        token_path.write_text(json.dumps(seed, indent=2))
    else:
        # Keep key/secret in sync with env in case they were rotated.
        data = json.loads(token_path.read_text())
        if (
            data.get("consumer_key") != settings.yahoo_consumer_key
            or data.get("consumer_secret") != settings.yahoo_consumer_secret
        ):
            data["consumer_key"] = settings.yahoo_consumer_key
            data["consumer_secret"] = settings.yahoo_consumer_secret
            token_path.write_text(json.dumps(data, indent=2))

    return token_path


def get_oauth(settings: Settings | None = None) -> OAuth2:
    """Return an authenticated, auto-refreshing Yahoo OAuth2 session.

    Triggers the interactive OOB login only if no valid token is cached.
    """
    settings = settings or get_settings()
    token_path = _ensure_token_file(settings)

    # yahoo_oauth reads everything (key/secret + cached token) from the file.
    oauth = OAuth2(None, None, from_file=str(token_path))
    if not oauth.token_is_valid():
        oauth.refresh_access_token()
    return oauth


def login(settings: Settings | None = None) -> None:
    """Force the interactive login flow and cache the token."""
    settings = settings or get_settings()
    token_path = _ensure_token_file(settings)
    # Remove any cached token fields so OAuth2 re-runs the browser/OOB flow.
    data = json.loads(token_path.read_text())
    for k in ("access_token", "refresh_token", "token_time", "token_type", "guid"):
        data.pop(k, None)
    token_path.write_text(json.dumps(data, indent=2))
    OAuth2(None, None, from_file=str(token_path))  # prompts + writes token


def has_cached_token(settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    token_path = Path(settings.yahoo_token_file)
    if not token_path.exists():
        return False
    try:
        data = json.loads(token_path.read_text())
    except (json.JSONDecodeError, OSError):
        return False
    return bool(data.get("refresh_token") or data.get("access_token"))
