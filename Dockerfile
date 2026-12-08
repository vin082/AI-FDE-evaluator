FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY fde_interview/ ./fde_interview/
COPY services/ ./services/

ARG SERVICE_APP=services.web_bff.app:app
ENV SERVICE_APP=${SERVICE_APP}
ENV PORT=8080

RUN useradd --create-home --shell /bin/bash appuser
USER appuser

EXPOSE 8080
CMD ["sh", "-c", "uvicorn ${SERVICE_APP} --host 0.0.0.0 --port ${PORT}"]
