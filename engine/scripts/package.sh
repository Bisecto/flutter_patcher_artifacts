#!/usr/bin/env bash
source "$(dirname -- "$0")/common.sh"
[[ $# == 2 ]] || die 'usage: package.sh <identity.json> <release-directory>'
assert_clean_builder
python3 "$BUILDER_REPO/engine/scripts/artifacts.py" package \
  --build-dir "$ENGINE_SRC/out" --identity "$1" --out "$2"
