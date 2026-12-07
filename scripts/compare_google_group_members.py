#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path


EMAIL = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")
EXPORT_EMAIL_HEADERS = {"email", "email address", "e-mail", "e-mail address"}


def normalize_email(value: object, location: str) -> str:
    if not isinstance(value, str) or not EMAIL.fullmatch(value.strip()):
        raise ValueError(f"{location}: missing or invalid email address")
    return value.strip().casefold()


def csv_emails(path: Path, columns: set[str], *, members_export: bool = False) -> set[str]:
    emails: set[str] = set()
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        header = [name.strip().casefold() for name in next(reader, [])]
        if members_export and ("key_file" in header or {"group_email", "member_email"} <= set(header)):
            raise ValueError(f"{path}: this is a migration input, not a Google Groups members export")
        matches = [index for index, name in enumerate(header) if name in columns]
        if len(matches) != 1:
            hint = "; use --members-email-column for a different header" if members_export else ""
            raise ValueError(f"{path}: expected exactly one email column{hint}")
        index = matches[0]
        for row in reader:
            if not row or not any(row):
                continue
            location = f"{path}, line {reader.line_num}"
            if len(row) != len(header):
                raise ValueError(f"{location}: malformed CSV row")
            email = normalize_email(row[index], location)
            if not members_export and email in emails:
                raise ValueError(f"{location}: duplicate expected service account: {email}")
            emails.add(email)
    return emails


def key_emails(directory: Path) -> set[str]:
    emails = set()
    for path in sorted(directory.glob("*.json")):
        try:
            with path.open(encoding="utf-8") as handle:
                key = json.load(handle)
        except (UnicodeError, ValueError):
            raise ValueError(f"{path}: invalid service-account JSON") from None
        if not isinstance(key, dict) or key.get("type") != "service_account":
            raise ValueError(f"{path}: not a service-account JSON file")
        email = normalize_email(key.get("client_email"), str(path))
        if email in emails:
            raise ValueError(f"{path}: duplicate expected service account: {email}")
        emails.add(email)
    return emails


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare expected service accounts against a Google Groups members CSV, without network access."
    )
    expected_input = parser.add_mutually_exclusive_group(required=True)
    expected_input.add_argument("--inventory-file", type=Path, help="Bootstrap inventory or rclone manifest CSV.")
    expected_input.add_argument("--keys-dir", type=Path, help="Directory containing service-account JSON keys.")
    parser.add_argument("--members-csv", type=Path, required=True, help="CSV exported from the group's Members page.")
    parser.add_argument("--members-email-column", help="Exact email header for a different or localized export.")
    args = parser.parse_args()

    try:
        if args.inventory_file is not None:
            expected = csv_emails(args.inventory_file.expanduser(), {"email"})
        else:
            expected = key_emails(args.keys_dir.expanduser())
        if not expected:
            raise ValueError("the expected source contains no service-account emails")
        columns = (
            {args.members_email_column.strip().casefold()}
            if args.members_email_column is not None else EXPORT_EMAIL_HEADERS
        )
        members = csv_emails(args.members_csv.expanduser(), columns, members_export=True)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")

    missing = expected - members
    print(f"Expected service accounts: {len(expected)}")
    print(f"Present in the export: {len(expected) - len(missing)}")
    print(f"Missing from the export: {len(missing)}")
    print(f"Other member emails in the export: {len(members - expected)}")
    for email in sorted(missing):
        print(email)
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
