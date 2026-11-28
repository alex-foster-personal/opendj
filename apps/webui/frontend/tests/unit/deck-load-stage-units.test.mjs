// requirement: PERF-12046
// requirement: PERF-16755
// [if] console line mixes stretchCreate ms and audioBytes bytes [then] parser splits them, [else stop].
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const units = await loadTypeScriptModule('src/lib/rb/deck-load-stage-units.ts');

test('parseDeckLoadPerfConsoleLine keeps audioBytes out of the ms map', () => {
	const parsed = units.parseDeckLoadPerfConsoleLine(
		'[perf] deck-load sid=abc deck=1 stretchCreate=45 facts.audioBytes=5059178 total=100'
	);
	assert.ok(parsed);
	assert.equal(parsed.stagesMs.stretchCreate, 45);
	assert.equal(parsed.facts.audioBytes, 5_059_178);
	assert.equal(parsed.stagesMs.audioBytes, undefined);
});

test('parseDeckLoadPerfConsoleLine separates legacy and modern facts from ms', () => {
	const facts = {
		audioBytes: 5_059_178,
		audioPrefetchHit: 0,
		stemmed: 1,
		deferredToStop: 0,
		decodedShareHit: 1
	};
	assert.deepEqual([...units.DECK_LOAD_STAGE_FACT_KEYS].sort(), Object.keys(facts).sort());
	for (const prefix of ['', 'facts.']) {
		const tokens = Object.entries(facts).map(([key, value]) => `${prefix}${key}=${value}`);
		const parsed = units.parseDeckLoadPerfConsoleLine(
			`[perf] deck-load sid=abc stretchCreate=45 audioBytes=5059178 ${tokens.join(' ')} total=100`
		);
		assert.ok(parsed);
		assert.deepEqual(parsed.stagesMs, { stretchCreate: 45, total: 100 });
		assert.deepEqual(parsed.facts, facts);
	}
});

test('parseDeckLoadPerfConsoleLine rejects unrelated lines and non-finite values', () => {
	assert.equal(units.parseDeckLoadPerfConsoleLine('deck-load stretchCreate=45'), null);
	const parsed = units.parseDeckLoadPerfConsoleLine(
		'[perf] deck-load stretchCreate=45 total=100 decodeMix=Infinity audioBytes=NaN facts.stemmed=Infinity facts.newFlag=1'
	);
	assert.deepEqual(parsed, { stagesMs: { stretchCreate: 45, total: 100 }, facts: {} });
	assert.equal(
		units.formatDeckLoadPerfFacts({ audioBytes: 5_059_178, stemmed: 0 }),
		'facts.audioBytes=5059178 facts.stemmed=0'
	);
});

test('splitDeckLoadStageMap matches NON_DURATION_STAGES', () => {
	const split = units.splitDeckLoadStageMap({
		stretchCreate: 45,
		audioBytes: 5_059_178,
		stemmed: 1,
		total: 100
	});
	assert.deepEqual(split.facts, {
		audioBytes: 5_059_178,
		stemmed: 1
	});
	assert.deepEqual(split.stagesMs, { stretchCreate: 45, total: 100 });
});
