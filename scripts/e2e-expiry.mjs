#!/usr/bin/env node
// End-to-end test of compact-before-expiry for one model.
//
// It drives a real Pi session over RPC: several turns of filler text until the
// context passes pi-cached-compaction's 140k-token floor (minContextTokens),
// then it sends nothing and waits. The test passes when Pi compacts on its own,
// at the rule's minute measured from the last cache-refreshing reply, and the
// compaction finishes. Expected minute = lifetime from the model's promptCache
// minus pi-cached-compaction's 20-second lead.
//
// Two turns at least are needed before the countdown can start: providers that
// never report cache writes (opencode-go DeepSeek, the Codex seats) show cache
// use only from the second request on, and pi-cached-compaction starts its
// clock from the last reply that read or wrote cache.
//
// Usage: node scripts/e2e-expiry.mjs --model opencode-go/deepseek-v4.1-flash --expect-minutes 29
import { spawn } from "node:child_process";
import { appendFileSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";

const args = Object.fromEntries(
	process.argv.slice(2).reduce((pairs, value, index, all) => (value.startsWith("--") ? [...pairs, [value.slice(2), all[index + 1]]] : pairs), []),
);
const model = args.model ?? "opencode-go/deepseek-v4.1-flash";
const expectMinutes = Number(args["expect-minutes"] ?? 29);
const targetTokens = Number(args["target-tokens"] ?? 150_000);
const turns = Number(args.turns ?? 8);
const toleranceSeconds = Number(args["tolerance-seconds"] ?? 15);
const log = args.log ?? join(process.cwd(), "e2e-expiry.jsonl");

const note = (event, data = {}) => {
	const line = { at: new Date().toISOString(), model, event, ...data };
	appendFileSync(log, `${JSON.stringify(line)}\n`);
	console.log(JSON.stringify(line));
};

// Deterministic filler from the system word list, so a rerun sends the same bytes.
const words = readFileSync("/usr/share/dict/words", "utf8").split("\n").filter(Boolean);
let seed = 12345;
const nextWord = () => {
	seed = (seed * 1103515245 + 12345) % 2 ** 31;
	return words[seed % words.length];
};
const filler = (chars) => {
	const parts = [];
	let length = 0;
	while (length < chars) {
		const word = nextWord();
		parts.push(word);
		length += word.length + 1;
	}
	return parts.join(" ");
};

const sessionDir = mkdtempSync(join(tmpdir(), "pi-e2e-expiry-"));
const pi = spawn("pi", ["--mode", "rpc", "--model", model, "--thinking", "off", "-nc", "--no-skills", "--no-tools", "--session-dir", sessionDir], {
	stdio: ["pipe", "pipe", "inherit"],
});
const send = (command) => pi.stdin.write(`${JSON.stringify(command)}\n`);

let turn = 0;
let charsPerToken = 3; // first guess, corrected after the first reply
let firstTurnChars = 0;
let lastRefreshAt; // timestamp of the last reply that read or wrote cache
let contextTokens = 0;
let compactionStartAt;
let finished = false;

const finish = (pass, reason) => {
	if (finished) return;
	finished = true;
	note("result", { pass, reason, sessionDir });
	pi.kill();
	process.exit(pass ? 0 : 1);
};

const nextTurn = () => {
	turn += 1;
	const remaining = Math.max(0, targetTokens - contextTokens);
	const turnsLeft = Math.max(1, turns - turn + 1);
	const chars = Math.max(2000, Math.round((remaining / turnsLeft) * charsPerToken));
	if (turn === 1) firstTurnChars = chars;
	note("prompt", { turn, chars });
	send({ id: `turn-${turn}`, type: "prompt", message: `Filler text for a cache test. Reply with the single word ok.\n\n${filler(chars)}` });
};

const rl = createInterface({ input: pi.stdout });
rl.on("line", (line) => {
	let event;
	try {
		event = JSON.parse(line);
	} catch {
		return;
	}
	if (event.type === "response" && event.success === false) finish(false, `command ${event.command} failed: ${event.error}`);
	if (event.type === "message_end" && event.message?.role === "assistant") {
		const usage = event.message.usage ?? {};
		const prompt = (usage.input ?? 0) + (usage.cacheRead ?? 0) + (usage.cacheWrite ?? 0);
		if (event.message.stopReason === "error") return finish(false, `provider error: ${event.message.errorMessage}`);
		if (turn === 1 && prompt > 0) charsPerToken = Math.max(1, firstTurnChars / prompt);
		contextTokens = prompt;
		if ((usage.cacheRead ?? 0) + (usage.cacheWrite ?? 0) > 0) lastRefreshAt = event.message.timestamp;
		note("reply", { turn, input: usage.input, cacheRead: usage.cacheRead, cacheWrite: usage.cacheWrite, contextTokens, refreshAt: lastRefreshAt && new Date(lastRefreshAt).toISOString() });
	}
	if (event.type === "agent_settled" && compactionStartAt === undefined) {
		if (turn < turns || contextTokens < targetTokens * 0.95 || lastRefreshAt === undefined) {
			if (turn >= turns + 4) return finish(false, `context reached only ${contextTokens} tokens after ${turn} turns`);
			return nextTurn();
		}
		const due = lastRefreshAt + expectMinutes * 60_000;
		note("idle", { contextTokens, compactionDueAt: new Date(due).toISOString() });
		setTimeout(() => finish(false, "no compaction within 5 minutes after the due time"), due - Date.now() + 5 * 60_000);
	}
	if (event.type === "compaction_start") {
		compactionStartAt = Date.now();
		const idleSeconds = lastRefreshAt === undefined ? undefined : (compactionStartAt - lastRefreshAt) / 1000;
		note("compaction_start", { reason: event.reason, idleSeconds, expectedSeconds: expectMinutes * 60 });
	}
	if (event.type === "compaction_end") {
		const idleSeconds = (compactionStartAt - lastRefreshAt) / 1000;
		const onTime = Math.abs(idleSeconds - expectMinutes * 60) <= toleranceSeconds;
		const ok = event.result !== undefined && !event.aborted;
		const usage = event.result?.usage ?? {};
		note("compaction_end", { ok, aborted: event.aborted, errorMessage: event.errorMessage, tokensBefore: event.result?.tokensBefore, summaryInput: usage.input, summaryCacheRead: usage.cacheRead });
		finish(onTime && ok, `compaction started ${idleSeconds.toFixed(1)} s after the last cache refresh (expected ${expectMinutes * 60} s, tolerance ${toleranceSeconds} s); compaction ${ok ? "succeeded" : "failed"}`);
	}
});

pi.stdin.on("error", () => {});
pi.on("exit", (code) => finish(false, `pi exited with code ${code}`));
nextTurn();
