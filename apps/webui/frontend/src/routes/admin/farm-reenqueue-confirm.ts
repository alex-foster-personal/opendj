/**
 * Two-step re-enqueue for the Backstage farm-jobs panel (issue #15547, parent
 * #11243): the first click arms a confirm for one row, the second runs the
 * re-enqueue, the same deliberate gate as account delete
 * (`$lib/account/overlay.svelte.ts` confirmingDelete).
 *
 * Plain state, no runes, so the node unit harness can drive it. The panel
 * mirrors each new snapshot into its own `$state` through `onChange`. The
 * re-enqueue itself is injected; the panel passes the jobs store's.
 */
import { type Job, reenqueueRefusal } from '$lib/rb/jobs-store.svelte';

export interface FarmReenqueueState {
	/** The row armed for its second click, or null. */
	readonly confirmingId: string | null;
	/** The last refusal, shown as the engine worded it, or null. */
	readonly error: string | null;
}

export type ReenqueueCall = (id: string) => Promise<unknown>;

export const FARM_REENQUEUE_IDLE: FarmReenqueueState = { confirmingId: null, error: null };

/** The refusal as the engine worded it: an ApiError's message is the 409's
 * `detail` text, kept verbatim rather than replaced by "action failed". */
function refusalText(exc: unknown): string {
	return exc instanceof Error ? exc.message : String(exc);
}

export function farmReenqueueConfirm(
	onChange: (state: FarmReenqueueState) => void = () => undefined
) {
	let state: FarmReenqueueState = FARM_REENQUEUE_IDLE;
	const set = (next: FarmReenqueueState): void => {
		state = next;
		onChange(state);
	};
	return {
		get state(): FarmReenqueueState {
			return state;
		},
		/** First click. Returns the refusal for a job that cannot re-enqueue
		 * (and arms nothing), or null once the row is armed. */
		ask(job: Pick<Job, 'id' | 'status'>): string | null {
			const refusal = reenqueueRefusal(job);
			if (refusal !== null) return refusal;
			set({ confirmingId: job.id, error: null });
			return null;
		},
		/** Stand down without re-enqueueing anything. */
		cancel(): void {
			set({ ...state, confirmingId: null });
		},
		/** Second click. Runs `reenqueue` only for the armed row; true when it ran clean. */
		async confirm(job: Pick<Job, 'id' | 'status'>, reenqueue: ReenqueueCall): Promise<boolean> {
			if (state.confirmingId !== job.id) return false;
			set({ confirmingId: null, error: null });
			try {
				await reenqueue(job.id);
				return true;
			} catch (exc) {
				set({ confirmingId: null, error: refusalText(exc) });
				return false;
			}
		}
	};
}
