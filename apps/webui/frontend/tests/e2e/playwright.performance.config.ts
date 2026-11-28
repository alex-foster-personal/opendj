import { defineConfig, devices } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { cpSync, existsSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { guardedWebServerCommand } from './support/guarded-web-server';

const DEFAULT_FRONTEND_BASE = 'http://127.0.0.1:5273';
const DEFAULT_API_BASE = 'http://127.0.0.1:8686';
const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));

const FIXTURE_BUILDER_MODULE = 'apps.webui.frontend.tests.e2e.support.deckload_fixture';
export const FIXTURE_DATA_DIR = join(
	FRONTEND_ROOT,
	'tests',
	'e2e',
	'fixtures',
	'performance-playwright-data'
);
export const FIXTURE_MANIFEST_PATH = join(FIXTURE_DATA_DIR, 'fixture-manifest.json');

/**
 * Pin (review thread, #1119): this suite dispatches 401 `feedback_mark`
 * commands (one real capture + 400 to prove the retention cap), and
 * `performance-preload1.spec.ts` in the same testMatch reads real preset
 * fixture state. The ORIGINAL fix for that pin copied the developer's
 * personal library into a disposable temp dir per run, so a 401-mark write
 * could never evict the maintainer's own recorded judgments in
 * `feedback/performance-marks.json` - but that copy was also why this suite
 * could not run anywhere the personal library does not exist (a clean
 * checkout, CI).
 *
 * Building a fresh, throwaway, real (no-mocks) fixture library here instead
 * satisfies the SAME "never touch the maintainer's real feedback file" requirement
 * MORE strongly than the disposable copy did: this data dir was never
 * the maintainer's, so there is nothing of his in it to evict, and it is rebuilt from
 * scratch (see `deckload_fixture.py`'s FIXTURE_REVISION / idempotency) on
 * every run rather than merely copied once. `--seed-autoplay-chain` extends
 * the base 2-track library the other e2e gates share with a 3rd,
 * key/BPM-tagged track and its own playlist (own function in
 * `deckload_fixture.py`, so those other 5 configs are unaffected), which is
 * what `performance-browser-sort-ipc.spec.ts` needs for a real
 * (non-mocked) AutoPlay compatibility walk. `--manifest` writes the
 * machine-readable sibling `tests/e2e/support/fixture-manifest.ts` reads,
 * replacing the old hardcoded `REAL_FLAWLESS_STABLE_ID`.
 *
 * TWO MODES, and neither one leaves acceptance coverage permanently dark.
 * `PERFORMANCE_E2E_FIXTURE=0` turns the fixture build off and leaves
 * MDT_DATA_DIR pointing at whatever real library the caller set, which is
 * REAL-LIBRARY MODE: `performance-controls.spec.ts` (needs >= 2 tracks with
 * a >= 32-beat rekordbox beatgrid) and `performance-preload1.spec.ts` (needs
 * the four personal-library stable_ids its product route hardcodes) both
 * run, and the four specs that read this fixture's manifest skip instead.
 * The default, FIXTURE MODE, is the mirror image: those two skip with a
 * named reason and the other four run, on a clean checkout and in CI, where
 * today the whole suite runs nothing at all. Every spec runs in one mode or
 * the other; none runs in neither.
 *
 * Fixture mode owns a disposable, analysis-backed library: `--seed-rescue-playback`
 * runs the production `apps.analysis` librosa backend over accented generated
 * audio and serves measured downbeats through `/beatgrid-fallback`. `/anlz`
 * remains empty for these unmapped local files by design (`local_anlz_payload`).
 * Real-library mode is unchanged and still hydrates a disposable copy of the
 * caller's personal library for feedback isolation.
 *
 * Only when this config owns the backend (startServers) -
 * PERFORMANCE_E2E_START_SERVERS=0 attaches to a server this process does
 * not control, so building (and isolating) a data dir is that caller's
 * responsibility.
 */
