"""Say which checks did not run, so that a skip never looks like a pass."""
import os


def skip(name, why):
    """Print a skip, and add it to the count that tools/test-targets.sh ends with. known-gaps.txt lists each name."""
    print(f"SKIP {name}: {why}", flush=True)
    if path := os.environ.get("SKIPPED"):
        with open(path, "a") as file:
            file.write(f"{name}\n")
