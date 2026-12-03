from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness only. Deliberately returns no configuration values."""
    return {"status": "ok"}
