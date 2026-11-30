import base64
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

from continuity.workspace import fingerprint, git


class PortableHandoffTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.folder / "source"
        self.clone = self.folder / "clone"
        self.into = self.folder / "restored"
        self.sender_db = self.folder / "sender.sqlite"
        self.receiver_db = self.folder / "receiver.sqlite"
        self.bundle = self.folder / "handoff.json"
        self.source.mkdir()
        git(self.source, "init", "-q", "-b", "main")
        (self.source / "calc.py").write_text("VALUE = 1\n")
        (self.source / ".gitignore").write_text("dummy.env\n")
        git(self.source, "add", ".")
        git(self.source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "Fixture")
        git(self.source, "clone", "-q", "--no-local", str(self.source), str(self.clone))
        (self.source / "calc.py").write_text("VALUE = 2\n")
        git(self.source, "add", "calc.py")
        (self.source / "calc.py").write_text("VALUE = 3\n")
        (self.source / "repro.dat").write_bytes(b"\0\x81synthetic data\r\n")
        (self.source / "repro.dat").chmod(0o755)
        (self.source / "dummy.env").write_text("excluded-dummy-credential-value")
        task = self.command(self.sender_db, "start", self.source, "--objective", "Continue fixture")
        self.task = task["task"]
        self.owner = task["token"]
        self.recovery = task["recovery_key"]
        self.command(self.sender_db, "checkpoint", self.task, "--include", "repro.dat", "--note",
                     "Check the one remaining case", "--next", "Handle empty input", owner=self.owner)
        self.command(self.sender_db, "verify", self.task, "--command",
                     f"{sys.executable} -c 'from calc import VALUE; assert VALUE == 3'", owner=self.owner)
        self.record = self.command(self.sender_db, "export-handoff", self.task)
        self.bundle.write_text(json.dumps(self.record))

    def command(self, database, *args, owner=None, code=0):
        environment = {key: value for key, value in os.environ.items() if key != "CONTINUITY_OWNER"}
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        if owner is not None:
            environment["CONTINUITY_OWNER"] = owner
        result = subprocess.run([sys.executable, "-m", "continuity", "--db", str(database), *map(str, args)],
                                env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout)
        return json.loads(result.stdout if code == 0 else result.stderr)

    def receive(self, *, code=0):
        return self.command(self.receiver_db, "import-handoff", self.bundle, "--repository", self.clone,
                            "--into", self.into, code=code)

    def test_an_independent_clone_can_preview_import_and_verify(self):
        for private in (self.owner, self.recovery, str(self.source), "excluded-dummy-credential-value"):
            self.assertNotIn(private, self.bundle.read_text())
        preview = self.command(self.receiver_db, "inspect-handoff", self.bundle, "--repository", self.clone)
        self.assertFalse(self.receiver_db.exists())
        self.assertFalse(self.into.exists())
        self.assertEqual(preview["paths"], ["calc.py", "repro.dat"])
        self.assertEqual(preview["verification_source"], "sender_reported")
        self.assertEqual(preview["verification"][0]["exit"], 0)
        self.source.rename(self.folder / "sender-offline")
        imported = self.receive()
        self.assertEqual(imported["checkpoint"], self.record["artifact"]["id"])
        self.assertEqual(imported["task"], self.task)
        self.assertEqual((self.into / "calc.py").read_text(), "VALUE = 3\n")
        self.assertEqual((self.into / "repro.dat").read_bytes(), b"\0\x81synthetic data\r\n")
        self.assertEqual(stat.S_IMODE((self.into / "repro.dat").stat().st_mode), 0o755)
        self.assertFalse((self.into / "dummy.env").exists())
        self.assertEqual((self.clone / "calc.py").read_text(), "VALUE = 1\n")
        duplicate = self.receive()
        self.assertTrue(duplicate["already_imported"])
        self.assertNotIn("token", duplicate)
        inspection = self.command(self.receiver_db, "inspect", self.task)
        self.assertTrue(inspection["clean_match"])
        self.assertEqual(inspection["verification"], [])
        self.assertEqual(inspection["sender_reported_verification"], self.record["verification"])
        self.command(self.receiver_db, "verify", self.task, "--command",
                     f"{sys.executable} -c 'from calc import VALUE; assert VALUE == 3'", owner=imported["token"])
        self.assertTrue(self.command(self.receiver_db, "inspect", self.task)["verification"][0]["matches"])

    def test_rejects_bad_version_bad_digest_and_outside_paths_without_checkout(self):
        for key, value in (("base", "8" * 40), ("sha256", "0" * 64), ("selected_untracked", ["../escaped"])):
            with self.subTest(key=key):
                record = {**self.record, "artifact": {**self.record["artifact"], key: value}}
                self.bundle.write_text(json.dumps(record))
                self.receive(code=2)
                self.assertFalse(self.into.exists())
        self.record["version"] = 999
        self.bundle.write_text(json.dumps(self.record))
        self.assertIn("Unsupported", self.receive(code=2)["error"])
        self.assertFalse(self.into.exists())

    def test_rejects_noncanonical_patch_even_with_a_consistent_digest(self):
        artifact = self.record["artifact"]
        patch = base64.b64decode(artifact["git_binary_patch_base64"]) + b"ignored trailing bytes\n"
        artifact["git_binary_patch_base64"] = base64.b64encode(patch).decode()
        artifact["sha256"] = fingerprint(artifact["base"], patch)
        self.record["verification"] = []
        self.bundle.write_text(json.dumps(self.record))
        self.assertIn("canonical", self.receive(code=2)["error"])
        self.assertFalse(self.into.exists())

    def test_missing_repository_base_and_existing_destination_fail(self):
        original = self.clone
        self.clone = self.folder / "unrelated"
        self.clone.mkdir()
        git(self.clone, "init", "-q", "-b", "main")
        git(self.clone, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "--allow-empty", "-qm", "Unrelated")
        self.receive(code=2)
        self.assertFalse(self.into.exists())
        self.clone = original
        self.into.mkdir()
        (self.into / "keep").touch()
        self.assertIn("fresh", self.receive(code=2)["error"])
        self.assertTrue((self.into / "keep").exists())
