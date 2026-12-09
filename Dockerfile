FROM python:3.12-slim
WORKDIR /app
COPY worker.py .
ENV PYTHONUNBUFFERED=1
ENV NOVA_DB_PATH=/data/nova.sqlite3
VOLUME ["/data"]
CMD ["python", "-u", "worker.py"]
