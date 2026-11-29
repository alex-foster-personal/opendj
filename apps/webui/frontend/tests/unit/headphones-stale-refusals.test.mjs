// requirement: AUDFID-17007
// [if] a pick names a device that is no longer listed [then] it is that bus's refusal with its guidance, not a bare RangeError, [else stop].
// [if] the device comes back, or the other bus moves off a shared output [then] the refusal clears, [else stop].
// [if] two buses are refused at once [then] neither refusal overwrites the other; clearing one shows the other, [else stop].
// Issue #16977 (review follow-up on PR 16740).
import assert from 'node:assert/strict';
import { after, afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const MAIN = 'room-speakers';
const CUE = 'usb-phones';
const BOOTH = 'booth-amp';
const MIC = 'usb-mic';
const savedNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
let hp;
let listed = [];

function installNavigator() {
	Object.defineProperty(globalThis, 'navigator', {
		value: {
			mediaDevices: {
				enumerateDevices: async () => [
					...listed.map((id) => ({ kind: 'audiooutput', deviceId: id, label: id, groupId: id })),
					{ kind: 'audioinput', deviceId: MIC, label: MIC, groupId: MIC }
				],
				addEventListener() {},
				removeEventListener() {}
			}
		},
		configurable: true,
		writable: true
	});
}

const output = (id) => ({ id, label: id });
const noAudio = () => {
	throw new Error('a refused pick must not open audio');
};

before(async () => {
	const store = new Map();
	globalThis.window = {
		localStorage: {
			getItem: (key) => (store.has(key) ? store.get(key) : null),
			setItem: (key, value) => store.set(key, String(value)),
			removeItem: (key) => store.delete(key)
		}
	};
	hp = await loadTypeScriptModule('tests/unit/fixtures/headphone-picks-entry.ts');
	installNavigator();
});

after(() => {
	if (savedNavigator === undefined) delete globalThis.navigator;
	else Object.defineProperty(globalThis, 'navigator', savedNavigator);
	delete globalThis.window;
});

afterEach(() => {
	hp.disposeHeadphoneMonitor();
	const state = hp.mixerState.headphones;
	Object.assign(state, {
		outputs: [],
		inputs: [],
		selected_output_device_id: null,
		selected_master_output_device_id: null,
		selected_input_device_id: null,
		output_mode: 'two_outputs',
		active: false
	});
	hp.mixerState.booth.selected_output_device_id = null;
});

function seed({ outputs = [MAIN, CUE, BOOTH], master = null, cue = null, booth = null } = {}) {
	const state = hp.mixerState.headphones;
	listed = [...outputs];
	state.outputs = outputs.map(output);
	state.inputs = [{ id: MIC, label: MIC }];
	state.output_mode = 'two_outputs';
	state.selected_master_output_device_id = master;
	state.selected_output_device_id = cue;
	state.active = cue !== null;
	hp.mixerState.booth.selected_output_device_id = booth;
	return state;
}

const refusal = () => hp.mixerState.headphones.routing_refusal;

test('a stale pick on every bus is that bus refusal with its guidance, not a RangeError', async () => {
	const cases = [
		['cue', 'CUE', () => hp.selectHeadphoneOutput('gone', noAudio)],
		['master', 'MAIN', () => hp.selectMasterOutput('gone', noAudio)],
		['booth', 'BOOTH', () => hp.selectBoothOutput('gone', noAudio)],
		['input', 'AUDIO IN', () => hp.selectAudioInput('gone')]
	];
	for (const [bus, role, pick] of cases) {
		seed();
		const message = `${role} device gone is no longer available. Rescan the audio devices, then choose an available ${role} device.`;
		await assert.rejects(pick(), (error) => {
			assert.equal(error.name, 'IoRoutingRefusalError', `${bus}: ${error}`);
			assert.equal(error.message, message);
			return true;
		});
		assert.deepEqual(refusal(), { bus, device_id: 'gone', message, code: 'invalid' }, bus);
		hp.disposeHeadphoneMonitor();
	}
});

test('a blank device id is still a TypeError, and sets no refusal (control)', async () => {
	seed();
	await assert.rejects(hp.selectHeadphoneOutput('  ', noAudio), TypeError);
	assert.equal(refusal(), null);
});

test('a stale-device refusal clears when its device returns', async () => {
	seed({ master: MAIN });
	listed = [CUE, BOOTH];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal()?.bus, 'master', 'precondition: the vanished MAIN is refused');
	assert.equal(refusal()?.device_id, MAIN);
	listed = [MAIN, CUE, BOOTH];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal(), null, 'MAIN is back, so its refusal is gone');
});

test('a stale pick refusal also clears when the device is listed again', async () => {
	seed({ outputs: [MAIN, BOOTH] });
	await assert.rejects(hp.selectHeadphoneOutput(CUE, noAudio));
	assert.equal(refusal()?.bus, 'cue');
	listed = [MAIN, CUE, BOOTH];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal(), null);
});

test('one bus refusal never overwrites another; clearing one shows the other again', async () => {
	seed({ master: MAIN, cue: CUE });
	listed = [BOOTH];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal()?.bus, 'cue', 'the newest refusal is shown');
	listed = [CUE, BOOTH];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal()?.bus, 'master', 'the CUE came back; MAIN is still refused, not lost');
	assert.equal(refusal()?.device_id, MAIN);
	listed = [MAIN, CUE, BOOTH];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal(), null);
});

test('a stale pick on one bus keeps the other bus refusal underneath it', async () => {
	seed({ master: MAIN });
	listed = [CUE, BOOTH];
	await hp.refreshHeadphoneOutputs();
	await assert.rejects(hp.selectBoothOutput('gone', noAudio));
	assert.equal(refusal()?.bus, 'booth');
	listed = [CUE, BOOTH, 'gone'];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal()?.bus, 'master', 'BOOTH cleared; MAIN refusal shows again');
});

test('a collision refusal clears when the other bus moves off the shared output', async () => {
	seed({ booth: BOOTH });
	await assert.rejects(
		hp.selectHeadphoneOutput(BOOTH, noAudio),
		/BOOTH and HEADPHONE CUE are the same output/
	);
	assert.equal(refusal()?.bus, 'cue');
	await hp.selectBoothOutput('', noAudio);
	assert.equal(refusal(), null, 'BOOTH left the output, so the CUE refusal no longer stands');
});

test('a collision refusal clears when a device change takes the other bus away', async () => {
	seed({ master: MAIN });
	await assert.rejects(hp.selectHeadphoneOutput(MAIN, noAudio), /MAIN and CUE are the same output/);
	assert.equal(refusal()?.bus, 'cue');
	listed = [CUE, BOOTH];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal()?.bus, 'master', 'only the vanished MAIN is refused now');
	assert.equal(refusal()?.device_id, MAIN);
	listed = [MAIN, CUE, BOOTH];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal(), null, 'MAIN is back and no CUE is picked onto it: nothing stands');
});

test('a collision refusal stands while the collision does (control)', async () => {
	seed({ booth: BOOTH });
	await assert.rejects(hp.selectHeadphoneOutput(BOOTH, noAudio));
	await hp.refreshHeadphoneOutputs();
	listed = [MAIN, CUE, BOOTH, 'extra'];
	await hp.refreshHeadphoneOutputs();
	assert.equal(refusal()?.bus, 'cue', 'BOOTH still holds the output');
});
