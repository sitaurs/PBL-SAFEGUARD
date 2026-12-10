FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app/backend
COPY requirements/backend.txt /tmp/requirements-all.txt
RUN sed '/^# tests \/ local PostgreSQL/,$d' /tmp/requirements-all.txt > /tmp/requirements-runtime.txt \
    && python -m pip install --no-cache-dir -r /tmp/requirements-runtime.txt \
    && groupadd --gid 10001 safeguard \
    && useradd --uid 10001 --gid safeguard --no-create-home --shell /usr/sbin/nologin safeguard
COPY backend/ /app/backend/
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "safeguard.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]
