"""Request bodies. Responses are plain dictionaries built by the service."""

from pydantic import BaseModel, ConfigDict, Field


class ConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidence_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    teams_enabled: bool | None = None
