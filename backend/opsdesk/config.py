from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network
from urllib.parse import urlsplit

from argon2 import Type, extract_parameters
from argon2.exceptions import InvalidHashError
from cryptography.fernet import Fernet, MultiFernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"), extra="ignore", hide_input_in_errors=True
    )

    database_url: SecretStr
    redis_url: SecretStr
    encryption_keys: SecretStr
    admin_password_hash: SecretStr
    app_origin: str = "http://localhost:8080"
    session_hours: int = Field(8, ge=1, le=24)
    http_allowed_networks: list[IPv4Network | IPv6Network] = []
    worker_concurrency: int = Field(8, ge=1, le=32)
    worker_metrics_host: str = "127.0.0.1"

    @model_validator(mode="after")
    def validate_config(self) -> "Config":
        origin = urlsplit(self.app_origin)
        port = origin.port
        loopback = origin.hostname in {"localhost", "127.0.0.1", "::1"}
        default_port = 443 if origin.scheme == "https" else 80
        host = origin.hostname or ""
        authority = f"[{host}]" if ":" in host else host
        if port is not None and port != default_port:
            authority += f":{port}"
        if (
            origin.scheme not in {"http", "https"}
            or not origin.hostname
            or not self.app_origin.isascii()
            or any(char.isspace() or char in "%\\" or ord(char) < 32 for char in self.app_origin)
            or self.app_origin != f"{origin.scheme}://{authority}"
            or port == 0
            or (origin.scheme == "http" and not loopback)
        ):
            raise ValueError("APP_ORIGIN must be a canonical HTTPS or loopback HTTP origin")
        try:
            params = extract_parameters(self.admin_password_hash.get_secret_value())
        except (InvalidHashError, ValueError) as exc:
            raise ValueError("ADMIN_PASSWORD_HASH must be an Argon2id hash") from exc
        if params.type != Type.ID:
            raise ValueError("ADMIN_PASSWORD_HASH must be an Argon2id hash")
        _ = self.cipher
        return self

    @property
    def secure_cookie(self) -> bool:
        return self.app_origin.startswith("https://")

    @property
    def cipher(self) -> MultiFernet:
        values = self.encryption_keys.get_secret_value().split(",")
        return MultiFernet([Fernet(value.strip().encode()) for value in values])


@lru_cache
def config() -> Config:
    return Config()  # type: ignore[call-arg]
