"""Environment-only configuration for the PATLive MCP server."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from ipaddress import ip_address
from urllib.parse import urlsplit

CREDENTIAL_ENV_VAR = "PATLIVE_AUTH_TOKEN"
PATLIVE_API_BASE_URL = "https://api.patlive.com/v2/"


class ConfigError(ValueError):
    """Raised when required server configuration is absent or invalid."""


def _validate_endpoint(value: str) -> None:
    """Validate the credential destination before building any requests."""
    message = (
        "base_url must be an absolute HTTPS URL with a valid host and port "
        "and no user information, query or fragment"
    )
    # urlsplit strips some control characters and loses empty '?' and '#' delimiters.
    if not isinstance(value, str) or re.search(r"[\s\x00-\x1f\x7f\\?#]", value):
        raise ConfigError(message)
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ConfigError(message) from None
    # Only IPv6 literals may use brackets, with an optional port after the closing bracket.
    if "[" in url.netloc and not re.fullmatch(r"\[[a-fA-F0-9:.]+\](?::[0-9]+)?", url.netloc):
        raise ConfigError(message)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.netloc.endswith(":")
        or port == 0
        or not _valid_host(url.hostname)
    ):
        raise ConfigError(message)


def _valid_host(host: str) -> bool:
    if "%" in host:
        return False
    if ":" in host or re.fullmatch(r"[0-9.]+", host):
        try:
            ip_address(host)
        except ValueError:
            return False
        return True
    try:
        name = host.removesuffix(".").encode("idna").decode("ascii")
    except UnicodeError:
        return False
    return len(name) <= 253 and all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in name.split(".")
    )


@dataclass(frozen=True, slots=True)
class PatliveConfig:
    """Validated PATLive connection settings."""

    auth_token: str = field(repr=False)
    base_url: str = PATLIVE_API_BASE_URL

    def __post_init__(self) -> None:
        _validate_endpoint(self.base_url)

    @classmethod
    def from_env(cls) -> PatliveConfig:
        """Load PATLive settings from environment variables."""
        auth_token = os.environ.get(CREDENTIAL_ENV_VAR, "").strip()
        if not auth_token:
            raise ConfigError(
                f"{CREDENTIAL_ENV_VAR} is required; set it to a PATLive bearer token "
                "generated for the account."
            )
        return cls(auth_token=auth_token)
