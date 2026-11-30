"""Validate and restore portable checkpoints from reviewed local files."""

import base64
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .workspace import ContinuityError, fingerprint, git, index_patch, root


FORMAT = "portable-agent-handoff"
MAX_BYTES = 16 * 1024 * 1024
CONTEXT_LISTS = ("constraints", "decisions", "next_actions", "acceptance")
SECRET_MARKER = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|gh[pousr]_[a-zA-Z0-9]{30,}|"
    rb"github_pat_[a-zA-Z0-9_]{30,}|(?:AKIA|ASIA)[A-Z0-9]{16}|"
    rb"xox[baprs]-[a-zA-Z0-9-]{10,}|sk-(?:proj-)?[a-zA-Z0-9_-]{24,}"
)


def encoded(record):
    return json.dumps(record, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContinuityError("Duplicate field in handoff")
        result[key] = value
    return result


def object_fields(record, keys):
    if not isinstance(record, dict) or record.keys() != set(keys):
        raise ContinuityError("Unexpected handoff fields")
    return record


def hexadecimal(value, lengths):
    if not isinstance(value, str) or len(value) not in lengths or re.fullmatch(r"[0-9a-f]+", value) is None:
        raise ContinuityError("Invalid handoff identifier or checksum")
    return value


def strings(value):
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ContinuityError("Expected a list of strings in handoff")
    return value


def validate_receipt(receipt, digest, version):
    keys = ("id", "snapshot_sha256", "exit", "log_sha256", "environment")
    has_argv = isinstance(receipt, dict) and "command" in receipt
    with_argv = version == 2 or (version == 3 and has_argv)
    object_fields(receipt, keys + (("command",) if with_argv else ()))
    hexadecimal(receipt["id"], (32,))
    hexadecimal(receipt["log_sha256"], (64,))
    if receipt["snapshot_sha256"] != digest or type(receipt["exit"]) is not int:
        raise ContinuityError("Verification receipt does not match the snapshot")
    environment = object_fields(receipt["environment"], ("os", "architecture", "runner_python", "git"))
    if not all(isinstance(value, str) for value in environment.values()):
        raise ContinuityError("Invalid verification environment")
    if with_argv:
        argv = strings(receipt["command"])
        if not argv or not argv[0] or any("\0" in arg for arg in argv):
            raise ContinuityError("Invalid historical verification command")


def safe_path(value):
    components = value.split("/")
    if (any(part.lower() in {"", ".", "..", ".git"} for part in components)
            or "\\" in value or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value)):
        raise ContinuityError("Handoff contains an unsupported path")
    return value


@contextmanager
def staging_index(repository, base):
    with tempfile.TemporaryDirectory(prefix="continuity-handoff-index-") as directory:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(directory) / "index"))
        git(repository, "read-tree", base, env=env)
        yield env


def changed_paths(repository, base, target=None, env=None):
    args = (base, target) if target else ("--cached", base)
    changed = git(repository, "diff", "--name-only", "-z", "--no-renames", *args, "--", env=env)
    return [os.fsdecode(path) for path in changed.split(b"\0") if path]


def screen(data):
    if SECRET_MARKER.search(data):
        raise ContinuityError("Handoff contains text matching a credential pattern")


def screen_files(repository, base, paths, index, env):
    if not paths:
        return
    for path in paths:
        filename = path.rsplit("/", 1)[-1].lower()
        if filename == ".env" or (filename.startswith(".env.") and filename not in {".env.example", ".env.sample"}):
            raise ContinuityError("A changed path is reserved for local credentials")
    before = git(repository, "ls-tree", "-r", "-z", base, "--", *paths, env=env)
    objects = {entry.split(b"\t", 1)[0].split()[2] for entry in before.split(b"\0") if entry}
    objects.update(index[path] for path in paths if path in index)
    remaining = 4 * MAX_BYTES
    for oid in sorted(objects):
        size = int(git(repository, "cat-file", "-s", oid, env=env))
        if size > min(MAX_BYTES, remaining):
            raise ContinuityError("Changed file contents exceed the publication inspection limit")
        screen(git(repository, "cat-file", "blob", oid, env=env))
        remaining -= size


