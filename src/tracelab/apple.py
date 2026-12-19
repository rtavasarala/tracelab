"""Pinned Harbor 0.28.0 extension for offline Apple Container trials."""

from harbor.environments.apple_container import AppleContainerEnvironment

# Run a single signal-aware process in our pinned Python guest. Leaving a
# shell waiting for sleep caused sporadic XPC stop timeouts on Apple 0.9.
IDLE = [
    "python3",
    "-I",
    "-c",
    "import signal,sys; signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); signal.pause()",
]


class OfflineApple(AppleContainerEnvironment):
    @property
    def capabilities(self):
        return super().capabilities.model_copy(update={"disable_internet": True})

    async def _run_container_command(self, args, **kwargs):
        if args[0] == "run":
            from .bench import IMAGE

            if args[-4:] != [IMAGE, "sh", "-c", "sleep infinity"]:
                raise RuntimeError("Expected the pinned Python image and Harbor 0.28 startup")
            args = ["run", "--network", "none", *args[1:-3], *IDLE]
        elif args[0] == "stop":
            args = ["stop", "--time", "1", *args[1:]]
        return await super()._run_container_command(args, **kwargs)


def disposable_ids(guests: list[dict], owned: set[str], image: str) -> list[str]:
    """Only already stopped guests matching both a completed trial and its pinned image."""
    return sorted(
        entry["configuration"]["id"]
        for entry in guests
        if entry["status"] == "stopped"
        and entry["configuration"]["id"] in owned
        and entry["configuration"]["image"]["reference"] == image
    )


def finish_cleanup(job):
    """Recover from Apple 0.9 reporting a late stop after Harbor's initial removal."""
    import json
    import subprocess
    import time

    from .bench import IMAGE

    owned = {
        path.parent.name.lower() + "__env"
        for path in job.glob("tl-*/result.json")
        if json.loads(path.read_text()).get("finished_at")
    }

    def inventory():
        return json.loads(
            subprocess.check_output(["container", "list", "--all", "--format", "json"])
        )

    removed = 0
    for attempt in range(5):
        guests = inventory()
        if not any(g["configuration"]["id"] in owned for g in guests):
            return removed
        finished = disposable_ids(guests, owned, IMAGE)
        if finished:
            subprocess.run(["container", "rm", *finished], check=True, stdout=subprocess.DEVNULL)
            removed += len(finished)
        elif attempt < 4:
            time.sleep(1)
    if any(g["configuration"]["id"] in owned for g in inventory()):
        raise RuntimeError(f"Check leftover containers for {job} before continuing")
    return removed
