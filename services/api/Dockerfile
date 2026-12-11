# TradingWave API — FastAPI (build context: repository root)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
RUN useradd --create-home --uid 10001 app
COPY libs/wave-core /srv/libs/wave-core
COPY services/api /srv/services/api
RUN pip install /srv/libs/wave-core /srv/services/api
WORKDIR /srv/services/api
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["sh", "-c", "uvicorn tw_api.asgi:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
