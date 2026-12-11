"""Run pip-audit and fail on any advisory not explicitly accepted below.

pip-audit's own `--ignore-vuln` takes advisory ids, and an unreachable package
(Pillow) collects dozens of them a year; accepting a *package*, with the reason
written down, keeps the list reviewable. Accepted advisories are still printed,
so a change in reachability is visible in every run.

    uv run python scripts/audit_deps.py
"""

from __future__ import annotations

import json
import subprocess
import sys

# package -> why its advisories cannot reach relay. Remove an entry as soon as
# the reason stops being true (here: when fastembed lifts its pin).
ACCEPTED = {
    "pillow": "pulled in by fastembed, which pins <13; relay embeds text only and never decodes an image",
}


def main() -> int:
    proc = subprocess.run(
        ["pip-audit", "--progress-spinner", "off", "-f", "json"],
        capture_output=True,
        text=True,
    )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        sys.stderr.write(proc.stdout + proc.stderr)
        return 2
    failing = 0
    for dep in report.get("dependencies", []):
        for vuln in dep.get("vulns", []):
            name = dep["name"].lower()
            fix = ", ".join(vuln.get("fix_versions") or []) or "none"
            line = f"{dep['name']} {dep['version']} {vuln['id']} (fixed in: {fix})"
            if name in ACCEPTED:
                print(f"accepted  {line} — {ACCEPTED[name]}")
            else:
                failing += 1
                print(f"VULNERABLE {line}")
    print(f"{failing} unaccepted advisories")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
