from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(prefix="/playground", include_in_schema=False)
ROOT = Path(__file__).resolve().parents[1] / "playground"
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'self'; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self'"
    ),
}


@router.get("")
async def playground() -> FileResponse:
    return FileResponse(ROOT / "index.html", headers=HEADERS)


@router.get("/{asset}")
async def playground_asset(asset: Literal["style.css", "app.js", "stream.js"]) -> FileResponse:
    return FileResponse(ROOT / asset, headers=HEADERS)
