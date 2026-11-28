/**
 * LINK-33: ONE requestAnimationFrame loop for every Link phase meter on screen
 * (the B2B panel's meter and the mini meter in the LINK button). Each mounted
 * meter takes a reference while Link is live; the first starts the loop, the
 * last stops it. The frame writes `linkPhase.activeBeat` only when the beat
 * index changes (a few times a second), and `phaseFrame` is one hoisted
 * function, so a frame with no beat change allocates and invalidates nothing.
 */
import { linkBeatNow } from '$lib/rb/link/link-beat-now';
import { linkSession } from '$lib/rb/link/link-session-state.svelte';
import { LINK_QUANTUM_DEFAULT, phaseInQuantum } from '$lib/rb/link/link-view';

/** -1 = nothing lit. */
export const linkPhase = $state({ activeBeat: -1 });

let users = 0;
let raf = 0;

function phaseFrame(now: number): void {
	const quantum = linkSession.quantum > 0 ? linkSession.quantum : LINK_QUANTUM_DEFAULT;
	const beat = linkBeatNow(now);
	const next = beat === null ? -1 : Math.floor(phaseInQuantum(beat, quantum));
	if (next !== linkPhase.activeBeat) linkPhase.activeBeat = next;
	raf = requestAnimationFrame(phaseFrame);
}

/** Take a reference on the shared loop; call the returned function to release it. */
export function acquireLinkPhaseClock(): () => void {
	users += 1;
	if (users === 1) raf = requestAnimationFrame(phaseFrame);
	let released = false;
	return () => {
		if (released) return;
		released = true;
		users -= 1;
		if (users === 0) {
			cancelAnimationFrame(raf);
			raf = 0;
			linkPhase.activeBeat = -1;
		}
	};
}

/** For tests and the perf register: how many meters hold the loop, and whether it runs. */
export function linkPhaseClockStats(): { users: number; running: boolean } {
	return { users, running: raf !== 0 };
}
