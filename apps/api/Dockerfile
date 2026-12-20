FROM python:3.12.15-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704 AS dependencies
WORKDIR /app
ARG DEBIAN_MIRROR=https://deb.debian.org
RUN sed -i "s#http://deb.debian.org#$DEBIAN_MIRROR#g" /etc/apt/sources.list.d/debian.sources && \
    apt-get -o Acquire::Retries=2 update && apt-get install -y --no-install-recommends libreoffice-calc libreoffice-writer poppler-utils fonts-noto-cjk && rm -rf /var/lib/apt/lists/*
COPY apps/api/requirements.lock /app/requirements.lock
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --no-cache-dir --no-deps -r requirements.lock && pip check
FROM dependencies AS runtime
COPY apps/api/src /app/src
COPY VERSION /VERSION
COPY apps/api/alembic.ini /app/alembic.ini
COPY apps/api/migrations /app/migrations
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1
RUN chmod 644 /VERSION && chmod -R a+rX /app && useradd -r -u 10001 -m mucont && mkdir -p /data && chown mucont /data
USER mucont
CMD ["sh", "-ec", "alembic upgrade head && python -m mu_contract_api.scripts.bootstrap && exec uvicorn mu_contract_api.main:app --host 0.0.0.0 --port 8000 --no-access-log"]
