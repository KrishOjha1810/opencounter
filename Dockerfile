# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HUB_DOWNLOAD_TIMEOUT=120
RUN apt-get update && apt-get install -y --no-install-recommends \
      libgl1 libglib2.0-0 libgomp1 fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
# the cache mount lets a retried build reuse what already downloaded
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --retries 10 --timeout 120 -r requirements.txt
COPY scripts/fetch_models.py scripts/fetch_models.py
RUN python scripts/fetch_models.py
COPY app app
COPY mocktally mocktally
COPY mockwa mockwa
COPY samples samples
COPY scripts scripts
ENV HF_HUB_OFFLINE=1 OC_DATA=/srv/var
EXPOSE 8080 9000
HEALTHCHECK --interval=10s --timeout=3s --start-period=60s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health')" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
