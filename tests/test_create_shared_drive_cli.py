from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "create_shared_drive.py"
SPEC = importlib.util.spec_from_file_location("create_shared_drive", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
APP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APP)


class SharedDriveSelectionTests(unittest.TestCase):
    def test_only_match_can_be_on_a_later_page(self) -> None:
        responses = [
            {"drives": [{"id": "other", "name": "Other"}], "nextPageToken": "second"},
            {"drives": [{"id": "selected", "name": "Migration"}]},
        ]
        output = io.StringIO()
        with patch.dict(os.environ, {"ALLOW_DUPLICATE_SHARED_DRIVE": "0", "WRITE_ENV": "0"}), \
             patch.object(sys, "argv", [str(SCRIPT), "--name", "Migration", "--apply"]), \
             patch.object(APP, "load_env_file"), patch.object(APP, "access_token", return_value="fixture"), \
             patch.object(APP, "drive_request", side_effect=responses) as request, \
             contextlib.redirect_stdout(output):
            self.assertEqual(APP.main(), 0)

        self.assertIn("SHARED_DRIVE_ID=selected", output.getvalue())
        self.assertEqual([call.args[1] for call in request.call_args_list], ["GET", "GET"])
        self.assertEqual(parse_qs(urlsplit(request.call_args.args[2]).query)["pageToken"], ["second"])

    def test_same_name_across_pages_does_not_create_a_drive_or_write_env(self) -> None:
        responses = [
            {"drives": [{"id": "first", "name": "Migration"}], "nextPageToken": "second"},
            {"drives": [{"id": "second", "name": "Migration"}]},
        ]
        with patch.dict(os.environ, {"ALLOW_DUPLICATE_SHARED_DRIVE": "0"}), \
             patch.object(sys, "argv", [str(SCRIPT), "--name", "Migration", "--apply", "--write-env"]), \
             patch.object(APP, "load_env_file"), patch.object(APP, "access_token", return_value="fixture"), \
             patch.object(APP, "drive_request", side_effect=responses) as request, \
             patch.object(APP, "update_env") as write_env, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "set SHARED_DRIVE_ID explicitly"):
                APP.main()

        self.assertEqual([call.args[1] for call in request.call_args_list], ["GET", "GET"])
        write_env.assert_not_called()


if __name__ == "__main__":
    unittest.main()
