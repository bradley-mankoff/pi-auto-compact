#!/usr/bin/env python3
"""Apply lifetimes.json to this Mac's Pi setup, then optionally check it.

What it does, in order:
1. Installs the pi-cached-compaction package named in lifetimes.json if
   settings.json does not list it yet (`pi install ...`), after removing any
   source it replaces, and merges lifetimes.json's cachedCompaction keys into
   settings.json.
2. Expands each rule's models ("*" means every model `pi --list-models`
   shows for that provider on this machine).
3. Writes modelOverrides.<model>.promptCache into models.json, keeping every
   other key. It backs up models.json first and changes nothing when the
   lifetimes are already in place.

Rules live in lifetimes.json rather than here so one file is the source on
both Macs. models.json itself is never committed: it holds API keys.

Usage:
  scripts/apply.py            apply, then check
  scripts/apply.py --dry-run  show what would change, write nothing
  scripts/apply.py --check    only check what Pi resolves now
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
AGENT_DIR = Path(os.environ.get("PI_CODING_AGENT_DIR", Path.home() / ".pi" / "agent"))
MODELS_JSON = AGENT_DIR / "models.json"
SETTINGS_JSON = AGENT_DIR / "settings.json"


def load_rules() -> dict:
    return json.loads((REPO / "lifetimes.json").read_text())


def listed_models() -> dict[str, list[str]]:
    """provider -> model ids, from `pi --list-models` on this machine."""
    out = subprocess.run(["pi", "--list-models"], capture_output=True, text=True, check=True).stdout
    models: dict[str, list[str]] = {}
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            models.setdefault(parts[0], []).append(parts[1])
    return models


def expected_lifetimes(rules: dict, available: dict[str, list[str]]) -> dict[tuple[str, str], dict[str, int]]:
    lead = int(rules["leadSeconds"])
    wanted: dict[tuple[str, str], dict[str, int]] = {}
    for rule in rules["rules"]:
        provider = rule["provider"]
        ids = available.get(provider, []) if rule["models"] == "*" else rule["models"]
        seconds = int(rule["compactAfterMinutes"]) * 60 + lead
        for model_id in ids:
            wanted[(provider, model_id)] = {tier: seconds for tier in rule["tiers"]}
    return wanted


def package_entries() -> list[str]:
    settings = json.loads(SETTINGS_JSON.read_text()) if SETTINGS_JSON.exists() else {}
    return [p if isinstance(p, str) else p.get("source", "") for p in settings.get("packages", [])]


def ensure_package(spec: str, replaces: list[str], dry_run: bool) -> None:
    """Install spec, and remove an older source of the same extension first (two copies would both run)."""
    for entry in package_entries():
        if any(entry.startswith(old) for old in replaces):
            print(f"package: removing {entry} (replaced by {spec})")
            if not dry_run:
                subprocess.run(["pi", "remove", entry], check=True)
    if spec in package_entries():
        print(f"package: {spec} already in {SETTINGS_JSON}")
        return
    print(f"package: installing {spec}")
    if not dry_run:
        subprocess.run(["pi", "install", spec], check=True)


def ensure_settings(wanted: dict, dry_run: bool) -> None:
    """Merge lifetimes.json's cachedCompaction keys into settings.json; runs after pi install, which rewrites that file."""
    data = json.loads(SETTINGS_JSON.read_text()) if SETTINGS_JSON.exists() else {}
    current = data.get("cachedCompaction", {})
    merged = {**current, **wanted}
    if "countdown" in merged and "countdown" not in wanted:
        # The fork's key is unknown to upstream and stops its extension
        # loading, so a settings file from the fork era loses it here.
        del merged["countdown"]
    if merged == current:
        print(f"settings: cachedCompaction already {current}")
        return
    print(f"settings: cachedCompaction {current or None} -> {merged}")
    if dry_run:
        return
    data["cachedCompaction"] = merged
    tmp = SETTINGS_JSON.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    shutil.copymode(SETTINGS_JSON, tmp)
    tmp.replace(SETTINGS_JSON)


def apply(wanted: dict[tuple[str, str], dict[str, int]], dry_run: bool) -> None:
    if MODELS_JSON.exists():
        text = MODELS_JSON.read_text()
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            # Pi accepts comments in models.json; rewriting would drop them, so stop.
            sys.exit(f"{MODELS_JSON} is not plain JSON ({error}); add the overrides by hand.")
    else:
        text, data = "", {}
    providers = data.setdefault("providers", {})
    changes = []
    for (provider, model_id), cache in sorted(wanted.items()):
        override = providers.setdefault(provider, {}).setdefault("modelOverrides", {}).setdefault(model_id, {})
        if override.get("promptCache") != cache:
            changes.append(f"{provider}/{model_id}: {override.get('promptCache')} -> {cache}")
            override["promptCache"] = cache
    if not changes:
        print(f"models.json: all {len(wanted)} lifetimes already in place")
        return
    print(f"models.json: {len(changes)} change(s)")
    for line in changes:
        print(f"  {line}")
    if dry_run:
        return
    if text:
        backup = MODELS_JSON.with_name(f"models.json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(MODELS_JSON, backup)
        print(f"  backup: {backup}")
    tmp = MODELS_JSON.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=4) + "\n")
    if MODELS_JSON.exists():
        shutil.copymode(MODELS_JSON, tmp)
    tmp.replace(MODELS_JSON)


def check(wanted: dict[tuple[str, str], dict[str, int]]) -> bool:
    """Ask Pi itself which lifetimes it resolved, and compare."""
    cmd = [
        "pi", "-p", "--no-session", "-nc", "--no-skills", "--no-tools",
        "-e", str(REPO / "scripts" / "check-lifetimes.ts"),
        "--model", "opencode-go/deepseek-v4.1-flash", "x",
    ]
    out = subprocess.run(cmd, capture_output=True, text=True).stdout
    line = next((l for l in out.splitlines() if l.startswith("PI_AUTO_COMPACT_LIFETIMES ")), None)
    if line is None:
        print("check: Pi printed no lifetimes; output was:\n" + out)
        return False
    resolved = {row["model"]: row["promptCache"] for row in json.loads(line.split(" ", 1)[1])}
    ok = True
    for (provider, model_id), cache in sorted(wanted.items()):
        got = resolved.get(f"{provider}/{model_id}") or {}
        match = all(got.get(tier) == seconds for tier, seconds in cache.items())
        ok &= match
        print(f"  {'ok ' if match else 'BAD'} {provider}/{model_id}: want {cache}, Pi has {got or None}")
    print(f"check: {'all lifetimes resolved' if ok else 'MISMATCH'} ({len(wanted)} models)")
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check", action="store_true", help="only check, change nothing")
    args = parser.parse_args()
    rules = load_rules()
    wanted = expected_lifetimes(rules, listed_models())
    if not args.check:
        ensure_package(rules["package"], rules.get("replaces", []), args.dry_run)
        ensure_settings(rules.get("cachedCompaction", {}), args.dry_run)
        apply(wanted, args.dry_run)
        if args.dry_run:
            return
    sys.exit(0 if check(wanted) else 1)


if __name__ == "__main__":
    main()
