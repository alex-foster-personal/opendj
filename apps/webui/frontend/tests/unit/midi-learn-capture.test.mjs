// [if] five entries on two wires of device A and one on device B are converted for A [then] distinct_wires is 2 with matching n and value range, and B is absent, [else stop]
// [if] entries arrive newest first as learnLog stores them [then] each wire's first_utc <= last_utc and captured_utc spans oldest to newest in ISO UTC, [else stop]
// [if] the port is 'DDJ-FLX4 MIDI 1/2' [then] captureFileName has no '/' and ends in .capture.json, [else stop]
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let capture;

before(async () => {
	capture = await loadTypeScriptModule('src/lib/components/rb/midi/midi-learn-capture.ts');
});

const EPOCH = Date.parse('2026-11-17T01:00:00.000Z');

function entry(ts, deviceName, status, data1, data2, mapped = false) {
	return {
		ts,
		deviceId: `${deviceName}-id`,
		deviceName,
		status,
		data1,
		data2,
		decoded: null,
		mapped,
		note: mapped ? 'deck_play_toggle' : 'unmapped'
	};
}

/** Newest first, the order the learn log keeps. */
function log() {
	return [
		entry(5000, 'A', 0xb0, 19, 64),
		entry(4000, 'B', 0x90, 11, 127),
		entry(3000, 'A', 0x90, 11, 0, true),
		entry(2000, 'A', 0xb0, 19, 10),
		entry(1500, 'A', 0xb0, 19, 120),
		entry(1000, 'A', 0x90, 11, 127, true)
	];
}

test('one device, two wires, counts and value ranges', () => {
	const out = capture.toObservedWires(log(), { device: 'A', epochAtPerfZeroMs: EPOCH });
	assert.equal(out.device, 'A');
	assert.equal(out.host, 'Open DJ learn log');
	assert.equal(out.distinct_wires, 2);
	assert.deepEqual(Object.keys(out.wires).sort(), ['144/11', '176/19']);
	assert.deepEqual(
		[out.wires['144/11'].n, out.wires['144/11'].value_min, out.wires['144/11'].value_max],
		[2, 0, 127]
	);
	assert.deepEqual(
		[out.wires['176/19'].n, out.wires['176/19'].value_min, out.wires['176/19'].value_max],
		[3, 10, 120]
	);
	assert.equal(out.wires['144/11'].label, 'deck_play_toggle');
	assert.equal(out.wires['176/19'].label, 'unmapped');
});

test('newest-first input gives first before last and a UTC span oldest to newest', () => {
	const out = capture.toObservedWires(log(), { device: 'A', epochAtPerfZeroMs: EPOCH });
	for (const wire of Object.values(out.wires)) {
		assert.ok(Date.parse(wire.first_utc) <= Date.parse(wire.last_utc), JSON.stringify(wire));
	}
	assert.equal(out.wires['176/19'].first_utc, '2026-11-17T01:00:01.500+00:00');
	assert.equal(out.captured_utc, '2026-11-17T01:00:01Z to 2026-11-17T01:00:05Z');
});

test('a port name with a slash becomes a safe capture file name', () => {
	const name = capture.captureFileName('DDJ-FLX4 MIDI 1/2', '2026-11-17T01:00:05.000Z');
	assert.equal(name.includes('/'), false);
	assert.ok(name.endsWith('.capture.json'), name);
	assert.ok(name.startsWith('DDJ-FLX4-MIDI-1-2-'), name);
});
