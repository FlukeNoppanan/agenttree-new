"""Provider connection and model API contracts."""

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProviderType(str, Enum):
    OPENAI = "openai"
    GEMINI = "gemini"
    GROQ = "groq"
    OPENROUTER = "openrouter"
    CEREBRAS = "cerebras"
    OPENAI_COMPATIBLE = "openai_compatible"
    OLLAMA = "ollama"


class ProviderStatus(str, Enum):
    NOT_CONFIGURED = "not_configured"
    TESTING = "testing"
    CONNECTED = "connected"
    ERROR = "error"
    DISABLED = "disabled"


class ModelQualificationStatus(str, Enum):
    UNKNOWN = "unknown"
    VERIFYING = "verifying"
    QUALIFIED = "qualified"
    LIMITED = "limited"
    UNAVAILABLE = "unavailable"
    TRANSIENT_ERROR = "transient_error"


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    provider_type: ProviderType
    secret_id: str | None = None
    base_url: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return value.strip()


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    provider_type: ProviderType | None = None
    secret_id: str | None = None
    base_url: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else value


class ProviderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    provider_type: ProviderType
    secret_id: str | None
    base_url: str | None
    status: ProviderStatus
    last_checked_at: datetime | None
    last_error: str | None
    models_count: int
    discovered_models_count: int
    unavailable_models_count: int
    transient_models_count: int
    limited_models_count: int = 0
    pending_models_count: int = 0
    checked_models_count: int = 0
    candidate_models_count: int = 0
    pending_rechecks_count: int = 0
    qualification_pause_code: str | None = None
    qualification_retry_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProviderModelRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    provider_connection_id: str
    model_id: str
    display_name: str | None
    metadata: dict[str, Any] | None
    model_preset: dict[str, Any] | None = None
    availability: str = "unknown"
    is_available: bool
    generation_candidate: bool
    qualification_status: ModelQualificationStatus
    qualification_checked_at: datetime | None
    qualification_error_code: str | None
    qualification_message: str | None
    discovered_at: datetime


class VerifyProviderModelRequest(BaseModel):
    model_id: str = Field(min_length=1, max_length=300)


class ProviderModelVerificationResponse(BaseModel):
    provider: ProviderRead
    model: ProviderModelRead


class ModelQualificationSummary(BaseModel):
    discovered_count: int
    candidate_count: int
    usable_count: int
    unavailable_count: int
    transient_error_count: int


class ModelDiscoveryResponse(BaseModel):
    provider: ProviderRead
    models: list[ProviderModelRead]
    summary: ModelQualificationSummary
