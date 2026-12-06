from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.chatgpt_plan import LOCAL_ORIGIN, router as chatgpt_plan_router
from app.api.routes import router
from app.core.config import get_settings

app = FastAPI(title="PoE 2 Build Item Checker", version="0.1.0")
app.include_router(router)
app.include_router(chatgpt_plan_router)


@app.middleware("http")
async def restrict_chatgpt_plan_to_local_browser(request: Request, call_next):
    settings = get_settings()
    if settings.poe2_ai_provider == "chatgpt_plan":
        expected_host = LOCAL_ORIGIN.removeprefix("http://")
        if request.headers.getlist("host") != [expected_host]:
            return JSONResponse({"detail": "Open the app at " + LOCAL_ORIGIN}, status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and (
            request.headers.getlist("origin") != [LOCAL_ORIGIN]
        ):
            return JSONResponse({"detail": "Invalid request origin."}, status_code=403)
    response = await call_next(request)
    if settings.poe2_ai_provider == "chatgpt_plan":
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
        # Chromium suppresses Origin on a navigation POST with no-referrer.\n        # Keep Origin for forms while withholding the referrer cross-origin.\n        # OAuth redirects explicitly set no-referrer and must keep it.\n        response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    if request.url.path.endswith("/equipment/import"):
        return JSONResponse(
            status_code=422,
            content={
                "detail": {
                    "code": "invalid_equipment_snapshot",
                    "message": "Der Equipment-Snapshot ist unvollständig oder entspricht nicht dem unterstützten Schema.",
                }
            },
        )
    if request.url.path.endswith("/upgrade-plan"):
        return JSONResponse(
            status_code=422,
            content={"detail": {
                "code": "invalid_upgrade_plan",
                "message": "Bitte Budget, Zielslot und die Angebotspreise prüfen.",
            }},
        )
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(exc.errors())})


@app.get("/api/{path:path}", include_in_schema=False)
async def unknown_api(path: str) -> None:
    raise HTTPException(status_code=404)

static_dir = Path(__file__).parent / "static"
if static_dir.is_dir():
    assets_dir = static_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        # Serve explicit static entry points, never a request-selected filesystem path.
        if path in {"favicon.ico", "favicon.svg", "favicon-32.png"}:
            return FileResponse(static_dir / path)
        return FileResponse(static_dir / "index.html")
