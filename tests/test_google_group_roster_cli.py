from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "compare_google_group_members.py"
FIRST = "one@fixture-project.iam.gserviceaccount.com"
SECOND = "two@fixture-project.iam.gserviceaccount.com"


class GroupRosterCliTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inventory = self.root / "rclone.manifest.csv"
        self.roster = self.root / "members.csv"

    def write_csv(self, path: Path, *rows: tuple[str, ...]) -> None:
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            csv.writer(handle).writerows(rows)

    def compare(self, *options: str | Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--members-csv", str(self.roster), *map(str, options)],
            capture_output=True, text=True, timeout=10,
        )

    def test_manifest_and_export_match_case_insensitively_and_deduplicate(self) -> None:
        self.write_csv(self.inventory, ("remote", "email", "key_file"), ("gdrive001", FIRST, "a,1.json"),
                       ("gdrive002", SECOND, "a2.json"))
        self.write_csv(self.roster, ("Name", "Email Address", "Role"), ("Service, One", f" {FIRST.upper()} ", "MEMBER"),
                       ("Duplicate", FIRST, "MEMBER"), ("Service Two", SECOND, "MEMBER"),
                       ("Owner", "owner@example.org", "OWNER"))
        result = self.compare("--inventory-file", self.inventory)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Present in the export: 2", result.stdout)
        self.assertIn("Other member emails in the export: 1", result.stdout)
        self.assertNotIn("owner@example.org", result.stdout)

    def test_key_directory_reports_exact_missing_email_with_localized_header(self) -> None:
        keys = self.root / "keys"
        keys.mkdir()
        for position, email in enumerate((FIRST, SECOND)):
            (keys / f"{position}.json").write_text(json.dumps({
                "type": "service_account", "client_email": email, "private_key": "synthetic-never-print",
            }))
        self.write_csv(self.roster, ("Nom", "Adresse e-mail"), ("Fixture", FIRST))
        result = self.compare("--keys-dir", keys, "--members-email-column", "Adresse e-mail")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Missing from the export: 1", result.stdout)
        self.assertEqual(result.stdout.splitlines()[-1], SECOND)
        self.assertNotIn("synthetic-never-print", result.stdout + result.stderr)

    def test_rejects_input_artifacts_and_rows_without_member_emails(self) -> None:
        self.write_csv(self.inventory, ("index", "account_id", "email", "key_file"), ("1", "one", FIRST, "one.json"))
        for rows, expected_error in [
            ([("group_email", "member_email", "role"), ("group@example.org", FIRST, "MEMBER")], "not a Google Groups"),
            ([("Name", "Email"), ("Hidden email", "")], "missing or invalid email"),
            ([("Email", "Email Address"), (FIRST, FIRST)], "exactly one email column"),
            ([("Name", "Email"), (FIRST,)], "malformed CSV row"),
        ]:
            with self.subTest(rows=rows):
                self.write_csv(self.roster, *rows)
                result = self.compare("--inventory-file", self.inventory)
                self.assertEqual(result.returncode, 2)
                self.assertIn(expected_error, result.stderr)
                self.assertEqual(result.stdout, "")

    def test_header_only_roster_lists_every_expected_email_as_missing(self) -> None:
        self.write_csv(self.inventory, ("email",), (FIRST,))
        self.write_csv(self.roster, ("Email",))
        result = self.compare("--inventory-file", self.inventory)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Present in the export: 0", result.stdout)
        self.assertEqual(result.stdout.splitlines()[-1], FIRST)

    def test_duplicate_expected_inventory_rows_do_not_report_success(self) -> None:
        self.write_csv(self.inventory, ("email",), (FIRST,), (FIRST.upper(),))
        self.write_csv(self.roster, ("Email",), (FIRST,))
        result = self.compare("--inventory-file", self.inventory)
        self.assertEqual(result.returncode, 2)
        self.assertIn("line 3: duplicate expected service account", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_duplicate_expected_keys_do_not_report_success(self) -> None:
        keys = self.root / "keys"
        keys.mkdir()
        for name, email in (("a-first.json", FIRST), ("b-duplicate.json", FIRST.upper())):
            (keys / name).write_text(json.dumps({"type": "service_account", "client_email": email}))
        self.write_csv(self.roster, ("Email",), (FIRST,))
        result = self.compare("--keys-dir", keys)
        self.assertEqual(result.returncode, 2)
        self.assertIn("b-duplicate.json: duplicate expected service account", result.stderr)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
