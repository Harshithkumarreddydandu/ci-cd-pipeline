FROM python:3.12-alpine@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89 AS runtime
ARG SERVICE_NAME=gateway
ARG APP_VERSION=dev
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SERVICE_NAME=${SERVICE_NAME} APP_VERSION=${APP_VERSION}
WORKDIR /srv
COPY requirements.txt .
RUN apk upgrade --no-cache && pip install --no-cache-dir -r requirements.txt && python -m pip uninstall -y pip setuptools && addgroup -g 10001 app && adduser -D -H -u 10001 -G app app
COPY --chown=10001:10001 app ./app
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8080/healthz', timeout=2)"]
CMD ["python", "-m", "app.server"]
