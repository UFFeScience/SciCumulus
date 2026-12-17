# syntax=docker/dockerfile:1
# SciCumulus: one image for the coordinator, the workers and local runs.
#   docker build -t scicumulus .
#   docker run --rm scicumulus --help

ARG PYTHON=3.14

FROM python:${PYTHON}-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/scicumulus
WORKDIR /src
# the dependencies first, so that a change in the code does not install them again
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable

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
EXPOSE 50051
ENTRYPOINT ["scicumulus"]
CMD ["--help"]
