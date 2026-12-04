# pi-auto-compact

Per-model rules for compacting a Pi session just before its prompt cache goes cold, and the cache measurements behind them.

The compaction itself comes from [pi-cached-compaction](https://github.com/nicobailon/pi-cached-compaction) (Nico Bailon, MIT), installed from npm. It shows a cache countdown in the footer and, when Pi has been idle long enough, compacts from the still-warm cache. The footer shows the time the cache has left: `⏱ 59m` down to `⏱ 2m`, then a seconds ticker under two minutes (`⏱ 1:59` down to `⏱ 0:25`, in the warning color for the last 30 seconds), then `cache cold`. It shows a cache countdown in the footer and, when Pi has been idle long enough, compacts from the still-warm cache. It knows when a cache goes cold only if the model declares a cache lifetime, and Pi's catalog declares none for the routes used here (opencode-go, the ChatGPT Business Codex seats, Claude through pi-claude-bridge). This repo supplies those lifetimes, measured rather than guessed.

## Rules

| Provider and models | Compacts after | Evidence (idle gap after a fresh cache write, measured from log timestamps) |
|---|---|---|
| `opencode-go/deepseek-v4.1-flash` | 29 min | Warm at 3, 6, 7, 8, 10, 12, 15, 20, 25 and 30 min; cold at 35 and 40 min (2026-12-01). One earlier probe was cold at 7.7 min (session `hone1`), which later probes did not repeat. |
| `opencode-go/gpt-6-luna`, `opencode-go/gpt-5.6-luna` | 29 min | `gpt-6-luna`: warm at 30.0 min; cold at 31.1, 32.0, 33.0 and 35.0 min. `gpt-5.6-luna` is not measured and follows the Codex family rule. |
| `opencode-go/muse-spark-1.3-contributor` | 28 min | Warm at 20, 25, 28 and 29.1 min; cold at 30.1 min. |
| `openai-codex/*`, `codex-arivan/*`, `codex-bradley/*` | 29 min | All Codex models share one timer, by decision. `gpt-6.1-sol`: warm at 30, 45, 60, 90 and 120 min, then cold at 120 and 180 min a day later. `gpt-6.1-terra`: warm at 45 and 90 min, then cold at 90, 105 and 120 min. Cache life on the seats varies from day to day, and 29 min sits under every warm result. |
| `claude-bridge/*` | 58 min (1-hour cache) | `claude-haiku-5-5`: warm at 60.1 min in two sessions (`bridge3`, `bridge4`), cold at 79.4 min (`bridge2`). Opus 5.5 follows Anthropic's documented 1-hour tier and is not measured. Only the long tier is declared, so a 5-minute cache that Claude Code reports keeps its 5 minutes. |

Two limits apply to every row. Each edge rests on one or two samples, so a provider under load can evict sooner. And `gpt-6.2-sol` shows no cache reuse at all on Pi 1.3, because Pi sends the system prompt as the Responses `instructions` field, which that model leaves out of its cache. That model gets no countdown until a reply reads from cache. Pi stays at 1.3 because Archon depends on it.

## How a rule becomes a lifetime

`lifetimes.json` holds the rules. `scripts/apply.py` writes each one into `~/.pi/agent/models.json` as `modelOverrides.<model>.promptCache`, with a lifetime of the rule's minutes times 60, plus 20 seconds. The extra 20 seconds exist because pi-cached-compaction compacts 20 seconds before the declared lifetime ends (`EXPIRY_LEAD_MS` in its `index.ts`). So a 29 minute rule is declared as 1760 seconds, and compaction starts at 29:00 of idle time.

pi-cached-compaction compacts before expiry only when all of these hold: Pi is idle with nothing queued, Pi's automatic compaction is on, the context holds at least 140,000 tokens (its `minContextTokens` setting), and its cached path is available. Below 140,000 tokens the cache is left to go cold, because rewriting a small context costs less than writing a summary.

The clock starts from the last reply that read or wrote cache. opencode-go DeepSeek, opencode-go Spark and the Codex seats never report cache writes, so on those models the countdown appears from the second reply on.

Declaring a lifetime would also make these models eligible for Pi's own cache warmer, but the warmer stays off on both Macs by decision (`cacheWarming: "off"` in `settings.json`): idle compaction above is the mechanism, and the warmer gets re-evaluated only when Pi improves it.

## Apply on a Mac

```sh
git clone https://github.com/bradley-mankoff/pi-auto-compact.git
cd pi-auto-compact
scripts/apply.py
```

The script removes `git:github.com/bradley-mankoff/pi-cached-compaction` if present, installs `npm:pi-cached-compaction` if `~/.pi/agent/settings.json` lacks it, and removes the fork-era `cachedCompaction.countdown` key, which upstream does not know and refuses to load with. It expands `"*"` to the models `pi --list-models` shows on that Mac, backs up `models.json`, and writes only the lifetimes that differ. Then it asks Pi which lifetimes it resolved and compares them with the rules. `--dry-run` shows the changes without writing; `--check` only compares. It honours `PI_CODING_AGENT_DIR`, so the Factory's separate agent folder is untouched unless that variable points there.

`models.json` is never committed: it holds API keys.

## Tests

- Footer format, per upstream: the status shows time left (`⏱ 58m` after the reply on a 58 minute rule, down to `⏱ 2m`, then a seconds ticker under two minutes), and clears while Pi is busy. The minutes-only elapsed footer the fork showed (`⏱ 0m/58m`) is gone with the fork.

- `scripts/apply.py --check` loads `scripts/check-lifetimes.ts` into a Pi run that exits at session start, before any request, and compares every model's resolved `promptCache` with the rules. It costs nothing.
- `scripts/e2e-expiry.mjs --model <provider/id> --expect-minutes <n>` drives a real Pi session over RPC past 140,000 tokens of filler, sends nothing more, and passes when Pi compacts on its own within 15 seconds of the rule's minute and the compaction succeeds. It writes every step to `e2e-expiry.jsonl`. One run takes the rule's minutes plus a few.

## Measuring a cache lifetime

`probe-pi.sh` sends a fixed prefix of about 5,700 tokens (`prefix-1200.txt`) with a one-token answer, thinking off and no tools, skills or context files. Each measurement is a fresh session: one write, one uninterrupted wait, one probe. Polling would refresh the cache and spoil the result. A reply that reads more than 1,000 tokens from cache is warm; a reply that reads none is cold. Runs on the same model in parallel use a different prefix file each (`PREFIX_FILE=...`, made by changing the first line of `prefix-1200.txt`), so they cannot share a cache. `probe-ttl.sh` does the same against provider APIs directly.

Every probe is a line in `ttl-probe-pi.jsonl` (this Mac) or `ttl-probe-work.jsonl` (the work Mac). The `probe` label is the planned gap; the real gap is the difference between the two `t` timestamps, and the table above uses the real one.
