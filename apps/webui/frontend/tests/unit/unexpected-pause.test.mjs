import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, describe, it } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/unexpected-pause.ts');
});

const base = {
	autoplay_armed: false,
	context_state: 'running',
	playing: false,
	position_ms: 0,
	duration_ms: 300_000,
	processor_error: null,
	autoplay_handoff_in_flight: false
};

const RAW_DIAGNOSTIC_TOKENS = [
	/cause=/,
	/position_ms=/,
	/decoded_duration_ms=/,
	/metadata_duration_ms=/
];

function assertHumanMessage(message) {
	for (const token of RAW_DIAGNOSTIC_TOKENS) {
		assert.doesNotMatch(message, token, `human toast must not contain ${token}`);
	}
}

describe('diagnoseUnexpectedPause', () => {
	it('returns null for a command pause', () => {
		assert.equal(mod.diagnoseUnexpectedPause({ ...base, origin: 'command' }), null);
	});

	it('returns null for natural-end with autoplay armed', () => {
		assert.equal(
			mod.diagnoseUnexpectedPause({ ...base, origin: 'natural-end', autoplay_armed: true }),
			null
		);
	});

	it('returns null for natural-end with autoplay off', () => {
		assert.equal(mod.diagnoseUnexpectedPause({ ...base, origin: 'natural-end' }), null);
	});

	it('returns context-suspended when the context is suspended and a deck claims playing', () => {
		assert.equal(
			mod.diagnoseUnexpectedPause({
				...base,
				origin: 'other',
				playing: true,
				context_state: 'suspended'
			}),
			'context-suspended'
		);
	});

	it('returns worklet-error when processor_error is set', () => {
		assert.equal(
			mod.diagnoseUnexpectedPause({ ...base, origin: 'other', processor_error: 'node died' }),
			'worklet-error'
		);
	});

	it('returns autoplay-handoff-failed when a handoff is in flight mid-track', () => {
		assert.equal(
			mod.diagnoseUnexpectedPause({
				...base,
				origin: 'other',
				autoplay_handoff_in_flight: true,
				position_ms: 167_090
			}),
			'autoplay-handoff-failed'
		);
	});

	it('returns source-ended-early for an untagged mid-track stop', () => {
		assert.equal(
			mod.diagnoseUnexpectedPause({
				...base,
				origin: 'other',
				position_ms: 167_090,
				duration_ms: 300_000
			}),
			'source-ended-early'
		);
	});
});

describe('formatMsAsClock', () => {
	it('floors fractional seconds and zero-pads', () => {
		assert.equal(mod.formatMsAsClock(29_692), '0:29');
	});

	it('renders minute boundaries', () => {
		assert.equal(mod.formatMsAsClock(60_000), '1:00');
	});
});

describe('formatUnexpectedPauseDiagnostic', () => {
	it('preserves raw cause, deck, and position fields', () => {
		const message = mod.formatUnexpectedPauseDiagnostic({
			cause: 'source-ended-early',
			deck: 2,
			position_ms: 29_692,
			decoded_duration_ms: 29_700,
			metadata_duration_ms: 252_000
		});
		assert.match(message, /cause=source-ended-early/);
		assert.match(message, /deck=2/);
		assert.match(message, /position_ms=29692/);
		assert.match(message, /decoded_duration_ms=29700/);
		assert.match(message, /metadata_duration_ms=252000/);
	});

	it('records null metadata duration for source-ended-early', () => {
		const message = mod.formatUnexpectedPauseDiagnostic({
			cause: 'source-ended-early',
			deck: 1,
			position_ms: 10_000,
			decoded_duration_ms: 30_000,
			metadata_duration_ms: null
		});
		assert.match(message, /metadata_duration_ms=null/);
	});

	it('includes context state when present', () => {
		const message = mod.formatUnexpectedPauseDiagnostic({
			cause: 'context-suspended',
			deck: 1,
			position_ms: 1_000,
			context_state: 'suspended'
		});
		assert.match(message, /state=suspended/);
	});
});

