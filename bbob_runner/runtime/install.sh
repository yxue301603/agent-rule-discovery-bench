#!/bin/sh
# Install public dependencies into a NEW directory. Never accepts keys or dispatches a study.
set -eu
test "$#" = 1 || { echo 'Usage: sh bbob_runner/runtime/install.sh NEW_CACHE_DIR' >&2; exit 2; }
here=$(CDPATH='' cd "$(dirname "$0")" && pwd)
mkdir "$1"
cache=$(CDPATH='' cd "$1" && pwd)
mkdir "$cache/clients-linux" "$cache/policy-linux"
cp "$here/package.json" "$here/package-lock.json" "$cache/clients-linux/"
node_image=node:24.24.0-bookworm-slim
python_image=python:3.13.7-slim-bookworm
docker pull "$node_image"
docker pull "$python_image"
docker run --rm --pull=never --user "$(id -u):$(id -g)" --env HOME=/tmp \
    -v "$cache/clients-linux:/work" -w /work "$node_image" \
    npm ci --include=optional --ignore-scripts --no-fund --no-audit
docker run --rm --pull=never --user "$(id -u):$(id -g)" --env HOME=/tmp \
    -v "$cache/policy-linux:/work" -w /work "$python_image" \
    python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: \
    --target /work/deps numpy==2.5.5 scipy==1.16.3
