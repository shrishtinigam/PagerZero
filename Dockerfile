FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001 /data
COPY fixtures/synthetic ./fixtures/synthetic
COPY pagerzero ./pagerzero
ENV PAGERZERO_DB=/data/pagerzero.sqlite3
USER 10001
EXPOSE 8000
CMD ["uvicorn", "pagerzero.api:app", "--host", "0.0.0.0", "--port", "8000"]
