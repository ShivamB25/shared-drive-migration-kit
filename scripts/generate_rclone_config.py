#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def key_email(key_file: Path) -> str:
    try:
        with key_file.open() as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        raise SystemExit(f"cannot read service-account JSON: {key_file}") from None
    if not isinstance(data, dict) or data.get("type") != "service_account":
        raise SystemExit(f"not a service-account JSON key: {key_file}")
    email = data.get("client_email")
    if not isinstance(email, str) or "@" not in email or any(c.isspace() for c in email):
        raise SystemExit(f"invalid client_email in service-account JSON: {key_file}")
    if any(not isinstance(data.get(field), str) or not data[field].strip() for field in ("private_key_id", "private_key")):
        raise SystemExit(f"missing key material in service-account JSON: {key_file}")
    return email


def inventory_key_files(inventory_file: Path) -> list[Path]:
    with inventory_file.open(newline="") as handle:
        reader = csv.DictReader(handle)
        if "key_file" not in (reader.fieldnames or []):
            raise SystemExit(f"inventory has no key_file column: {inventory_file}")
        key_files = []
        for row in reader:
            if not row.get("key_file"):
                raise SystemExit(f"missing key_file in {inventory_file} at line {reader.line_num}")
            key_files.append(Path(row["key_file"]).expanduser())
        return key_files


def discover_key_files(keys_dir: Path) -> list[Path]:
    return sorted(keys_dir.expanduser().glob("*.json"))


def main() -> int:
    root_dir = Path(__file__).resolve().parents[1]
    load_env_file(root_dir / ".env")

    parser = argparse.ArgumentParser(description="Generate an rclone config for Google shared drive service-account remotes.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--inventory-file", type=Path, help="Read key paths from this CSV inventory.")
    source.add_argument("--keys-dir", type=Path, help="Use this directory instead of the default inventory.")
    parser.add_argument("--out", default=os.environ.get("RCLONE_CONFIG_OUT", "generated/rclone.conf"))
    parser.add_argument("--remote-prefix", default=os.environ.get("RCLONE_REMOTE_PREFIX", "gdrive-sa"))
    parser.add_argument("--shared-drive-id", default=os.environ.get("SHARED_DRIVE_ID", ""))
    parser.add_argument("--root-folder-id", default=os.environ.get("ROOT_FOLDER_ID", ""))
    args = parser.parse_args()

    if not args.shared_drive_id:
        raise SystemExit("SHARED_DRIVE_ID is required.")

    if args.keys_dir is not None:
        key_files = discover_key_files(args.keys_dir)
    else:
        inventory_file = (
            args.inventory_file or Path(os.environ.get("INVENTORY_FILE", "generated/service_accounts.csv"))
        ).expanduser()
        if inventory_file.is_file():
            key_files = inventory_key_files(inventory_file)
        elif args.inventory_file is not None:
            raise SystemExit(f"missing inventory file: {inventory_file}")
        else:
            key_files = discover_key_files(Path(os.environ.get("KEY_DIR", "secrets/service-accounts")))

    if not key_files:
        raise SystemExit("No service-account JSON keys found. Check --keys-dir or --inventory-file.")

    lines: list[str] = []
    manifest_rows: list[dict[str, str]] = []
    seen_accounts: set[str] = set()
    for number, key_file in enumerate(key_files, start=1):
        key_file = key_file.resolve()
        if not key_file.is_file():
            raise SystemExit(f"missing key file: {key_file}")
        if "\n" in str(key_file) or "\r" in str(key_file):
            raise SystemExit("service-account key paths must not contain line breaks.")
        remote = f"{args.remote_prefix}{number:03d}"
        email = key_email(key_file)
        identity = email.casefold()
        if identity in seen_accounts:
            raise SystemExit(f"more than one key for {email}; select one key per service account.")
        seen_accounts.add(identity)
        lines.extend(
            [
                f"[{remote}]",
                "type = drive",
                "scope = drive",
                f"service_account_file = {key_file}",
                f"team_drive = {args.shared_drive_id}",
            ]
        )
        if args.root_folder_id:
            lines.append(f"root_folder_id = {args.root_folder_id}")
        lines.append("")
        manifest_rows.append({"remote": remote, "email": email, "key_file": str(key_file)})

    os.umask(0o077)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines))
    out.chmod(0o600)

    manifest = out.with_suffix(".manifest.csv")
    with manifest.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["remote", "email", "key_file"])
        writer.writeheader()
        writer.writerows(manifest_rows)
    manifest.chmod(0o600)

    print(f"wrote rclone config: {out}")
    print(f"wrote manifest: {manifest}")
    print(f"remotes: {len(manifest_rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

