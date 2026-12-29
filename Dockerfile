FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DJANGO_DEBUG=false
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY manage.py ./
COPY config ./config
COPY trips ./trips
# Compiled ahead, so a sleeping container starts faster.
RUN python -m compileall -q config trips && useradd --system app
USER app

EXPOSE 8080
# One process: forecasts are cached in its memory. Threads serve requests while others wait for the weather.
CMD ["gunicorn", "config.wsgi", "--bind=0.0.0.0:8080", "--workers=1", "--threads=8", "--no-control-socket", "--timeout=60", "--access-logfile=-"]
