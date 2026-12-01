"""Audit every package version in uv.lock for known vulnerabilities.

A lockfile can hold different versions of one package for different Python
versions or platforms. pip-audit skips entries that don't apply to the machine
it runs on, so this audits all of them, regardless of environment markers.
"""

import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

PIP_AUDIT = "pip-audit@2.10.1"


def batches(lock: dict) -> list[list[str]]:
    """Group pins so that no group names the same package twice."""
    versions: dict[str, set[str]] = {}
    for package in lock["package"]:
        if "registry" in package["source"]:  # skips this project itself
            versions.setdefault(package["name"], set()).add(package["version"])
    ordered = {name: sorted(found) for name, found in sorted(versions.items())}
    depth = max(map(len, ordered.values()), default=0)
    return [
        [f"{name}=={found[i]}" for name, found in ordered.items() if i < len(found)]
        for i in range(depth)
    ]


def main(path: str = "uv.lock") -> int:
    groups = batches(tomllib.loads(Path(path).read_text(encoding="utf-8")))
    if not groups:
        print(f"No packages found in {path}", file=sys.stderr)
        return 1
    status = 0
    with tempfile.TemporaryDirectory() as folder:
        for number, pins in enumerate(groups, 1):
            requirements = Path(folder) / f"requirements-{number}.txt"
            requirements.write_text("\n".join(pins) + "\n", encoding="utf-8")
            print(f"Auditing group {number} of {len(groups)}: {len(pins)} packages", flush=True)
            command = ["uvx", PIP_AUDIT, "--no-deps", "--disable-pip", "-r", str(requirements)]
            # Fixed program; the only input is this repository's own lockfile.
            status |= subprocess.run(command, check=False).returncode  # noqa: S603
    return 1 if status else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
