"""ASGI app. Run: uvicorn safeguard.main:app --host 0.0.0.0 --port 8000 --workers 1"""
import logging
import time
import uuid

from fastapi import FastAPI, Request

from . import errors
from .config import get_settings
from .routes_admin import router as admin_router
from .routes_api import router as api_router
from .routes_auth import router as auth_router
from .routes_edge import router as edge_router
from .routes_live import router as live_router
from .routes_control import router as control_router
from .routes_media import router as media_router

log = logging.getLogger('safeguard.access')


def create_app() -> FastAPI:
    get_settings()  # fail fast on missing configuration
    app = FastAPI(title='SafeGuard Backend', version='0.1.0', docs_url=None, redoc_url=None, openapi_url=None)
    errors.install(app)

    @app.middleware('http')
    async def request_context(request: Request, call_next):
        request.state.request_id = str(uuid.uuid4())
        started = time.monotonic()
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        log.info('request_id=%s %s %s %s %.1fms', request.state.request_id, request.method, request.url.path,
                 response.status_code, (time.monotonic() - started) * 1000)
        return response

    @app.get('/health/live')
    def liveness():
        return {'status': 'ok', 'api_version': 'v1'}

    app.include_router(auth_router)
    app.include_router(api_router)
    app.include_router(admin_router)
    app.include_router(edge_router)
    app.include_router(live_router)
    app.include_router(control_router)
    app.include_router(media_router)
    return app


app = create_app()
