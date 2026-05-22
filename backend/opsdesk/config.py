from functools import lru_cache
from ipaddress import IPv4Network, IPv6Network
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, MultiFernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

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
        loopback = origin.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            origin.scheme not in {"http", "https"}
            or not origin.hostname
            or origin.username is not None
            or origin.path
            or origin.query
            or origin.fragment
            or (origin.scheme == "http" and not loopback)
        ):
            raise ValueError("APP_ORIGIN must be an HTTPS origin or a loopback HTTP origin")
        if not self.admin_password_hash.get_secret_value().startswith("$argon2id$"):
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
