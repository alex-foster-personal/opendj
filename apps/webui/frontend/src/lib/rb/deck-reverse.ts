/**
 * DECKUX-16907: deck REV (rekordbox REVERSE), the deck plays backwards at its tempo.
 *
 * The forward transport runs through the Signalsmith Stretch worklet, whose
 * schedule only takes positive rates and reads forward windows, so a negative
 * rate would give forward grains stepping backwards rather than reversed audio.
 * REV therefore parks the forward processor (inactive at the REV-on position)
 * and plays a reversed copy of the decoded mix through its own
 * AudioBufferSourceNode into the deck's channel strip, at playbackRate = the
 * deck's tempo (pitch follows tempo while reversing; key lock is a follow-up).
 *
 * The math is pure and exported for tests. The controller reaches the engine
 * only through `ReverseEnginePorts`, so audio-engine.svelte.ts gains hooks, not
 * logic. This module imports no engine module, so it cannot form a cycle.
 */
import type { DeckId } from '$lib/rb/deck-slots';
import type { DeckState } from '$lib/rb/deck-state-types';

export const REVERSE_UNSUPPORTED = 'REVERSE_UNSUPPORTED';

//----- pure math

/** A reverse voice started at `startContextTime` from `startPositionSec`, moving back at `tempoRatio`. */
export interface ReverseAnchor {
	startContextTime: number;
	startPositionSec: number;
	tempoRatio: number;
	durationSec: number;
}

export function createReverseAnchor(input: ReverseAnchor): ReverseAnchor {
	for (const [name, value] of Object.entries(input)) {
		if (!Number.isFinite(value))
			throw new RangeError(`reverse anchor ${name} must be finite, got ${value}`);
	}
	if (input.tempoRatio <= 0)
		throw new RangeError(`reverse anchor tempoRatio must be > 0, got ${input.tempoRatio}`);
	if (input.durationSec <= 0)
		throw new RangeError(`reverse anchor durationSec must be > 0, got ${input.durationSec}`);
	if (input.startPositionSec < 0 || input.startPositionSec > input.durationSec) {
		throw new RangeError(
			`reverse anchor startPositionSec ${input.startPositionSec} outside 0..${input.durationSec}`
		);
	}
	return { ...input };
}

/** The reverse playhead at `contextTime`: back from the start at the anchor's tempo, never below 0. */
export function reversePositionSecAt(anchor: ReverseAnchor, contextTime: number): number {
	if (!Number.isFinite(contextTime))
		throw new RangeError(`contextTime must be finite, got ${contextTime}`);
	const elapsedSec = Math.max(0, contextTime - anchor.startContextTime);
	return Math.max(0, anchor.startPositionSec - elapsedSec * anchor.tempoRatio);
}

/** The context time the reverse playhead reaches the start of the track. */
export function reverseReachesStartAt(anchor: ReverseAnchor): number {
	return anchor.startContextTime + anchor.startPositionSec / anchor.tempoRatio;
}

/** Offset into the reversed buffer that sounds track position `positionSec`. */
export function reverseSourceOffsetSec(durationSec: number, positionSec: number): number {
	if (!(durationSec > 0) || !(positionSec >= 0) || positionSec > durationSec) {
		throw new RangeError(
			`reverse source offset needs 0 <= position ${positionSec} <= duration ${durationSec}`
		);
	}
	return durationSec - positionSec;
}

/** Where forward play resumes when REV turns off: the SLIP hidden playhead when SLIP ran, else the reverse playhead. */
export function reverseResumePositionSec(args: {
	reversePositionSec: number;
	slipHiddenPositionSec: number | null;
}): number {
	return args.slipHiddenPositionSec ?? args.reversePositionSec;
}

type BufferFactory = Pick<BaseAudioContext, 'createBuffer'>;

/** A sample-reversed copy of every channel of `buffer`. */
export function reverseAudioBuffer(ctx: BufferFactory, buffer: AudioBuffer): AudioBuffer {
	const reversed = ctx.createBuffer(buffer.numberOfChannels, buffer.length, buffer.sampleRate);
	for (let channel = 0; channel < buffer.numberOfChannels; channel += 1) {
		const source = buffer.getChannelData(channel);
		const target = new Float32Array(source.length);
		for (let i = 0, j = source.length - 1; j >= 0; i += 1, j -= 1) target[i] = source[j];
		reversed.getChannelData(channel).set(target);
	}
	return reversed;
}

//----- controller

/** What the controller needs of a loaded deck. Throws (the engine's _requireLoaded) when unloaded. */
export interface ReverseDeckMedia {
	audioBuffer: AudioBuffer;
	durationSec: number;
	tempoRatio: number;
	output: AudioNode;
}

