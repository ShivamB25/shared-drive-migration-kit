#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# shellcheck disable=SC1091
source "$ROOT_DIR/scripts/env.sh"
load_env_file .env

BUNDLE_DIR="${MODAL_RCLONE_BUNDLE_DIR:-generated/modal-rclone-bundle}"
CREDS_VOLUME="${MODAL_CREDS_VOLUME_NAME:-sdmig-credentials}"
REPLACE="${MODAL_RCLONE_REPLACE:-0}"

if [[ "${BUNDLE_DIR%/}" != "modal-rclone-bundle" && "${BUNDLE_DIR%/}" != */modal-rclone-bundle ]]; then
  echo "the bundle directory must be named modal-rclone-bundle." >&2
  exit 1
fi
if [[ "$REPLACE" != "0" && "$REPLACE" != "1" ]]; then
  echo "MODAL_RCLONE_REPLACE must be 0 or 1." >&2
  exit 1
fi

if [[ ! -d "$BUNDLE_DIR" ]]; then
  echo "missing bundle directory: $BUNDLE_DIR" >&2
  echo "run: scripts/generate_modal_rclone_bundle.py" >&2
  exit 1
fi

for required in rclone.conf rclone.manifest.csv bundle.json; do
  if [[ ! -s "$BUNDLE_DIR/$required" ]]; then
    echo "missing or empty bundle file: $BUNDLE_DIR/$required" >&2
    echo "run: scripts/generate_modal_rclone_bundle.py" >&2
    exit 1
  fi
done

if ! find "$BUNDLE_DIR/service-accounts" -maxdepth 1 -name '*.json' -type f -print -quit 2>/dev/null | grep -q .; then
  echo "bundle has no service-account JSON files: $BUNDLE_DIR/service-accounts" >&2
  echo "run: scripts/generate_modal_rclone_bundle.py" >&2
  exit 1
fi

volumes="$(modal volume list)"
if ! grep -Fq "$CREDS_VOLUME" <<< "$volumes"; then
  modal volume create --version=2 "$CREDS_VOLUME"
fi

put_args=(volume put)
if [[ "$REPLACE" == "1" ]]; then
  put_args+=(--force)
fi
modal "${put_args[@]}" "$CREDS_VOLUME" "$BUNDLE_DIR" /

echo "uploaded $BUNDLE_DIR to Modal volume: $CREDS_VOLUME"
echo "expected worker mount path: /creds"
