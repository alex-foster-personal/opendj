// requirement: B2BMCAST-04
// Fixtures are GET /api/v1/b2b/multicast bodies produced by the backend's own pure diagnosis
// code (apps/ableton_link/multicast_diagnosis.py: diagnose_link, NearbyHold, diagnosis_answer),
// so the copy below is the backend's, not retyped: a blocked network (0 Link peers for 42.6 s,
// partner up), the partner's Link off, and a healthy pair (message null).
// [if] message is null [then] no notice at all, [else stop]
// [if] Link is named multicast_blocked [then] a warn notice with the three fixes verbatim, [else stop]
// [if] the partner's Link is off [then] an info notice with no fixes and no number, [else stop]
// [if] a number is shown [then] it is the rounded seconds and carries a title explaining it, [else stop]
// [if] the severity is anything but warn or info [then] it throws, never renders as fine
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mv;

before(async () => {
	mv = await loadTypeScriptModule('src/lib/rb/link/b2b-multicast-view.ts');
});

const fixture = (name) =>
	JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8'));
const BLOCKED = fixture('b2b-multicast-blocked.json');
const LINK_OFF_REMOTE = fixture('b2b-multicast-link-off-remote.json');
const OK = fixture('b2b-multicast-ok.json');

describe('b2bMulticastNotice', () => {
	test('a null message shows nothing', () => {
		assert.equal(OK.message, null);
		assert.equal(mv.b2bMulticastNotice(OK), null);
	});

	test('multicast_blocked is a warn notice with the three fixes verbatim', () => {
		const notice = mv.b2bMulticastNotice(BLOCKED);
		assert.equal(notice.code, 'multicast_blocked');
		assert.equal(notice.severity, 'warn');
		assert.equal(notice.headline, 'This network is blocking Link');
		assert.equal(notice.text, BLOCKED.message.text);
		assert.match(notice.text, /Ableton Link uses to find Peter/);
		assert.deepEqual(notice.fixes, [
			'Connect the two laptops with an Ethernet or Thunderbolt cable.',
			'Or share a phone hotspot and join both laptops to it.',
			'Or bring a travel router and join both laptops to it.'
		]);
		assert.equal(notice.title, BLOCKED.message.title);
	});

	test('link_off_remote is an info notice with no fixes and no number', () => {
		const notice = mv.b2bMulticastNotice(LINK_OFF_REMOTE);
		assert.equal(notice.code, 'link_off_remote');
		assert.equal(notice.severity, 'info');
		assert.equal(notice.headline, "Peter's Link is off");
		assert.deepEqual(notice.fixes, []);
		assert.equal(notice.count, null);
	});

	test('the 0-peer number is rounded seconds and carries a title', () => {
		assert.equal(BLOCKED.link.for_s, 42.6);
		const { count } = mv.b2bMulticastNotice(BLOCKED);
		assert.equal(count.text, '0 Link peers for 43 s');
		assert.match(count.title, /continuously for 42\.6 s/);
		assert.match(count.title, /10 s/);
	});

	test('an unmeasured duration says unknown, never a number', () => {
		const { count } = mv.b2bMulticastNotice({ ...BLOCKED, link: { ...BLOCKED.link, for_s: null } });
		assert.equal(count.text, '0 Link peers, duration unknown');
		assert.ok(count.title.length > 0);
	});

	test('an unknown severity throws instead of rendering', () => {
		const bad = { ...BLOCKED, message: { ...BLOCKED.message, severity: 'ok' } };
		assert.throws(() => mv.b2bMulticastNotice(bad), /unknown message severity/);
	});
});
