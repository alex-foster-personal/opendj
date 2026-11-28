import assert from 'node:assert/strict';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const maps = await loadTypeScriptModule('src/lib/player/controller-channel-maps.ts');

const XDJ_AZ_FIXTURE_NAMES = ['XDJ-AZ', 'AlphaTheta XDJ-AZ ASIO'];

// requirement: CUEOUT-15090
test('enumerated XDJ-AZ fixture names resolve to documented master and cue pairs', () => {
	for (const name of XDJ_AZ_FIXTURE_NAMES) {
		const hit = maps.lookupControllerChannelMap(name);
		assert.deepEqual(hit.masterPair, [9, 10]);
		assert.deepEqual(hit.cuePair, [7, 8]);
		assert.notDeepEqual(hit.masterPair, hit.cuePair);
		assert.match(hit.source, /38061110483737/);
	}
});

// requirement: CUEOUT-15090
test('unknown device label raises explicit no channel map error', () => {
	assert.throws(
		() => maps.lookupControllerChannelMap('Unknown Four-Channel Interface'),
		(err) => {
			assert.ok(err instanceof maps.NoControllerChannelMapError);
			assert.match(err.message, /no channel map for this device/);
			return true;
		}
	);
});

// requirement: CUEOUT-15090
test('adding a controller later is a single table row without changing lookup', () => {
	assert.equal(maps.CONTROLLER_CHANNEL_MAPS.length, 1);
	const row = maps.CONTROLLER_CHANNEL_MAPS[0];
	assert.match(String(row.deviceNameMatch), /XDJ-AZ/i);
});
