import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import test from 'node:test';

const frontendRoot = join(dirname(fileURLToPath(import.meta.url)), '../..');
const read = (rel) => readFileSync(join(frontendRoot, rel), 'utf8');

// PR #12832 (issue #11467) moved the settings catalog and the non-default admin panels behind
// import(). What that buys is structural: those modules sit outside the static closure of the
// eagerly loaded shell and of the /settings, /admin, and /performance route nodes. A byte pin on
// other-lazy cannot prove that and breaks on any unrelated growth, so the size half reads the
// surface's recorded budget (budgets/other-lazy/base.json plus its charges, the same limit the
// bundle gate enforces) and the structural half reads Vite's module graph.

const VITE_MANIFEST = '.svelte-kit/output/client/.vite/manifest.json';
const NODES_DIR = '.svelte-kit/generated/client-optimized/nodes';
const ISSUE_OTHER_LAZY_MAX = 305152;
const SETTINGS_OVERLAY = 'src/lib/components/settings/SettingsOverlay.svelte';
const ADMIN_LAZY_PANELS = [
	'DiagnosticsPanel',
	'PlaygroundPanel',
	'SpotifyPanes',
	'TitleFixPanel'
].map((name) => `src/routes/admin/${name}.svelte`);

function _routeNodeKey(component) {
	const keys = readdirSync(join(frontendRoot, NODES_DIR))
		.filter((file) =>
			readFileSync(join(frontendRoot, NODES_DIR, file), 'utf8').includes(`/${component}"`)
		)
		.map((file) => `${NODES_DIR}/${file}`);
	assert.equal(
		keys.length,
		1,
		`exactly one route node renders ${component}, found ${keys.join(', ') || 'none'}`
	);
	return keys[0];
}

function _staticClosure(manifest, roots) {
	const seen = new Set();
	const queue = [...roots];
	while (queue.length) {
		const key = queue.pop();
		if (seen.has(key)) continue;
		assert.ok(manifest[key], `${key} is not in the Vite manifest`);
		seen.add(key);
		queue.push(...(manifest[key].imports ?? []));
	}
	return seen;
}

function _emittedJsFiles(root, prefix = '') {
	const files = [];
	for (const name of readdirSync(root)) {
		const relative = prefix ? `${prefix}/${name}` : name;
		const absolute = join(root, name);
		if (statSync(absolute).isDirectory()) files.push(..._emittedJsFiles(absolute, relative));
		else if (name.endsWith('.js')) files.push(relative);
	}
	return files.sort();
}

function _chunkKeyNamed(manifest, name) {
	const keys = Object.keys(manifest).filter((key) => manifest[key].name === name);
	assert.equal(
		keys.length,
		1,
		`exactly one chunk is named "${name}", found ${keys.join(', ') || 'none'}`
	);
	return keys[0];
}

test('[if] production build and bundle-budget JSON [then] other-lazy gzip is within its recorded budget, [else stop].', (t) => {
	if (!existsSync(join(frontendRoot, 'build/_app/immutable'))) {
		// The unit job on CI runs before the production build is restored, so there is nothing to measure there.
		t.skip('needs a production build on disk (pnpm build); this job has none');
		return;
	}
	const measurePath = join(frontendRoot, 'build', '.tmp-bundle-measure.json');
	execFileSync('node', ['scripts/bundle-budget.mjs', '--attribution', '--measure', measurePath], {
		cwd: frontendRoot,
		stdio: 'pipe'
	});
	const report = JSON.parse(readFileSync(measurePath, 'utf8'));
	const bytes = report.totals['other-lazy']?.bytes;
	const budget = report.budgets.find((b) => b.name === 'other-lazy');
	assert.equal(typeof bytes, 'number');
	assert.ok(budget, 'the measurement carries the other-lazy budget');
	assert.ok(
		bytes <= budget.limit,
		`other-lazy ${bytes} > limit ${budget.limit} = base ${budget.base.limit} + charges ${budget.charged}`
	);
	assert.equal(report.unattributed?.length ?? 0, 0, 'no UNATTRIBUTED chunks');
	const emitted = _emittedJsFiles(join(frontendRoot, 'build/_app/immutable'));
	const attributed = report.files?.map(({ file }) => file) ?? [];
	assert.equal(attributed.length, emitted.length, 'every emitted JS file has one attribution row');
	assert.equal(
		new Set(attributed).size,
		attributed.length,
		'no emitted JS file is attributed twice'
	);
	assert.deepEqual(
		[...attributed].sort(),
		emitted,
		'attribution covers the complete emitted JS inventory'
	);
	const surfaces = new Set(report.budgets.map(({ name }) => name));
	for (const row of report.files ?? [])
		assert.ok(surfaces.has(row.surface), `unknown surface ${row.surface}`);
	for (const budgetRow of report.budgets) {
		const bytes = (report.files ?? [])
			.filter(({ surface }) => surface === budgetRow.name)
			.reduce((sum, { bytes }) => sum + bytes, 0);
		assert.equal(
			bytes,
			report.totals[budgetRow.name]?.bytes,
			`${budgetRow.name} attribution matches its total`
		);
	}
});

