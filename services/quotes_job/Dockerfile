# Build-Kontext ist das Repository-Hauptverzeichnis (libs/common wird mitgebaut).
FROM python:3.12-slim
ARG SUPERCRONIC_VERSION=v0.2.33
ARG TARGETARCH
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends curl util-linux ca-certificates \
 && curl -fsSL -o /usr/local/bin/supercronic \
    "https://github.com/aptible/supercronic/releases/download/${SUPERCRONIC_VERSION}/supercronic-linux-${TARGETARCH}" \
 && chmod +x /usr/local/bin/supercronic && rm -rf /var/lib/apt/lists/*
# TODO: SHA-Pruefsumme fuer supercronic pinnen
WORKDIR /app
COPY libs/common /src/libs/common
COPY services/quotes_job /src/services/quotes_job
RUN pip install --no-cache-dir /src/libs/common /src/services/quotes_job
COPY services/quotes_job/migrations /app/migrations
COPY services/quotes_job/crontab /app/crontab
COPY services/quotes_job/entrypoint.sh /app/entrypoint.sh
USER 10001
ENTRYPOINT ["/app/entrypoint.sh"]
