// requirement: AUDFID-01 (actionable, persistent refusals for invalid audio I/O choices)
// [if] a routing refusal is published or corrected [then] it remains structured, actionable and owned by the operation that created it ⛔️
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const FRONTEND = fileURLToPath(new URL('../..', import.meta.url));
const HEADPHONES = `${FRONTEND}/src/lib/player/headphones.ts`;
let refusal;
let headphones;

before(async () => {
	refusal = await loadTypeScriptModule('src/lib/player/io-routing-refusal.ts');
	headphones = await loadTypeScriptModule('src/lib/player/headphones.ts');
});

test('a routing refusal carries a stable code and serializable operator fix', () => {
	const value = {
		bus: 'cue',
		device_id: 'room',
		message: headphones.sameDeviceCueRefusalText('Room'),
		code: 'invalid'
	};
	const error = new refusal.IoRoutingRefusalError(value);
	assert.equal(error.name, 'IoRoutingRefusalError');
	assert.equal(error.code, 'invalid');
	assert.deepEqual(error.refusal, value);
	assert.equal(refusal.isIoRoutingRefusalError(error), true);
	assert.match(JSON.stringify(error.refusal), /Pick another CUE device/);
});

test('selection validation and capability refusal happen before route side effects', () => {
	const source = readFileSync(HEADPHONES, 'utf8');
	const cue = source.indexOf('export async function selectHeadphoneOutput');
	const cueValidation = source.indexOf(
		'assertHeadphoneOutputSelection(deviceId, mixerState.headphones.outputs)',
		cue
	);
	const cueMembership = source.indexOf("_assertListedDevice('cue', deviceId", cue);
	assert.ok(cueValidation >= cue, 'CUE shape validation is in the CUE selection path');
	// Issue #16977: membership first, or the RangeError for a stale device skips the refusal.
	assert.ok(
		cueMembership > cue && cueMembership < cueValidation,
		'CUE membership is refused before the shape validation that would throw RangeError'
	);

	const guardStart = source.indexOf('function _requireOutputSelectionApi');
	const guardEnd = source.indexOf('\nfunction ', guardStart + 1);
	const guard = source.slice(guardStart, guardEnd);
	assert.ok(guardStart > 0, 'the output selection guard exists');
	assert.ok(
		!guard.includes('_outputPinningIsSupported()'),
		'pinning is read from the live context, never the prototype, so instance-pinned contexts are not refused'
	);

	const master = source.slice(source.indexOf('export async function selectMasterOutput('));
	const masterGuard = master.search(
		/_refuseRoutingOnThrow\('master', deviceId, \(\) =>\s*assertMasterCanSound\(/
	);
	assert.ok(masterGuard > 0, 'the MAIN jack-mute guard publishes a MAIN refusal');
	assert.ok(masterGuard < master.indexOf('try {'), 'the MAIN guard runs before the first try');

	const cueBody = source.slice(cue);
	const cueGuard = cueBody.search(
		/_refuseRoutingOnThrow\('cue', deviceId, \(\) =>\s*assertCueNotWirelessDelayed\(/
	);
	assert.ok(cueGuard > 0, 'the CUE wireless guard publishes a CUE refusal');
	assert.ok(cueGuard < cueBody.indexOf('try {'), 'the CUE guard runs before the first try');
});

test('successful corrections are role-scoped and revision-owned', () => {
	const source = readFileSync(HEADPHONES, 'utf8');
	assert.match(source, /let _routingRefusalRevision = 0/);
	assert.match(
		source,
		/if \(expectedRevision !== undefined && entry\.revision > expectedRevision\) continue;/
	);
	assert.match(source, /_clearRoutingRefusal\('cue', refusalRevision\)/);
	assert.match(source, /_clearRoutingRefusal\('master', refusalRevision\)/);
	assert.match(source, /if \(previousMode !== mode && mode !== 'two_outputs'\)/);
	assert.match(source, /pushToast\(refusal\.message, 'warn'/);
	// Review on PR #17007: what clears a refusal is the kind recorded where it
	// was raised, never a match on its message text.
	const clearResolved = source.slice(
		source.indexOf('function _clearResolvedRoutingRefusals'),
		source.indexOf('function _refuseRouting(')
	);
	assert.match(clearResolved, /kind === 'stale' \? listed : kind === 'collision'/);
	assert.doesNotMatch(clearResolved, /_staleDeviceMessage|refusal\.message/);
	assert.match(source, /_staleDeviceMessage\(bus, deviceId\), 'invalid', 'stale'\)/);
});

test('refresh and restore use the shared refusal warning instead of duplicate notices', () => {
	const source = readFileSync(HEADPHONES, 'utf8');
	const refresh = source.slice(source.indexOf('export async function refreshHeadphoneOutputs'));
	assert.doesNotMatch(refresh, /access\.notices\.push\(assignment\.(cue|booth)Refusal\)/);
	assert.match(refresh, /code: 'invalid'\s*\},\s*true,\s*'collision'\s*\);/);
	assert.match(
		source,
		/if \(error instanceof IoRoutingRefusalError\) \{\n\s*pushToast\(error\.refusal\.message, 'warn'/
	);
});
