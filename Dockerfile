FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m appuser
COPY app.py .
COPY coverage.py .
COPY templates ./templates
RUN mkdir -p /data && chown appuser:appuser /data
USER appuser
EXPOSE 8080
CMD ["gunicorn","--bind","0.0.0.0:8080","--workers","2","--threads","4","--timeout","60","app:app"]
