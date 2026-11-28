/**
 * Issue #11531: channel meter ballistics follow post-crossfader heard peaks.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/** [if] crossfader center while playing [then] bar uses heardDb ballistics, not pre-xfader db scaled on main thread, [else stop]. */
test('the channel bar draws heardDb for segments and the dB readout', async () => {
	const tapMod = await loadTypeScriptModule('src/lib/rb/meter-tap.ts');
	const math = await loadTypeScriptModule('src/lib/rb/meter-math.ts');
	const tap = tapMod.createMeterTap();
	tapMod.noteMeterObservation(tap, { seq: 1, peak: 1, heard: 0.5 });
	const reading = tapMod.readMeterTap(tap, 1000);
	const thresholds = math.segmentThresholdsForRed(null);
	const fromHeard = math.segmentsLitFromDbfs(reading.heardDb, thresholds);
	const fromPre = math.segmentsLitFromDbfs(reading.db, thresholds);
	assert.notEqual(fromHeard, fromPre, 'control: center crossfade separates heard from pre-xfader');
	assert.ok(
		math.segmentsLitFromDbfs(reading.heardDb, thresholds) > 0,
		'heard level lights segments the UI would draw'
	);
	assert.ok(reading.heardDb < reading.db, 'heard is lower than pre-xfader tap at half crossfade');
});

/** [if] silent decay then crossfader moves [then] heard bar is not rewritten by the new position, [else stop]. */
test('a decaying heard bar is not re-lit when only the crossfader would change', async () => {
	const tapMod = await loadTypeScriptModule('src/lib/rb/meter-tap.ts');
	const math = await loadTypeScriptModule('src/lib/rb/meter-math.ts');
	const tap = tapMod.createMeterTap();
	tapMod.noteMeterObservation(tap, { seq: 1, peak: 1, heard: 0 });
	const first = tapMod.readMeterTap(tap, 1000);
	const decaying = tapMod.readMeterTap(tap, 1100);
	assert.ok(decaying.db < first.db && decaying.db > math.METER_FLOOR_DBFS, 'pre-xf tap decays');
	assert.equal(
		decaying.heardDb,
		math.METER_FLOOR_DBFS,
		'heard stays on its ballistics, not rescored'
	);
});

/** [if] post-crossfader samples clip under their xf gain [then] pip latches from heardClipSeq, [else stop]. */
test('the clip pip latches on heardClipSeq after a post-crossfader clip', async () => {
	const tapMod = await loadTypeScriptModule('src/lib/rb/meter-tap.ts');
	const math = await loadTypeScriptModule('src/lib/rb/meter-math.ts');
	const tap = tapMod.createMeterTap();
	const pip = math.createClipPipCursor();
	pip.activate(0);
	tapMod.noteMeterObservation(tap, { seq: 1, peak: 1.2, heard: 1.2 });
	const reading = tapMod.readMeterTap(tap, 1016);
	assert.equal(reading.heardClipSeq, 1);
	assert.equal(pip.frame(reading.heardClipSeq), true);
	assert.equal(
		math.clipHeldUntil(true, 1016, 0),
		1016 + math.CHANNEL_CLIP_LATCH_MS,
		'the latch window matches the channel pip policy'
	);
});

/** [if] ?extroute= meters a deck [then] heard follows that deck fader path via heardSource, [else stop]. */
test('an externally routed deck still meters heard on its fader path', () => {
	const graph = readFileSync(
		fileURLToPath(new URL('../../src/lib/rb/deck-channel-graph-core.ts', import.meta.url)),
		'utf8'
	);
	assert.match(graph, /heardSource: extsplit === null \? xf : \(extDirect \?\? fader\)/);
});
