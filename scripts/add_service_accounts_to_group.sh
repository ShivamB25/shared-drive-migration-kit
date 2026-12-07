#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# shellcheck disable=SC1091
source "$ROOT_DIR/scripts/env.sh"
load_env_file .env

INVENTORY_FILE="${INVENTORY_FILE:-generated/service_accounts.csv}"
GROUP_EMAIL="${GROUP_EMAIL-}"
ROLE="${GROUP_ROLE-MEMBER}"
LOG_FILE="${LOG_FILE:-logs/add_service_accounts_to_group.log}"
LIMIT="${LIMIT-0}"
APPLY="${APPLY-0}"

if [[ -z "$GROUP_EMAIL" ]]; then
  echo "GROUP_EMAIL is required." >&2
  exit 1
fi

if [[ ! -f "$INVENTORY_FILE" ]]; then
  echo "missing inventory file: $INVENTORY_FILE" >&2
  exit 1
fi

case "$ROLE" in
  MEMBER|MANAGER|OWNER) ;;
  *)
    echo "GROUP_ROLE must be MEMBER, MANAGER, or OWNER." >&2
    exit 1
    ;;
esac

if [[ "$APPLY" != "0" && "$APPLY" != "1" ]]; then
  echo "APPLY must be 0 (preview) or 1 (apply)." >&2
  exit 1
fi

EMAILS_FILE="$(mktemp)"
TMP_ERR=""
cleanup() {
  rm -f "$EMAILS_FILE"
  if [[ -n "$TMP_ERR" ]]; then
    rm -f "$TMP_ERR"
  fi
}
trap cleanup EXIT

if ! python3 - "$INVENTORY_FILE" "$GROUP_EMAIL" "$LIMIT" > "$EMAILS_FILE" <<'PY'
import csv
import re
import sys
from pathlib import Path


EMAIL_RE = re.compile(
    r"^[^@\s,;<>\"']+@(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?$"
)


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(1)


inventory_path = Path(sys.argv[1])
group_email = sys.argv[2]
limit_text = sys.argv[3]
if not EMAIL_RE.fullmatch(group_email):
    fail("GROUP_EMAIL must be a valid email address.")
if not re.fullmatch(r"[0-9]+", limit_text):
    fail("LIMIT must be a non-negative integer (0 means all).")

emails = []
seen = set()
try:
    with inventory_path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle, strict=True)
        header = next(reader, None)
        if not header:
            fail(f"inventory file is empty or missing a header: {inventory_path}")
        email_columns = [
            index for index, column in enumerate(header) if column.strip().casefold() == "email"
        ]
        if len(email_columns) != 1:
            fail(f"inventory must have exactly one email column: {inventory_path}")
        email_index = email_columns[0]

        for row_number, row in enumerate(reader, start=2):
            if not row:
                continue
            if len(row) != len(header):
                fail(f"malformed inventory row {row_number}: expected {len(header)} columns, got {len(row)}.")
            email = row[email_index].strip()
            if not EMAIL_RE.fullmatch(email):
                fail(f"malformed or empty email in inventory row {row_number}.")
            folded_email = email.casefold()
            if folded_email not in seen:
                seen.add(folded_email)
                emails.append(email)
except (OSError, UnicodeError, csv.Error) as exc:
    fail(f"could not read inventory CSV {inventory_path}: {exc}")

if not emails:
    fail(f"inventory contains no service account emails: {inventory_path}")

limit = int(limit_text)
if limit:
    emails = emails[:limit]
for email in emails:
    print(email)
PY
then
  exit 1
fi

processed=0
added=0
already=0
failed=0

if [[ "$APPLY" != "1" ]]; then
  while IFS= read -r email; do
    [[ -z "$email" ]] && continue
    processed=$((processed + 1))
    echo "would add $email to $GROUP_EMAIL"
  done < "$EMAILS_FILE"

  echo "processed: $processed"
  echo "would add: $processed"
  echo "added:     0"
  echo "already:   0"
  echo "failed:    0"
  echo "log:       not written (preview)"
  exit 0
fi

umask 077
mkdir -p "$(dirname "$LOG_FILE")"
: > "$LOG_FILE"
chmod 600 "$LOG_FILE"
TMP_ERR="$(mktemp)"

while IFS= read -r email; do
  [[ -z "$email" ]] && continue
  processed=$((processed + 1))

  echo "adding $email to $GROUP_EMAIL"
  if gcloud identity groups memberships add \
    --group-email="$GROUP_EMAIL" \
    --member-email="$email" \
    --roles="$ROLE" \
    --format=json >>"$LOG_FILE" 2>"$TMP_ERR"; then
    if [[ -s "$TMP_ERR" ]]; then
      cat "$TMP_ERR" >> "$LOG_FILE"
    fi
    added=$((added + 1))
    continue
  fi

  if grep -qiE 'ALREADY_EXISTS|HTTP[^0-9]*409|HTTPError[^0-9]*409' "$TMP_ERR"; then
    echo "already member: $email"
    cat "$TMP_ERR" >> "$LOG_FILE"
    already=$((already + 1))
    continue
  fi

  echo "failed: $email" >&2
  cat "$TMP_ERR" >> "$LOG_FILE"
  failed=$((failed + 1))
done < "$EMAILS_FILE"

echo "processed: $processed"
echo "added:     $added"
echo "already:   $already"
echo "failed:    $failed"
echo "log:       $LOG_FILE"

if (( failed > 0 )); then
  exit 1
fi
