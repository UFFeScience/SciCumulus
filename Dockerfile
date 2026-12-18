# syntax=docker/dockerfile:1
# SciCumulus: one image for the coordinator, the workers and local runs.
#   docker build -t scicumulus .
#   docker run --rm scicumulus --help

ARG PYTHON=3.14

# the web interface (scicumulus ui), built into src/scicumulus/web/static
FROM node:26-slim AS ui
WORKDIR /src/ui
COPY ui/package.json ui/package-lock.json ui/.npmrc ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund
COPY ui ./
RUN npm run build

FROM python:${PYTHON}-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/scicumulus
WORKDIR /src
# the dependencies first, so that a change in the code does not install them again
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra ui --no-install-project
COPY README.md LICENSE ./
COPY src ./src
COPY --from=ui /src/src/scicumulus/web/static ./src/scicumulus/web/static
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra ui --no-editable

FROM python:${PYTHON}-slim
# The examples' programs are Java jar files; set JAVA=false for an image without Java, and
# build FROM this image to add what your own workflows run.
ARG JAVA=true
RUN if [ "$JAVA" = true ]; then \
        apt-get update && apt-get install -y --no-install-recommends default-jre-headless \
        && rm -rf /var/lib/apt/lists/*; \
    fi \
    && useradd --uid 1000 --create-home scicumulus
COPY --from=build /opt/scicumulus /opt/scicumulus
ENV PATH=/opt/scicumulus/bin:$PATH PYTHONUNBUFFERED=1
USER scicumulus
WORKDIR /work
# 50051: coordinator (gRPC); 8000: scicumulus ui
EXPOSE 50051 8000
ENTRYPOINT ["scicumulus"]
CMD ["--help"]
