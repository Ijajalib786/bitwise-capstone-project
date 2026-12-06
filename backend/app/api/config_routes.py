"""Settings the reviewer may see and change. Secrets are never returned or accepted here."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.api.schemas import ConfigUpdate
from app.api.service import ApiService

router = APIRouter()
Service = Annotated[ApiService, Depends(get_service)]


@router.get("/config")
def get_config(service: Service) -> dict[str, Any]:
    return service.config()


@router.put("/config")
def put_config(update: ConfigUpdate, service: Service) -> dict[str, Any]:
    return service.update_config(update.confidence_threshold, update.teams_enabled)
