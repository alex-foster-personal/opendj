/** Shared screen/MIDI adapter for the momentary Beat Loop / Roll bank. */

import { deckStates } from '$lib/rb/audio-engine.svelte';
import type { DeckId } from '$lib/rb/deck-id';
import {
	BeatLoopRollPadController,
	type RollPadHoldKey,
	type RollPadTransition
} from '$lib/rb/beat-loop-roll-pads';
import {
	dispatchPerformanceCommand,
	runPerformanceCommandFromUi
} from '$lib/rb/performance-ipc.svelte';
import type { CommandSource } from '$lib/rb/deck-stop-log';
import type { PerformanceUiCommandResult } from '$lib/rb/performance-ipc-types';

const controllers: Record<DeckId, BeatLoopRollPadController> = {
	1: new BeatLoopRollPadController(),
	2: new BeatLoopRollPadController(),
	3: new BeatLoopRollPadController(),
	4: new BeatLoopRollPadController()
};

const generations: Record<DeckId, number> = {
	1: deckStates[1].load_generation,
	2: deckStates[2].load_generation,
	3: deckStates[3].load_generation,
	4: deckStates[4].load_generation
};
const pendingEngages: Record<DeckId, Map<string, Promise<boolean>>> = {
	1: new Map(),
	2: new Map(),
	3: new Map(),
	4: new Map()
};

function holdId(hold: RollPadHoldKey): string {
	return `${hold.source}\u0000${hold.pad}\u0000${hold.identity}`;
}

function syncGeneration(deck: DeckId): void {
	const generation = deckStates[deck].load_generation;
	if (generations[deck] === generation) return;
	controllers[deck].clear();
	pendingEngages[deck].clear();
	generations[deck] = generation;
}

async function runTransition(
	transition: RollPadTransition,
	pressT0Ms: number | undefined,
	source: CommandSource
): Promise<boolean> {
	if (source === 'user-ui') {
		const result: PerformanceUiCommandResult = await runPerformanceCommandFromUi(
			transition.command,
			pressT0Ms,
			undefined,
			'user-ui',
			{ if_load_generation: transition.if_load_generation }
		);
		return result.ok;
	}
	await dispatchPerformanceCommand(transition.command, pressT0Ms, source, undefined, {
		if_load_generation: transition.if_load_generation
	});
	return true;
}

function dispatchTransition(
	deck: DeckId,
	transition: RollPadTransition,
	pressT0Ms: number | undefined,
	source: CommandSource
): void {
	const key = holdId(transition.hold);
	if (transition.command.beats === null) {
		const engage = pendingEngages[deck].get(key) ?? Promise.resolve(true);
		void engage
			.then((ok) => (ok ? runTransition(transition, pressT0Ms, source) : undefined))
			.catch(() => undefined);
		return;
	}

	const engage = runTransition(transition, pressT0Ms, source)
		.then((ok) => {
			if (!ok) {
				for (const cleanup of controllers[deck].reject(transition)) {
					dispatchTransition(deck, cleanup, undefined, source);
				}
			}
			return ok;
		})
		.catch(() => {
			for (const cleanup of controllers[deck].reject(transition)) {
				dispatchTransition(deck, cleanup, undefined, source);
			}
			return false;
		});
	pendingEngages[deck].set(key, engage);
	void engage.finally(() => {
		if (pendingEngages[deck].get(key) === engage) pendingEngages[deck].delete(key);
	});
}

export function pressBeatLoopRoll(
	deck: DeckId,
	key: RollPadHoldKey,
	beats: number,
	pressT0Ms: number | undefined,
	source: CommandSource
): boolean {
	syncGeneration(deck);
	const result = controllers[deck].press(deck, key, beats, deckStates[deck].load_generation);
	if (result.transition !== null) dispatchTransition(deck, result.transition, pressT0Ms, source);
	return result.accepted;
}

export function releaseBeatLoopRoll(
	deck: DeckId,
	key: RollPadHoldKey,
	pressT0Ms: number | undefined,
	source: CommandSource
): void {
	syncGeneration(deck);
	for (const transition of controllers[deck].release(deck, key)) {
		dispatchTransition(deck, transition, pressT0Ms, source);
	}
}

export function releaseBeatLoopRollSource(
	deck: DeckId,
	sourceKey: string,
	pressT0Ms: number | undefined,
	source: CommandSource
): void {
	syncGeneration(deck);
	for (const transition of controllers[deck].releaseSource(deck, sourceKey)) {
		dispatchTransition(deck, transition, pressT0Ms, source);
	}
}

/** Route teardown must not enqueue cleanup into the session it is invalidating. */
export function resetBeatLoopRollRuntime(): void {
	for (const deck of [1, 2, 3, 4] as const) {
		controllers[deck].clear();
		pendingEngages[deck].clear();
		generations[deck] = deckStates[deck].load_generation;
	}
}
