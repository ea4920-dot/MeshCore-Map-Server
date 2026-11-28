FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends build-essential gdal-bin libgdal-dev \
    && pip install --no-cache-dir -r requirements.txt \
    && useradd -u 10001 -m appuser \
    && apt-get purge -y --auto-remove build-essential libgdal-dev \
    && rm -rf /var/lib/apt/lists/*
COPY app.py .
COPY coverage.py .
COPY location_lab.py .
COPY repeater_planner.py .
COPY templates ./templates
RUN mkdir -p /data && chown appuser:appuser /data
USER appuser
EXPOSE 8080
CMD ["gunicorn","--bind","0.0.0.0:8080","--workers","2","--threads","4","--timeout","60","app:app"]
