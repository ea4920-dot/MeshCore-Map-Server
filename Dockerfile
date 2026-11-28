FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && useradd -u 10001 -m appuser \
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
