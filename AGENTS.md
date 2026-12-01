# pi-auto-compact

Per-model compact-before-expiry rules for pi-cached-compaction, plus the cache probes and logs that justify them. `README.md` explains the rules and their evidence.

- `lifetimes.json` is the only place a rule lives. Change it there and run `scripts/apply.py` on each Mac (this one and the work Mac, `ssh work-mac`). Never hand-edit `modelOverrides.*.promptCache` in `models.json`.
- Never commit `~/.pi/agent/models.json` or a copy of it: it holds API keys.
- The 20-second `leadSeconds` matches `EXPIRY_LEAD_MS` in pi-cached-compaction (the bradley-mankoff fork of 0.2.0, `~/Developer/projects/pi-cached-compaction`). If the fork moves to a newer upstream, check that constant again.
- Pi stays at 1.3 because Archon depends on it. Do not run `pi update self` to fix a cache problem.
- A cache measurement is one fresh session: write, one uninterrupted sleep, one probe. Never poll; every hit refreshes the cache. Use thinking off and a separate `PREFIX_FILE` for runs in parallel.
- Ask the Boss before probing Codex Sol again.
- Commits use `52721920+bradley-mankoff@users.noreply.github.com`; this repo is public.
