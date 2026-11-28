/**
 * Lazy batch fetch of library structure summaries for visible rows (#15210).
 */
import type { LibraryStructureSummary } from '$lib/rb/api-rb';
import { fetchLibraryStructure } from '$lib/rb/api-rb';

export const STRUCTURE_FILL_DEBOUNCE_MS = 150;
export const STRUCTURE_FILL_MAX_IDS = 200;
export const STRUCTURE_FILL_RETRY_MS = 5000;

export interface StructureFillState {
	dueAt: number;
	settled: boolean;
}

export interface StructureFillDeps {
	fetchBatch(ids: string[]): Promise<Record<string, LibraryStructureSummary | null>>;
	onSummary(stable_id: string, summary: LibraryStructureSummary | null): void;
	onError(error: unknown): void;
	now(): number;
	setTimer(fn: () => void, ms: number): unknown;
	clearTimer(handle: unknown): void;
}

export function idsDueForStructure(
	visible: readonly string[],
	state: ReadonlyMap<string, StructureFillState>,
	inFlight: ReadonlySet<string>,
	now: number
): string[] {
	const out: string[] = [];
	for (const id of new Set(visible)) {
		if (out.length === STRUCTURE_FILL_MAX_IDS) break;
		if (inFlight.has(id)) continue;
		const s = state.get(id);
		if (s === undefined || (!s.settled && s.dueAt <= now)) out.push(id);
	}
	return out;
}

export function nextStructureFillState(
	prev: StructureFillState | undefined,
	answered: boolean,
	now: number
): StructureFillState {
	if (answered) return { dueAt: Number.POSITIVE_INFINITY, settled: true };
	return { dueAt: now + STRUCTURE_FILL_RETRY_MS, settled: false };
}

export class StructureFiller {
	readonly #deps: StructureFillDeps;
	#visible: string[] = [];
	readonly #state = new Map<string, StructureFillState>();
	readonly #inFlight = new Set<string>();
	#timer: unknown = null;
	#disposed = false;

	constructor(deps: StructureFillDeps) {
		this.#deps = deps;
	}

	setVisible(ids: readonly string[]): void {
		this.#visible = [...new Set(ids)];
		const keep = new Set(this.#visible);
		for (const id of [...this.#state.keys()]) {
			if (!keep.has(id)) this.#state.delete(id);
		}
		this.#schedule(STRUCTURE_FILL_DEBOUNCE_MS);
	}

	reopen(ids: readonly string[]): void {
		for (const id of ids) {
			if (this.#state.get(id)?.settled === true) this.#state.delete(id);
		}
	}

	nudge(ids: readonly string[]): void {
		this.reopen(ids);
		const keep = new Set(this.#visible);
		for (const id of ids) keep.add(id);
		this.#visible = [...keep];
		this.#schedule(STRUCTURE_FILL_DEBOUNCE_MS);
	}

	dispose(): void {
		this.#disposed = true;
		if (this.#timer !== null) this.#deps.clearTimer(this.#timer);
		this.#timer = null;
	}

	#schedule(ms: number): void {
		if (this.#disposed) return;
		if (this.#timer !== null) this.#deps.clearTimer(this.#timer);
		this.#timer = this.#deps.setTimer(() => {
			this.#timer = null;
			void this.#run();
		}, ms);
	}

	async #run(): Promise<void> {
		const ids = idsDueForStructure(this.#visible, this.#state, this.#inFlight, this.#deps.now());
		if (ids.length > 0) {
			for (const id of ids) this.#inFlight.add(id);
			let batch: Record<string, LibraryStructureSummary | null> | undefined;
			try {
				batch = await this.#deps.fetchBatch(ids);
			} catch (error) {
				this.#deps.onError(error);
			} finally {
				for (const id of ids) this.#inFlight.delete(id);
			}
			if (this.#disposed) return;
			const now = this.#deps.now();
			const visible = new Set(this.#visible);
			for (const id of ids) {
				const answered = batch !== undefined;
				const summary = batch?.[id] ?? null;
				if (answered) this.#deps.onSummary(id, summary);
				if (!visible.has(id)) continue;
				this.#state.set(id, nextStructureFillState(this.#state.get(id), answered, now));
			}
		}
		this.#scheduleNextDue();
	}

	#scheduleNextDue(): void {
		let due = Number.POSITIVE_INFINITY;
		for (const id of this.#visible) {
			const s = this.#state.get(id);
			if (s === undefined && !this.#inFlight.has(id)) due = Math.min(due, 0);
			else if (s !== undefined && !s.settled) due = Math.min(due, s.dueAt);
		}
		if (due === Number.POSITIVE_INFINITY) return;
		this.#schedule(Math.max(0, due - this.#deps.now()));
	}
}

export function structureLessIdsNear<
	Row extends { stable_id: string; structure_summary?: LibraryStructureSummary | null }
>(rows: readonly Row[], startIndex: number, endIndex: number, margin: number): string[] {
	return rows
		.slice(Math.max(0, startIndex - margin), endIndex + margin)
		.filter((r) => r.structure_summary === undefined)
		.map((r) => r.stable_id);
}

export async function fetchAndApplyStructure<
	T extends { stable_id: string; structure_summary?: LibraryStructureSummary | null }
>(
	ids: string[],
	patchRow: (stable_id: string, map: (row: T) => T) => void
): Promise<Record<string, LibraryStructureSummary | null>> {
	const batch = await fetchLibraryStructure(ids);
	for (const id of ids) {
		patchRow(id, (row) => ({ ...row, structure_summary: batch[id] ?? null }));
	}
	return batch;
}
