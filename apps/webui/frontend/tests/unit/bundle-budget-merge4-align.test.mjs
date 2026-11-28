// Synthetic unit inputs, not historical build or release evidence (issue #11530).
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { gzipSync } from 'node:zlib';
import {
	MERGE4_MEASURED_ON,
	MERGE4_SHA,
	MERGE4_SURFACES,
	PRE_MERGE4_MISALIGNED_PERFORMANCE
} from '../../scripts/bundle-budget-merge4.mjs';

const FRONTEND = fileURLToPath(new URL('../../', import.meta.url));
const GATE = join(FRONTEND, 'scripts/bundle-budget.mjs');
const gzipBytes = (source) => gzipSync(Buffer.from(source)).length;

// Tune actual compressed bytes, including imports, rather than raw string length.
function paddedModule(prefix, target) {
	let state = 11530;
	const buffer = Buffer.alloc(target * 2);
	for (let index = 0; index < buffer.length; index += 1) {
		state ^= state << 13;
		state ^= state >>> 17;
		state ^= state << 5;
		buffer[index] = state & 255;
	}
	const render = (length) =>
		`${prefix}export const payload="${buffer.subarray(0, length).toString('base64')}";`;
	let low = 0;
	let high = buffer.length;
	while (low < high) {
		const mid = Math.floor((low + high) / 2);
		if (gzipBytes(render(mid)) < target) low = mid + 1;
		else high = mid;
	}
	const source = render(low);
	assert.ok(Math.abs(gzipBytes(source) - target) < 16);
	return source;
}

function fixture(t, sizes = {}) {
	const root = mkdtempSync(join(tmpdir(), 'merge4-budget-'));
	t.after(() => rmSync(root, { recursive: true, force: true }));
	const immutable = join(root, 'build/_app/immutable');
	const budgets = join(root, 'budgets');
	const write = (path, source) => {
		mkdirSync(dirname(path), { recursive: true });
		writeFileSync(path, source, 'utf8');
	};
	const files = {
		'entry/start.js': 'import "../chunks/shared.js";',
		'entry/app.js': 'import("../nodes/1.js");import("../chunks/deferred.js");',
		'nodes/0.js': 'import "../chunks/shared.js";',
		'nodes/1.js': 'export const error=true;',
		'nodes/2.js': 'import "../chunks/library.js";',
		'nodes/3.js': 'import "../chunks/performance.js";',
		'nodes/4.js': 'import "../chunks/other-lazy.js";',
		'chunks/shared.js': 'export const shared=true;',
		'chunks/library.js': 'import "./shared.js";',
		'chunks/performance.js':
			'import "./shared.js";new URL("../assets/worklet.js",import.meta.url);',
		'chunks/other-lazy.js': 'import "./shared.js";',
		'chunks/deferred.js': 'export const deferred=true;',
		'assets/worklet.js': 'registerProcessor("fixture",class extends AudioWorkletProcessor {});'
	};
	const owners = {
		library: ['entry/start.js', 'entry/app.js', 'nodes/0.js', 'nodes/2.js', 'chunks/shared.js'],
		performance: ['nodes/3.js', 'assets/worklet.js'],
		'other-lazy': ['nodes/1.js', 'nodes/4.js', 'chunks/deferred.js']
	};
	for (const [index, [name, record]] of Object.entries(MERGE4_SURFACES).entries()) {
		const overhead = owners[name].reduce((sum, file) => sum + gzipBytes(files[file]), 0);
		const chunk = `chunks/${name}.js`;
		files[chunk] = paddedModule(files[chunk], (sizes[name] ?? record.measured) - overhead);
		write(
			join(budgets, name, 'base.json'),
			JSON.stringify({
				note: 'Synthetic merge4 unit budget',
				order: (index + 1) * 10,
				attribution: { graph: name === 'other-lazy' ? 'other' : name },
				...record,
				measured_on: MERGE4_MEASURED_ON,
				baseline_sha: MERGE4_SHA
			})
		);
	}
	for (const [file, source] of Object.entries(files)) write(join(immutable, file), source);
	write(
		join(root, 'build/index.html'),
		'<script src="/_app/immutable/entry/start.js"></script><script src="/_app/immutable/entry/app.js"></script>'
	);
	write(
		join(root, '.svelte-kit/generated/client/app.js'),
		'export const dictionary = {\n"/": [2], "/performance": [3], "/sets": [4]\n};'
	);
	return { root, budgets, immutable, write };
}

function run(f) {
	const measurement = join(f.root, 'measurement.json');
	const result = spawnSync(
		process.execPath,
		[
			GATE,
			'--root',
			f.root,
			'--budgets',
			f.budgets,
			'--json',
			'--attribution',
			'--measure',
			measurement
		],
		{
			encoding: 'utf8',
			timeout: 30000
		}
	);
	assert.ifError(result.error);
	assert.notEqual(result.status, null, result.stderr);
	return {
		code: result.status,
		report: JSON.parse(readFileSync(measurement, 'utf8')),
		stderr: result.stderr
	};
}

function inventory(root, prefix = '') {
	return readdirSync(root, { withFileTypes: true })
		.flatMap((entry) => {
			const file = `${prefix}${entry.name}`;
			if (entry.isDirectory()) return inventory(join(root, entry.name), `${file}/`);
			return file.endsWith('.js') ? [file] : [];
		})
		.sort();
}

