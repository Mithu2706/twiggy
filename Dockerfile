FROM python:3.11-slim

# Production by default: the app refuses to start until TOKEN_SECRET is set to a real value.
# Anything below can be overridden by the host's environment variables.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production \
    DB_PATH=/data/twiggy.db \
    DATASET_DIR=/srv/dataset

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copies the app and, if you made one next to this file before building, a dataset/ folder
# holding restaurants.json and dishes.json (git ignores it; .dockerignore keeps .env and *.db out).
COPY . .

# Mount a persistent volume here, or the database starts empty again on every deploy.
RUN mkdir -p /data

EXPOSE 8000

# $PORT is set by Render, Railway and similar hosts; 8000 otherwise.
# --proxy-headers makes the client address (used for rate limits) the real one behind the host's proxy.
CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'
