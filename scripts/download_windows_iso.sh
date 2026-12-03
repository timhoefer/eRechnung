#!/usr/bin/env bash
# Download fixed evaluation media; a partial/error response must never reach QEMU.
set -euo pipefail
iso_url=$1
iso_path=$2
iso_sha=$3

# Default curl retries omit connection resets (exit 56). --output lets curl
# discard a failed partial transfer before retrying instead of appending to it.
curl --fail --location --retry 3 --retry-all-errors --retry-max-time 900 \
  --connect-timeout 30 --max-time 900 --output "$iso_path" "$iso_url"
printf '%s  %s\n' "$iso_sha" "$iso_path" | sha256sum -c -
