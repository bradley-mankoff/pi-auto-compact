// Pi extension used only by `scripts/apply.py --check`. It prints every model
// that declares a prompt-cache lifetime, as one JSON line on stdout, and exits
// at session start, before Pi sends any request. Reading the live registry is
// the point: it shows what Pi resolved after models.json overrides and
// extension providers (claude-bridge, the Codex seats), which reading
// models.json by hand would not.
import { writeSync } from "node:fs";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default function checkLifetimes(pi: ExtensionAPI) {
	pi.on("session_start", (_event, ctx) => {
		const rows = ctx.modelRegistry
			.getAll()
			.filter((model) => model.promptCache !== undefined)
			.map((model) => ({ model: `${model.provider}/${model.id}`, promptCache: model.promptCache }));
		// writeSync, not console.log: process.exit can drop buffered pipe output.
		writeSync(1, `PI_AUTO_COMPACT_LIFETIMES ${JSON.stringify(rows)}\n`);
		process.exit(0);
	});
}
