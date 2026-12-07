#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

APPLY="${APPLY:-0}"

# shellcheck disable=SC1091
source "$ROOT_DIR/scripts/env.sh"
load_env_file .env

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:-}"
SA_PREFIX="${SA_PREFIX:-drive-migrate}"
SA_COUNT="${SA_COUNT:-100}"
SA_START_INDEX="${SA_START_INDEX:-1}"
KEY_DIR="${KEY_DIR:-secrets/service-accounts}"
INVENTORY_FILE="${INVENTORY_FILE:-generated/service_accounts.csv}"

die() {
  echo "$*" >&2
  exit 1
}

need_command() {
  local name="$1"
  if ! command -v "$name" >/dev/null 2>&1; then
    die "missing required command: $name"
  fi
}

print_command() {
  printf '+ '
  printf '%q ' "$@"
  printf '\n'
}

run_command() {
  print_command "$@"
  "$@"
}

json_check() {
  python3 - "$@" <<'PY'
import json
import sys
from datetime import datetime, timezone


def load_json(path):
    try:
        with open(path, encoding="utf-8") as source:
            return json.load(source)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("could not read valid JSON") from exc


def load_local_key(path, project, email):
    value = load_json(path)
    if not isinstance(value, dict):
        raise ValueError("local key is not a JSON object")
    if (
        value.get("type") != "service_account"
        or value.get("project_id") != project
        or value.get("client_email") != email
        or not isinstance(value.get("private_key_id"), str)
        or not value["private_key_id"]
        or not isinstance(value.get("private_key"), str)
        or not value["private_key"]
    ):
        raise ValueError("local key is not valid for the configured project and account")
    return value


def load_accounts(path):
    accounts = load_json(path)
    if not isinstance(accounts, list):
        raise ValueError("service-account list was not a JSON array")
    for account in accounts:
        if (
            not isinstance(account, dict)
            or not isinstance(account.get("email"), str)
            or ("disabled" in account and type(account["disabled"]) is not bool)
        ):
            raise ValueError("service-account list has incomplete account status")
    return accounts


def load_user_keys(path):
    keys = load_json(path)
    if not isinstance(keys, list):
        raise ValueError("user-managed key list was not a JSON array")
    for key in keys:
        if (
            not isinstance(key, dict)
            or key.get("keyType") != "USER_MANAGED"
            or not isinstance(key.get("name"), str)
            or "/keys/" not in key["name"]
        ):
            raise ValueError("user-managed key list has an unexpected format")
    return keys


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


try:
    mode = sys.argv[1]
    if mode == "local":
        key = load_local_key(sys.argv[2], sys.argv[3], sys.argv[4])
        print(key["private_key_id"])
    elif mode == "accounts":
        load_accounts(sys.argv[2])
    elif mode == "account-state":
        accounts = load_accounts(sys.argv[2])
        matches = [account for account in accounts if account["email"] == sys.argv[3]]
        if len(matches) > 1:
            raise ValueError("service-account list contains duplicate account entries")
        if not matches:
            print("missing")
        else:
            print("disabled" if matches[0].get("disabled", False) else "enabled")
    elif mode == "keys":
        load_user_keys(sys.argv[2])
    elif mode == "has-keys":
        sys.exit(0 if load_user_keys(sys.argv[2]) else 1)
    elif mode == "match-key":
        project, email = sys.argv[4], sys.argv[5]
        local = load_local_key(sys.argv[2], project, email)
        keys = load_user_keys(sys.argv[3])
        key_name = (
            f"projects/{project}/serviceAccounts/{email}/keys/"
            f"{local['private_key_id']}"
        )
        matches = [key for key in keys if key["name"] == key_name]
        if not matches:
            print("not-registered")
            sys.exit(2)
        registered = matches[0]
        now = datetime.now(timezone.utc)
        valid_after = parse_time(registered.get("validAfterTime"))
        valid_before = parse_time(registered.get("validBeforeTime"))
        if (
            registered.get("disabled", False) is not False
            or valid_after is None
            or valid_before is None
            or valid_after > now
            or valid_before <= now
        ):
            raise ValueError(
                "local key is not an enabled, unexpired registered IAM key"
            )
    else:
        raise ValueError("unknown JSON validation operation")
except (IndexError, ValueError) as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(1)
PY
}