/**
 * OWN BEATGRID. Since #3561 the deck refuses the legacy librosa grid for an
 * unmapped track whose own lane is `missing`, so a fixture built without the
 * own producer has NO grid on any deck and every Beat Sync spec is dark.
 * `--seed-own-beatgrid` runs the production producer (Beat This!) over the
 * generated audio, so `/anlz` serves a measured own grid. It needs the
 * verified checkpoint, named by MDT_BEATGRID_WEIGHTS (install it with
 * `python -m apps.analysis_beatgrid.weights install --from <file>`), plus
 * ffmpeg. PERFORMANCE_E2E_OWN_BEATGRID=1 requires it (the builder fails
 * loudly without the weights), =0 turns it off, and unset seeds it whenever
 * MDT_BEATGRID_WEIGHTS is set. Specs that need a grid skip with that reason
 * when it is off (support/own-beatgrid.ts).
 */
export const OWN_BEATGRID_SEEDED =
	process.env.PERFORMANCE_E2E_OWN_BEATGRID === '1' ||
	(process.env.PERFORMANCE_E2E_OWN_BEATGRID !== '0' &&
		(process.env.MDT_BEATGRID_WEIGHTS ?? '').trim() !== '');

function _buildPerformanceFixture(): void {
	execFileSync(
		'uv',
		[
			'run',
			'--no-sync',
			'python',
			'-m',
			FIXTURE_BUILDER_MODULE,
			'--data-dir',
			FIXTURE_DATA_DIR,
			'--seed-rescue-playback',
			...(OWN_BEATGRID_SEEDED ? ['--seed-own-beatgrid'] : []),
			'--manifest',
			FIXTURE_MANIFEST_PATH
		],
		{ cwd: REPOSITORY_ROOT, stdio: 'inherit' }
	);
	process.env.MDT_DATA_DIR = FIXTURE_DATA_DIR;
}

/**
 * REAL-LIBRARY MODE keeps main's isolation, unchanged (Codex P1, #1628).
 *
 * Fixture mode is isolated because the data dir was never the maintainer's. Real-library
 * mode has no such property: `PERFORMANCE_E2E_FIXTURE=0` points MDT_DATA_DIR at
 * a library he owns, and this suite dispatches 401 real `feedback_mark`
 * commands plus `performance-feedback-card-dismiss.spec.ts`, which archives a
 * synthetic pin - a permanent append to `feedback/archive-*.json`. So that mode
 * still hydrates a disposable copy first, exactly as `main` did for every mode.
 * Same DB rows and same stable_ids, so preload1's four personal-library ids and
 * controls' rekordbox beatgrids still resolve through the copy.
 */
function _hydrateDisposableDataDir(): void {
	const source = process.env.MDT_DATA_DIR ?? join(REPOSITORY_ROOT, 'data');
	const disposable = join(mkdtempSync(join(tmpdir(), 'performance-e2e-data-')), 'data');
	if (existsSync(source)) {
		cpSync(source, disposable, { recursive: true });
	}
	process.env.MDT_DATA_DIR = disposable;
}
/**
 * A worker must not prepare the data dir again; it inherits the main process's.
 *
 * Playwright evaluates this config in the main process and again in every
 * worker, and a worker imports it only AFTER webServer has booted the engine
 * on MDT_DATA_DIR. Rebuilding the fixture there wrote state.db beside a live
 * engine whose own startup writes (analysis autostart) commit concurrently, and
 * `provenance.write_field` opens a deferred SAVEPOINT, so a commit between its
 * read and its write fails at once with "database is locked" instead of waiting
 * out busy_timeout (e2e gate job 109106840542, agentbox-12). Real-library mode
 * had the same shape: each worker hydrated its OWN temp copy, so specs read a
 * different MDT_DATA_DIR than the engine served. The main process exports
 * MDT_DATA_DIR before spawning workers, and Playwright passes it on.
 */
