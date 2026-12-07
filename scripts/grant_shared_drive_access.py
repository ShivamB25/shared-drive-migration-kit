#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def access_token() -> str:
    try:
        result = subprocess.run(
            ["gcloud", "auth", "print-access-token"],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Could not obtain a Google Cloud access token; verify gcloud authentication.") from exc
    token = result.stdout.strip()
    if not token:
        raise RuntimeError("gcloud returned an empty Drive access token.")
    return token


def drive_api_request(token: str, url: str, method: str = "GET", body: dict | None = None) -> dict:
    encoded_body = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url,
        data=encoded_body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        with exc:
            detail = exc.read().decode(errors="replace")
        raise RuntimeError(f"Drive API {method} failed: HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Drive API {method} failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise RuntimeError(f"Drive API {method} timed out.") from exc

    try:
        return json.loads(payload.decode()) if payload else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Drive API {method} returned invalid JSON.") from exc


def get_shared_drive(token: str, drive_id: str) -> dict:
    encoded_id = urllib.parse.quote(drive_id, safe="")
    query = urllib.parse.urlencode({"fields": "id,name"})
    drive = drive_api_request(
        token,
        f"https://www.googleapis.com/drive/v3/drives/{encoded_id}?{query}",
    )
    if drive.get("id") != drive_id:
        raise RuntimeError(f"Drive API did not confirm shared drive ID {drive_id!r}.")
    return drive


def list_permissions(token: str, drive_id: str) -> list[dict]:
    encoded_id = urllib.parse.quote(drive_id, safe="")
    permissions = []
    page_token = None
    while True:
        params = {
            "supportsAllDrives": "true",
            "pageSize": "100",
            "fields": "nextPageToken,permissions(id,type,emailAddress,role,deleted)",
        }
        if page_token:
            params["pageToken"] = page_token
        url = (
            f"https://www.googleapis.com/drive/v3/files/{encoded_id}/permissions?"
            f"{urllib.parse.urlencode(params)}"
        )
        page = drive_api_request(token, url)
        permissions.extend(page.get("permissions", []))
        page_token = page.get("nextPageToken")
        if not page_token:
            return permissions


def create_permission(token: str, drive_id: str, email: str, member_type: str, role: str) -> dict:
    encoded_id = urllib.parse.quote(drive_id, safe="")
    query = urllib.parse.urlencode(
        {"supportsAllDrives": "true", "sendNotificationEmail": "false"}
    )
    url = f"https://www.googleapis.com/drive/v3/files/{encoded_id}/permissions?{query}"
    return drive_api_request(
        token,
        url,
        method="POST",
        body={"type": member_type, "role": role, "emailAddress": email},
    )


def find_permission(permissions: list[dict], email: str, member_type: str) -> dict | None:
    folded_email = email.casefold()
    folded_type = member_type.casefold()
    for permission in permissions:
        if permission.get("deleted") is True:
            continue
        if str(permission.get("type", "")).casefold() != folded_type:
            continue
        if str(permission.get("emailAddress", "")).casefold() == folded_email:
            return permission
    return None


def main() -> int:
    root_dir = Path(__file__).resolve().parents[1]
    load_env_file(root_dir / ".env")

    parser = argparse.ArgumentParser(description="Grant a Workspace group or service account access to a shared drive.")
    parser.add_argument("--shared-drive-id", default=os.environ.get("SHARED_DRIVE_ID", ""))
    parser.add_argument("--email", default=os.environ.get("GROUP_EMAIL", ""))
    parser.add_argument("--type", choices=["group", "user"], default="group")
    parser.add_argument(
        "--role",
        choices=["reader", "commenter", "writer", "fileOrganizer", "organizer"],
        default=os.environ.get("SHARED_DRIVE_ROLE", "fileOrganizer"),
        help="fileOrganizer maps to Content manager in shared drives.",
    )
    parser.add_argument("--apply", action="store_true", default=os.environ.get("APPLY", "0") == "1")
    args = parser.parse_args()

    if not args.shared_drive_id:
        raise SystemExit("SHARED_DRIVE_ID is required.")
    if not args.email:
        raise SystemExit("--email or GROUP_EMAIL is required.")

    print(f"shared drive: {args.shared_drive_id}")
    print(f"principal:    {args.email}")
    print(f"type:         {args.type}")
    print(f"role:         {args.role}")
    print(f"apply:        {int(args.apply)}")

    if not args.apply:
        print("dry run only. Re-run with --apply or APPLY=1 to create the Drive permission.")
        print("Use a Drive-scoped login for the intended Workspace operator.")
        return 0

    try:
        token = access_token()
        try:
            get_shared_drive(token, args.shared_drive_id)
        except RuntimeError as exc:
            raise RuntimeError(
                f"Could not verify target {args.shared_drive_id!r} as a Shared Drive. "
                f"No permission changes were made. {exc}"
            ) from exc
        existing = find_permission(
            list_permissions(token, args.shared_drive_id),
            args.email,
            args.type,
        )
        if existing is not None:
            actual_role = existing.get("role")
            if actual_role == args.role:
                print(f"permission already exists for {args.email} with role {args.role}; no changes made.")
                return 0
            raise RuntimeError(
                f"Existing permission for {args.email} has role {actual_role!r}; "
                f"requested role is {args.role!r}. No permission changes were made."
            )

        response = create_permission(token, args.shared_drive_id, args.email, args.type, args.role)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    permission_id = response.get("id")
    if permission_id:
        print(f"created Drive permission for {args.email} with role {args.role} (id: {permission_id}).")
    else:
        print(f"created Drive permission for {args.email} with role {args.role}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
