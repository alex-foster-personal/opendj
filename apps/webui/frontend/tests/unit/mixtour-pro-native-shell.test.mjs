/**
 * Native-shell transport wiring guard for the Mixtour Pro.
 *
 * These source assertions are structural regression guards, not hardware
 * acceptance. The dated Air report remains the evidence for real CoreMIDI and
 * four-channel audio behavior.
 */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const root = new URL('../../', import.meta.url);
const read = (path) => readFile(new URL(path, root), 'utf8');

test('Mixtour Pro requests the native master 1/2 plus cue 3/4 topology', async () => {
	const [map, runtime, topology] = await Promise.all([
		read('src/lib/rb/midi/maps/reloop-mixtour-pro.ts'),
		read('src/lib/rb/midi/webmidi.svelte.ts'),
		read('src/lib/rb/audio-output-topology.ts')
	]);
	assert.match(map, /nativeAudioProfile:\s*'master12-cue34'/);
	// IOPIN-12 moved the URL edit into a pure, unit-tested helper (see
	// iopin-12-djio-stereo-fallback.test.mjs for its behavior).
	assert.match(runtime, /djioRedirectTarget\(window\.location\.href, \[\.\.\.profiles\]\[0\], \{\s*savedExternalRouting: hasSavedExternalRouting\(/);
	assert.match(topology, /url\.searchParams\.set\('djio', profile\)/);
});

test('installed-shell MIDI is a bounded CoreMIDI transport into the shared runtime', async () => {
	const [native, runtime] = await Promise.all([
		read('../../desktop/src-tauri/src/midi.rs'),
		read('src/lib/rb/midi/webmidi.svelte.ts')
	]);
	assert.match(native, /MidiInputConnection/);
	assert.match(native, /data\.len\(\) != 3/);
	assert.match(native, /opendj-native-midi-message/);
	assert.match(runtime, /listen<_NativeMidiMessage>/);
	assert.match(runtime, /_dispatch\(device, \{ data: new Uint8Array\(event\.payload\.data\) \}\)/);
	assert.match(runtime, /if \(await _rescanNativePorts\(\)\) return;\s*_nativeUnlisten = await listen/);
	assert.match(runtime, /if \(_transport === 'native'\) \{\s*await _rescanNativePorts\(\);\s*return;/);
});

test('remote shell authority exposes only the bounded MIDI commands and event listener', async () => {
	const [buildScript, capabilityText, updaterText, secondScreenText] = await Promise.all([
		read('../../desktop/src-tauri/build.rs'),
		read('../../desktop/src-tauri/capabilities/midi.json'),
		read('../../desktop/src-tauri/capabilities/updater.json'),
		read('../../desktop/src-tauri/capabilities/second-screen.json')
	]);
	const capability = JSON.parse(capabilityText);
	// The app command list is the two MIDI commands, INSTALL-40's install_local_update
	// (loopback-only manifest, signature-verified install), and SECONDSCREEN's
	// open_second_screen (its own capability, no event listener). Any further command
	// widens the remote-origin authority and must fail here.
	assert.match(
		buildScript,
		/commands\(&\[\s*"native_midi_snapshot",\s*"native_midi_send",\s*"install_local_update",\s*"open_second_screen",\s*"control_shell_window",\s*"query_shell_window_labels",?\s*\]\)/
	);
	// install_local_update is granted by the updater capability alone, never by MIDI.
	assert.deepEqual(JSON.parse(updaterText).permissions, [
		'updater:default',
		'process:allow-restart',
		'process:allow-exit',
		'allow-install-local-update'
	]);
	assert.deepEqual(JSON.parse(secondScreenText).permissions, [
		'allow-open-second-screen',
		'allow-control-shell-window',
		'allow-query-shell-window-labels',
		'core:event:allow-listen',
		'core:event:allow-unlisten'
	]);
	assert.deepEqual(capability.permissions, [
		'allow-native-midi-snapshot',
		'allow-native-midi-send',
		'core:event:allow-listen',
		'core:event:allow-unlisten'
	]);
});

test('four-channel graph assigns stereo master to 1/2 and stereo monitor to 3/4', async () => {
	const topology = await read('src/lib/rb/audio-output-topology.ts');
	assert.match(topology, /masterSplitter\.connect\(merger, 0, 0\)/);
	assert.match(topology, /masterSplitter\.connect\(merger, 1, 1\)/);
	assert.match(topology, /cueSplitter\.connect\(merger, 0, 2\)/);
	assert.match(topology, /cueSplitter\.connect\(merger, 1, 3\)/);
	assert.match(topology, /multichannelMonitorActive:\s*true/);
});
