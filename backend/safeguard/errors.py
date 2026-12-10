"""Uniform error envelope (CONTRACT-NOTES section 11)."""
import logging
import math
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, InterfaceError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger('safeguard')

MESSAGES = {
    'BAD_REQUEST': 'Request tidak dapat dibaca.',
    'UNAUTHENTICATED': 'Login diperlukan atau sesi tidak berlaku.',
    'FORBIDDEN': 'Peran Anda tidak boleh melakukan operasi ini.',
    'NOT_FOUND': 'Data tidak ditemukan.',
    'VERSION_CONFLICT': 'Data berubah, muat ulang detail.',
    'INVALID_TRANSITION': 'Perubahan status penanganan tidak diizinkan.',
    'IDEMPOTENCY_CONFLICT': 'Kunci idempotensi sudah dipakai dengan isi berbeda.',
    'REVISION_CONFLICT': 'Revisi insiden bertentangan dengan data tersimpan.',
    'UNKNOWN_CAMERA': 'Kamera tidak terdaftar untuk gateway ini.',
    'INCIDENT_NOT_INGESTED': 'Insiden belum diterima backend.',
    'CREDENTIAL_REPLAY_EXPIRED': 'Kredensial tidak dapat ditampilkan ulang.',
    'CONFLICT': 'Data bertentangan dengan data yang sudah ada.',
    'PAYLOAD_TOO_LARGE': 'Ukuran data terlalu besar.',
    'UNSUPPORTED_MEDIA_TYPE': 'Tipe konten tidak didukung.',
    'VALIDATION_ERROR': 'Data tidak valid.',
    'RATE_LIMITED': 'Terlalu banyak request, coba lagi nanti.',
    'INTERNAL_ERROR': 'Terjadi kesalahan internal.',
    'DEPENDENCY_UNAVAILABLE': 'Layanan pendukung sedang tidak tersedia.',
    'PREVIEW_UNAVAILABLE': 'Preview kamera belum tersedia.',
    'PREVIEW_STALE': 'Preview kamera sudah basi.',
}


class ApiError(Exception):
    def __init__(self, status, code, message=None, details=None, retry_after=None):
        super().__init__(code)
        self.status, self.code = status, code
        self.message = message or MESSAGES.get(code, code)
        self.details = details or []
        self.retry_after = retry_after


def err(status, code, message=None, field=None, retry_after=None):
    return ApiError(status, code, message, [{'field': field, 'message': message or MESSAGES[code]}] if field else None,
                    retry_after)


def not_found():
    return ApiError(404, 'NOT_FOUND')


def validation(field, message):
    return ApiError(422, 'VALIDATION_ERROR', details=[{'field': field, 'message': message}])


def request_id(request: Request) -> str:
    rid = getattr(request.state, 'request_id', None)
    if rid is None:
        rid = request.state.request_id = str(uuid.uuid4())
    return rid


def error_response(request, status, code, message=None, details=None, retry_after=None):
    body = {'error': {'code': code, 'message': (message or MESSAGES.get(code, code))[:200],
                      'request_id': request_id(request), 'details': details or []}}
    headers = {}
    if retry_after is not None:
        headers['Retry-After'] = str(max(1, math.ceil(retry_after)))
    return JSONResponse(body, status_code=status, headers=headers)


def install(app: FastAPI):
    @app.exception_handler(ApiError)
    async def _api(request, exc: ApiError):
        return error_response(request, exc.status, exc.code, exc.message, exc.details, exc.retry_after)

    @app.exception_handler(RequestValidationError)
    async def _validation(request, exc: RequestValidationError):
        errors = exc.errors()
        if any(e.get('type') == 'json_invalid' for e in errors):
            return error_response(request, 400, 'BAD_REQUEST')
        details = [{'field': '.'.join(str(p) for p in e.get('loc', ())), 'message': str(e.get('msg', ''))[:200]}
                   for e in errors]
        return error_response(request, 422, 'VALIDATION_ERROR', details=details)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request, exc: StarletteHTTPException):
        code = {400: 'BAD_REQUEST', 401: 'UNAUTHENTICATED', 403: 'FORBIDDEN', 404: 'NOT_FOUND',
                413: 'PAYLOAD_TOO_LARGE', 415: 'UNSUPPORTED_MEDIA_TYPE'}.get(exc.status_code, 'BAD_REQUEST')
        return error_response(request, exc.status_code, code)

    @app.exception_handler(OperationalError)
    async def _db(request, exc):
        log.warning('database unavailable request_id=%s: %s', request_id(request), type(exc).__name__)
        return error_response(request, 503, 'DEPENDENCY_UNAVAILABLE', retry_after=5)

    @app.exception_handler(InterfaceError)
    async def _db2(request, exc):
        return error_response(request, 503, 'DEPENDENCY_UNAVAILABLE', retry_after=5)

    @app.exception_handler(Exception)
    async def _any(request, exc):
        log.exception('unhandled error request_id=%s', request_id(request))
        return error_response(request, 500, 'INTERNAL_ERROR')
