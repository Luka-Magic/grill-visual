#!/usr/bin/env bash
# テストを回す(uvx pytest)。子も中心もテストはこれで回す(フックが直接の実行を止める)。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
uvx pytest -q tests
