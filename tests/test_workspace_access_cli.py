from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.parse


REPO_ROOT = Path(__file__).resolve().parents[1]
MEMBERSHIP_SCRIPT = REPO_ROOT / "scripts" / "add_service_accounts_to_group.sh"
DRIVE_SCRIPT = REPO_ROOT / "scripts" / "grant_shared_drive_access.py"
DRIVE_SPEC = importlib.util.spec_from_file_location("grant_shared_drive_access", DRIVE_SCRIPT)
assert DRIVE_SPEC is not None and DRIVE_SPEC.loader is not None
DRIVE_CLI = importlib.util.module_from_spec(DRIVE_SPEC)
DRIVE_SPEC.loader.exec_module(DRIVE_CLI)


class WorkspaceMembershipCliTests(unittest.TestCase):
    def run_membership(
        self,
        inventory: str,
        *,
        apply: str = "0",
        limit: str = "0",
        gcloud_body: str = "printf '{}\\n'\n",
    ) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        inventory_path = root / "inventory.csv"
        inventory_path.write_text(inventory, encoding="utf-8")
        log_path = root / "private logs" / "memberships.log"
        calls_path = root / "calls.txt"
        bin_path = root / "bin"
        bin_path.mkdir()
        fake_gcloud = bin_path / "gcloud"
        fake_gcloud.write_text(
            "#!/bin/bash\n"
            "set -eu\n"
            'printf \'%s\\n\' "$*" >> "$CALLS_PATH"\n'
            f"{gcloud_body}",
            encoding="utf-8",
        )
        fake_gcloud.chmod(0o700)

        env = os.environ.copy()
        env.update(
            {
                "APPLY": apply,
                "CALLS_PATH": str(calls_path),
                "GROUP_EMAIL": "workspace-group@example.test",
                "GROUP_ROLE": "MEMBER",
                "INVENTORY_FILE": str(inventory_path),
                "LIMIT": limit,
                "LOG_FILE": str(log_path),
                "PATH": f"{bin_path}{os.pathsep}{env['PATH']}",
            }
        )
        result = subprocess.run(
            ["/bin/bash", str(MEMBERSHIP_SCRIPT)],
            cwd=REPO_ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        return result, log_path, calls_path

    def test_manifest_preview_deduplicates_without_gcloud_or_log_writes(self) -> None:
        result, log_path, calls_path = self.run_membership(
            "remote,email,key_file\n"
            'rclone001,"sa+one@example.test",keys/one.json\n'
            "rclone002,SA+ONE@example.test,keys/duplicate.json\n"
            "rclone003,sa-two@example.test,keys/two.json\n"
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("would add sa+one@example.test", result.stdout)
        self.assertIn("would add sa-two@example.test", result.stdout)
        self.assertIn("processed: 2", result.stdout)
        self.assertIn("log:       not written (preview)", result.stdout)
        self.assertFalse(calls_path.exists())
        self.assertFalse(log_path.parent.exists())

    def test_bootstrap_inventory_limited_apply_calls_only_unique_rows(self) -> None:
        result, log_path, calls_path = self.run_membership(
            "index,account_id,email,key_file\n"
            '1,account-1,"first@example.test",keys/one.json\n'
            "2,account-duplicate,FIRST@example.test,keys/duplicate.json\n"
            "3,account-2,second@example.test,keys/two.json\n",
            apply="1",
            limit="1",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        calls = calls_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(calls), 1)
        self.assertIn("--member-email=first@example.test", calls[0])
        self.assertIn("processed: 1", result.stdout)
        self.assertIn("added:     1", result.stdout)
        self.assertTrue(log_path.is_file())
        self.assertEqual(stat.S_IMODE(log_path.stat().st_mode), 0o600)

    def test_membership_conflict_is_idempotent_but_other_errors_continue_and_fail(self) -> None:
        result, log_path, calls_path = self.run_membership(
            "remote,email,key_file\n"
            "one,already@example.test,keys/one.json\n"
            "two,denied@example.test,keys/two.json\n"
            "three,success@example.test,keys/three.json\n",
            apply="1",
            gcloud_body=(
                'for arg in "$@"; do\n'
                '  case "$arg" in\n'
                '    --member-email=already@example.test) echo "HTTP 409 Conflict" >&2; exit 1 ;;\n'
                '    --member-email=denied@example.test) echo "PERMISSION_DENIED" >&2; exit 1 ;;\n'
                "  esac\n"
                "done\n"
                "printf '{}\\n'\n"
            ),
        )

        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(calls_path.read_text(encoding="utf-8").splitlines()), 3)
        self.assertIn("processed: 3", result.stdout)
        self.assertIn("added:     1", result.stdout)
        self.assertIn("already:   1", result.stdout)
        self.assertIn("failed:    1", result.stdout)
        self.assertIn("failed: denied@example.test", result.stderr)
        self.assertNotIn("PERMISSION_DENIED", result.stderr)
        self.assertIn("HTTP 409 Conflict", log_path.read_text(encoding="utf-8"))
        self.assertIn("PERMISSION_DENIED", log_path.read_text(encoding="utf-8"))
        self.assertEqual(stat.S_IMODE(log_path.stat().st_mode), 0o600)

    def test_malformed_csv_and_limit_fail_before_any_cloud_or_log_action(self) -> None:
        invalid_inputs = (
            ("remote,email,key_file\nrow,,key.json\n", "0"),
            ('remote,email,key_file\nrow,"unterminated,key.json\n', "0"),
            ("remote,email,key_file\nrow,valid@example.test,key.json\n", "-1"),
        )
        for inventory, limit in invalid_inputs:
            with self.subTest(inventory=inventory, limit=limit):
                result, log_path, calls_path = self.run_membership(inventory, limit=limit)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(calls_path.exists())
                self.assertFalse(log_path.parent.exists())


class _JsonResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = json.dumps(payload).encode()

    def __enter__(self) -> _JsonResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


class DrivePermissionCliTests(unittest.TestCase):
    def run_cli(self, args: list[str], urlopen) -> tuple[int, str, str, mock.MagicMock]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
            mock.patch.object(DRIVE_CLI, "access_token", return_value="test-access-token") as token,
            mock.patch.object(DRIVE_CLI.urllib.request, "urlopen", side_effect=urlopen),
            mock.patch.object(sys, "argv", [str(DRIVE_SCRIPT), *args]),
        ):
            result = DRIVE_CLI.main()
        return result, stdout.getvalue(), stderr.getvalue(), token

    @staticmethod
    def apply_args() -> list[str]:
        return [
            "--shared-drive-id",
            "drive-123",
            "--email",
            "Group@Example.test",
            "--apply",
        ]

    def test_apply_rerun_paginates_and_noops_on_case_insensitive_exact_permission(self) -> None:
        requests = []

        def urlopen(request, **_):
            requests.append(request)
            parsed = urllib.parse.urlparse(request.full_url)
            if parsed.path.endswith("/drives/drive-123"):
                return _JsonResponse({"id": "drive-123", "name": "Migration"})
            query = urllib.parse.parse_qs(parsed.query)
            self.assertEqual(query["supportsAllDrives"], ["true"])
            self.assertIn("nextPageToken,permissions(", query["fields"][0])
            if "pageToken" not in query:
                return _JsonResponse({"permissions": [], "nextPageToken": "page-2"})
            self.assertEqual(query["pageToken"], ["page-2"])
            return _JsonResponse(
                {
                    "permissions": [
                        {
                            "id": "permission-1",
                            "type": "GROUP",
                            "emailAddress": "group@example.TEST",
                            "role": "fileOrganizer",
                        }
                    ]
                }
            )

        result, stdout, stderr, token = self.run_cli(self.apply_args(), urlopen)

        self.assertEqual(result, 0, stderr)
        self.assertEqual(len(requests), 3)
        self.assertTrue(all(request.get_method() == "GET" for request in requests))
        self.assertIn("no changes made", stdout)
        token.assert_called_once_with()

    def test_apply_role_mismatch_reports_roles_without_updating_permission(self) -> None:
        requests = []

        def urlopen(request, **_):
            requests.append(request)
            if request.full_url.split("?", 1)[0].endswith("/drives/drive-123"):
                return _JsonResponse({"id": "drive-123"})
            return _JsonResponse(
                {
                    "permissions": [
                        {
                            "type": "group",
                            "emailAddress": "group@example.test",
                            "role": "writer",
                        }
                    ]
                }
            )

        result, _, stderr, _ = self.run_cli(self.apply_args(), urlopen)

        self.assertEqual(result, 1)
        self.assertIn("writer", stderr)
        self.assertIn("fileOrganizer", stderr)
        self.assertIn("No permission changes were made", stderr)
        self.assertTrue(all(request.get_method() == "GET" for request in requests))

    def test_non_shared_drive_target_stops_before_permission_reads_or_writes(self) -> None:
        requests = []

        def urlopen(request, **_):
            requests.append(request)
            raise urllib.error.HTTPError(
                request.full_url,
                404,
                "Not found",
                None,
                io.BytesIO(b"No shared drive with this ID"),
            )

        result, _, stderr, _ = self.run_cli(self.apply_args(), urlopen)

        self.assertEqual(result, 1)
        self.assertEqual(len(requests), 1)
        self.assertIn("/drive/v3/drives/drive-123", requests[0].full_url)
        self.assertNotIn("/permissions", requests[0].full_url)
        self.assertIn("shared drive", stderr.casefold())
        self.assertIn("No permission changes were made", stderr)

    def test_dry_run_does_not_fetch_a_token_or_call_drive_api(self) -> None:
        stdout = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            mock.patch.object(DRIVE_CLI, "access_token") as token,
            mock.patch.object(DRIVE_CLI.urllib.request, "urlopen") as request,
            mock.patch.object(
                sys,
                "argv",
                [str(DRIVE_SCRIPT), "--shared-drive-id", "drive-123", "--email", "group@example.test"],
            ),
        ):
            result = DRIVE_CLI.main()

        self.assertEqual(result, 0)
        token.assert_not_called()
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