test('[if] ISSUE_11467_STRICT=1 and a production build exists [then] other-lazy is at or below 305152 gzip bytes, [else stop].', (t) => {
	if (process.env.ISSUE_11467_STRICT !== '1') {
		t.skip('set ISSUE_11467_STRICT=1 for the issue acceptance check');
		return;
	}
	if (!existsSync(join(frontendRoot, 'build/_app/immutable'))) {
		t.skip('needs a production build on disk (pnpm build); this job has none');
		return;
	}
	const measurePath = join(frontendRoot, 'build', '.tmp-bundle-measure.json');
	execFileSync('node', ['scripts/bundle-budget.mjs', '--attribution', '--measure', measurePath], {
		cwd: frontendRoot,
		stdio: 'pipe'
	});
	const report = JSON.parse(readFileSync(measurePath, 'utf8'));
	const bytes = report.totals['other-lazy']?.bytes;
	assert.equal(typeof bytes, 'number');
	assert.ok(
		bytes <= ISSUE_OTHER_LAZY_MAX,
		`other-lazy ${bytes} > issue ceiling ${ISSUE_OTHER_LAZY_MAX}`
	);
	assert.equal(report.unattributed?.length ?? 0, 0, 'no UNATTRIBUTED chunks');
});

test('[if] production build module graph [then] settings catalog/apply and admin panels are outside eager, /settings, /admin, and /performance static closures, [else stop].', (t) => {
	if (!existsSync(join(frontendRoot, VITE_MANIFEST))) {
		// The unit job on CI runs before the production build is restored, so there is nothing to measure there.
		t.skip('needs a production build on disk (pnpm build); this job has none');
		return;
	}
	const manifest = JSON.parse(read(VITE_MANIFEST));
	const catalog = _chunkKeyNamed(manifest, 'catalog');
	const apply = 'src/lib/settings/apply.ts';
	const settingsOverlay = _chunkKeyNamed(manifest, 'SettingsOverlay');
	assert.equal(
		settingsOverlay,
		SETTINGS_OVERLAY,
		`${SETTINGS_OVERLAY} is the overlay manifest entry`
	);
	assert.ok(
		manifest[settingsOverlay]?.isDynamicEntry,
		`${settingsOverlay} is its own lazily loaded chunk`
	);
	assert.ok(manifest[apply]?.isDynamicEntry, `${apply} is its own lazily loaded chunk`);
	const settingsNode = _routeNodeKey('src/routes/settings/+page.svelte');
	const adminNode = _routeNodeKey('src/routes/admin/+page.svelte');
	const performanceNode = _routeNodeKey('src/routes/performance/+page.svelte');
	const performancePreloadNode = _routeNodeKey('src/routes/performance/preload1/+page.svelte');
	const layoutNode = _routeNodeKey('src/routes/+layout.svelte');
	const eagerRoots = [
		...Object.keys(manifest).filter(
			(key) => manifest[key].isEntry && !key.startsWith(`${NODES_DIR}/`)
		),
		_routeNodeKey('src/routes/+layout.svelte'),
		_routeNodeKey('src/routes/+page.svelte')
	];
	const closures = {
		eager: _staticClosure(manifest, eagerRoots),
		'/settings': _staticClosure(manifest, [settingsNode]),
		'/admin': _staticClosure(manifest, [adminNode]),
		'/performance': _staticClosure(manifest, [performanceNode, performancePreloadNode])
	};
	for (const [where, closure] of Object.entries(closures)) {
		for (const deferred of [catalog, apply, settingsOverlay, ...ADMIN_LAZY_PANELS]) {
			assert.ok(!closure.has(deferred), `${deferred} is statically reachable from ${where}`);
		}
	}
	const layoutClosure = _staticClosure(manifest, [layoutNode]);
	assert.ok(
		!layoutClosure.has(settingsOverlay),
		'SettingsOverlay is not in the layout static closure'
	);
	const overlayReachable = new Set();
	for (const key of layoutClosure) {
		for (const dynamic of manifest[key]?.dynamicImports ?? []) overlayReachable.add(dynamic);
	}
	assert.ok(overlayReachable.has(settingsOverlay), 'layout can dynamically reach SettingsOverlay');
	assert.ok(
		manifest[settingsNode].dynamicImports?.includes(catalog),
		'/settings loads the catalog with import()'
	);
	for (const panel of ADMIN_LAZY_PANELS) {
		assert.ok(
			manifest[adminNode].dynamicImports?.includes(panel),
			`/admin loads ${panel} with import()`
		);
	}
});

test('[if] settings/admin modules load after those routes open [then] they are not static-imported there, [else stop].', () => {
	const admin = read('src/routes/admin/+page.svelte');
	const settings = read('src/routes/settings/+page.svelte');
	const layout = read('src/routes/+layout.svelte');
	assert.doesNotMatch(admin, /from '\.\/DiagnosticsPanel\.svelte'/);
	assert.doesNotMatch(settings, /from '\$lib\/settings\/catalog'/);
	assert.doesNotMatch(layout, /from '\$lib\/settings\/(catalog|apply)'/);
	assert.match(admin, /import\('\.\/DiagnosticsPanel\.svelte'\)/);
	assert.match(settings, /import\('\$lib\/settings\/catalog'\)/);
});

test('[if] Cmd+, wiring and the settings overlay loader [then] still lazy-load SettingsOverlay, [else stop].', () => {
	const loader = read('src/lib/components/settings/settings-overlay-loader.ts');
	const layout = read('src/routes/+layout.svelte');
	assert.match(loader, /import\('\.\/SettingsOverlay\.svelte'\)/);
	assert.match(layout, /loadSettingsOverlay/);
	assert.match(layout, /prefetchSettingsOverlay/);
});

test('[if] /settings route source [then] it still calls catalogLinkSettings and openSettings for real, [else stop].', () => {
	const settings = read('src/routes/settings/+page.svelte');
	assert.match(settings, /catalogLinkSettings\('cloudsync'\)/);
	assert.match(settings, /openSettings\(\)/);
	assert.doesNotMatch(settings, /mock.*catalogLinkSettings/i);
});
