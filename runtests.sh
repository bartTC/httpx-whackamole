#!/usr/bin/env bash

set -euxo pipefail

for python in 3.{11..15}; do
    uv run --isolated --python="$python" pytest "$@"
done
