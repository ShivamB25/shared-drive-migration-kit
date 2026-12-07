#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# shellcheck disable=SC1091
source "$ROOT_DIR/scripts/env.sh"
load_env_file .env

need_command() {
  local name="$1"
  if ! command -v "$name" >/dev/null 2>&1; then
    echo "missing required command: $name" >&2
    exit 1
  fi
}

need_command gcloud
need_command rclone
need_command jq
need_command python3

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:-}"
if [[ -z "$PROJECT_ID" ]]; then
  echo "GOOGLE_CLOUD_PROJECT is required." >&2
  exit 1
fi

if [[ -z "${SHARED_DRIVE_ID:-}" ]]; then
  echo "SHARED_DRIVE_ID is not set. Fill it in .env before generating rclone config." >&2
  exit 1
fi

active_account="${CLOUDSDK_CORE_ACCOUNT:-}"
if [[ -z "$active_account" ]]; then
  active_account="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null || true)"
fi
if [[ -z "$active_account" ]]; then
  echo "gcloud has no active account. Run: gcloud auth login" >&2
  exit 1
fi

project_from_gcloud="$(gcloud projects describe "$PROJECT_ID" \
  --project "$PROJECT_ID" \
  --format='value(projectId)' \
  2>/dev/null || true)"
if [[ "$project_from_gcloud" != "$PROJECT_ID" ]]; then
  echo "gcloud could not confirm configured project '$PROJECT_ID'; check project access and GOOGLE_CLOUD_PROJECT." >&2
  exit 1
fi

echo "gcloud account: $active_account"
echo "gcloud project: $PROJECT_ID"
echo "shared drive:   $SHARED_DRIVE_ID"
echo "rclone:         $(rclone version | head -n 1)"
echo "preflight ok"
