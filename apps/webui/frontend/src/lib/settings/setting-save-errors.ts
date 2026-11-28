/**
 * Where a settings write that failed on disk is reported (PR #4014, Sol P1
 * r4167041271). apply.ts reports here instead of importing the toast store
 * itself, which would add one more importer to the most-imported module in the
 * frontend (frontend.max_fan_in). app-init.ts, which already owns a toast
 * import, installs the toast sink at boot. Until then, the failure goes to
 * console.error, never nowhere.
 */
type SettingSaveErrorSink = (message: string, cause: unknown) => void;

let sink: SettingSaveErrorSink = (message, cause) => {
	console.error(`[settings] ${message}`, cause);
};

/** While a Cmd K pick is in flight, save failures also reach runAction's error line. */
let saveWatchDepth = 0;
const saveWatchMessages: string[] = [];

export interface SettingSaveWatch {
	end: () => string | null;
}

export function beginSettingSaveWatch(): SettingSaveWatch {
	const from = saveWatchMessages.length;
	saveWatchDepth += 1;
	return {
		end: () => {
			saveWatchDepth = Math.max(0, saveWatchDepth - 1);
			return saveWatchMessages[from] ?? null;
		}
	};
}

export function installSettingSaveErrorSink(next: SettingSaveErrorSink): void {
	sink = next;
}

export function reportSettingSaveError(message: string, cause: unknown): void {
	sink(message, cause);
	if (saveWatchDepth > 0) saveWatchMessages.push(message);
}