function _requireInheritedDataDir(fixtureMode: boolean): void {
	const inherited = process.env.MDT_DATA_DIR;
	if (inherited === undefined || inherited === '') {
		throw new Error(
			'performance e2e worker: MDT_DATA_DIR not inherited from the main process, which prepares the data dir before starting the engine'
		);
	}
	if (fixtureMode && inherited !== FIXTURE_DATA_DIR) {
		throw new Error(
			`performance e2e worker: fixture mode expects MDT_DATA_DIR=${FIXTURE_DATA_DIR}, got ${inherited}`
		);
	}
}

const fixtureEnabled = process.env.PERFORMANCE_E2E_FIXTURE !== '0';
const inPlaywrightWorker = process.env.TEST_WORKER_INDEX !== undefined;
if (process.env.PERFORMANCE_E2E_START_SERVERS !== '0') {
	if (inPlaywrightWorker) _requireInheritedDataDir(fixtureEnabled);
	else if (fixtureEnabled) _buildPerformanceFixture();
	else _hydrateDisposableDataDir();
}

function _loopbackUrl(name: string, raw: string): URL {
	const url = new URL(raw);
	if (url.protocol !== 'http:') {
		throw new Error(`${name} must use http, got ${url.protocol}`);
	}
	if (url.hostname !== '127.0.0.1' && url.hostname !== 'localhost') {
		throw new Error(`${name} must be loopback, got ${url.hostname}`);
	}
	if (url.port === '') {
		throw new Error(`${name} must include an explicit port`);
	}
	if (url.pathname !== '/' || url.search !== '' || url.hash !== '') {
		throw new Error(`${name} must be an origin without path, query, or fragment`);
	}
	return url;
}

const frontend = _loopbackUrl(
	'PERFORMANCE_E2E_BASE_URL',
	process.env.PERFORMANCE_E2E_BASE_URL ?? DEFAULT_FRONTEND_BASE
);
const api = _loopbackUrl(
	'PERFORMANCE_E2E_API_BASE',
	process.env.PERFORMANCE_E2E_API_BASE ?? DEFAULT_API_BASE
);
const startServers = process.env.PERFORMANCE_E2E_START_SERVERS !== '0';

// ENGINE profile (F10 / GB-6841): the release harness must measure the engine
// the app actually ships with. `apps.engine_core serve` is that engine - it
// mounts the integrated routes (/api/v1/flags among them) that the legacy
// `apps.webui.server --prod` asset server answers 404 for. That legacy default
// let Playwright's readiness probe pass on /api/v1/health while the first spec
// asserted against a UI with no engine behind it, so the failure read as a
// product bug instead of a harness bug. Default = engine. `--prod` survives
// only behind an explicit PERFORMANCE_E2E_ENGINE=legacy, and an unknown value
// is refused rather than silently defaulted to either one.
//
// The production engine takes the library root explicitly as `--data-dir`
// (EngineConfig.apply_env_contract then publishes MDT_DATA_DIR for the legacy
// modules), so the default template carries {data_dir} and this config proves
// it exists before booting: the engine refuses a missing --data-dir, and a
// harness that read `data/` out of the checkout would be measuring a library
// nobody put there.
const ENGINE_PROFILE = process.env.PERFORMANCE_E2E_ENGINE ?? 'engine';
if (ENGINE_PROFILE !== 'engine' && ENGINE_PROFILE !== 'legacy') {
	throw new Error(`PERFORMANCE_E2E_ENGINE must be engine or legacy, got ${ENGINE_PROFILE}`);
}
const ENGINE_CMD_TEMPLATE =
	process.env.ENGINE_CMD ??
	(ENGINE_PROFILE === 'legacy'
		? 'uv run --no-sync python -m apps.webui.server --host {host} --port {port} --prod'
		: 'uv run --no-sync python -m apps.engine_core serve --data-dir {data_dir} --host {host} --port {port}');
