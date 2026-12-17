FROM python:3.12-slim
WORKDIR /opt/nexora
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV NEXORA_DB=/data/nexora.db NEXORA_STORAGE=/storage NEXORA_BACKUPS=/backups NEXORA_MAX_UPLOAD_MB=256
VOLUME ["/data", "/storage", "/backups"]
EXPOSE 8000
CMD ["gunicorn", "--preload", "-w", "3", "--worker-class", "gthread", "--threads", "4", "--timeout", "600", "-b", "0.0.0.0:8000", "app:app"]
