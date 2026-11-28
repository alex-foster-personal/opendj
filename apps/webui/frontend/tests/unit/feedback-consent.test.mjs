// requirement: PLATFORM-16069
/**
 * Issue #15276: feedback metadata is opt-in. The pin body says whether the
 * operator consented, and the helper adds nothing else to it.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let consent;
before(async () => {
	consent = await loadTypeScriptModule('src/lib/feedback/feedback-consent.ts');
});

const BODY = { text: 'clock overlaps', page: '/performance' };

test('no consent sends feedback_consent false', () => {
	assert.deepEqual(consent.withFeedbackConsent(BODY, false), { ...BODY, feedback_consent: false });
});

test('consent sends feedback_consent true', () => {
	assert.deepEqual(consent.withFeedbackConsent(BODY, true), { ...BODY, feedback_consent: true });
});

test('the helper adds no other key and leaves the body untouched', () => {
	const out = consent.withFeedbackConsent(BODY, true);
	assert.deepEqual(Object.keys(out).sort(), ['feedback_consent', 'page', 'text']);
	assert.equal('feedback_consent' in BODY, false);
});

test('the checkbox label names exactly what is attached', () => {
	assert.equal(consent.FEEDBACK_CONSENT_LABEL, 'Attach app version and support ID');
});