if [[ -z "$PROJECT_ID" ]]; then
  die "GOOGLE_CLOUD_PROJECT is required."
fi

case "$APPLY" in
  0|1) ;;
  *) die "APPLY must be 0 or 1." ;;
esac

if ! [[ "$SA_COUNT" =~ ^[0-9]+$ ]]; then
  die "SA_COUNT must be a positive integer."
fi
if ! [[ "$SA_START_INDEX" =~ ^[0-9]+$ ]]; then
  die "SA_START_INDEX must be a positive integer."
fi
SA_COUNT_NUM=$((10#$SA_COUNT))
SA_START_INDEX_NUM=$((10#$SA_START_INDEX))
if (( SA_COUNT_NUM < 1 )); then
  die "SA_COUNT must be a positive integer."
fi
if (( SA_START_INDEX_NUM < 1 )); then
  die "SA_START_INDEX must be a positive integer."
fi

if ! [[ "$SA_PREFIX" =~ ^[a-z][a-z0-9-]*[a-z0-9]$ ]]; then
  die "SA_PREFIX must start with a lowercase letter and contain only lowercase letters, digits, and hyphens."
fi

if [[ -L "$KEY_DIR" || ( -e "$KEY_DIR" && ! -d "$KEY_DIR" ) ]]; then
  die "KEY_DIR must be a directory and must not be a symlink: $KEY_DIR"
fi
inventory_dir="$(dirname "$INVENTORY_FILE")"
if [[ -L "$INVENTORY_FILE" || -d "$INVENTORY_FILE" ]]; then
  die "INVENTORY_FILE must be a regular output path, not a symlink or directory: $INVENTORY_FILE"
fi
if [[ -e "$inventory_dir" && ! -d "$inventory_dir" ]]; then
  die "inventory parent is not a directory: $inventory_dir"
fi

last_index=$((SA_START_INDEX_NUM + SA_COUNT_NUM - 1))
for index in $(seq "$SA_START_INDEX_NUM" "$last_index"); do
  suffix="$(printf '%03d' "$index")"
  account_id="${SA_PREFIX}-${suffix}"
  if (( ${#account_id} > 30 )); then
    die "service account id '$account_id' is longer than the 30 character limit."
  fi

  email="${account_id}@${PROJECT_ID}.iam.gserviceaccount.com"
  key_file="${KEY_DIR}/${account_id}.json"
  if [[ -L "$key_file" ]]; then
    die "refusing to use a symlink as a service-account key: $key_file"
  fi
  if [[ -e "$key_file" ]]; then
    if [[ ! -f "$key_file" ]]; then
      die "service-account key path is not a regular file: $key_file"
    fi
    if ! json_check local "$key_file" "$PROJECT_ID" "$email" >/dev/null; then
      die "invalid local service-account JSON for $email: $key_file"
    fi
  fi
done

echo "project: $PROJECT_ID"
echo "service accounts: $SA_COUNT_NUM starting at $SA_START_INDEX_NUM"
echo "apply mode: $APPLY"

if [[ "$APPLY" != "1" ]]; then
  for api in serviceusage.googleapis.com iam.googleapis.com cloudresourcemanager.googleapis.com drive.googleapis.com; do
    print_command gcloud services enable "$api" --project "$PROJECT_ID"
  done
  print_command gcloud iam service-accounts list --project "$PROJECT_ID" --format=json
  for index in $(seq "$SA_START_INDEX_NUM" "$last_index"); do
    suffix="$(printf '%03d' "$index")"
    account_id="${SA_PREFIX}-${suffix}"
    email="${account_id}@${PROJECT_ID}.iam.gserviceaccount.com"
    key_file="${KEY_DIR}/${account_id}.json"
    print_command gcloud iam service-accounts create "$account_id" \
      --project "$PROJECT_ID" \
      --display-name "Shared drive migration ${suffix}"
    print_command gcloud iam service-accounts keys list \
      --iam-account "$email" \
      --managed-by=user \
      --project "$PROJECT_ID" \
      --format=json
    if [[ ! -e "$key_file" ]]; then
      print_command gcloud iam service-accounts keys create "$key_file" \
        --iam-account "$email" \
        --project "$PROJECT_ID"
    fi
  done
  echo "dry run complete. No gcloud calls or files were changed. Re-run with APPLY=1 to apply."
  exit 0
fi

need_command gcloud
need_command python3

work_dir="$(mktemp -d)"
tmp_inventory=""
pending_key_dir=""
cleanup() {
  [[ -z "$tmp_inventory" ]] || rm -f "$tmp_inventory"
  [[ -z "$pending_key_dir" ]] || rm -rf "$pending_key_dir"
  [[ -z "$work_dir" ]] || rm -rf "$work_dir"
}
preserve_pending_key() {
  local saved_dir="$pending_key_dir"
  pending_key_dir=""
  echo "private key retained for secure recovery at: $saved_dir/key.json (do not share it)." >&2
}
trap cleanup EXIT
accounts_json="$work_dir/accounts.json"
keys_json="$work_dir/keys.json"

fetch_accounts() {
  local output="$work_dir/accounts.pending"
  print_command gcloud iam service-accounts list --project "$PROJECT_ID" --format=json
  if ! gcloud iam service-accounts list \
    --project "$PROJECT_ID" \
    --format=json \
    > "$output" 2> "$work_dir/gcloud.err"; then
    cat "$work_dir/gcloud.err" >&2
    echo "could not list service accounts in project $PROJECT_ID." >&2
    rm -f "$output"
    return 1
  fi
  if ! json_check accounts "$output" >/dev/null 2> "$work_dir/json.err"; then
    cat "$work_dir/json.err" >&2
    echo "gcloud returned an invalid project-scoped service-account list." >&2
    rm -f "$output"
    return 1
  fi
  mv "$output" "$accounts_json"
}

account_state() {
  json_check account-state "$accounts_json" "$1"
}

is_transient_create_error() {
  grep -Eiq 'RESOURCE_EXHAUSTED|QUOTA[_ ]EXCEEDED|quota exceeded|rate.?limit|(^|[^0-9])429([^0-9]|$)|UNAVAILABLE|temporarily unavailable|(^|[^0-9])50[03]([^0-9]|$)' "$1"
}

create_account() {
  local account_id="$1"
  local suffix="$2"
  local email="$3"
  local attempt state
  for attempt in 1 2 3; do
    print_command gcloud iam service-accounts create "$account_id" \
      --project "$PROJECT_ID" \
      --display-name "Shared drive migration ${suffix}"
    if gcloud iam service-accounts create "$account_id" \
      --project "$PROJECT_ID" \
      --display-name "Shared drive migration ${suffix}" \
      >/dev/null 2> "$work_dir/create.err"; then
      echo "created service account: $email"
      return 0
    fi

    cat "$work_dir/create.err" >&2
    if ! fetch_accounts; then
      return 1
    fi
    if ! state="$(account_state "$email")"; then
      echo "could not determine service-account status for $email." >&2
      return 1
    fi
    case "$state" in
      enabled)
        echo "service account is present after create response: $email"
        return 0
        ;;
      disabled)
        echo "service account is disabled: $email" >&2
        return 1
        ;;
      missing) ;;
      *)
        echo "unknown service-account status for $email." >&2
        return 1
        ;;
    esac

    if (( attempt == 3 )) || ! is_transient_create_error "$work_dir/create.err"; then
      echo "failed to create service account $email; only recognized transient errors are retried." >&2
      return 1
    fi
    echo "transient service-account create error; retrying in $((attempt * 5))s ($attempt/3)" >&2
    sleep "$((attempt * 5))"
  done
  return 1
}

is_account_propagation_error() {
  grep -Eiq 'NOT_FOUND|(^|[^0-9])404([^0-9]|$)|service account .* (not found|does not exist)|not yet propagated' "$1"
}

fetch_user_keys() {
  local email="$1"
  local allow_propagation="$2"
  local attempt output
  for attempt in 1 2 3; do
    output="$work_dir/keys.pending"
    print_command gcloud iam service-accounts keys list \
      --iam-account "$email" \
      --managed-by=user \
      --project "$PROJECT_ID" \
      --format=json
    if gcloud iam service-accounts keys list \
      --iam-account "$email" \
      --managed-by=user \
      --project "$PROJECT_ID" \
      --format=json \
      > "$output" 2> "$work_dir/gcloud.err"; then
      if ! json_check keys "$output" >/dev/null 2> "$work_dir/json.err"; then
        cat "$work_dir/json.err" >&2
        echo "gcloud returned an invalid user-managed key list for $email." >&2
        rm -f "$output"
        return 1
      fi
      mv "$output" "$keys_json"
      return 0
    fi

    if [[ "$allow_propagation" == "1" ]] \
      && (( attempt < 3 )) \
      && is_account_propagation_error "$work_dir/gcloud.err"; then
      echo "service account $email is not visible to IAM yet; retrying key list in 3s ($attempt/3)" >&2
      sleep 3
      continue
    fi
    cat "$work_dir/gcloud.err" >&2
    echo "could not list user-managed IAM keys for $email." >&2
    rm -f "$output"
    return 1
  done
  return 1
}

run_command gcloud services enable serviceusage.googleapis.com --project "$PROJECT_ID"
run_command gcloud services enable iam.googleapis.com --project "$PROJECT_ID"
run_command gcloud services enable cloudresourcemanager.googleapis.com --project "$PROJECT_ID"
run_command gcloud services enable drive.googleapis.com --project "$PROJECT_ID"

if ! fetch_accounts; then
  die "refusing to distinguish missing service accounts without a successful project-scoped list."
fi

mkdir -p "$KEY_DIR" "$inventory_dir"
chmod 700 "$KEY_DIR"
tmp_inventory="$(mktemp "$inventory_dir/.service_accounts.XXXXXX")"
printf '%s\n' 'index,account_id,email,key_file' > "$tmp_inventory"

for index in $(seq "$SA_START_INDEX_NUM" "$last_index"); do
  suffix="$(printf '%03d' "$index")"
  account_id="${SA_PREFIX}-${suffix}"
  email="${account_id}@${PROJECT_ID}.iam.gserviceaccount.com"
  key_file="${KEY_DIR}/${account_id}.json"

  if ! state="$(account_state "$email")"; then
    die "could not determine service-account status for $email."
  fi
  account_is_new=0
  case "$state" in
    enabled)
      echo "service account exists: $email"
      ;;
    disabled)
      die "service account is disabled: $email"
      ;;
    missing)
      if [[ -e "$key_file" ]]; then
        die "local key exists but the service account is absent from project $PROJECT_ID: $key_file"
      fi
      if ! create_account "$account_id" "$suffix" "$email"; then
        die "failed to create service account $email."
      fi
      account_is_new=1
      ;;
    *)
      die "unknown service-account status for $email."
      ;;
  esac

  if ! fetch_user_keys "$email" "$account_is_new"; then
    die "cannot safely inspect IAM keys for $email; no private key was created."
  fi

  if [[ -e "$key_file" ]]; then
    if ! json_check match-key "$key_file" "$keys_json" "$PROJECT_ID" "$email" \
      >/dev/null 2> "$work_dir/json.err"; then
      cat "$work_dir/json.err" >&2
      die "local key does not match an enabled, unexpired registered IAM key for $email: $key_file"
    fi
    chmod 600 "$key_file"
    echo "verified local key: $key_file"
  else
    if json_check has-keys "$keys_json"; then
      die "local key is missing for $email, but IAM already has user-managed keys. Restore the matching JSON from a secure backup or perform an explicit key rotation; refusing to create a duplicate."
    fi

    pending_key_dir="$(mktemp -d "$KEY_DIR/.${account_id}.XXXXXX")"
    local_key_file="$pending_key_dir/key.json"
    print_command gcloud iam service-accounts keys create "$local_key_file" \
      --iam-account "$email" \
      --project "$PROJECT_ID"
    if ! gcloud iam service-accounts keys create "$local_key_file" \
      --iam-account "$email" \
      --project "$PROJECT_ID" \
      >/dev/null 2> "$work_dir/create-key.err"; then
      cat "$work_dir/create-key.err" >&2
      if [[ -f "$local_key_file" ]] \
        && json_check local "$local_key_file" "$PROJECT_ID" "$email" >/dev/null 2>&1 \
        && chmod 600 "$local_key_file"; then
        preserve_pending_key
        die "gcloud reported key-creation failure for $email but produced valid private JSON; inspect IAM and recover from the retained file before any explicit rotation: $local_key_file"
      fi
      die "key creation failed for $email and was not retried; inspect IAM before any explicit rotation."
    fi
    if [[ ! -f "$local_key_file" ]] || ! json_check local "$local_key_file" "$PROJECT_ID" "$email" \
      >/dev/null 2> "$work_dir/json.err"; then
      cat "$work_dir/json.err" >&2 2>/dev/null || true
      die "gcloud did not produce valid service-account JSON for $email; inspect IAM before any explicit rotation."
    fi
    chmod 600 "$local_key_file"

    local_key_id="$(json_check local "$local_key_file" "$PROJECT_ID" "$email")"
    registered=0
    for attempt in 1 2 3; do
      if ! fetch_user_keys "$email" "$account_is_new"; then
        preserve_pending_key
        die "key was created for $email but IAM registration could not be verified; inspect IAM and recover or explicitly rotate before rerunning."
      fi
      if json_check match-key "$local_key_file" "$keys_json" "$PROJECT_ID" "$email" \
        >/dev/null 2> "$work_dir/json.err"; then
        registered=1
        break
      else
        match_status=$?
      fi
      if [[ "$match_status" != "2" ]]; then
        cat "$work_dir/json.err" >&2 2>/dev/null || true
        preserve_pending_key
        die "created key is not enabled and unexpired in IAM for $email; inspect IAM before any explicit rotation."
      fi
      if (( attempt < 3 )); then
        echo "created key $local_key_id is not visible in IAM yet; retrying key list in 3s ($attempt/3)" >&2
        sleep 3
      fi
    done
    if [[ "$registered" != "1" ]]; then
      preserve_pending_key
      die "created key for $email did not become visible in IAM; inspect IAM and explicitly recover or rotate before rerunning."
    fi

    if [[ -e "$key_file" || -L "$key_file" ]]; then
      preserve_pending_key
      die "refusing to overwrite a key file that appeared during creation; recover the new key from: $local_key_file"
    fi
    chmod 600 "$local_key_file"
    if ! ln "$local_key_file" "$key_file"; then
      preserve_pending_key
      die "could not publish the new key without overwriting an existing file; recover it from the retained path above."
    fi
    rm -f "$local_key_file"
    rmdir "$pending_key_dir"
    pending_key_dir=""
    echo "created private key: $key_file"
  fi

  python3 - "$tmp_inventory" "$index" "$account_id" "$email" "$key_file" <<'PY'
import csv
import sys

with open(sys.argv[1], "a", newline="", encoding="utf-8") as inventory:
    csv.writer(inventory, lineterminator="\n").writerow(sys.argv[2:])
PY
done

mv -f "$tmp_inventory" "$INVENTORY_FILE"
tmp_inventory=""
echo "wrote inventory: $INVENTORY_FILE"
