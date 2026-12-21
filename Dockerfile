FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY policy ./policy
RUN useradd -m svc && mkdir -p data && chown svc data
USER svc
# Mount a volume at /srv/data so the audit database survives restarts.
VOLUME ["/srv/data"]
EXPOSE 8080
# One worker: SQLite is written from one process. Move to Postgres before scaling out.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
