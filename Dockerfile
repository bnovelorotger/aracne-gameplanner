FROM node:24-bookworm-slim AS web
WORKDIR /web
RUN npm install -g pnpm@11.25.0
COPY apps/web/package.json apps/web/pnpm-lock.yaml apps/web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY apps/web/ ./
ENV NEXT_PUBLIC_ARACNE_CONTAINER=1 NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_NEXUS_DATA_MODE=grid-canonical-history NEXT_PUBLIC_API_URL=/api NEXUS_API_PROXY_TARGET=http://127.0.0.1:8871
RUN pnpm build && CI=true pnpm prune --prod && rm -rf .next-canonical-same-origin/cache

FROM python:3.12-slim-bookworm
WORKDIR /srv
COPY pyproject.toml ./
RUN python -c "import tomllib; print(*tomllib.load(open('pyproject.toml','rb'))['project']['dependencies'],sep='\n')" > /tmp/requirements.txt && pip install --no-cache-dir -r /tmp/requirements.txt
COPY scripts/fetch_release.py /srv/fetch_release.py
ARG SNAPSHOT_REVISION=review-v1
RUN --mount=type=secret,id=aracne-fetch python /srv/fetch_release.py
COPY apps/api/ apps/api/
COPY packages/ packages/
RUN pip install --no-cache-dir --no-deps . && useradd --create-home reviewer
COPY --from=web /usr/local/bin/node /usr/local/bin/node
COPY --from=web --chown=reviewer /web /srv/web
USER reviewer
ENV PYTHONPATH=/srv/apps/api:/srv/packages/data_core NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_NEXUS_DATA_MODE=grid-canonical-history NEXT_PUBLIC_API_URL=/api NEXUS_API_PROXY_TARGET=http://127.0.0.1:8871 \
    NEXUS_ENVIRONMENT=grid-canonical-history NEXUS_DATABASE_URL=sqlite:///:memory: OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
EXPOSE 10000
CMD ["python", "-m", "nexus_gateway.render"]
