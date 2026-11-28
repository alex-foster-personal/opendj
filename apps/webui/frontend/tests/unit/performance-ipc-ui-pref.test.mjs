// requirement: CUSTSCR-15869
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// Issue #10204: one `ui_pref` performance command sets any implemented
// boolean, enum or number Settings catalog entry, validated against the
// catalog, through the Settings overlay's own `applySettingChange`.

const catalog = await loadTypeScriptModule('src/lib/settings/catalog.ts');
const uiPref = await loadTypeScriptModule('src/lib/settings/ui-pref-command.ts');
const guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');

const CATALOG = catalog.SETTINGS_CATALOG;

function _spy() {
	const calls = [];
	return { calls, apply: (id, value) => calls.push([id, value]) };
}

function _byKind(kind) {
	const def = CATALOG.find((entry) => entry.implemented && entry.control.kind === kind);
	assert.ok(def, `the catalog has an implemented ${kind} entry`);
	return def;
}

test('[if] ui_pref names library_density with value compact [then] applySettingChange is called once with that id and value, [else stop].', () => {
	const spy = _spy();
	uiPref.runUiPrefCommand(
		{ id: 'library_density', value: 'compact' },
		{ catalog: CATALOG, apply: spy.apply }
	);
	assert.deepEqual(spy.calls, [['library_density', 'compact']]);
});

test('[if] ui_pref names an unknown id, an unimplemented entry, or a path_lines, link or multi_bool entry [then] it is refused naming the id and nothing is written, [else stop].', () => {
	const spy = _spy();
	const run =
		(id, value, cat = CATALOG) =>
		() =>
			uiPref.runUiPrefCommand({ id, value }, { catalog: cat, apply: spy.apply });
	assert.throws(
		run('no_such_setting', true),
		/ui_pref: no_such_setting is not a Settings catalog id/
	);
	const unimplemented = [
		{ ...CATALOG.find((d) => d.id === 'library_density'), implemented: false }
	];
	assert.throws(
		run('library_density', 'compact', unimplemented),
		/ui_pref: library_density is not implemented/
	);
	for (const kind of ['path_lines', 'link', 'multi_bool']) {
		const def = _byKind(kind);
		assert.throws(
			run(def.id, 'x'),
			new RegExp(`ui_pref: ${def.id.replace('.', '\\.')} is a ${kind} entry`)
		);
	}
	assert.deepEqual(spy.calls, [], 'nothing is written');
});

test('[if] ui_pref gives an enum value outside the options or a number outside min..max [then] it is refused with the allowed set or range, [else stop].', () => {
	const spy = _spy();
	const density = CATALOG.find((d) => d.id === 'library_density');
	const options = density.control.options.map((o) => o.value).join('|');
	assert.throws(
		() =>
			uiPref.runUiPrefCommand(
				{ id: 'library_density', value: 'huge' },
				{ catalog: CATALOG, apply: spy.apply }
			),
		{ message: `ui_pref: library_density must be one of ${options}, got huge` }
	);
	const number = _byKind('number');
	const { min, max } = number.control;
	assert.throws(
		() =>
			uiPref.runUiPrefCommand(
				{ id: number.id, value: max + 1 },
				{ catalog: CATALOG, apply: spy.apply }
			),
		new RegExp(`must be within ${min}\\.\\.${max}`)
	);
	assert.throws(
		() =>
			uiPref.runUiPrefCommand(
				{ id: number.id, value: 'loud' },
				{ catalog: CATALOG, apply: spy.apply }
			),
		new RegExp(`takes a number in ${min}\\.\\.${max}`)
	);
	const bool = _byKind('boolean');
	assert.throws(
		() =>
			uiPref.runUiPrefCommand(
				{ id: bool.id, value: 'yes' },
				{ catalog: CATALOG, apply: spy.apply }
			),
		/takes true or false/
	);
	assert.deepEqual(spy.calls, []);
	// A number in range goes over as its text, as the overlay slider writes it.
	uiPref.runUiPrefCommand({ id: number.id, value: min }, { catalog: CATALOG, apply: spy.apply });
	assert.deepEqual(spy.calls, [[number.id, String(min)]]);
});

test('[if] an enum option is a numeral and the CLI sends it as a number [then] it is applied as the option text, [else stop].', () => {
	const fake = [
		{
			id: 'fake_db',
			label: 'x',
			group: 'mixer',
			keywords: [],
			title: 't',
			detail: 'd',
			implemented: true,
			control: {
				kind: 'enum',
				options: [
					{ value: '0', label: '0' },
					{ value: '-6', label: '-6' }
				]
			}
		}
	];
	const spy = _spy();
	uiPref.runUiPrefCommand({ id: 'fake_db', value: -6 }, { catalog: fake, apply: spy.apply });
	assert.deepEqual(spy.calls, [['fake_db', '-6']]);
});

test('[if] the bus receives ui_pref [then] the wire parser takes exactly id and a boolean, string or finite number value, [else stop].', () => {
	assert.deepEqual(
		guards._parseCommand({ type: 'ui_pref', id: 'library_density', value: 'compact' }),
		{
			type: 'ui_pref',
			id: 'library_density',
			value: 'compact'
		}
	);
	assert.deepEqual(guards._parseCommand({ type: 'ui_pref', id: 'x', value: 2 }), {
		type: 'ui_pref',
		id: 'x',
		value: 2
	});
	assert.throws(
		() => guards._parseCommand({ type: 'ui_pref', id: '', value: true }),
		/Settings catalog id/
	);
	assert.throws(
		() => guards._parseCommand({ type: 'ui_pref', id: 'x', value: null }),
		/boolean, string or finite number/
	);
	assert.throws(
		() => guards._parseCommand({ type: 'ui_pref', id: 'x', value: Number.NaN }),
		/finite number/
	);
	assert.throws(
		() => guards._parseCommand({ type: 'ui_pref', id: 'x', value: true, deck: 1 }),
		/unexpected fields: deck/
	);
});

test('[if] ui_pref runs through the page dispatcher [then] the setting is written and the mirror reads it; a refusal rejects naming the id, [else stop].', async () => {
	const ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts');
	globalThis.window = {};
	const uninstall = ipc.installPerformanceBrowserIpc();
	try {
		const state = await ipc.dispatchPerformanceCommand({
			type: 'ui_pref',
			id: 'mixer_mode',
			value: 'external'
		});
		assert.equal(state.mixer.mixer_mode.mode, 'external');
		await assert.rejects(
			ipc.dispatchPerformanceCommand({ type: 'ui_pref', id: 'mixer_mode', value: 'hardware' }),
			/ui_pref: mixer_mode must be one of internal\|external/
		);
		assert.equal(ipc.queryPerformanceState().mixer.mixer_mode.mode, 'external');
	} finally {
		uninstall();
		delete globalThis.window;
	}
});
