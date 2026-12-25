FROM python:3.12-slim@sha256:09f7da3bc104798d0afb40bc08d23ab2da20a76130cec1f2ef170848f5d85217

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app/backend

COPY backend/requirements.txt ./
RUN PIP_NO_CACHE_DIR=1 pip install --no-cache-dir -r requirements.txt \
    && python -c "import shutil; shutil.rmtree('/root/.cache/pip', ignore_errors=True)"

COPY backend/ ./

RUN mkdir -p /app/backend/logs /app/backend/db

EXPOSE 8000

CMD ["sh", "/app/backend/entrypoint.sh"]
