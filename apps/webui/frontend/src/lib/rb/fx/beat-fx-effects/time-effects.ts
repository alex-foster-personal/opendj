/**
 * Registers every row of the time-based catalog as a beat FX effect (issue #13726).
 * Rows with `builtOnMain: false` register too, so the unit can refuse them by name.
 * Built rows carry their slot kernel: delay, echo, pingpong and tape share the echo kernel
 * (issue #9782), each in the kernel mode its name gives (issue #13843); helix, spiral,
 * multitap and reverse_delay host their own kernels (issue #10015).
 */
import {
	TIME_FX_CATALOG,
	assertTimeFxDivisionAllowed,
	type TimeFxEffectName
} from '../time-fx-catalog';
import { createEchoSlotKernel, echoSlotMode } from './echo-slot-kernel';
import { RecordingKernelHost, type BeatFxKernel } from './kernel-host';
import { registerBeatFxEffect } from './registry';
import {
	createHelixSlotKernel,
	createMultiTapSlotKernel,
	createReverseDelaySlotKernel,
	createSpiralSlotKernel
} from './time-slot-kernels';

type SlotFactory = (ctx: BaseAudioContext) => BeatFxKernel;

/** The echo slot in `effect`'s mode; the mode is checked once at registration. */
function _echoSlot(effect: TimeFxEffectName): SlotFactory {
	const mode = echoSlotMode(effect);
	return (ctx) => createEchoSlotKernel(ctx, mode);
}

const _SLOT_FACTORIES: Record<TimeFxEffectName, SlotFactory> = {
	delay: _echoSlot('delay'),
	echo: _echoSlot('echo'),
	pingpong: _echoSlot('pingpong'),
	tape: _echoSlot('tape'),
	helix: createHelixSlotKernel,
	spiral: createSpiralSlotKernel,
	multitap: createMultiTapSlotKernel,
	reverse_delay: createReverseDelaySlotKernel
};

/** The slot kernel factory for a built row; throws naming the row when none exists. */
function _slotFactory(name: TimeFxEffectName): SlotFactory {
	const factory = _SLOT_FACTORIES[name];
	if (factory === undefined)
		throw new Error(`beat_fx effect ${name} is built but has no slot kernel`);
	return factory;
}

for (const row of TIME_FX_CATALOG) {
	registerBeatFxEffect({
		name: row.name,
		levelLaw: row.levelLaw,
		builtOnMain: row.builtOnMain,
		usesDivision: true,
		assertDivisionAllowed: (beats, bpm) => assertTimeFxDivisionAllowed(row.name, beats, bpm),
		createHost: () => new RecordingKernelHost(row.name),
		...(row.builtOnMain ? { createKernel: _slotFactory(row.name) } : {})
	});
}
