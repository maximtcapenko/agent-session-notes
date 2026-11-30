#!/usr/bin/env bash

set -euo pipefail

for path in "$@"; do
  case "$path" in
    *.md|docs/*|.github/workflows/*|chart/*|charts/*)
      ;;
    *)
      exec make test
      ;;
  esac
done

echo "Skipping tests: changes are limited to docs, Markdown, workflows, or charts."