if (ENGINE_CMD_TEMPLATE.includes('{data_dir}') && startServers) {
	const configuredDataDir = (process.env.MDT_DATA_DIR ?? '').trim();
	if (configuredDataDir === '') {
		throw new Error(
			'ENGINE_CMD references {data_dir} but MDT_DATA_DIR is not set; the performance harness never guesses a library root'
		);
	}
	if (!existsSync(configuredDataDir)) {
		throw new Error(
			`ENGINE_CMD references {data_dir} but MDT_DATA_DIR=${configuredDataDir} does not exist`
		);
	}
}
const engineCmd = ENGINE_CMD_TEMPLATE.replaceAll('{host}', api.hostname)
	.replaceAll('{port}', String(api.port))
	.replaceAll('{data_dir}', process.env.MDT_DATA_DIR ?? '');
const autoplayOverrideEnabled = process.env.PERFORMANCE_E2E_AUTOPLAY !== '0';
const audioActivationPolicy =
	process.env.PERFORMANCE_E2E_AUDIO_ACTIVATION ??
	(autoplayOverrideEnabled ? 'auto' : 'require-gesture');
if (audioActivationPolicy !== 'auto' && audioActivationPolicy !== 'require-gesture') {
	throw new Error(
		`PERFORMANCE_E2E_AUDIO_ACTIVATION must be auto or require-gesture, got ${audioActivationPolicy}`
	);
}

export default defineConfig({
	// Off: on a pull_request CI run the default git fetch stalls webServer start (#4419).
	captureGitInfo: { commit: false, diff: false },
	testDir: '.',
	testMatch: [
		'autoplay-never-silent.spec.ts',
		'performance-*.spec.ts',
		// PERF-LEAK-11717 (#10278): headless load, play, unload heap and handle probe.
		'leak-cycle-probe.spec.ts'
	],
	testIgnore: process.env.PERFORMANCE_E2E_CUE_QA === '1' ? [] : 'performance-cue-marker-qa.spec.ts',
	fullyParallel: false,
	// One worker only: fixed loopback ports, singleton engine + AudioContext per page,
	// and real-library mode hydrates a disposable data dir shared across specs.
	workers: 1,
	// After webServer boot, before the first spec: prove the server actually is
	// the production engine (F10 / GB-6841), not an asset server that happens to
	// answer the readiness probe.
	globalSetup: './support/performance-engine-preflight.ts',
	reporter: [['list']],
	retries: 0,
	timeout: 120_000,
	expect: { timeout: 15_000 },
	...(startServers
		? {
				webServer: [
					{
						command: guardedWebServerCommand('performance-engine', engineCmd),
						cwd: REPOSITORY_ROOT,
						url: `${api.origin}/api/v1/health`,
						reuseExistingServer: false,
						timeout: 120_000
					},
					{
						command: guardedWebServerCommand(
							'performance-vite',
							'pnpm exec vite --config tests/e2e/vite.performance.config.ts'
						),
						cwd: FRONTEND_ROOT,
						url: `${frontend.origin}/performance`,
						reuseExistingServer: false,
						timeout: 120_000,
						env: {
							...process.env,
							PERFORMANCE_E2E_BASE_URL: frontend.origin,
							PERFORMANCE_E2E_API_BASE: api.origin,
							VITE_PERFORMANCE_AUDIO_ACTIVATION: audioActivationPolicy
						}
					}
				]
			}
		: {}),
	use: {
		baseURL: frontend.origin,
		viewport: { width: 2000, height: 1250 },
		trace: 'retain-on-failure',
		screenshot: 'only-on-failure',
		launchOptions: {
			args: autoplayOverrideEnabled
				? ['--autoplay-policy=no-user-gesture-required']
				: [
						'--autoplay-policy=user-gesture-required',
						'--disable-features=PreloadMediaEngagementData,MediaEngagementBypassAutoplayPolicies'
					]
		}
	},
	projects: [
		{
			name: 'performance-chromium',
			use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } }
		}
	]
});
