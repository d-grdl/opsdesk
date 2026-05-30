from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator

Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TargetBase(Input):
    name: Label
    enabled: bool = True
    interval: int = Field(60, ge=30, le=3600)


class ServerInput(TargetBase):
    kind: Literal["server"]
    host: str = Field(min_length=1, max_length=253, pattern=r"^[a-zA-Z0-9.:-]+$")
    port: int = Field(22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    host_key: str = Field(min_length=16, max_length=4096)
    auth_method: Literal["password", "key"]
    secret: SecretStr | None = Field(None, min_length=1, max_length=32768)
    passphrase: SecretStr | None = Field(None, max_length=1024)

    @model_validator(mode="after")
    def validate_passphrase(self) -> "ServerInput":
        if self.passphrase is not None and (self.secret is None or self.auth_method != "key"):
            raise ValueError("Passphrase requires a private key")
        return self


class HttpInput(TargetBase):
    kind: Literal["http"]
    url: str = Field(min_length=8, max_length=2048)
    expected_status: int = Field(200, ge=200, le=599)
    server_id: UUID | None = None


TargetInput = Annotated[ServerInput | HttpInput, Field(discriminator="kind")]


class Reading(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    ok: bool
    error: str | None = None
    cpu: float | None = None
    ram: float | None = None
    disk: float | None = None
    load: float | None = None
    uptime: int | None = None
    duration_ms: int | None = None
    status_code: int | None = None
    tls_expires_at: datetime | None = None


class TargetView(BaseModel):
    id: UUID
    kind: str
    name: str
    server_id: UUID | None
    config: dict[str, object]
    enabled: bool
    interval: int
    checked_at: datetime | None
    latest: Reading | None

    model_config = ConfigDict(from_attributes=True)


class SampleView(BaseModel):
    time: datetime
    result: Reading

    model_config = ConfigDict(from_attributes=True)


class IncidentView(BaseModel):
    id: UUID
    target_id: UUID
    rule: str
    summary: str
    opened_at: datetime
    resolved_at: datetime | None
    acknowledged_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class SettingsInput(Input):
    availability_alerts: bool = True
    cpu_threshold: int = Field(90, ge=0, le=100)
    ram_threshold: int = Field(90, ge=0, le=100)
    disk_threshold: int = Field(90, ge=0, le=100)
    tls_warning_days: int = Field(14, ge=0, le=90)
    sample_retention_days: int = Field(30, ge=1, le=365)
    capture_retention_days: int = Field(7, ge=1, le=90)


class CommandInput(Input):
    name: Label
    text: str = Field(min_length=1, max_length=4096, pattern=r"^[^\x00-\x1f\x7f]+$")


class CommandView(CommandInput):
    id: UUID

    model_config = ConfigDict(from_attributes=True)