@dataclass(frozen=True)
class Handoff:
    record: dict
    patch: bytes

    @property
    def artifact(self):
        return self.record["artifact"]

    @property
    def payload_digest(self):
        return hashlib.sha256(encoded(self.record)).hexdigest()

    @classmethod
    def from_record(cls, record):
        version = record.get("version") if isinstance(record, dict) else None
        if type(version) is not int or version not in (1, 2, 3) or record.get("format") != FORMAT:
            raise ContinuityError("Unsupported handoff format or version")
        keys = ("format", "version", "task", "objective", "context", "artifact", "verification")
        object_fields(record, keys + (("lineage", "historical_verification") if version == 3 else ()))
        hexadecimal(record["task"], (32,))
        artifact = object_fields(record["artifact"], ("id", "base", "sha256", "selected_untracked",
                                                      "git_binary_patch_base64"))
        hexadecimal(artifact["id"], (32,))
        base = hexadecimal(artifact["base"], (40, 64))
        digest = hexadecimal(artifact["sha256"], (64,))
        if version == 3:
            if not isinstance(record["lineage"], list):
                raise ContinuityError("Invalid checkpoint ancestry")
            seen = {artifact["id"]: digest}
            for ancestor in record["lineage"]:
                object_fields(ancestor, ("id", "sha256"))
                ancestor_id = hexadecimal(ancestor["id"], (32,))
                hexadecimal(ancestor["sha256"], (64,))
                if ancestor_id in seen:
                    raise ContinuityError("Checkpoint ancestry contains a repeated checkpoint")
                seen[ancestor_id] = ancestor["sha256"]
            if not isinstance(record["historical_verification"], list):
                raise ContinuityError("Invalid historical receipts")
            for item in record["historical_verification"]:
                object_fields(item, ("checkpoint", "receipt"))
                checkpoint = hexadecimal(item["checkpoint"], (32,))
                if checkpoint not in seen:
                    raise ContinuityError("Historical receipt does not reference this lineage")
                validate_receipt(item["receipt"], seen[checkpoint], version)
        includes = [safe_path(item) for item in strings(artifact["selected_untracked"])]
        if sorted(set(includes)) != includes:
            raise ContinuityError("Selected paths must be sorted and unique")
        context = object_fields(record["context"], ("note", *CONTEXT_LISTS))
        if not all(isinstance(value, str) and "\0" not in value for value in (context["note"], record["objective"])):
            raise ContinuityError("Missing or invalid handoff notes")
        for key in CONTEXT_LISTS:
            strings(context[key])
        try:
            patch = base64.b64decode(artifact["git_binary_patch_base64"], validate=True)
        except (TypeError, ValueError) as error:
            raise ContinuityError("Invalid handoff patch encoding") from error
        if fingerprint(base, patch) != digest:
            raise ContinuityError("Handoff snapshot checksum is invalid")
        if not isinstance(record["verification"], list):
            raise ContinuityError("Invalid verification receipts")
        for receipt in record["verification"]:
            validate_receipt(receipt, digest, version)
        return cls(record, patch)

    @classmethod
    def read(cls, path):
        with open(path, "rb") as source:
            data = source.read(MAX_BYTES + 2)
        return cls.decode(data.removesuffix(b"\n"))

    @classmethod
    def decode(cls, data):
        if len(data) > MAX_BYTES:
            raise ContinuityError("Handoff exceeds the 16 MiB size limit")
        try:
            return cls.from_record(json.loads(data, object_pairs_hook=unique_pairs))
        except (ValueError, RecursionError) as error:
            raise ContinuityError("Invalid handoff JSON") from error

    @classmethod
    def export(cls, manifest, *, with_check_commands=False, with_lineage=False):
        keys = ("task", "objective", "context", "artifact", "verification")
        record = {key: manifest[key] for key in keys}
        record.update(format=FORMAT, version=2 if with_check_commands else 1)
        if with_lineage:
            record.update(version=3, lineage=manifest["lineage"],
                          historical_verification=manifest.get("historical_verification", []))
        record["context"] = {"note": record["context"]["note"], **{
            key: record["context"].get(key, []) for key in CONTEXT_LISTS
        }}
        digest = record["artifact"]["sha256"]
        record["verification"] = [
            receipt for receipt in record["verification"] if receipt["snapshot_sha256"] == digest
        ]
        if len(encoded(record)) > MAX_BYTES:
            raise ContinuityError("Handoff exceeds the 16 MiB size limit")
        return cls.from_record(record)

    def inspect(self, repository, *, preview_reconcile=False, publication=False, show_patch=False):
        repository = root(repository)
        base = self.artifact["base"]
        resolved = git(repository, "rev-parse", "--verify", f"{base}^{{commit}}").decode().strip()
        if base != resolved:
            raise ContinuityError("Handoff base must identify an exact commit")
        with staging_index(repository, base) as env:
            if self.patch:
                git(repository, "apply", "--cached", "--whitespace=nowarn", "-", data=self.patch, env=env)
            paths = [safe_path(path) for path in changed_paths(repository, base, env=env)]
            required = self.artifact["selected_untracked"]
            blobs = {}
            if paths or required:
                rows = git(repository, "ls-files", "--stage", "-z", "--", *sorted(set(paths + required)), env=env)
                files = {}
                for row in filter(None, rows.split(b"\0")):
                    header, path = row.split(b"\t", 1)
                    mode, oid, _ = header.split()
                    files[os.fsdecode(path)] = mode
                    blobs[os.fsdecode(path)] = oid
                if any(mode not in {b"100644", b"100755"} for mode in files.values()):
                    raise ContinuityError("Handoffs support regular files and executable files")
                if not set(required) <= files.keys():
                    raise ContinuityError("Handoff patch is missing a selected file")
            if index_patch(repository, base, env) != self.patch:
                raise ContinuityError("Handoff patch does not match the canonical Git snapshot")
            if publication:
                screen(encoded(self.record))
                screen(self.patch)
                screen_files(repository, base, paths, blobs, env)
        destination = git(repository, "rev-parse", "HEAD").decode().strip()
        intervening = set(changed_paths(repository, base, destination)) if destination != base else set()
        result = {
            "repository": str(repository), "destination_base": destination, "drifted": destination != base,
            "overlapping_paths": sorted(intervening.intersection(paths)),
            "saved_base": base, "paths": paths, "payload_sha256": self.payload_digest,
            "artifact": {key: value for key, value in self.artifact.items() if key != "git_binary_patch_base64"},
            "objective": self.record["objective"], "context": self.record["context"],
            "verification": self.record["verification"], "verification_source": "sender_reported",
        }
        if preview_reconcile:
            result["reconciliation"], _ = self.reconcile(repository, destination)
        if show_patch:
            result["git_patch"] = self.patch.decode("utf-8", errors="backslashreplace")
        if "lineage" in self.record:
            result["lineage"] = self.record["lineage"]
            result["historical_verification"] = self.record["historical_verification"]
        return result

    def reconcile(self, repository, destination):
        if destination == self.artifact["base"]:
            return {"state": "exact", "snapshot_sha256": self.artifact["sha256"]}, self.patch
        with staging_index(repository, destination) as env:
            if self.patch:
                try:
                    git(repository, "apply", "--cached", "--3way", "--whitespace=nowarn", "-",
                        data=self.patch, env=env)
                except ContinuityError:
                    unmerged = git(repository, "ls-files", "--unmerged", "-z", env=env)
                    conflicts = {os.fsdecode(entry.split(b"\t", 1)[1]) for entry in unmerged.split(b"\0") if entry}
                    return {"state": "conflict" if conflicts else "blocked", "conflict_paths": sorted(conflicts)}, None
            patch = index_patch(repository, destination, env)
        return {"state": "clean", "snapshot_sha256": fingerprint(destination, patch)}, patch
