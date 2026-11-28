/**
 * Shared booth, the mirror's feed from the engine-backed store (slice S2b, contract v3
 * "Frontend"). Adapts `BoothStore` (S1b, `booth.svelte.ts`: one stream to this laptop's engine)
 * to `BoothMirrorFeed`, the narrow interface `booth-mirror.svelte.ts` consumes. No decisions:
 * the engine holds the booth, the store re-emits what it pushes, this only routes events.
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 B2BBOOTH-35 the mirror runs on the engine's push stream.
 *     [if] the engine pushes a committed op, a partner control or a position [then] the mirror's matching listener gets it, unchanged
 *     [if] a new epoch arrives [then] the mirror's epoch listener fires (cseq starts again)
 *     [if] the engine has not named this laptop's side or role yet [then] the snapshot says so (null), never a default
 *   ✔︎ ✅ 🎯 B2BBOOTH-37 the audio laptop's page posts its position samples to its own engine.
 *     [if] the mirror sends a sample [then] the store's sendPosition gets deck, frames, rate and the sample's own Link time
 *   ✔︎ B2BBOOTH-102 a late consumer starts from the store's catch-up and every later op carries its seq.
 *     [if] the mirror installs after the snapshot was pushed [then] catchUp has its ops, both sides' controls and the positions
 *     [if] a committed op is routed [then] the listener gets its seq beside it
 */

import type { BoothStore } from './booth.svelte';
import type { BoothMirrorFeed, BoothFeedPosition, BoothProposeResult } from './booth-mirror.svelte';
import type { BoothSide, BoothTrace } from './booth-protocol';
import type { BoothControl, BoothOp } from './booth-remote';

/** The slice of `BoothStore` the feed reads (tests pass a fake). */
export type BoothFeedStore = Pick<
	BoothStore,
	'view' | 'subscribe' | 'propose' | 'sendControl' | 'sendPosition' | 'catchUp'
>;

type Listeners<T extends unknown[]> = Set<(...args: T) => void>;

function _on<T extends unknown[]>(set: Listeners<T>, cb: (...args: T) => void): () => void {
	set.add(cb);
	return () => set.delete(cb);
}

export interface BoothFeedHandle {
	feed: BoothMirrorFeed;
	/** Stop routing store events (the store keeps running). */
	close(): void;
}

export function boothMirrorFeed(store: BoothFeedStore): BoothFeedHandle {
	const committed: Listeners<[BoothOp, number, BoothSide]> = new Set();
	const controls: Listeners<[BoothControl, BoothTrace | undefined]> = new Set();
	const positions: Listeners<[BoothFeedPosition]> = new Set();
	const epochs: Listeners<[]> = new Set();
	const refusals: Listeners<[string, number | null]> = new Set();
	const states: Listeners<[]> = new Set();

	const close = store.subscribe((event) => {
		switch (event.type) {
			case 'op':
				for (const cb of committed)
					cb(event.committed.op as BoothOp, event.committed.seq, event.committed.by as BoothSide);
				return;
			case 'control':
				for (const cb of controls) cb(event.control as BoothControl, event.trace);
				return;
			case 'position':
				for (const cb of positions) cb(event.position);
				return;
			case 'epoch':
				for (const cb of epochs) cb();
				for (const cb of states) cb();
				return;
			case 'refusal':
				for (const cb of refusals) cb(event.reason, event.pid ?? null);
				return;
			case 'state':
			case 'settings':
			case 'units':
			case 'decks':
				for (const cb of states) cb();
				return;
			default: {
				const _exhaustive: never = event;
				throw new Error(`booth feed: unhandled event ${JSON.stringify(_exhaustive)}`);
			}
		}
	});

	const feed: BoothMirrorFeed = {
		snapshot: () => ({
			state: store.view.state,
			side: store.view.side,
			role: store.view.role,
			two_outputs: store.view.settings?.two_outputs ?? false
		}),
		unit: (unit) => {
			const view = store.view.units[unit];
			return { holder: view.holder, locked: view.locked };
		},
		propose: async (op): Promise<BoothProposeResult> => {
			const result = await store.propose(op);
			return { refused: result.refused, pid: result.pid };
		},
		sendControl: (control) => store.sendControl(control),
		sendPosition: (sample) =>
			store.sendPosition(sample.deck, sample.pos_frames, sample.rate, sample.at_link_us),
		catchUp: () => {
			const caught = store.catchUp();
			return {
				seq: caught.seq,
				ops: caught.ops.map((c) => ({ seq: c.seq, op: c.op as BoothOp, by: c.by as BoothSide })),
				controls: caught.controls,
				positions: caught.positions,
				side: store.view.side
			};
		},
		onCommitted: (cb) => _on(committed, cb),
		onControl: (cb) => _on(controls, cb),
		onPosition: (cb) => _on(positions, cb),
		onEpoch: (cb) => _on(epochs, cb),
		onRefusal: (cb) => _on(refusals, cb),
		onStateChange: (cb) => _on(states, cb)
	};
	return { feed, close };
}
