/**
 * OJ-SKILLS editor autosave: save 600 ms after the last key, write nothing when the text equals
 * what the engine holds (the dirty flag never trusts an editor's change event), and a line
 * that never says "Saved" unless the engine holds exactly the text on screen.
 *
 * Pure: the save call and the clock are injected, so a unit test drives it with no browser.
 */

export const AUTOSAVE_DELAY_MS = 600;

export interface SkillDraft {
	description: string;
	body: string;
}

export type SaveOutcome<C> =
	| { ok: true; updatedAt: string | null }
	| { ok: false; conflict: C }
	| { ok: false; error: string };

export type AutosaveStatus<C> =
	| { kind: 'saved' }
	| { kind: 'pending' }
	| { kind: 'saving' }
	| { kind: 'failed'; reason: string }
	| { kind: 'conflict'; theirs: C };

export interface AutosaveDeps<C> {
	save: (draft: SkillDraft, expectedUpdatedAt: string | null) => Promise<SaveOutcome<C>>;
	onStatus: (status: AutosaveStatus<C>) => void;
	delayMs?: number;
	setTimer?: (fn: () => void, ms: number) => unknown;
	clearTimer?: (handle: unknown) => void;
}

export interface Autosave<C> {
	/** The text on screen changed (or may have: the editor fired an event). */
	edit: (draft: SkillDraft) => void;
	/** Save now if anything is unsaved (blur, close, switching skill). */
	flush: () => Promise<void>;
	/** The engine now holds `draft` at `updatedAt` (a load, a restore, a chosen conflict side). */
	reset: (draft: SkillDraft, updatedAt: string | null) => void;
	/** A conflict was settled by keeping mine: save it over theirs. */
	keepMine: (theirsUpdatedAt: string | null) => Promise<void>;
	dirty: () => boolean;
	dispose: () => void;
}

export const sameDraft = (a: SkillDraft, b: SkillDraft): boolean =>
	a.description === b.description && a.body === b.body;

/** The words under the editor. "Saved" only for the saved kind; a failure always says why. */
export function autosaveLine<C>(status: AutosaveStatus<C>): string {
	switch (status.kind) {
		case 'saved':
			return 'Saved';
		case 'pending':
			return 'Not saved yet';
		case 'saving':
			return 'Saving';
		case 'failed':
			return `Not saved: ${status.reason}`;
		case 'conflict':
			return 'Not saved: changed somewhere else, pick a version';
		default: {
			const _exhaustive: never = status;
			throw new Error(`Unhandled autosave status: ${JSON.stringify(_exhaustive)}`);
		}
	}
}

export function createAutosave<C>(
	initial: SkillDraft,
	initialUpdatedAt: string | null,
	deps: AutosaveDeps<C>
): Autosave<C> {
	const delay = deps.delayMs ?? AUTOSAVE_DELAY_MS;
	const setTimer = deps.setTimer ?? ((fn, ms) => setTimeout(fn, ms));
	const clearTimer = deps.clearTimer ?? ((h) => clearTimeout(h as ReturnType<typeof setTimeout>));
	let saved: SkillDraft = { ...initial };
	let draft: SkillDraft = { ...initial };
	let updatedAt = initialUpdatedAt;
	let timer: unknown = null;
	let inFlight: Promise<void> | null = null;
	let conflicted = false;
	let disposed = false;

	const status = (s: AutosaveStatus<C>): void => {
		if (!disposed) deps.onStatus(s);
	};
	const cancelTimer = (): void => {
		if (timer !== null) clearTimer(timer);
		timer = null;
	};

	/** Reads `updatedAt` when it runs, so a save queued behind another sends the newer stamp. */
	async function write(): Promise<void> {
		if (disposed || conflicted || sameDraft(draft, saved)) return;
		const sent = { ...draft };
		status({ kind: 'saving' });
		let outcome: SaveOutcome<C>;
		try {
			outcome = await deps.save(sent, updatedAt);
		} catch (error) {
			outcome = { ok: false, error: error instanceof Error ? error.message : String(error) };
		}
		if (outcome.ok) {
			saved = sent;
			updatedAt = outcome.updatedAt;
			if (sameDraft(draft, saved)) status({ kind: 'saved' });
			else schedule();
		} else if ('conflict' in outcome) {
			conflicted = true;
			status({ kind: 'conflict', theirs: outcome.conflict });
		} else {
			status({ kind: 'failed', reason: outcome.error });
		}
	}

	function run(): Promise<void> {
		cancelTimer();
		const next = (inFlight ?? Promise.resolve()).then(write);
		inFlight = next.finally(() => {
			if (inFlight === next) inFlight = null;
		});
		return next;
	}

	function schedule(): void {
		cancelTimer();
		if (conflicted || disposed) return;
		if (sameDraft(draft, saved)) {
			status({ kind: 'saved' });
			return;
		}
		status({ kind: 'pending' });
		timer = setTimer(() => {
			timer = null;
			void run();
		}, delay);
	}

	return {
		edit(next) {
			draft = { ...next };
			schedule();
		},
		async flush() {
			if (conflicted || sameDraft(draft, saved)) return;
			await run();
		},
		reset(next, at) {
			cancelTimer();
			conflicted = false;
			saved = { ...next };
			draft = { ...next };
			updatedAt = at;
			status({ kind: 'saved' });
		},
		async keepMine(theirsUpdatedAt) {
			conflicted = false;
			updatedAt = theirsUpdatedAt;
			await run();
		},
		dirty: () => !sameDraft(draft, saved),
		dispose() {
			cancelTimer();
			disposed = true;
		}
	};
}
