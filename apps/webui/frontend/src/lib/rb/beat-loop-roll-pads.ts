/** The shared momentary Beat Loop / Roll pad bank and its hold transitions. */

import type { DeckId } from './deck-id';
import { CONTROLLER_LOOP_BEATS } from './midi/controller-loop-pads';
import { ROLL_STACK_MAX } from '$lib/player/transport/roll-state';

const SLOTS = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H'] as const;

export interface BeatLoopRollPad {
	slot: (typeof SLOTS)[number];
	pad: number;
	beats: number;
}

/** The eight lengths shared with the Mixtour Pro bounce-loop bank. */
export const BEAT_LOOP_ROLL_PADS: readonly BeatLoopRollPad[] =
	CONTROLLER_LOOP_BEATS.bounce_loop.map((beats, index) => ({
		slot: SLOTS[index],
		pad: index + 1,
		beats
	}));

export function beatLoopRollPadLabel(beats: number): string {
	return beats < 1 ? `1/${Math.round(1 / beats)}` : String(beats);
}

export type RollPadCommand = { type: 'roll'; deck: DeckId; beats: number | null };

/** Identity is separate from the physical pad so pointer/key holds can overlap. */
export interface RollPadHoldKey {
	source: string;
	pad: number;
	identity: string;
}

export interface RollPadTransition {
	command: RollPadCommand;
	/** Internal execution metadata; never add this to the public roll payload. */
	if_load_generation: number;
	hold: RollPadHoldKey;
	/** Internal identity that prevents a late failed engage from removing a new hold. */
	token: number;
}

interface HeldRollPad extends RollPadTransition {
	released: boolean;
}

export interface RollPadPressResult {
	transition: RollPadTransition | null;
	accepted: boolean;
}

function holdId(key: RollPadHoldKey): string {
	return `${key.source}\u0000${key.pad}\u0000${key.identity}`;
}

function assertPad(beats: number): void {
	const bank: readonly number[] = CONTROLLER_LOOP_BEATS.bounce_loop;
	if (!bank.includes(beats)) {
		throw new RangeError(`beat loop roll beats must be one of the eight pad sizes; got ${beats}`);
	}
}

/**
 * Pure per-deck state machine for momentary roll pads.
 *
 * Releases speak the engine's LIFO protocol. An older hold released first is
 * marked and drained only after the newer hold releases, so it is never
 * replayed as a fake sustained roll.
 */
export class BeatLoopRollPadController {
	private readonly held: HeldRollPad[] = [];
	private nextToken = 0;

	press(
		deck: DeckId,
		key: RollPadHoldKey,
		beats: number,
		ifLoadGeneration: number
	): RollPadPressResult {
		assertPad(beats);
		if (this.held.some((entry) => holdId(entry.hold) === holdId(key))) {
			return { transition: null, accepted: true };
		}
		if (this.held.length >= ROLL_STACK_MAX) {
			return { transition: null, accepted: false };
		}
		const transition: RollPadTransition = {
			command: { type: 'roll', deck, beats },
			if_load_generation: ifLoadGeneration,
			hold: { ...key },
			token: this.nextToken++
		};
		this.held.push({ ...transition, released: false });
		return { transition, accepted: true };
	}

	release(deck: DeckId, key: RollPadHoldKey): RollPadTransition[] {
		const index = this.held.findIndex((entry) => holdId(entry.hold) === holdId(key));
		if (index < 0) return [];
		this.held[index].released = true;
		const transitions: RollPadTransition[] = [];
		while (this.held.at(-1)?.released === true) {
			const entry = this.held.pop();
			if (entry === undefined) break;
			transitions.push({
				command: { type: 'roll', deck, beats: null },
				if_load_generation: entry.if_load_generation,
				hold: { ...entry.hold },
				token: entry.token
			});
		}
		return transitions;
	}

	/** Remove a failed engage without emitting a release for an effect that never started. */
	reject(
		keyOrTransition: RollPadHoldKey | RollPadTransition,
		ifLoadGeneration?: number
	): RollPadTransition[] {
		const index =
			'token' in keyOrTransition
				? this.held.findIndex((entry) => entry.token === keyOrTransition.token)
				: this.held.findIndex(
						(entry) =>
							holdId(entry.hold) === holdId(keyOrTransition) &&
							(ifLoadGeneration === undefined || entry.if_load_generation === ifLoadGeneration)
					);
		if (index < 0) return [];
		this.held.splice(index, 1);
		const transitions: RollPadTransition[] = [];
		while (this.held.at(-1)?.released === true) {
			const entry = this.held.pop();
			if (entry === undefined) break;
			transitions.push({
				command: { type: 'roll', deck: entry.command.deck, beats: null },
				if_load_generation: entry.if_load_generation,
				hold: { ...entry.hold },
				token: entry.token
			});
		}
		return transitions;
	}

	releaseSource(deck: DeckId, source: string): RollPadTransition[] {
		const keys = this.held
			.filter((entry) => entry.hold.source === source)
			.map((entry) => entry.hold);
		return keys.flatMap((key) => this.release(deck, key));
	}

	clear(): void {
		this.held.length = 0;
	}

	get depth(): number {
		return this.held.length;
	}
}
