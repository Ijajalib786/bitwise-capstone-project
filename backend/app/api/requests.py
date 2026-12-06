"""Endpoints for runs: submit, list, read, decide, download."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from app.api.deps import get_service
from app.api.service import ApiError, ApiService
from app.models.reports import ReviewDecision

router = APIRouter()
Service = Annotated[ApiService, Depends(get_service)]
CHUNK = 1024 * 1024


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    """Read an upload, stopping as soon as it is too big."""
    data = bytearray()
    while chunk := await upload.read(CHUNK):
        data += chunk
        if len(data) > limit:
            raise ApiError(413, "The upload is too large.")
    return bytes(data)


@router.post("/requests", status_code=202)
async def submit(
    request: Request,
    service: Service,
    file: Annotated[UploadFile | None, File()] = None,
    text: Annotated[str | None, Form()] = None,
    images: Annotated[list[UploadFile] | None, File()] = None,
    category: Annotated[str | None, Form()] = None,
) -> dict[str, str]:
    settings = service.settings
    limit = settings.max_upload_mb * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit * (settings.max_upload_images + 1):
        raise ApiError(413, "The upload is too large.")
    if (file is None) == (text is None):
        raise ApiError(422, "Send either an email file or pasted text.")
    images = images or []
    if len(images) > settings.max_upload_images:
        raise ApiError(413, f"At most {settings.max_upload_images} images are allowed.")
    if file is not None:
        if images:
            raise ApiError(422, "Images go with pasted text, not with an email file.")
        data = await _read_limited(file, limit)
        run_id = await _in_thread(service.submit_file, data, file.filename, category)
    else:
        pasted = [
            ((image.filename or "image")[:100], await _read_limited(image, limit))
            for image in images
        ]
        run_id = await _in_thread(service.submit_pasted, text or "", pasted, category)
    return {"run_id": run_id}


async def _in_thread(function, *args):
    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(function, *args)


@router.get("/requests")
def list_requests(
    service: Service,
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    return service.list_requests(status, limit, offset)


@router.get("/requests/{run_id}")
def get_request(run_id: str, service: Service) -> dict[str, Any]:
    return service.detail(run_id)


@router.get("/requests/{run_id}/images/{number}")
def get_image(run_id: str, number: int, service: Service) -> FileResponse:
    path = service.image_path(run_id, number)
    return FileResponse(path, media_type="image/png", headers={"X-Content-Type-Options": "nosniff"})


@router.post("/requests/{run_id}/review")
def review(run_id: str, decision: ReviewDecision, service: Service) -> dict[str, Any]:
    return service.review(run_id, decision)


def _download(service: ApiService, run_id: str, part: str) -> Response:
    content, media_type, name = service.package(run_id, part)
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/requests/{run_id}/package")
def package(run_id: str, service: Service) -> Response:
    return _download(service, run_id, "zip")


@router.get("/requests/{run_id}/package/sql")
def package_sql(run_id: str, service: Service) -> Response:
    return _download(service, run_id, "sql")


@router.get("/requests/{run_id}/package/report")
def package_report(run_id: str, service: Service) -> Response:
    return _download(service, run_id, "report")


def api_error_handler(_: Request, error: ApiError) -> JSONResponse:
    return JSONResponse({"detail": error.message}, status_code=error.status)
