import logging
import hmac
import time
from collections import defaultdict, deque
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy.exc import SQLAlchemyError
from app.api.routes import router as api_router
from app.core.config import get_settings
from app.db.session import init_db

settings = get_settings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("trip_planner")
app = FastAPI(title=settings.app_name, version="0.1.0", description="Constraint-aware Edinburgh trip planning for groups up to 10.")
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=False,
                   allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type", "X-Request-ID"])

# Small in-process rate limiter for the single-container MVP. Use Redis/API gateway in production.
_request_windows: dict[str, deque] = defaultdict(deque)

@app.get("/", include_in_schema=False)
def serve_frontend():
    return FileResponse("app/static/index.html")

@app.on_event("startup")
def startup():
    init_db()


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    start = time.monotonic()
    request_id = request.headers.get("X-Request-ID", "")[:80] or "unassigned"
    if settings.app_api_key and request.url.path != "/health":
        supplied = request.headers.get("Authorization", "")
        if not hmac.compare_digest(supplied, f"Bearer {settings.app_api_key}"):
            return JSONResponse(status_code=401, content={"detail": "Missing or invalid API key", "request_id": request_id})
    client_ip = request.client.host if request.client else "unknown"
    now = time.monotonic()
    bucket = _request_windows[client_ip]
    while bucket and now - bucket[0] > 60:
        bucket.popleft()
    if len(bucket) >= 120:
        return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded", "request_id": request_id})
    bucket.append(now)
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("unhandled_request_error", extra={"request_id": request_id, "path": request.url.path})
        return JSONResponse(status_code=500, content={"detail": "Internal server error", "request_id": request_id})
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Request-ID"] = request_id
    logger.info("request_complete", extra={"request_id": request_id, "method": request.method,
                                           "path": request.url.path, "status_code": response.status_code,
                                           "duration_ms": round((time.monotonic() - start) * 1000, 2)})
    return response


@app.exception_handler(SQLAlchemyError)
async def database_error_handler(request: Request, exc: SQLAlchemyError):
    logger.exception("database_error", extra={"path": request.url.path})
    return JSONResponse(status_code=503, content={"detail": "Database operation failed; please retry"})


app.include_router(api_router, prefix="/api/v1")
