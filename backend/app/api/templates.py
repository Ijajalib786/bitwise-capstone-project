"""The template library: which request types exist and what they change."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.api.deps import get_service
from app.api.service import ApiService

router = APIRouter()


@router.get("/templates")
def templates(service: Annotated[ApiService, Depends(get_service)]) -> list[dict[str, Any]]:
    return service.templates()