test('merge4 historical pairs and later live rebaseline provenance remain explicit', () => {
	assert.equal(MERGE4_SHA, '0f403cb7cc');
	assert.equal(MERGE4_MEASURED_ON, 'Wed 28 Oct 2026');
	assert.deepEqual(MERGE4_SURFACES, {
		library: { measured: 293390, limit: 295936 },
		performance: { measured: 291002, limit: 293888 },
		'other-lazy': { measured: 382057, limit: 382976 }
	});
	assert.deepEqual(PRE_MERGE4_MISALIGNED_PERFORMANCE, { measured: 291224, limit: 294912 });
	const current = {
		library: [324631, 331776, '20a77a0b3e'],
		performance: [399251, 407552, '86084188b4'],
		'other-lazy': [485775, 495616, '86084188b4']
	};
	const history = readFileSync(join(FRONTEND, 'budgets/HISTORY.md'), 'utf8');
	assert.match(history, /discussion_r4411069465/);
	assert.match(history, /merge6/);
	for (const [name, record] of Object.entries(MERGE4_SURFACES)) {
		assert.ok(history.includes(`| ${name} | ${record.measured} | ${record.limit} |`));
		const base = JSON.parse(readFileSync(join(FRONTEND, 'budgets', name, 'base.json'), 'utf8'));
		assert.deepEqual([base.measured, base.limit, base.baseline_sha], current[name]);
		assert.equal(base.measured_on, 'Thu 5 Nov 2026');
		assert.ok(base.note.includes(`budgets/${name}/HISTORY.md`));
		const surfaceHistory = readFileSync(join(FRONTEND, 'budgets', name, 'HISTORY.md'), 'utf8');
		assert.ok(surfaceHistory.includes(`measured ${record.measured}, limit ${record.limit}`));
	}
});

for (const sizes of [{}, { library: 4096 }]) {
	test(`merge4-compliant graphs pass with complete unique attribution (${JSON.stringify(sizes)})`, (t) => {
		const f = fixture(t, sizes);
		const { code, report, stderr } = run(f);
		for (const [name, total] of Object.entries(report.totals)) {
			assert.ok(Math.abs(total.bytes - (sizes[name] ?? MERGE4_SURFACES[name].measured)) < 16);
			assert.ok(total.bytes < MERGE4_SURFACES[name].limit);
			const rows = report.files.filter((row) => row.surface === name);
			assert.equal(
				total.bytes,
				rows.reduce((sum, row) => sum + row.bytes, 0)
			);
			assert.equal(total.files, rows.length);
		}
		assert.equal(code, 0, stderr);
		assert.deepEqual(report.unattributed, []);
		assert.deepEqual(report.files.map((row) => row.file).sort(), inventory(f.immutable));
		assert.equal(new Set(report.files.map((row) => row.file)).size, report.files.length);
		assert.ok(report.files.every((row) => row.surface in MERGE4_SURFACES));
		for (const [file, surface] of [
			['chunks/shared.js', 'library'],
			['assets/worklet.js', 'performance'],
			['chunks/deferred.js', 'other-lazy']
		]) {
			assert.equal(report.files.find((row) => row.file === file)?.surface, surface);
		}
	});
}

test('corrected performance ceiling rejects bytes the stale extra KiB permitted', (t) => {
	const f = fixture(t, { library: 4096, performance: 294400 });
	const corrected = run(f);
	assert.ok(corrected.report.totals.performance.bytes > 293888);
	assert.ok(corrected.report.totals.performance.bytes < 294912);
	assert.equal(corrected.code, 1);
	assert.match(corrected.stderr, /budget "performance" exceeded/);
	assert.doesNotMatch(corrected.stderr, /budget "(?:library|other-lazy)" exceeded/);
	const path = join(f.budgets, 'performance/base.json');
	const base = JSON.parse(readFileSync(path, 'utf8'));
	f.write(path, JSON.stringify({ ...base, ...PRE_MERGE4_MISALIGNED_PERFORMANCE }));
	const stale = run(f);
	assert.deepEqual(stale.report.totals, corrected.report.totals);
	assert.equal(stale.code, 0, stale.stderr);
});

test('small library cannot hide other-lazy exceeding its aligned ceiling', (t) => {
	const f = fixture(t, { library: 4096, 'other-lazy': 383488 });
	const { code, report, stderr } = run(f);
	assert.ok(report.totals['other-lazy'].bytes > MERGE4_SURFACES['other-lazy'].limit);
	assert.ok(report.totals.library.bytes < MERGE4_SURFACES.library.limit);
	assert.equal(code, 1);
	assert.match(stderr, /budget "other-lazy" exceeded/);
	assert.doesNotMatch(stderr, /budget "(?:library|performance)" exceeded/);
});

test('nested unreachable emitted JS still fails as UNATTRIBUTED', (t) => {
	const f = fixture(t);
	f.write(join(f.immutable, 'workers/nested/orphan.js'), 'export const orphan=true;');
	const { code, report, stderr } = run(f);
	assert.equal(code, 1);
	assert.deepEqual(
		report.unattributed.map((row) => row.file),
		['workers/nested/orphan.js']
	);
	assert.equal(
		report.files.find((row) => row.file === 'workers/nested/orphan.js').surface,
		'UNATTRIBUTED'
	);
	assert.match(stderr, /belong to no budget/);
});
