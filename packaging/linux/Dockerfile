# syntax=docker/dockerfile:1
#
# Builds the standalone Linux packages of bootagents (the same three PyInstaller builds as on Windows, see bootagents.spec and
# the README section "Standalone exe") and tests them in a clean machine image before handing them out.
#
#     packaging\linux\build.ps1          (Windows, with Docker Desktop)      packaging/linux/build.sh   (Linux, macOS)
#         ->  dist-linux/bootagents-linux-x86_64.tar.gz
#
# PyInstaller builds for the system it runs on, it cannot cross-compile, so the Linux build has to run on Linux: this file is
# that Linux. The build image is Debian 12 (glibc 2.36): a binary runs on any Linux with an equal or newer glibc, so building on
# a older image makes the package run on more systems. Build for another CPU with `--platform linux/arm64`.
#
# Run from the project root:  docker build -f packaging/linux/Dockerfile --target out --output type=local,dest=dist-linux .
ARG PYTHON=3.13

# ---- 1. build: the three one-folder builds, packed into one archive (tar keeps the executable bit, which a copy out of a
#         container onto a Windows folder would lose)
FROM python:${PYTHON}-slim-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends binutils && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY pyproject.toml README.md AGENT_INTERFACES.md PROPERTIES.md SKILLS.md TOOLS.md EVALUATION.md bootagents.spec ./
COPY evals/README.md ./evals/README.md
COPY src ./src
RUN pip install --no-cache-dir ".[build]"
RUN pyinstaller bootagents.spec --noconfirm --distpath /out/dist --workpath /tmp/pyinstaller
RUN cd /out/dist && tar -czf "/out/bootagents-linux-$(uname -m).tar.gz" bootagents bootagents-web bootagents-sql

# ---- 2. smoke: unpack on a machine with no Python and run it (the build fails here if the package does not work)
FROM debian:bookworm-slim AS smoke
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=build /out/bootagents-linux-*.tar.gz /tmp/package.tar.gz
RUN mkdir /opt/bootagents && tar -xzf /tmp/package.tar.gz -C /opt/bootagents
COPY packaging/linux/smoke.sh /smoke.sh
RUN sed -i 's/\r$//' /smoke.sh \
 && (sh /smoke.sh /opt/bootagents > /smoke-test-passed.txt 2>&1 || { cat /smoke-test-passed.txt; exit 1; }) \
 && cat /smoke-test-passed.txt

# ---- 3. out: only the archive (and the log of the smoke test, which is also what makes this stage wait for it)
FROM scratch AS out
COPY --from=build /out/bootagents-linux-*.tar.gz /
COPY --from=smoke /smoke-test-passed.txt /
