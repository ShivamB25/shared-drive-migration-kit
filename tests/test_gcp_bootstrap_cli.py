from __future__ import annotations

import csv
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP = REPO_ROOT / "scripts" / "bootstrap_gcp_service_accounts.sh"
PROJECT_ID = "test-project"
ACCOUNT_ID = "drive-migrate-001"
EMAIL = f"{ACCOUNT_ID}@{PROJECT_ID}.iam.gserviceaccount.com"

FAKE_GCLOUD = r'''#!/usr/bin/env python3
import json
import os
import sys

args = sys.argv[1:]
with open(os.environ["FAKE_GCLOUD_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\n")


def flag_value(name):
    try:
        return args[args.index(name) + 1]
    except (ValueError, IndexError):
        return None


def read_state():
    with open(os.environ["FAKE_GCLOUD_STATE"], encoding="utf-8") as source:
        return json.load(source)


def write_state(state):
    with open(os.environ["FAKE_GCLOUD_STATE"], "w", encoding="utf-8") as target:
        json.dump(state, target)


project = flag_value("--project")
if project != os.environ["FAKE_PROJECT"]:
    print("every fake gcloud command must specify the expected --project", file=sys.stderr)
    sys.exit(91)

if args[:2] == ["services", "enable"]:
    sys.exit(0)

state = read_state()
if args[:3] == ["iam", "service-accounts", "list"]:
    if os.environ.get("FAKE_FAIL_ACCOUNT_LIST") == "1":
        print("simulated account-list permission failure", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(state["accounts"]))
elif args[:3] == ["iam", "service-accounts", "create"]:
    account_id = args[3]
    email = f"{account_id}@{project}.iam.gserviceaccount.com"
    if not any(account["email"] == email for account in state["accounts"]):
        state["accounts"].append({"email": email, "disabled": False})
        write_state(state)
elif args[:4] == ["iam", "service-accounts", "keys", "list"]:
    email = flag_value("--iam-account")
    print(json.dumps(state["keys"].get(email, [])))
elif args[:4] == ["iam", "service-accounts", "keys", "create"]:
    output_path = args[4]
    email = flag_value("--iam-account")
    if os.path.exists(output_path):
        print("refusing to overwrite key output", file=sys.stderr)
        sys.exit(2)
    key_id = "synthetic-key-001"
    payload = {
        "type": "service_account",
        "project_id": project,
        "private_key_id": key_id,
        "private_key": "synthetic-private-key",
        "client_email": email,
    }
    with open(output_path, "w", encoding="utf-8") as target:
        json.dump(payload, target)
    os.chmod(output_path, 0o600)
    state["keys"].setdefault(email, []).append(
        {
            "name": f"projects/{project}/serviceAccounts/{email}/keys/{key_id}",
            "keyType": "USER_MANAGED",
            "disabled": False,
            "validAfterTime": "2020-01-01T00:00:00Z",
            "validBeforeTime": "2099-01-01T00:00:00Z",
        }
    )
    write_state(state)
else:
    print("unexpected fake gcloud invocation", file=sys.stderr)
    sys.exit(92)
'''


class GcpBootstrapCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.fake_gcloud = self.bin_dir / "gcloud"
        self.fake_gcloud.write_text(FAKE_GCLOUD, encoding="utf-8")
        self.fake_gcloud.chmod(0o755)
        self.state_file = self.root / "gcloud-state.json"
        self.log_file = self.root / "gcloud-calls.jsonl"
        self.key_dir = self.root / "keys,private"
        self.inventory = self.root / "inventory,accounts.csv"
        self.set_state({"accounts": [], "keys": {}})

    def tearDown(self) -> None:
        self.temp.cleanup()

    def set_state(self, state: dict[str, object]) -> None:
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

    def load_state(self) -> dict[str, object]:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def environment(self, **overrides: str) -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{self.bin_dir}{os.pathsep}{env.get('PATH', '')}",
                "GOOGLE_CLOUD_PROJECT": PROJECT_ID,
                "SA_PREFIX": "drive-migrate",
                "SA_COUNT": "1",
                "SA_START_INDEX": "1",
                "KEY_DIR": str(self.key_dir),
                "INVENTORY_FILE": str(self.inventory),
                "FAKE_GCLOUD_STATE": str(self.state_file),
                "FAKE_GCLOUD_LOG": str(self.log_file),
                "FAKE_PROJECT": PROJECT_ID,
            }
        )
        env.update(overrides)
        return env

    def run_bootstrap(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(BOOTSTRAP)],
            cwd=REPO_ROOT,
            env=self.environment(**overrides),
            text=True,
            capture_output=True,
            check=False,
        )

    def calls(self) -> list[list[str]]:
        if not self.log_file.exists():
            return []
        return [json.loads(line) for line in self.log_file.read_text().splitlines()]

    def registered_key(self, key_id: str = "registered-key") -> dict[str, object]:
        return {
            "name": f"projects/{PROJECT_ID}/serviceAccounts/{EMAIL}/keys/{key_id}",
            "keyType": "USER_MANAGED",
            "disabled": False,
            "validAfterTime": "2020-01-01T00:00:00Z",
            "validBeforeTime": "2099-01-01T00:00:00Z",
        }

    def local_key(self, key_id: str, project_id: str = PROJECT_ID) -> dict[str, str]:
        return {
            "type": "service_account",
            "project_id": project_id,
            "private_key_id": key_id,
            "private_key": "synthetic-private-key",
            "client_email": EMAIL,
        }

    def test_dry_run_leaves_inventory_and_filesystem_untouched(self) -> None:
        self.inventory.write_text("keep this inventory\n", encoding="utf-8")
        original = self.inventory.read_bytes()

        result = self.run_bootstrap(APPLY="0")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.inventory.read_bytes(), original)
        self.assertFalse(self.key_dir.exists())
        self.assertEqual(self.calls(), [])
        self.assertIn("--project", result.stdout)
        self.assertIn("dry run complete", result.stdout)

    def test_unregistered_local_key_is_rejected_without_creating_another(self) -> None:
        self.key_dir.mkdir()
        key_file = self.key_dir / f"{ACCOUNT_ID}.json"
        key_file.write_text(json.dumps(self.local_key("not-registered")), encoding="utf-8")
        self.set_state(
            {
                "accounts": [{"email": EMAIL, "disabled": False}],
                "keys": {EMAIL: [self.registered_key()]},
            }
        )
        self.inventory.write_text("old inventory\n", encoding="utf-8")

        result = self.run_bootstrap(APPLY="1")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match an enabled, unexpired registered IAM key", result.stderr)
        self.assertEqual(self.inventory.read_text(encoding="utf-8"), "old inventory\n")
        self.assertFalse(any(call[:4] == ["iam", "service-accounts", "keys", "create"] for call in self.calls()))

    def test_missing_local_key_with_registered_iam_key_stops_before_key_creation(self) -> None:
        self.set_state(
            {
                "accounts": [{"email": EMAIL, "disabled": False}],
                "keys": {EMAIL: [self.registered_key()]},
            }
        )
        self.inventory.write_text("old inventory\n", encoding="utf-8")

        result = self.run_bootstrap(APPLY="1")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Restore the matching JSON from a secure backup", result.stderr)
        self.assertFalse(self.key_dir.joinpath(f"{ACCOUNT_ID}.json").exists())
        self.assertFalse(any(call[:4] == ["iam", "service-accounts", "keys", "create"] for call in self.calls()))
        self.assertEqual(self.inventory.read_text(encoding="utf-8"), "old inventory\n")

    def test_apply_then_resume_uses_explicit_project_and_csv_paths(self) -> None:
        first = self.run_bootstrap(APPLY="1")

        self.assertEqual(first.returncode, 0, first.stderr)
        key_file = self.key_dir / f"{ACCOUNT_ID}.json"
        self.assertTrue(key_file.is_file())
        self.assertEqual(stat.S_IMODE(self.key_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(key_file.stat().st_mode), 0o600)
        with self.inventory.open(newline="", encoding="utf-8") as source:
            rows = list(csv.reader(source))
        self.assertEqual(rows, [["index", "account_id", "email", "key_file"], ["1", ACCOUNT_ID, EMAIL, str(key_file)]])
        self.assertNotIn("synthetic-private-key", first.stdout + first.stderr)

        second = self.run_bootstrap(APPLY="1")

        self.assertEqual(second.returncode, 0, second.stderr)
        calls = self.calls()
        self.assertTrue(calls)
        self.assertTrue(all("--project" in call and call[call.index("--project") + 1] == PROJECT_ID for call in calls))
        self.assertEqual(sum(call[:4] == ["iam", "service-accounts", "keys", "create"] for call in calls), 1)
        self.assertEqual(sum(call[:3] == ["iam", "service-accounts", "create"] for call in calls), 1)
        with self.inventory.open(newline="", encoding="utf-8") as source:
            self.assertEqual(list(csv.reader(source)), rows)

    def test_failed_project_scoped_account_list_does_not_create_accounts_or_publish(self) -> None:
        self.inventory.write_text("old inventory\n", encoding="utf-8")

        result = self.run_bootstrap(APPLY="1", FAKE_FAIL_ACCOUNT_LIST="1")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("successful project-scoped list", result.stderr)
        self.assertFalse(any(call[:3] == ["iam", "service-accounts", "create"] for call in self.calls()))
        self.assertEqual(self.inventory.read_text(encoding="utf-8"), "old inventory\n")


if __name__ == "__main__":
    unittest.main()
