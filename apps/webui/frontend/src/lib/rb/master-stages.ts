/**
 * The master-bus stages the engine builds after its master gain, kept out of audio-engine.svelte.ts:
 *
 * - Issue #10095 MONO / STEREO: a stage after the master gain. The silence tap, the cue taps and
 *   the split-cable path read the master gain (stereo); the speaker paths and the meter read
 *   `masterOut`.
 * - Issue #10098 master attenuator: the setting re-applies the live master gain through the
 *   engine's applier.
 * - Issue #10113 TALK OVER: the decks reach the master through the duck stage (`deckInput`); the
 *   mic joins the master gain after it, so it is never ducked. Mode and level come from settings.
 * - Issue #10111 MIC channel: ON/OFF, LEVEL and EQ; the input joins the master bus upstream of the
 *   master volume. A graph teardown takes the mic with it; the channel reads off until switched on.
 *
 * The engine calls `wireMasterStages` once per graph build and `dropMasterStages` on teardown.
 */
import {
	applyMic,
	applyTalkover,
	attachTalkoverStage,
	buildTalkoverStage,
	dropMicForTeardown,
	openSelectedMicInput
} from '$lib/player/mic-channel';
import { registerMasterAttenuatorApplier } from '$lib/rb/master-attenuator';
import {
	applyMasterMono,
	buildMasterMonoStage,
	registerMasterMonoApplier,
	type MasterMonoStage
} from '$lib/rb/master-mono';
import type { MixerState } from '$lib/rb/mixer-types';
import { registerTalkoverSettingsApplier } from '$lib/rb/talkover-settings';

let _ctx: AudioContext | null = null;
let _masterGain: GainNode | null = null;
let _monoStage: MasterMonoStage | null = null;

export interface MasterStagesInput {
	ctx: AudioContext;
	masterGain: GainNode;
	mixer: MixerState;
	prefs: {
		master_mono: boolean;
		mic_talkover_mode: MixerState['mic']['talkover']['mode'];
		mic_talkover_level_db: MixerState['mic']['talkover']['level_db'];
	};
	/** Re-apply the live master gain (master volume, ceiling and attenuator). */
	reapplyMasterGain: () => void;
}

/** Build the stages on a new graph: `masterOut` feeds the speaker paths and the meter,
 * `deckInput` is where the deck channels join the master bus. */
export function wireMasterStages(input: MasterStagesInput): {
	masterOut: AudioNode;
	deckInput: GainNode;
} {
	const { ctx, masterGain, mixer, prefs } = input;
	_ctx = ctx;
	_masterGain = masterGain;
	const monoStage = buildMasterMonoStage(ctx, masterGain, prefs.master_mono);
	_monoStage = monoStage;
	registerMasterAttenuatorApplier(input.reapplyMasterGain);
	registerMasterMonoApplier((mono) => {
		if (_ctx !== null && _monoStage === monoStage)
			applyMasterMono(monoStage, mono, _ctx.currentTime);
	});
	const talkover = buildTalkoverStage(ctx, masterGain);
	attachTalkoverStage(talkover);
	mixer.mic.talkover.mode = prefs.mic_talkover_mode;
	mixer.mic.talkover.level_db = prefs.mic_talkover_level_db;
	registerTalkoverSettingsApplier((mode, level_db) => applyTalkover(mixer.mic, { mode, level_db }));
	return { masterOut: monoStage.output, deckInput: talkover.input };
}

/** Graph teardown: unplug the appliers and drop the mic; the channel reads off. */
export function dropMasterStages(mixer: MixerState): void {
	_ctx = null;
	_masterGain = null;
	_monoStage = null;
	registerMasterMonoApplier(null);
	registerMasterAttenuatorApplier(null);
	dropMicForTeardown();
	registerTalkoverSettingsApplier(null);
	mixer.mic.talkover.engaged = false;
	mixer.mic.enabled = false;
	mixer.mic.state = 'off';
}

/** Issue #10111 MIC channel: ON/OFF, LEVEL and EQ on the live graph's master bus. */
export function setMic(
	mixer: MixerState,
	update: { enabled?: boolean; level?: number; eq_high?: number; eq_low?: number }
): Promise<void> {
	return applyMic(mixer.mic, update, {
		context: () => _ctx,
		masterInput: () => _masterGain,
		openInput: () => openSelectedMicInput(mixer.headphones.selected_input_device_id),
		wait: (ms) => new Promise((resolve) => setTimeout(resolve, ms))
	});
}
