from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PYTHON = REPO_ROOT / ".venv" / "bin" / "python"
MAIN = REPO_ROOT / "main.py"
TASKS_LIST_ID = "<todo-list-id>"


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(PYTHON), str(MAIN), *args],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


class CliJsonSmokeTests(unittest.TestCase):
    maxDiff = None

    def parse_json_stdout(self, proc: subprocess.CompletedProcess[str]) -> dict:
        self.assertTrue(proc.stdout.strip(), msg=f"expected stdout, stderr={proc.stderr!r}")
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            self.fail(f"stdout was not valid JSON: {exc}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        self.assertIsInstance(data, dict)
        return data

    def test_tasks_lists_json_success_shape(self) -> None:
        proc = run_cli("tasks-lists", "--top", "5", "--json")
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertFalse(data["dry_run"])
        self.assertEqual(data["action"], "tasks-lists")
        self.assertIn("mailbox", data)
        self.assertIn("count", data)
        self.assertIn("task_lists", data)
        self.assertIsInstance(data["task_lists"], list)

    def test_contacts_add_dry_run_json_success_shape(self) -> None:
        proc = run_cli(
            "contacts-add",
            "--name",
            "Smoke Test Contact",
            "--email",
            "smoke@example.com",
            "--dry-run",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["action"], "contacts-add")
        self.assertEqual(data["name"], "Smoke Test Contact")
        self.assertEqual(data["email"], "smoke@example.com")

    def test_calendar_add_dry_run_json_success_shape(self) -> None:
        proc = run_cli(
            "calendar-add",
            "--subject",
            "Smoke Test Event",
            "--start",
            "2026-03-30T10:00:00+02:00",
            "--end",
            "2026-03-30T11:00:00+02:00",
            "--dry-run",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["action"], "calendar-add")
        self.assertEqual(data["subject"], "Smoke Test Event")
        self.assertIn("start", data)
        self.assertIn("end", data)

    def test_task_get_json_error_shape(self) -> None:
        proc = run_cli(
            "task-get",
            "--list-id",
            TASKS_LIST_ID,
            "--task-id",
            "definitely-not-a-real-task-id",
            "--json",
        )
        self.assertEqual(proc.returncode, 1)
        data = self.parse_json_stdout(proc)
        self.assertFalse(data["ok"])
        self.assertEqual(data["command"], "task-get")
        self.assertIn("error", data)
        self.assertIn("error_type", data)

    def test_mail_find_json_success_shape(self) -> None:
        proc = run_cli(
            "mail-find",
            "--query",
            "gmail",
            "--top",
            "3",
            "--from",
            "sender@example.com",
            "--days",
            "30",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertFalse(data["dry_run"])
        self.assertEqual(data["action"], "mail-find")
        self.assertIn("query", data)
        self.assertEqual(data["from"], "sender@example.com")
        self.assertEqual(data["days"], 30)
        self.assertIn("messages", data)
        self.assertIsInstance(data["messages"], list)

    def test_mail_get_json_error_shape(self) -> None:
        proc = run_cli("mail-get", "--message-id", "definitely-not-a-real-message-id", "--json")
        self.assertEqual(proc.returncode, 1)
        data = self.parse_json_stdout(proc)
        self.assertFalse(data["ok"])
        self.assertEqual(data["command"], "mail-get")
        self.assertIn("error", data)

    def test_reply_draft_dry_run_json_success_shape(self) -> None:
        proc = run_cli(
            "reply-draft",
            "--message-id",
            "dummy-message-id",
            "--body",
            "Thanks, will review.",
            "--dry-run",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["action"], "reply-draft")
        self.assertEqual(data["message_id"], "dummy-message-id")

    def test_reply_draft_json_error_shape(self) -> None:
        proc = run_cli(
            "reply-draft",
            "--message-id",
            "dummy-message-id",
            "--json",
        )
        self.assertEqual(proc.returncode, 1)
        data = self.parse_json_stdout(proc)
        self.assertFalse(data["ok"])
        self.assertEqual(data["command"], "reply-draft")
        self.assertIn("error", data)

    def test_reply_draft_conversation_dry_run_json_success_shape(self) -> None:
        proc = run_cli(
            "reply-draft",
            "--conversation-id",
            "<graph-conversation-id>",
            "--body",
            "Thanks, will review.",
            "--dry-run",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["action"], "reply-draft")
        self.assertEqual(
            data["conversation_id"],
            "<graph-conversation-id>",
        )
        self.assertIn("message_id", data)

    def test_reply_draft_requires_exactly_one_target(self) -> None:
        proc = run_cli(
            "reply-draft",
            "--message-id",
            "dummy-message-id",
            "--conversation-id",
            "dummy-conversation-id",
            "--body",
            "Thanks, will review.",
            "--json",
        )
        self.assertEqual(proc.returncode, 1)
        data = self.parse_json_stdout(proc)
        self.assertFalse(data["ok"])
        self.assertEqual(data["command"], "reply-draft")
        self.assertIn("error", data)

    def test_mail_flag_dry_run_json_success_shape(self) -> None:
        proc = run_cli(
            "mail-flag",
            "--message-id",
            "dummy-message-id",
            "--dry-run",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["action"], "mail-flag")
        self.assertEqual(data["message_id"], "dummy-message-id")
        self.assertEqual(data["flag"]["flagStatus"], "flagged")

    def test_mail_unflag_dry_run_json_success_shape(self) -> None:
        proc = run_cli(
            "mail-unflag",
            "--message-id",
            "dummy-message-id",
            "--dry-run",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["action"], "mail-unflag")
        self.assertEqual(data["message_id"], "dummy-message-id")
        self.assertEqual(data["flag"]["flagStatus"], "notFlagged")

    def test_mail_complete_flag_dry_run_json_success_shape(self) -> None:
        proc = run_cli(
            "mail-complete-flag",
            "--message-id",
            "dummy-message-id",
            "--dry-run",
            "--json",
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        data = self.parse_json_stdout(proc)
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["action"], "mail-complete-flag")
        self.assertEqual(data["message_id"], "dummy-message-id")
        self.assertEqual(data["flag"]["flagStatus"], "complete")


if __name__ == "__main__":
    unittest.main()
