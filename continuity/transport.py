"""Publish and retrieve explicitly reviewed handoffs on the selected Git remote."""

from .handoff import Handoff, MAX_BYTES, encoded, hexadecimal
from .workspace import ContinuityError, git, root


NAMESPACE = "refs/portable-handoffs/"


def reference(checkpoint):
    return NAMESPACE + hexadecimal(checkpoint, (32,))


def selected_remote(repository, remote, *, writing=False):
    if not remote or remote.startswith("-") or any(char.isspace() for char in remote):
        raise ContinuityError("Specify a configured Git remote by name")
    fetch_urls = git(repository, "remote", "get-url", "--all", remote).splitlines()
    if len(fetch_urls) != 1:
        raise ContinuityError("Handoff transport requires one fetch URL for the selected remote")
    if writing:
        destinations = git(repository, "remote", "get-url", "--push", "--all", remote).splitlines()
        if destinations != fetch_urls:
            raise ContinuityError("Handoff publication requires one shared fetch and push URL")
    return remote


def advertised(repository, remote, pattern):
    rows = git(repository, "ls-remote", "--refs", "--", remote, pattern).decode().splitlines()
    result = {}
    for row in rows:
        oid, ref = row.split("\t", 1)
        if not ref.startswith(NAMESPACE):
            continue
        checkpoint = ref.removeprefix(NAMESPACE)
        if len(checkpoint) == 32 and all(char in "0123456789abcdef" for char in checkpoint):
            result[ref] = hexadecimal(oid, (40, 64))
    return result


def publish_handoff(repository, remote, handoff, reviewed_sha256):
    repository = root(repository)
    remote = selected_remote(repository, remote, writing=True)
    if reviewed_sha256 != handoff.payload_digest:
        raise ContinuityError("Reviewed SHA-256 does not match this handoff")
    handoff.inspect(repository, publication=True)
    ref = reference(handoff.artifact["id"])
    oid = git(repository, "hash-object", "-w", "--stdin", data=encoded(handoff.record)).decode().strip()
    current = advertised(repository, remote, ref).get(ref)
    already_present = current == oid
    if current and not already_present:
        raise ContinuityError("Remote checkpoint ID already contains another handoff")
    if not already_present:
        try:
            git(repository, "push", "--porcelain", f"--force-with-lease={ref}:", "--", remote, f"{oid}:{ref}")
        except ContinuityError:
            # The receiver can accept before the client sees the acknowledgment.
            if advertised(repository, remote, ref).get(ref) != oid:
                raise
        if advertised(repository, remote, ref).get(ref) != oid:
            raise ContinuityError("Remote did not advertise the uploaded handoff")
    return {"remote": remote, "ref": ref, "object_id": oid, "already_present": already_present,
            "payload_sha256": handoff.payload_digest}


def list_handoffs(repository, remote, *, task=None):
    repository = root(repository)
    remote = selected_remote(repository, remote)
    refs = advertised(repository, remote, f"{NAMESPACE}*")
    if task is None:
        return [{"checkpoint": ref.removeprefix(NAMESPACE), "object_id": oid} for ref, oid in sorted(refs.items())]
    hexadecimal(task, (32,))
    candidates = sorted(refs)
    matches = []
    for offset in range(0, len(candidates), 64):
        batch = candidates[offset:offset + 64]
        git(repository, "fetch", "--no-tags", "--no-write-fetch-head", "--", remote, *batch)
        for ref in batch:
            checkpoint = ref.removeprefix(NAMESPACE)
            handoff = read_remote_handoff(repository, refs[ref], checkpoint)
            if handoff.record["task"] == task:
                matches.append({"checkpoint": checkpoint, "object_id": refs[ref], "task": task,
                                "base": handoff.artifact["base"], "objective": handoff.record["objective"]})
    return matches


def fetch_handoff(repository, remote, checkpoint):
    repository = root(repository)
    remote = selected_remote(repository, remote)
    ref = reference(checkpoint)
    oid = advertised(repository, remote, ref).get(ref)
    if oid is None:
        raise ContinuityError("Remote handoff checkpoint was not found")
    git(repository, "fetch", "--no-tags", "--no-write-fetch-head", "--", remote, ref)
    return read_remote_handoff(repository, oid, checkpoint).record


def read_remote_handoff(repository, oid, checkpoint):
    kind = git(repository, "cat-file", "-t", oid).strip()
    size = int(git(repository, "cat-file", "-s", oid))
    if kind != b"blob" or size > MAX_BYTES:
        raise ContinuityError("Remote handoff is not a supported blob")
    handoff = Handoff.decode(git(repository, "cat-file", "blob", oid))
    if handoff.artifact["id"] != checkpoint:
        raise ContinuityError("Remote ref does not match the handoff checkpoint ID")
    return handoff
