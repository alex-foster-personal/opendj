// requirement: USBPLAY-13
/**
 * - [if] the synthesized mounted-stick export has one absent file [then] the
 *   strict parser accepts it and row mapping preserves its broken status
 * - [if] the export carries play counts 7 and 0 [then] row mapping preserves
 *   both counts for the browser table
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const FIXTURE = await loadTypeScriptModule('tests/e2e/support/usb-broken-rows-fixture.ts', {});
const WIRE = await loadTypeScriptModule('src/lib/rb/usb-row-wire.ts', {});

test('[if] the synthesized mounted-stick export has one absent file [then] strict parsing and mapping preserve the broken row', () => {
	const parsed = WIRE.parseUsbLibraryWire(FIXTURE.USB_BROKEN_LIBRARY);
	assert.deepEqual(
		parsed.tracks.map((track) => track.id),
		[FIXTURE.USB_BROKEN_MISSING_ID, FIXTURE.USB_BROKEN_PLAYED_ID, FIXTURE.USB_BROKEN_UNPLAYED_ID]
	);
	const rows = parsed.tracks.map((track, index) =>
		WIRE.rowFromUsbTrack(
			track,
			{ volume_uuid: FIXTURE.USB_BROKEN_VOLUME_UUID, present: true },
			index + 1
		)
	);
	assert.deepEqual(
		rows.map((row) => [row.stable_id, row.file_exists, row.file_availability, row.order]),
		[
			[FIXTURE.USB_BROKEN_MISSING_ID, false, 'absent', 1],
			[FIXTURE.USB_BROKEN_PLAYED_ID, true, 'present', 2],
			[FIXTURE.USB_BROKEN_UNPLAYED_ID, true, 'present', 3]
		]
	);
});

test('[if] the export carries play counts 7 and 0 [then] row mapping preserves both counts', () => {
	const parsed = WIRE.parseUsbLibraryWire(FIXTURE.USB_BROKEN_LIBRARY);
	const rows = parsed.tracks.map((track, index) =>
		WIRE.rowFromUsbTrack(
			track,
			{ volume_uuid: FIXTURE.USB_BROKEN_VOLUME_UUID, present: true },
			index + 1
		)
	);
	assert.deepEqual(
		rows.map((row) => [row.stable_id, row.play_count]),
		[
			[FIXTURE.USB_BROKEN_MISSING_ID, 0],
			[FIXTURE.USB_BROKEN_PLAYED_ID, 7],
			[FIXTURE.USB_BROKEN_UNPLAYED_ID, 0]
		]
	);
});
