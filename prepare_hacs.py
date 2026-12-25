"""Fill in the local manifest when the repository owner and name are known."""

import argparse
import json
from pathlib import Path
import re

parser = argparse.ArgumentParser()
parser.add_argument("repository", help="GitHub OWNER/REPOSITORY")
repo = parser.parse_args().repository
if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*/[a-zA-Z0-9_][a-zA-Z0-9_.-]*", repo):
    parser.error("Expected OWNER/REPOSITORY")
path = Path(__file__).resolve().parent / "custom_components/openwrt_iwinfo/manifest.json"
manifest = json.loads(path.read_text(encoding="utf-8"))
manifest.update(
    codeowners=["@" + repo.split("/")[0]],
    documentation=f"https://github.com/{repo}#readme",
    issue_tracker=f"https://github.com/{repo}/issues",
)
path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
