FROM python:3.12-slim AS runtime
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001 /data
COPY pagerzero ./pagerzero
ENV PAGERZERO_DB=/data/pagerzero.sqlite3
ENV PYTHONDONTWRITEBYTECODE=1
USER 10001

FROM runtime AS test
USER root
COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY fixtures/synthetic ./fixtures/synthetic
COPY evaluation/fixtures.py ./evaluation/
COPY tests ./tests
COPY docs/telemetry.md ./docs/telemetry.md
COPY benchmark.py evaluate.py ./
COPY evaluation/rcaeval.py evaluation/rcaeval.json ./evaluation/
COPY evaluation/synthetic/ground_truth.json ./evaluation/synthetic/
USER 10001
ENV PAGERZERO_MODE=offline
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]

FROM runtime AS production
EXPOSE 8000
CMD ["uvicorn", "pagerzero.api:app", "--host", "0.0.0.0", "--port", "8000"]
