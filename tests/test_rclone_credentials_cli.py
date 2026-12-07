from __future__ import annotations

import csv
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RcloneCredentialsCliTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        self.keys = self.work / "new keys"
        self.keys.mkdir()
        self.output = self.work / "rclone.conf"
        self.manifest = self.output.with_suffix(".manifest.csv")
        self.inventory = self.work / "prior-inventory.csv"
        self.env = dict(os.environ, INVENTORY_FILE=str(self.inventory), KEY_DIR=str(self.keys))

    def key(self, name: str, account: str) -> Path:
        path = self.keys / f"{name}.json"
        path.write_text(json.dumps({
            "type": "service_account",
            "client_email": f"{account}@example-project.iam.gserviceaccount.com",
            "private_key_id": "fixture-id",
            "private_key": "synthetic-key-material",
        }))
        return path

    def csv(self, path: Path, rows: list[tuple[str, ...]]) -> None:
        with path.open("w", newline="") as handle:
            csv.writer(handle).writerows(rows)

    def script(self, name: str, *args: object) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / name), *map(str, args)],
            cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=10,
        )

    def generate(self, *args: object) -> subprocess.CompletedProcess[str]:
        return self.script(
            "generate_rclone_config.py", "--shared-drive-id", "fixture-drive", "--root-folder-id", "",
            "--remote-prefix", "test-sa", "--out", self.output, *args,
        )

    def test_explicit_directory_selects_keys_even_when_an_inventory_exists(self) -> None:
        key = self.key("new", "new")
        self.csv(self.inventory, [("key_file",), (str(self.work / "old.json"),)])

        result = self.generate("--keys-dir", self.keys)

        self.assertEqual(result.returncode, 0, result.stderr)
        with self.manifest.open(newline="") as handle:
            self.assertEqual(list(csv.DictReader(handle)), [{
                "remote": "test-sa001",
                "email": "new@example-project.iam.gserviceaccount.com",
                "key_file": str(key),
            }])
        self.assertIn(f"service_account_file = {key}\n", self.output.read_text())
        self.assertEqual(stat.S_IMODE(self.manifest.stat().st_mode), 0o600)

    def test_bad_sources_do_not_replace_an_existing_config(self) -> None:
        key = self.key("first", "fixture")
        self.key("duplicate", "fixture")
        self.csv(self.inventory, [("key_file",), (str(key),), (str(self.work / "lost.json"),)])
        self.output.write_text("keep-current-config")
        for options, error in [
            (("--keys-dir", self.keys), "more than one key"),
            (("--inventory-file", self.inventory), "missing key file"),
            (("--inventory-file", self.inventory, "--keys-dir", self.keys), "not allowed"),
        ]:
            with self.subTest(options=options):
                result = self.generate(*options)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertEqual(self.output.read_text(), "keep-current-config")
                self.assertFalse(self.manifest.exists())

    def bundle(self, out: Path) -> subprocess.CompletedProcess[str]:
        return self.script(
            "generate_modal_rclone_bundle.py", "--manifest", self.manifest, "--out", out,
            "--mount-path", "/creds/modal-rclone-bundle", "--shared-drive-id", "fixture-drive",
            "--root-folder-id", "fixture-folder",
        )

    def test_bundle_is_private_and_does_not_replace_existing_files(self) -> None:
        key = self.key("first", "fixture")
        result = self.generate("--keys-dir", self.keys)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = self.work / "modal-rclone-bundle"

        result = self.bundle(out)

        self.assertEqual(result.returncode, 0, result.stderr)
        copied = out / "service-accounts" / "test-sa001.json"
        self.assertEqual(copied.read_bytes(), key.read_bytes())
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(copied.stat().st_mode), 0o600)
        config = (out / "rclone.conf").read_text()
        self.assertIn("service_account_file = /creds/modal-rclone-bundle/service-accounts/test-sa001.json\n", config)
        self.assertIn("root_folder_id = fixture-folder\n", config)
        marker = out / "existing-file"
        marker.write_text("keep")
        result = self.bundle(out)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(marker.read_text(), "keep")

    def test_bundle_rejects_a_key_from_a_different_account(self) -> None:
        key = self.key("first", "new")
        self.csv(self.manifest, [("remote", "email", "key_file"), ("test-sa001", "old@example.org", str(key))])
        out = self.work / "modal-rclone-bundle"

        result = self.bundle(out)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("manifest email does not match", result.stderr)
        self.assertFalse(out.exists())

    def test_modal_uploader_does_not_overwrite_without_opt_in(self) -> None:
        self.key("first", "fixture")
        result = self.generate("--keys-dir", self.keys)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = self.work / "modal-rclone-bundle"
        result = self.bundle(out)
        self.assertEqual(result.returncode, 0, result.stderr)
        remote_file = self.work / "remote-existing"
        remote_file.write_text("old")
        modal = self.work / "modal"
        modal.write_text(
            '#!/bin/sh\n'
            'case "$1 $2" in\n'
            '  "volume list") echo "fixture-volume" ;;\n'
            '  "volume put")\n'
            '    if [ "$3" != "--force" ]; then echo "already exists" >&2; exit 1; fi\n'
            '    printf "new" > "$FIXTURE_REMOTE_FILE" ;;\n'
            '  *) exit 99 ;;\n'
            'esac\n'
        )
        modal.chmod(0o700)
        env = dict(
            self.env, PATH=f"{self.work}{os.pathsep}{os.environ['PATH']}",
            MODAL_CREDS_VOLUME_NAME="fixture-volume", MODAL_RCLONE_BUNDLE_DIR=str(out),
            FIXTURE_REMOTE_FILE=str(remote_file),
        )
        for replace, expected_code, content in [("0", 1, "old"), ("1", 0, "new")]:
            with self.subTest(replace=replace):
                result = subprocess.run(
                    [str(ROOT / "scripts" / "upload_modal_rclone_bundle.sh")],
                    cwd=ROOT, env=dict(env, MODAL_RCLONE_REPLACE=replace),
                    capture_output=True, text=True, timeout=10,
                )
                self.assertEqual(result.returncode, expected_code, result.stderr)
                self.assertEqual(remote_file.read_text(), content)


if __name__ == "__main__":
    unittest.main()