// private-path-redacted section 1: human source-ended-early copy must stay
// truthful for every duration-evidence state (issue #13223).
describe('source-ended-early duration evidence', () => {
	it('[if] listed duration is available for an early source end [then] the toast names deck, stop, and listed end, [else stop].', () => {
		const message = mod.formatUnexpectedPauseMessage({
			cause: 'source-ended-early',
			deck: 2,
			position_ms: 29_692,
			decoded_duration_ms: 29_700,
			metadata_duration_ms: 252_000
		});
		assert.equal(
			message,
			"Deck 2 stopped at 0:29, before the track's listed end (4:12). The audio file may be cut short."
		);
		assert.doesNotMatch(message, /decoded audio ends/);
		assertHumanMessage(message);
	});

	it('[if] only decoded duration is available for an early source end [then] the toast names decoded end not listed length, [else stop].', () => {
		const message = mod.formatUnexpectedPauseMessage({
			cause: 'source-ended-early',
			deck: 1,
			position_ms: 29_692,
			decoded_duration_ms: 30_000,
			metadata_duration_ms: null
		});
		assert.equal(
			message,
			'Deck 1 stopped at 0:29, before the decoded audio ends (0:30). The audio file may be cut short.'
		);
		assert.doesNotMatch(message, /listed end/);
		assertHumanMessage(message);
	});

	it('[if] neither duration is available [then] the toast says listed length is unavailable, [else stop].', () => {
		const message = mod.formatUnexpectedPauseMessage({
			cause: 'source-ended-early',
			deck: 2,
			position_ms: 29_692,
			decoded_duration_ms: null,
			metadata_duration_ms: null
		});
		assert.match(
			message,
			/Deck 2 stopped at 0:29 before the track should have ended\. The listed length is unavailable\. The audio file may be cut short\./
		);
		assert.doesNotMatch(message, /listed end/);
		assert.doesNotMatch(message, /decoded audio ends/);
		assertHumanMessage(message);
	});
});

describe('formatUnexpectedPauseMessage', () => {
	it('formats context-suspended without diagnostic tokens', () => {
		const message = mod.formatUnexpectedPauseMessage({
			cause: 'context-suspended',
			deck: 3,
			position_ms: 45_000,
			context_state: 'suspended'
		});
		assert.match(message, /Deck 3/);
		assert.match(message, /interrupted/);
		assertHumanMessage(message);
	});

	it('formats worklet-error without diagnostic tokens', () => {
		const message = mod.formatUnexpectedPauseMessage({
			cause: 'worklet-error',
			deck: 4,
			position_ms: 12_345
		});
		assert.match(message, /Deck 4/);
		assert.match(message, /processor failed/);
		assertHumanMessage(message);
	});

	it('formats autoplay-handoff-failed without diagnostic tokens', () => {
		const message = mod.formatUnexpectedPauseMessage({
			cause: 'autoplay-handoff-failed',
			deck: 1,
			position_ms: 167_090
		});
		assert.match(message, /Deck 1/);
		assert.match(message, /AutoPlay/);
		assertHumanMessage(message);
	});
});

describe('commanded stops carry the command origin', () => {
	// if a DJ's own stop reaches the classifier as origin "other", pressing CUE
	// on a playing deck raises "The audio file may be cut short" -- broken.
	const engine = readFileSync(
		new URL('../../src/lib/rb/audio-engine.svelte.ts', import.meta.url),
		'utf8'
	);

	function methodBody(signature) {
		const start = engine.indexOf(signature);
		assert.notEqual(start, -1, `${signature} not found in the audio engine`);
		const end = engine.indexOf('\n\t}\n', start);
		assert.notEqual(end, -1, `${signature} has no closing brace`);
		return engine.slice(start, end);
	}

	for (const [signature, stopCall] of [
		['async pressCue(deck: DeckId, pressT0Ms?: number): Promise<void> {', '_schedulePress('],
		['async rescueStopAllTogether(decks: readonly DeckId[]): Promise<void> {', 'decks.map(stop)']
	]) {
		it(`${signature.split('(')[0]} schedules its stop inside withPauseOrigin('command')`, () => {
			const body = methodBody(signature);
			const stop = body.indexOf(stopCall);
			assert.notEqual(stop, -1, `${stopCall} not found: the method no longer stops a deck here`);
			const scope = body.lastIndexOf("withPauseOrigin('command', () =>", stop);
			assert.notEqual(scope, -1, 'the stop is scheduled with no command origin');
			// The origin is restored when the callback returns, so the schedule
			// call must start before any await inside that callback.
			assert.doesNotMatch(body.slice(scope, stop), /await /);
		});
	}
});
