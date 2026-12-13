# syntax=docker/dockerfile:1
FROM python:3.14-alpine@sha256:fc403c2c50f4565c87acd31ec1c134cd3bbd7819a35f3018307515d7ed1f6c86 AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

FROM base AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

# Tesztkörnyezet: ugyanaz az alap és ugyanaz a lockfile, plusz a fejlesztői csomagok.
FROM build AS test
RUN uv sync --frozen
COPY tests ./tests
# A segédprogramok csak a lint miatt kellenek itt.
COPY tooling ./tooling
COPY samples ./samples
ENV PATH=/opt/venv/bin:$PATH

FROM base AS runtime
# A futó alkalmazás nem telepít csomagot; a pip csak támadási felület lenne.
RUN pip uninstall -y pip && rm -rf /root/.cache
COPY --from=build /opt/venv /opt/venv
ARG APP_VERSION=dev
ARG VCS_REF=unknown
ENV PATH=/opt/venv/bin:$PATH APP_VERSION=$APP_VERSION
LABEL org.opencontainers.image.title="meroor" \
      org.opencontainers.image.version=$APP_VERSION \
      org.opencontainers.image.revision=$VCS_REF
USER 10001:10001
EXPOSE 8000 9100
CMD ["python", "-m", "meroor.api"]