export interface ReverseEnginePorts {
	deckState(deck: DeckId): DeckState;
	context(): BaseAudioContext | null;
	media(deck: DeckId): ReverseDeckMedia;
	/** The earliest safe transport time, `_futureScheduleTime`. */
	scheduleTime(deck: DeckId): number;
	projectPositionAt(deck: DeckId, contextTime: number): number;
	/** Schedule the forward processor inactive (`active=false`) or active at `positionSec` from `contextTime`. */
	scheduleForward(
		deck: DeckId,
		contextTime: number,
		positionSec: number,
		active: boolean
	): Promise<number>;
	/** Park the paused transport cursor, `_setPausedPosition`. */
	parkAt(deck: DeckId, positionMs: number): void;
	notePosition(deck: DeckId): void;
	ensureFrames(): void;
	slip: {
		activate(deck: DeckId, anchor: ReverseAnchor): void;
		hiddenPositionAt(deck: DeckId, contextTime: number): number;
		recordTempo(deck: DeckId, contextTime: number, tempoRatio: number): void;
		clear(deck: DeckId): void;
	};
}

interface ReverseVoice {
	anchor: ReverseAnchor;
	source: AudioBufferSourceNode;
}

export interface DeckReverseController {
	set(deck: DeckId, enabled: boolean): Promise<void>;
	isReversing(deck: DeckId): boolean;
	/** Called at the entry of `_scheduleDeck`: a forward schedule while reversing is refused by name. */
	assertScheduleAllowed(deck: DeckId): void;
	/** PLAY with REV armed: starts the reverse voice and returns true; false leaves PLAY to the forward path. */
	play(deck: DeckId): boolean;
	/** PAUSE while reversing: stops the voice, parks at the reverse playhead, returns true. */
	pause(deck: DeckId): boolean;
	/** Publish the reverse playhead for a frame; true when the deck is reversing (forward publish is skipped). */
	tick(deck: DeckId, contextTime: number): boolean;
	/** A tempo move while reversing re-anchors the voice; true when it did. */
	retime(deck: DeckId, tempoRatio: number): boolean;
	reset(): void;
}

function unsupported(what: string): Error {
	return new Error(`${REVERSE_UNSUPPORTED}: ${what}`);
}

