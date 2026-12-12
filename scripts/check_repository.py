"""Report file names and line numbers only, never the matched contents."""

import json
import re
import subprocess
from pathlib import Path

scan = subprocess.check_output(["detect-secrets", "scan"])
issues = []
for name, hits in json.loads(scan)["results"].items():
    issues.extend(f"{name}:{hit['line_number']}: review detected value" for hit in hits)
local = re.compile(r"(?i)(?:\b[A-Z]:[\\/]+|/(?:Users|home|mnt/[a-z])/)[\w .-]+[\\/]")
files = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"])
for name in files.decode("utf-8").split("\0"):
    path = Path(name)
    if path.suffix not in {".py", ".md", ".txt", ".ps1", ".sh", ".toml", ".yml", ".json"} or not path.is_file():
        continue
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if local.search(line):
            issues.append(f"{name}:{index}: absolute local path")
if issues:
    raise SystemExit("\n".join(issues))
print("Repository checks passed")
