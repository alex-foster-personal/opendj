// requirement: B2BBOOTH-16134d
// [if] a booth-received track id (usb-peer-<lender>-<id>) is routed to the physical USB routes [then] the partner's deck never loads
// [if] a physical stick id or a library id stops routing where it did [then] stick and library loads break
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let source;
before(async () => {
	source = await loadTypeScriptModule('src/lib/rb/track-source.ts');
});

test('a booth-received track loads from the B2B routes', () => {
	assert.equal(source.isPeerUsbTrackId('usb-peer-e36ced28ec0f-748382f5'), true);
	assert.equal(
		source.trackApiPath('usb-peer-e36ced28ec0f-748382f5', '/audio'),
		'/api/v1/b2b/usb/tracks/usb-peer-e36ced28ec0f-748382f5/audio'
	);
});

test('stick and library ids route as before', () => {
	assert.equal(source.isPeerUsbTrackId('usb-1A2B3C4D-5'), false);
	assert.equal(source.trackApiPath('usb-1A2B3C4D-5'), '/api/v1/usb/tracks/usb-1A2B3C4D-5');
	assert.equal(source.trackApiPath('abc123', '/anlz'), '/api/v1/tracks/abc123/anlz');
});