export function createDeckReverseController(ports: ReverseEnginePorts): DeckReverseController {
	const voices = new Map<DeckId, ReverseVoice>();
	const reversedBuffers = new WeakMap<AudioBuffer, AudioBuffer>();
	let internalSchedule = false;

	const requireContext = (): BaseAudioContext => {
		const ctx = ports.context();
		if (ctx === null) throw new Error('REV: audio graph not initialised');
		return ctx;
	};

	const reversedOf = (ctx: BaseAudioContext, buffer: AudioBuffer): AudioBuffer => {
		const cached = reversedBuffers.get(buffer);
		if (cached !== undefined) return cached;
		const reversed = reverseAudioBuffer(ctx, buffer);
		reversedBuffers.set(buffer, reversed);
		return reversed;
	};

	const startVoice = (deck: DeckId, contextTime: number, positionSec: number): ReverseVoice => {
		const ctx = requireContext();
		const media = ports.media(deck);
		const anchor = createReverseAnchor({
			startContextTime: contextTime,
			startPositionSec: positionSec,
			tempoRatio: media.tempoRatio,
			durationSec: media.durationSec
		});
		const source = ctx.createBufferSource();
		source.buffer = reversedOf(ctx, media.audioBuffer);
		source.playbackRate.value = media.tempoRatio;
		source.connect(media.output);
		source.start(contextTime, reverseSourceOffsetSec(media.durationSec, positionSec));
		const voice = { anchor, source };
		voices.set(deck, voice);
		return voice;
	};

	const stopVoice = (deck: DeckId, contextTime: number): number => {
		const voice = voices.get(deck);
		if (voice === undefined) throw new Error(`REV: deck ${deck} has no reverse voice to stop`);
		voices.delete(deck);
		voice.source.onended = () => voice.source.disconnect();
		voice.source.stop(contextTime);
		return reversePositionSecAt(voice.anchor, contextTime);
	};

	const scheduleForward = (
		deck: DeckId,
		contextTime: number,
		positionSec: number,
		active: boolean
	): Promise<number> => {
		internalSchedule = true;
		try {
			return ports.scheduleForward(deck, contextTime, positionSec, active);
		} finally {
			internalSchedule = false;
		}
	};

	const assertReversible = (st: DeckState): void => {
		if (st.stems.playback === 'stems')
			throw unsupported('REV on stem playback is a follow-up; switch the deck to the original mix');
		if (st.loop?.engaged === true)
			throw unsupported('REV inside an engaged loop or roll is a follow-up; exit the loop first');
	};

	/** The deck stops at the track start, REV stays lit (rekordbox). */
	const stopAtStart = (deck: DeckId, contextTime: number): void => {
		stopVoice(deck, contextTime);
		const st = ports.deckState(deck);
		st.playing = false;
		st.audible = false;
		if (st.slip_active) ports.slip.clear(deck);
		ports.parkAt(deck, 0);
	};

	const enableWhilePlaying = async (deck: DeckId, st: DeckState): Promise<void> => {
		const contextTime = ports.scheduleTime(deck);
		const positionSec = ports.projectPositionAt(deck, contextTime);
		const media = ports.media(deck);
		if (st.slip_enabled && !st.slip_active) {
			ports.slip.activate(deck, {
				startContextTime: contextTime,
				startPositionSec: positionSec,
				tempoRatio: media.tempoRatio,
				durationSec: media.durationSec
			});
		}
		startVoice(deck, contextTime, positionSec);
		st.reverse_enabled = true;
		try {
			await scheduleForward(deck, contextTime, positionSec, false);
		} catch (error) {
			stopVoice(deck, contextTime);
			throw error;
		}
		st.playing = true;
		st.audible = true;
		ports.ensureFrames();
	};

	const disableWhileReversing = async (deck: DeckId, st: DeckState): Promise<void> => {
		const contextTime = ports.scheduleTime(deck);
		const slipHiddenPositionSec = st.slip_active
			? ports.slip.hiddenPositionAt(deck, contextTime)
			: null;
		const reversePositionSec = stopVoice(deck, contextTime);
		st.reverse_enabled = false;
		await scheduleForward(
			deck,
			contextTime,
			reverseResumePositionSec({ reversePositionSec, slipHiddenPositionSec }),
			true
		);
		if (st.slip_active) ports.slip.clear(deck);
	};

	return {
		async set(deck, enabled) {
			if (typeof enabled !== 'boolean') throw new TypeError('setReverse: enabled must be boolean');
			const st = ports.deckState(deck);
			if (enabled === st.reverse_enabled) return;
			ports.media(deck); // refuses an unloaded deck by name
			if (enabled) {
				assertReversible(st);
				if (st.playing) await enableWhilePlaying(deck, st);
				else st.reverse_enabled = true;
			} else if (voices.has(deck)) {
				await disableWhileReversing(deck, st);
			} else {
				st.reverse_enabled = false;
			}
		},
		isReversing: (deck) => voices.has(deck),
		assertScheduleAllowed(deck) {
			if (voices.has(deck) && !internalSchedule) {
				throw unsupported(
					`deck ${deck} transport moves while REV plays are a follow-up; turn REV off first`
				);
			}
		},
		play(deck) {
			const st = ports.deckState(deck);
			if (voices.has(deck)) return true;
			if (!st.reverse_enabled) return false;
			assertReversible(st);
			const positionSec = st.position_ms / 1000;
			if (positionSec <= 0) return true; // REV at the track start has nothing to play: the deck stays stopped
			const ctx = requireContext();
			const media = ports.media(deck);
			const contextTime = ctx.currentTime;
			st.playing = true;
			st.audible = true;
			if (st.slip_enabled && !st.slip_active) {
				ports.slip.activate(deck, {
					startContextTime: contextTime,
					startPositionSec: positionSec,
					tempoRatio: media.tempoRatio,
					durationSec: media.durationSec
				});
			}
			startVoice(deck, contextTime, positionSec);
			ports.ensureFrames();
			return true;
		},
		pause(deck) {
			if (!voices.has(deck)) return false;
			const contextTime = requireContext().currentTime;
			const positionSec = stopVoice(deck, contextTime);
			const st = ports.deckState(deck);
			st.playing = false;
			st.audible = false;
			if (st.slip_active) ports.slip.clear(deck);
			ports.parkAt(deck, positionSec * 1000);
			return true;
		},
		tick(deck, contextTime) {
			const voice = voices.get(deck);
			if (voice === undefined) return false;
			if (contextTime >= reverseReachesStartAt(voice.anchor)) {
				stopAtStart(deck, contextTime);
				return true;
			}
			const st = ports.deckState(deck);
			st.audible = true; // the parked forward processor presents silence; the reverse voice is what sounds
			st.position_ms = reversePositionSecAt(voice.anchor, contextTime) * 1000;
			if (st.slip_active)
				st.slip_position_ms = ports.slip.hiddenPositionAt(deck, contextTime) * 1000;
			ports.notePosition(deck);
			return true;
		},
		retime(deck, tempoRatio) {
			const voice = voices.get(deck);
			if (voice === undefined) return false;
			const contextTime = requireContext().currentTime;
			voice.anchor = createReverseAnchor({
				...voice.anchor,
				startContextTime: contextTime,
				startPositionSec: reversePositionSecAt(voice.anchor, contextTime),
				tempoRatio
			});
			voice.source.playbackRate.setValueAtTime(tempoRatio, contextTime);
			if (ports.deckState(deck).slip_active) ports.slip.recordTempo(deck, contextTime, tempoRatio);
			return true;
		},
		reset() {
			for (const voice of voices.values()) voice.source.disconnect();
			voices.clear();
		}
	};
}
