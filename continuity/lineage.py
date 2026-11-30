"""Compare ordered checkpoint claims against locally saved snapshot identities."""


def relationship(local, incoming, *, has_ancestry):
    local_positions = {item["id"]: i for i, item in enumerate(local)}
    incoming_positions = {item["id"]: i for i, item in enumerate(incoming)}
    shared = local_positions.keys() & incoming_positions.keys()
    for checkpoint in shared:
        if local[local_positions[checkpoint]] != incoming[incoming_positions[checkpoint]]:
            return "checkpoint_collision", None
    if local[-1] == incoming[-1]:
        return "already_applied", None
    if incoming[-1]["id"] in local_positions:
        return "older", None
    if not has_ancestry or not shared:
        return "ancestry_unavailable", None
    local_head_position = incoming_positions.get(local[-1]["id"])
    if local_head_position is None:
        return "divergent", None
    count = min(len(local), local_head_position + 1)
    if local[-count:] != incoming[local_head_position + 1 - count:local_head_position + 1]:
        return "divergent", None
    merged = local[:-count] + incoming
    if len({item["id"] for item in merged}) != len(merged):
        return "divergent", None
    return "successor", merged[:-1]
