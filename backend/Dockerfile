# Local / container runtime for the WarmthGrid API (uvicorn).
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt "uvicorn[standard]==0.58.0"
COPY app ./app
RUN useradd --uid 10001 --create-home wg && mkdir -p /srv/.data && chown wg /srv/.data
USER wg
ENV WG_ENV=local WG_STATE_FILE=/srv/.data/state.json
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8787/health',timeout=2).status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8787"]
