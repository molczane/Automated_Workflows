ARG PYTHON_BASE=python:3.12.16-slim-bookworm@sha256:1475c4f5b6bcb7d35e57661d6f5d7429ec4041275633c15f2b49350ac898276d
FROM ${PYTHON_BASE} AS runtime-base
ADD --checksum=sha256:cae5ded666d8573dd33060bc66fbac21eea8b101a6b56e2af8bd590fcfa65d79 https://snapshot.debian.org/file/8970d5d8442de89fdf973b9c214299790b6726bb /tmp/libexpat1.deb
RUN dpkg -i /tmp/libexpat1.deb && rm /tmp/libexpat1.deb

FROM runtime-base AS build
WORKDIR /build
RUN python -m venv /opt/eo
COPY container/requirements-linux-amd64.txt .
RUN /opt/eo/bin/python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements-linux-amd64.txt
COPY README.md pyproject.toml ./
COPY eo_processing/ eo_processing/
RUN /opt/eo/bin/python -m pip install --no-cache-dir --no-deps --no-build-isolation . && /opt/eo/bin/python -m pip check

FROM runtime-base
LABEL org.opencontainers.image.version="1.4.0"
COPY --from=build /opt/eo /opt/eo
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=/tmp/eo-matplotlib PROJ_NETWORK=OFF
WORKDIR /app
USER 65532:65532
ENTRYPOINT ["/opt/eo/bin/python", "-m", "eo_processing"]
CMD ["--help"]
