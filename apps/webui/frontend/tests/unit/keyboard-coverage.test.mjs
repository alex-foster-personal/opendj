// requirement: KEYB-13737, KEYB-14823, KEYB-16175
/**
 * Keyboard coverage report and ratchet (#13689, epic #10346).
 *
 * Regression lines:
 * - if a KEYMAP_COMMANDS id with no opendj chord is missing from noChord.opendj then broken
 * - if a command missing from the Cmd-K row listing is not counted under noPaletteRow then broken
 * - if a hand-written palette row id is counted as having no Cmd-K row then broken
 * - if a gap count rises above its ceiling without the test failing and naming the ids then broken
 * - if the report does not round-trip through JSON unchanged then broken
 *
 * Ratchet: when a PR closes gaps, lower the matching ceiling below to the printed count.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

/** Counts with #13797 and #13737 combined (Fri 13 Nov 2026). Gap buckets may only fall; performanceLetterDigitChords may only rise.
 * #10360 (Tue 17 Nov 2026): Open DJ binds the crossfader keys (opendj 193 -> 191) and adds four Open DJ-only
 * mixer commands (snap left/right, recent-deck cue, master mute) that the rekordbox and Serato presets do not
 * bind yet, so those two ceilings rise by exactly 4; binding them there lowers them again.
 * #14705 (Wed 18 Nov 2026): noPaletteRow is measured from the Cmd-K row listing again, ceiling 0. */
const CEILINGS = {
	noChord: { opendj: 191, rekordbox: 169, serato: 159 },
	noPaletteRow: 0,
	performanceLetterDigitChords: 43
};

let coverage;
let presets;
let palette;
let rows;
let report;

before(async () => {
	coverage = await loadTypeScriptModule('src/lib/keyboard/coverage.ts');
	presets = await loadTypeScriptModule('src/lib/keyboard/presets/index.ts');
	palette = await loadTypeScriptModule('src/lib/palette/commands.ts');
	rows = await loadTypeScriptModule('src/lib/palette/keyboard-command-rows.ts');
	report = coverage.keyboardCoverageReport();
	console.log(JSON.stringify({ keyboardCoverage: report.counts }));
});

function sourcesWith(extra) {
	const sources = coverage.shippedCoverageSources();
	return { ...sources, commands: [...sources.commands, ...extra] };
}

// [if] a KEYMAP_COMMANDS id has no chord in the opendj preset [then] it is listed under noChord.opendj, [else stop].
test('noChord.opendj lists exactly the keymap commands the opendj preset leaves unbound', () => {
	const unbound = presets.unboundCommands('opendj').map((c) => c.id);
	const keymapIds = new Set(
		coverage
			.shippedCoverageSources()
			.commands.filter((c) => c.source === 'keymap')
			.map((c) => c.id)
	);
	assert.deepEqual(
		report.noChord.opendj.filter((id) => keymapIds.has(id)),
		unbound
	);
	assert.ok(report.noChord.opendj.includes('deck.1.play'));
	assert.ok(!report.noChord.opendj.includes('transport.toggle'));
	assert.ok(
		!report.noChord.opendj.includes('dial.position.1'),
		'a registry defaultKey counts as a chord'
	);
});

// [if] every keymap and registry command is listed by the keyboard command rows [then] the report
// counts 0 commands with no Cmd-K row [else stop].
test('every keymap and registry command is listed by the keyboard command rows, so noPaletteRow is 0', () => {
	assert.equal(report.counts.noPaletteRow, 0);
	assert.deepEqual(report.noPaletteRow, []);
	const sources = coverage.shippedCoverageSources();
	const listed = new Set(sources.paletteRowIds);
	for (const cmd of sources.commands) assert.ok(listed.has(cmd.id), cmd.id);
});

// [if] a command is removed from the row listing in a test fixture [then] it is counted as having
// no Cmd-K row [else stop].
test('a command dropped from the Cmd-K row listing is counted under noPaletteRow', () => {
	const dropped = ['deck.1.play', 'dial.position.1'];
	const sources = coverage.shippedCoverageSources();
	const fixture = {
		...sources,
		paletteRowIds: sources.paletteRowIds.filter((id) => !dropped.includes(id))
	};
	const missing = coverage.buildKeyboardCoverageReport(fixture);
	assert.deepEqual(missing.noPaletteRow, dropped);
	assert.equal(missing.counts.noPaletteRow, 2);
	const breach = coverage
		.coverageBreaches(missing, CEILINGS)
		.find((b) => b.bucket === 'noPaletteRow');
	assert.ok(breach, 'noPaletteRow breach');
	assert.deepEqual(breach.ids, dropped);
});

// [if] a command only has a hand-written palette row [then] it still counts as a Cmd-K row [else stop].
test('hand-written palette rows count as Cmd-K rows', () => {
	const handWritten = palette.PALETTE_REGISTRY.commands
		.filter((entry) => entry.run !== null)
		.map((entry) => entry.id);
	assert.ok(handWritten.length > 0, 'the hand-written palette has runnable rows');
	assert.deepEqual(
		rows.cmdkCommandIds({ list: () => [] }).sort(),
		[...new Set(handWritten)].sort()
	);
	const shippedIds = new Set(coverage.shippedCoverageSources().commands.map((c) => c.id));
	const extraId = handWritten.find((id) => !shippedIds.has(id));
	assert.ok(extraId, 'a hand-written row id outside the keymap and registry');
	const withHandWritten = coverage.buildKeyboardCoverageReport(
		sourcesWith([{ id: extraId, source: 'keymap', scopes: ['global'], defaultKeys: [] }])
	);
	assert.ok(!withHandWritten.noPaletteRow.includes(extraId), extraId);
});

// [if] any count rises above its ceiling [then] the test fails and names the new ids, [else stop].
test('shipped counts stay within the ratchet ceilings and a new gap names its id', () => {
	const breaches = coverage.coverageBreaches(report, CEILINGS);
	assert.deepEqual(
		breaches.map((b) => `${b.bucket} ${b.count} > ${b.ceiling}`),
		[],
		`keyboard coverage regressed:\n${breaches.map((b) => `${b.bucket}: ${b.ids.join(', ')}`).join('\n')}`
	);
	const grown = coverage.buildKeyboardCoverageReport(
		sourcesWith([{ id: 'deck.9.brake', source: 'keymap', scopes: ['deck'], defaultKeys: [] }])
	);
	const grownBreaches = coverage.coverageBreaches(grown, CEILINGS);
	assert.deepEqual(
		grownBreaches.map((b) => b.bucket),
		['noChord.opendj', 'noChord.rekordbox', 'noChord.serato', 'noPaletteRow']
	);
	for (const breach of grownBreaches) assert.ok(breach.ids.includes('deck.9.brake'), breach.bucket);
});

// [if] the report is serialised [then] it is plain JSON with the counts and id lists, [else stop].
test('report round-trips through JSON and every count equals its id list length', () => {
	assert.deepEqual(JSON.parse(JSON.stringify(report)), report);
	for (const preset of presets.KEYMAP_PRESET_IDS) {
		assert.equal(report.counts.noChord[preset], report.noChord[preset].length);
	}
	assert.equal(report.counts.noPaletteRow, report.noPaletteRow.length);
	assert.equal(report.counts.performanceLetterDigitChords, report.performanceShortcuts.length);
	assert.ok(
		report.performanceShortcuts.some((s) => s.chord === 'Shift+K' && s.action === 'tempo-reset')
	);
});
