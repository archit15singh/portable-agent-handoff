import base64
import concurrent.futures
import json
import os
from pathlib import Path
import stat
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from continuity.handoff import Handoff
from continuity.transport import publish_handoff

from continuity.workspace import ContinuityError, fingerprint, git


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

    def advance(self, path, content):
        (self.clone / path).write_text(content)
        git(self.clone, "add", path)
        git(self.clone, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "Advance destination")
        return git(self.clone, "rev-parse", "HEAD").decode().strip()

    def preview_reconciliation(self):
        return self.command(self.receiver_db, "inspect-handoff", self.bundle, "--repository", self.clone,
                            "--preview-reconcile")

    def reconcile_at(self, base, *, code=0):
        return self.command(self.receiver_db, "import-handoff", self.bundle, "--repository", self.clone,
                            "--into", self.into, "--reconcile-at", base, code=code)

    def test_clean_reconciliation_keeps_advanced_files_and_refreshes_verification(self):
        head = self.advance("independent.txt", "advanced\n")
        preview = self.preview_reconciliation()
        self.assertTrue(preview["drifted"])
        self.assertEqual(preview["destination_base"], head)
        self.assertEqual(preview["overlapping_paths"], [])
        self.assertEqual(preview["reconciliation"]["state"], "clean")
        self.assertFalse(self.into.exists())
        result = self.reconcile_at(head)
        self.assertEqual(result["digest"], preview["reconciliation"]["snapshot_sha256"])
        self.assertNotEqual(result["digest"], result["source_sha256"])
        self.assertNotEqual(result["checkpoint"], result["source_checkpoint"])
        self.assertEqual((self.into / "independent.txt").read_text(), "advanced\n")
        self.assertEqual((self.into / "calc.py").read_text(), "VALUE = 3\n")
        self.assertTrue(self.reconcile_at(head)["already_imported"])
        inspection = self.command(self.receiver_db, "inspect", self.task)
        self.assertEqual(inspection["verification"], [])
        self.assertEqual(inspection["sender_reported_verification"][0]["snapshot_sha256"], result["source_sha256"])
        self.command(self.receiver_db, "verify", self.task, "--command",
                     f"{sys.executable} -c 'from calc import VALUE; assert VALUE == 3'", owner=result["token"])
        self.assertTrue(self.command(self.receiver_db, "inspect", self.task)["verification"][0]["matches"])
        self.assertEqual(git(self.clone, "status", "--porcelain"), b"")

    def test_exact_restore_and_conflict_report_are_available_after_drift(self):
        head = self.advance("calc.py", "VALUE = 44\n")
        preview = self.preview_reconciliation()
        self.assertEqual(preview["overlapping_paths"], ["calc.py"])
        self.assertEqual(preview["reconciliation"], {"state": "conflict", "conflict_paths": ["calc.py"]})
        self.assertIn("conflict", self.reconcile_at(head, code=2)["error"])
        self.assertFalse(self.into.exists())
        self.assertEqual((self.clone / "calc.py").read_text(), "VALUE = 44\n")
        self.receive()
        self.assertEqual((self.into / "calc.py").read_text(), "VALUE = 3\n")

    def test_reconciliation_rejects_a_moved_head(self):
        old = self.advance("independent.txt", "first\n")
        self.preview_reconciliation()
        self.advance("independent.txt", "second\n")
        self.assertIn("HEAD moved", self.reconcile_at(old, code=2)["error"])
        self.assertFalse(self.into.exists())

    def connect_remote(self):
        self.remote = self.folder / "remote.git"
        git(self.folder, "init", "--bare", "-q", str(self.remote))
        for repository in (self.source, self.clone):
            git(repository, "remote", "add", "handoffs", str(self.remote))

    def remote_command(self, command, *args, repository=None, code=0):
        return self.command(self.receiver_db, command, *args, "--repository", repository or self.source,
                            "--remote", "handoffs", code=code)

    def reviewed_digest(self):
        return self.command(self.receiver_db, "inspect-handoff", self.bundle, "--repository",
                            self.source)["payload_sha256"]

    def test_publish_discover_fetch_and_import_from_independent_clone(self):
        self.connect_remote()
        checkpoint = self.record["artifact"]["id"]
        self.assertIn("Reviewed SHA", self.remote_command("publish-handoff", self.bundle, "--reviewed-sha256",
                                                          "0" * 64, code=2)["error"])
        self.assertEqual(self.remote_command("list-handoffs"), [])
        reviewed = self.reviewed_digest()
        first = self.remote_command("publish-handoff", self.bundle, "--reviewed-sha256", reviewed)
        self.assertFalse(first["already_present"])
        self.assertTrue(self.remote_command("publish-handoff", self.bundle,
                                            "--reviewed-sha256", reviewed)["already_present"])
        self.assertEqual(self.remote_command("list-handoffs", repository=self.clone),
                         [{"checkpoint": checkpoint, "object_id": first["object_id"]}])
        fetched = self.remote_command("fetch-handoff", checkpoint, repository=self.clone)
        self.assertEqual(fetched, self.record)
        self.bundle.write_text(json.dumps(fetched))
        self.receive()
        self.assertEqual((self.into / "repro.dat").read_bytes(), b"\0\x81synthetic data\r\n")
        self.record["context"]["note"] = "Changed after publication"
        self.bundle.write_text(json.dumps(self.record))
        conflict = self.remote_command("publish-handoff", self.bundle, "--reviewed-sha256",
                                       self.reviewed_digest(), code=2)
        self.assertIn("another handoff", conflict["error"])

    def test_publication_refuses_a_credential_pattern_inside_binary_content(self):
        self.connect_remote()
        marker = b"gh" + b"p_" + b"a" * 36
        (self.source / "repro.dat").write_bytes(b"\0\x81" + marker)
        self.command(self.sender_db, "checkpoint", self.task, "--include", "repro.dat", "--note",
                     "Check binary file", owner=self.owner)
        self.record = self.command(self.sender_db, "export-handoff", self.task)
        self.bundle.write_text(json.dumps(self.record))
        self.assertNotIn(marker.decode(), self.bundle.read_text())
        denied = self.remote_command("publish-handoff", self.bundle, "--reviewed-sha256",
                                     self.reviewed_digest(), code=2)
        self.assertIn("credential pattern", denied["error"])
        self.assertEqual(self.remote_command("list-handoffs"), [])

    def test_publish_converges_when_git_push_loses_its_acknowledgment(self):
        self.connect_remote()
        handoff = Handoff.read(self.bundle)

        def after_push(directory, *args, **kwargs):
            result = git(directory, *args, **kwargs)
            if args[0] == "push":
                raise ContinuityError("Synthetic disconnect after update")
            return result

        with patch("continuity.transport.git", side_effect=after_push):
            first = publish_handoff(self.source, "handoffs", handoff, handoff.payload_digest)
        self.assertFalse(first["already_present"])
        retry = publish_handoff(self.source, "handoffs", handoff, handoff.payload_digest)
        self.assertTrue(retry["already_present"])
        self.assertEqual(retry["object_id"], first["object_id"])

    def test_review_can_show_patch_and_opt_in_to_historical_verification_argv(self):
        self.assertEqual(self.record["version"], 1)
        self.assertNotIn("command", self.record["verification"][0])
        expanded = self.command(self.sender_db, "export-handoff", self.task, "--include-check-commands")
        self.assertEqual(expanded["version"], 2)
        self.bundle.write_text(json.dumps(expanded))
        review = self.command(self.receiver_db, "inspect-handoff", self.bundle, "--repository",
                              self.clone, "--show-patch")
        self.assertIn("+VALUE = 3", review["git_patch"])
        self.assertEqual(review["verification"][0]["command"][-1], "from calc import VALUE; assert VALUE == 3")
        self.assertEqual(review["verification_source"], "sender_reported")
        imported = self.receive()
        self.assertEqual(imported["digest"], self.record["artifact"]["sha256"])
        stored = self.command(self.receiver_db, "inspect", self.task)
        self.assertEqual(stored["verification"], [])
        self.assertEqual(stored["sender_reported_verification"], expanded["verification"])

    def test_lineage_starts_at_the_saved_head_of_a_legacy_database(self):
        with sqlite3.connect(self.sender_db) as connection:
            connection.execute("DROP TABLE checkpoint_lineage")
        anchor = self.record["artifact"]
        checkpoint_one = self.command(self.sender_db, "checkpoint", self.task, "--include", "repro.dat",
                                      "--note", "Migration checkpoint", owner=self.owner)
        self.command(self.sender_db, "checkpoint", self.task, "--include", "repro.dat",
                     "--note", "Second checkpoint", owner=self.owner)
        bundle = self.command(self.sender_db, "export-handoff", self.task, "--with-lineage")
        self.assertEqual(bundle["version"], 3)
        self.assertEqual(bundle["lineage"], [{"id": anchor["id"], "sha256": anchor["sha256"]},
                                            {"id": checkpoint_one["checkpoint"], "sha256": checkpoint_one["digest"]}])
        self.bundle.write_text(json.dumps(bundle))
        received = self.receive()
        next_bundle = self.command(self.receiver_db, "export-handoff", self.task, "--with-lineage")
        self.assertEqual(next_bundle["lineage"], bundle["lineage"])
        self.assertEqual(next_bundle["historical_verification"], bundle["historical_verification"])
        self.assertEqual(bundle["historical_verification"][0]["checkpoint"], anchor["id"])
        self.assertEqual(received["checkpoint"], next_bundle["artifact"]["id"])
        self.assertEqual(self.command(self.sender_db, "export-handoff", self.task)["version"], 1)

    def test_lineage_rejects_cycles_and_duplicate_ids(self):
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate):
                node = {"id": "7" * 32 if duplicate else self.record["artifact"]["id"],
                        "sha256": self.record["artifact"]["sha256"]}
                record = {**self.record, "version": 3, "lineage": [node, node] if duplicate else [node],
                          "historical_verification": []}
                self.bundle.write_text(json.dumps(record))
                self.assertIn("repeated checkpoint", self.receive(code=2)["error"])
                self.assertFalse(self.into.exists())

    def successor(self, note="Next checkpoint"):
        initial = self.command(self.sender_db, "export-handoff", self.task, "--with-lineage")
        self.bundle.write_text(json.dumps(initial))
        imported = self.receive()
        (self.into / "calc.py").write_text("VALUE = 5\n")
        self.command(self.receiver_db, "checkpoint", self.task, "--include", "repro.dat",
                     "--note", "Intermediate", owner=imported["token"])
        (self.into / "calc.py").write_text("VALUE = 6\n")
        self.command(self.receiver_db, "checkpoint", self.task, "--include", "repro.dat",
                     "--note", note, owner=imported["token"])
        bundle = self.command(self.receiver_db, "export-handoff", self.task, "--with-lineage")
        self.bundle.write_text(json.dumps(bundle))
        return initial, imported, bundle

    def review_local(self, database, repository):
        return self.command(database, "inspect-handoff", self.bundle, "--repository", repository, "--local-task")

    def adopt(self, database, repository, destination, review, token, *, code=0, extra=()):
        return self.command(database, "import-handoff", self.bundle, "--repository", repository, "--into", destination,
                            "--adopt", review["adoption"]["local_checkpoint"], "--reviewed-sha256",
                            review["payload_sha256"], *extra, owner=token, code=code)

    def test_one_task_can_travel_a_to_b_to_a_to_b(self):
        initial, recipient, successor = self.successor()
        return_path = self.folder / "returned"
        reviewed = self.review_local(self.sender_db, self.source)
        self.assertEqual(reviewed["adoption"], {
            "state": "successor", "local_checkpoint": initial["artifact"]["id"], "local_workspace_matches": True,
        })
        self.assertEqual(len(successor["lineage"]), 2)
        self.assertEqual(successor["historical_verification"][0]["checkpoint"], initial["artifact"]["id"])
        adopted = self.adopt(self.sender_db, self.source, return_path, reviewed, self.owner)
        self.assertEqual(adopted["task"], self.task)
        self.assertEqual((return_path / "calc.py").read_text(), "VALUE = 6\n")
        self.assertEqual((self.source / "calc.py").read_text(), "VALUE = 3\n")
        replay = self.adopt(self.sender_db, self.source, return_path, reviewed, self.owner)
        self.assertTrue(replay["already_imported"])
        self.assertNotIn("token", replay)
        self.assertIn("Stale", self.command(self.sender_db, "checkpoint", self.task, "--note", "Old owner",
                                            owner=self.owner, code=2)["error"])
        self.bundle.write_text(json.dumps(initial))
        self.assertEqual(self.review_local(self.sender_db, self.source)["adoption"]["state"], "older")
        self.bundle.write_text(json.dumps(successor))
        self.assertEqual(self.review_local(self.sender_db, self.source)["adoption"]["state"], "already_applied")
        (return_path / "calc.py").write_text("VALUE = 7\n")
        self.command(self.sender_db, "checkpoint", self.task, "--include", "repro.dat",
                     "--note", "Third workstation leg", owner=adopted["token"])
        self.bundle.write_text(json.dumps(self.command(self.sender_db, "export-handoff", self.task, "--with-lineage")))
        review_b = self.review_local(self.receiver_db, self.clone)
        final = self.adopt(self.receiver_db, self.clone, self.folder / "returned-twice", review_b, recipient["token"])
        self.assertEqual((Path(final["workspace"]) / "calc.py").read_text(), "VALUE = 7\n")
        finished = self.command(self.receiver_db, "inspect", self.task)
        self.assertEqual(finished["verification"], [])
        self.assertEqual(finished["historical_verification"][0]["checkpoint"], initial["artifact"]["id"])

    def test_successor_adoption_preserves_unsaved_and_divergent_work(self):
        _, _, successor = self.successor()
        review = self.review_local(self.sender_db, self.source)
        (self.source / "progress.txt").write_text("unsaved")
        self.assertFalse(self.review_local(self.sender_db, self.source)["adoption"]["local_workspace_matches"])
        result = self.adopt(self.sender_db, self.source, self.folder / "denied", review, self.owner, code=2)
        self.assertIn("unsaved", result["error"])
        self.assertEqual((self.source / "progress.txt").read_text(), "unsaved")
        self.assertFalse((self.folder / "denied").exists())
        (self.source / "calc.py").write_text("VALUE = 20\n")
        self.command(self.sender_db, "checkpoint", self.task, "--include", "repro.dat",
                     "--note", "Divergent", owner=self.owner)
        self.assertEqual(self.review_local(self.sender_db, self.source)["adoption"]["state"], "divergent")
        missing = dict(successor, version=1)
        del missing["lineage"]
        del missing["historical_verification"]
        self.bundle.write_text(json.dumps(missing))
        self.assertEqual(self.review_local(self.sender_db, self.source)["adoption"]["state"], "ancestry_unavailable")

    def test_two_concurrent_successor_adoptions_have_one_winner(self):
        self.successor()
        review = self.review_local(self.sender_db, self.source)
        destinations = [self.folder / "contender-one", self.folder / "contender-two"]
        args = (
            "import-handoff", self.bundle, "--repository", self.source,
            "--adopt", review["adoption"]["local_checkpoint"], "--reviewed-sha256", review["payload_sha256"],
        )

        def contender(destination):
            command = [sys.executable, "-m", "continuity", "--db", str(self.sender_db),
                       *map(str, args), "--into", str(destination)]
            return subprocess.run(command, capture_output=True, env=dict(os.environ, CONTINUITY_OWNER=self.owner))

        with concurrent.futures.ThreadPoolExecutor() as pool:
            results = list(pool.map(contender, destinations))
        self.assertEqual(sorted(result.returncode for result in results), [0, 2])
        self.assertEqual(sum(destination.exists() for destination in destinations), 1)

    def test_adopted_reconciliation_records_source_checkpoint_as_parent(self):
        _, _, successor = self.successor()
        destination_clone = self.folder / "advanced-clone"
        git(self.source, "clone", "-q", "--no-local", str(self.source), str(destination_clone))
        (destination_clone / "separate.txt").write_text("advanced base\n")
        git(destination_clone, "add", "separate.txt")
        git(destination_clone, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "Advance")
        head = git(destination_clone, "rev-parse", "HEAD").decode().strip()
        review = self.review_local(self.sender_db, destination_clone)
        result = self.adopt(self.sender_db, destination_clone, self.folder / "reconciled", review, self.owner,
                            extra=("--reconcile-at", head))
        bundle = self.command(self.sender_db, "export-handoff", self.task, "--with-lineage")
        self.assertNotEqual(result["digest"], result["source_sha256"])
        self.assertEqual(bundle["lineage"][-1], {"id": successor["artifact"]["id"],
                                                 "sha256": successor["artifact"]["sha256"]})
        self.assertEqual((Path(result["workspace"]) / "separate.txt").read_text(), "advanced base\n")

    def test_guided_import_launches_once_in_its_verified_worktree_and_can_resume(self):
        bin_directory = self.folder / "bin"
        bin_directory.mkdir()
        witness = self.folder / "launches.txt"
        failure = self.folder / "runtime-fails"
        failure.touch()
        shell = bin_directory / "codex"
        shell.write_text(
            f"#!{sys.executable}\n"
            "import os, sys\nfrom pathlib import Path\n"
            "assert 'CONTINUITY_OWNER' not in os.environ\n"
            "assert 'CONTINUITY_RECOVERY_KEY' not in os.environ\n"
            "assert Path.cwd() == Path(os.environ['PWD'])\n"
            "assert (Path.cwd() / 'calc.py').read_text() == 'VALUE = 3\\n'\n"
            f"with Path({str(witness)!r}).open('a') as out: out.write(str(Path.cwd()) + '\\n')\n"
            f"sys.exit(7 if Path({str(failure)!r}).exists() else 0)\n"
        )
        shell.chmod(0o755)
        base = ("--db", str(self.receiver_db), "import-handoff", str(self.bundle),
                "--repository", str(self.clone), "--into", str(self.into), "--runtime", "codex")
        env = dict(os.environ, PATH=f"{bin_directory}{os.pathsep}{os.environ['PATH']}",
                   CONTINUITY_OWNER="dummy-local-owner", CONTINUITY_RECOVERY_KEY="dummy-recovery")
        cli = [sys.executable, "-m", "continuity"]
        blocked = subprocess.run([*cli, *base], env=env, capture_output=True)
        self.assertEqual(blocked.returncode, 2)
        self.assertFalse(self.into.exists())
        review = self.reviewed_digest()
        args = [*cli, *base, "--reviewed-sha256", review]
        attempted = subprocess.run(args, env=env, capture_output=True)
        self.assertEqual(attempted.returncode, 7, attempted.stderr or attempted.stdout)
        first = json.loads(attempted.stdout)
        self.assertEqual(first["workspace"], str(self.into.resolve()))
        duplicate = subprocess.run(args, env=env, capture_output=True, check=True)
        self.assertTrue(json.loads(duplicate.stdout)["already_imported"])
        self.assertEqual(witness.read_text().splitlines(), [str(self.into.resolve())])
        failure.unlink()
        env["CONTINUITY_OWNER"] = first["token"]
        retry = [*cli, "--db", str(self.receiver_db), "resume-handoff", self.task, "--runtime", "codex"]
        completed = subprocess.run(retry, env=env, capture_output=True, check=True)
        self.assertEqual(json.loads(completed.stdout)["workspace"], first["workspace"])
        self.assertEqual(witness.read_text().splitlines(), [str(self.into.resolve())] * 2)
        (self.into / "calc.py").write_text("VALUE = 99\n")
        dirty = subprocess.run(retry, env=env, capture_output=True)
        self.assertEqual(dirty.returncode, 2)
        self.assertIn(b"differs from the checkpoint", dirty.stderr)
        worktrees = git(self.clone, "worktree", "list", "--porcelain")
        self.assertEqual(sum(line.startswith(b"worktree ") for line in worktrees.splitlines()), 2)

    def test_discover_remote_checkpoints_by_task(self):
        self.connect_remote()
        self.remote_command("publish-handoff", self.bundle, "--reviewed-sha256", self.reviewed_digest())
        found = self.remote_command("list-handoffs", "--task", self.task, repository=self.clone)
        self.assertEqual(found[0]["task"], self.task)
        self.assertEqual(found[0]["checkpoint"], self.record["artifact"]["id"])
        self.assertEqual(found[0]["objective"], "Continue fixture")
        self.assertEqual(self.remote_command("list-handoffs", "--task", "0" * 32, repository=self.clone), [])
