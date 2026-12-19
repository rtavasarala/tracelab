"""Independent, dependency-free Harbor verifier for synthetic decisions."""

import json
from pathlib import Path


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def correct(payload: bytes, expected: str) -> bool:
    if not 0 < len(payload) <= 1024:
        return False
    try:
        answer = json.loads(payload.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return False
    return answer == {"choice": expected}


def evaluate(path: Path, expected: str) -> int:
    if path.is_symlink() or not path.is_file():
        return 0
    with path.open("rb") as f:
        return int(correct(f.read(1025), expected))


if __name__ == "__main__":
    import socket

    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise RuntimeError("A TraceLab guest requires loopback only")
    gold = Path(__file__).with_name("answer.txt").read_text().strip()
    result = evaluate(Path("/tmp/decision.json"), gold)
    Path("/logs/verifier/reward.txt").write_text(f"{result}\n")
