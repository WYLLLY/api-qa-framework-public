"""Immutable HTTP client configuration."""

import ipaddress
import math
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit


def _is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    if host is None or "%" in host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Settings:
    base_url: str = "http://127.0.0.1"
    connect: float = 2
    read: float = 5
    write: float = 5
    pool: float = 2

    def __post_init__(self) -> None:
        message = "base_url must be an HTTP(S) origin without credentials"
        if not isinstance(self.base_url, str) or any(
            char.isspace() or ord(char) < 32 or ord(char) == 127 for char in self.base_url
        ):
            raise ValueError(message)
        try:
            url = urlsplit(self.base_url)
            valid = (
                url.scheme in {"http", "https"}
                and bool(url.hostname)
                and "@" not in url.netloc
                and "?" not in self.base_url
                and "#" not in self.base_url
                and url.path in {"", "/"}
            )
            _ = url.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError(message)
        if url.scheme == "http" and not _is_loopback(url.hostname):
            raise ValueError("base_url must use HTTPS outside loopback")
        for value in (self.connect, self.read, self.write, self.pool):
            if type(value) not in {int, float} or not math.isfinite(value) or value <= 0:
                raise ValueError("timeout must be a positive finite number")

    @classmethod
    def resolve(cls, cli: Mapping[str, object], env: Mapping[str, str]) -> "Settings":
        values: dict[str, object] = {}
        for name in ("base_url", "connect", "read", "write", "pool"):
            value = cli.get(name)
            if value is None:
                value = env.get("APIQA_" + name.upper())
            if value is not None:
                if name != "base_url":
                    if isinstance(value, bool):
                        raise ValueError("timeout must be a positive finite number")
                    try:
                        value = float(str(value))
                    except ValueError:
                        raise ValueError("timeout must be numeric") from None
                values[name] = value
        return cls(**values)  # type: ignore[arg-type]
