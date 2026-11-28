/**
 * PERFMODE-16122, the Gig side of the carry: which deck's track carries
 * over when Gig is left for Library or Player, and how it comes back.
 *
 * Pure policy here (`pickCarry`, `planCarryBack`); the engine wiring is the
 * small `createGigExitPlan` / `carryBackToGig` pair the route calls.
 */
import type { CarryPlayback, GigCarry, GigExitPlan } from '$lib/rb/gig-engine-park';

type DeckId = 1 | 2 | 3 | 4;
const DECKS: readonly DeckId[] = [1, 2, 3, 4];

export interface CarryDeckRead {
	stable_id: string | null;
	playing: boolean;
	is_master: boolean;
	position_ms: number;
	duration_ms: number | null;
	title?: string | null;
}

/** The master deck if it is playing, else the first playing deck; null when
 * nothing plays (a paused room has nothing to continue). */
export function pickCarry(read: (deck: DeckId) => CarryDeckRead): GigCarry | null {
	const playing = DECKS.filter((deck) => {
		const state = read(deck);
		return state.stable_id !== null && state.playing && (state.duration_ms ?? 0) > 0;
	});
	const deck = playing.find((d) => read(d).is_master) ?? playing[0];
	if (deck === undefined) return null;
	const state = read(deck);
	return {
		deck,
		stable_id: state.stable_id as string,
		position_ms: state.position_ms,
		duration_ms: state.duration_ms as number,
		playing: true,
		title: state.title ?? null
	};
}

export type CarryBackStep =
	| { type: 'seek'; deck: DeckId; position_ms: number; exact: true }
	| { type: 'play'; deck: DeckId; playing: true };

/**
 * Where the carried deck goes on a return to Gig: to the library playback's
 * position, playing if it still plays. With no library playback (it never
 * started, or the library moved on to another track) the deck resumes where
 * it was left, playing as it was.
 */
export function planCarryBack(carry: GigCarry, playback: CarryPlayback | null): CarryBackStep[] {
	const now = playback?.read() ?? { position_ms: carry.position_ms, playing: carry.playing };
	const steps: CarryBackStep[] = [
		{ type: 'seek', deck: carry.deck, position_ms: Math.round(now.position_ms), exact: true }
	];
	if (now.playing) steps.push({ type: 'play', deck: carry.deck, playing: true });
	return steps;
}

export interface GigCarryDeps {
	read(deck: DeckId): CarryDeckRead;
	pause(deck: DeckId): Promise<void>;
	dispatch(step: CarryBackStep): Promise<unknown>;
	reportError(message: string): void;
	now(): number;
	sleep(ms: number): Promise<void>;
}

/** PERFMODE-16526: the light player handover (gig-light-handover.ts), injected. */
export type GigHandOver = (
	carry: GigCarry,
	pauseDecks: () => Promise<void>,
	reportError: (message: string) => void
) => Promise<unknown>;

export function createGigExitPlan(
	deps: Pick<GigCarryDeps, 'read' | 'pause' | 'reportError'> & { handOver?: GigHandOver },
	teardown: () => void,
	graceMs: number
): GigExitPlan {
	const pauseDecks = async (): Promise<void> => {
		const pausing = DECKS.filter((deck) => deps.read(deck).playing).map((deck) =>
			deps.pause(deck).catch((error: unknown) => {
				deps.reportError(`Library hold: could not pause deck ${deck} (${String(error)})`);
			})
		);
		await Promise.all(pausing);
	};
	const plan: GigExitPlan = {
		teardown,
		graceMs,
		readCarry: () => pickCarry(deps.read),
		pauseDecks: () => void pauseDecks()
	};
	const handOver = deps.handOver;
	if (handOver !== undefined) {
		plan.handOver = (carry) =>
			handOver(carry, pauseDecks, deps.reportError).then(
				() => undefined,
				(error: unknown) => {
					deps.reportError(`Light player handover failed (${String(error)})`);
				}
			);
	}
	return plan;
}

/** How long a return waits for the carried deck to hold its track again. */
export const CARRY_BACK_WAIT_MS = 20_000;

/** On a return to Gig: once the carried deck holds its track, seek it to where
 * the library playback is NOW and play, then stop the library playback. The
 * library keeps the room playing until the deck has been told to play: after
 * the grace the deck reloads its track first (about 1.5 s), so a position read
 * at return would jump back and an early stop would leave a gap. */
export async function carryBackToGig(
	carry: GigCarry,
	playback: CarryPlayback | null,
	deps: GigCarryDeps
): Promise<void> {
	const deadline = deps.now() + CARRY_BACK_WAIT_MS;
	while (deps.read(carry.deck).stable_id !== carry.stable_id) {
		if (deps.now() >= deadline) {
			deps.reportError(
				`Deck ${carry.deck} did not get ${carry.stable_id} back within ${CARRY_BACK_WAIT_MS / 1000} s`
			);
			return;
		}
		await deps.sleep(100);
	}
	for (const step of planCarryBack(carry, playback)) await deps.dispatch(step);
	playback?.stop();
}
