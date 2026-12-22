# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Hook body for coding agents working in this checkout (Claude Code, Codex, OpenCode).

Reads one tool event as JSON on stdin, in the Claude Code hook schema. Before an edit it
refuses protected paths; after an edit it reminds the agent to refresh a stale release-asset
checksum. Prints a blocking decision as JSON when it has something to say, nothing otherwise.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "dependencies" / "ASSETS.json"
TRACKED_DEPENDENCIES = {"README.md", "PINNED.md", "ASSETS.json"}
PATH_KEYS = ("file_path", "filePath", "notebook_path", "path")
PATCH_TARGET = re.compile(r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.M)


def targets(event: dict) -> list[Path]:
    """Every file the tool call names, resolved against the session's working directory."""
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    names = [tool_input[k] for k in PATH_KEYS if isinstance(tool_input.get(k), str)]
    for value in tool_input.values():
        if isinstance(value, str):
            names += PATCH_TARGET.findall(value)
    cwd = Path(event.get("cwd") or ROOT)
    return [(cwd / name.strip()).resolve() for name in names if name.strip()]


def _inside(path: Path) -> Path | None:
    try:
        return path.relative_to(ROOT)
    except ValueError:
        return None


def refusal(path: Path) -> str | None:
    """Why an edit to `path` is not allowed, or None when it is."""
    rel = _inside(path)
    if rel is None:
        return None
    if rel.name == ".env":
        return (
            f"{rel} holds local credentials and model settings; agents do not edit it. "
            "Change .env.example for a new setting and tell the user what to set."
        )
    if rel.parts[:1] == ("dependencies",) and rel.as_posix() not in {
        f"dependencies/{name}" for name in TRACKED_DEPENDENCIES
    }:
        return (
            f"{rel} is a downloaded upstream checkout that setup overwrites. Make the change "
            "as a patch under third_party/patches/ (see the update-release-assets skill)."
        )
    return None


def stale_asset(path: Path) -> str | None:
    """A reminder when `path` is a release asset whose recorded checksum no longer matches."""
    rel = _inside(path)
    if rel is None or not path.is_file():
        return None
    try:
        expected = json.loads(ASSETS.read_text(encoding="utf-8")).get(rel.as_posix())
    except (OSError, ValueError):
        return None
    if expected is None or hashlib.sha256(path.read_bytes()).hexdigest() == expected:
        return None
    return (
        f"{rel} is a checksummed release asset and no longer matches dependencies/ASSETS.json. "
        "Before finishing, follow the update-release-assets skill."
    )


def decide(event: dict) -> str | None:
    check = stale_asset if event.get("hook_event_name") == "PostToolUse" else refusal
    reasons = [reason for reason in map(check, targets(event)) if reason]
    return " ".join(dict.fromkeys(reasons)) or None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    reason = decide(event)
    if reason is None:
        return 0
    out = {"decision": "block", "reason": reason}
    if event.get("hook_event_name") != "PostToolUse":
        out["hookSpecificOutput"] = {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
