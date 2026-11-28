// Port of the tests in src-tauri/src/shell_health.rs, over real HTTP.
import * as assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { test } from 'node:test';

import { coerceEngineVersionFromHealthJson, SHELL_LOCK_FILE, ShellHealthServer } from '../src/shell-health';
import { engineHealthProbe } from '../src/engine';
import { POSIX_ONLY, jsonHealthServer, scratchDir } from './helpers';

async function call(port: number, method: string, route: string): Promise<{ status: number; body: Record<string, unknown> }> {
	const response = await fetch(`http://127.0.0.1:${port}${route}`, { method });
	return { status: response.status, body: (await response.json()) as Record<string, unknown> };
}

test('the health endpoint reports a dead engine', async () => {
	const dir = scratchDir('shell-health');
	const server = await ShellHealthServer.start(dir, () => '{}');
	try {
		server.update({
			status: 'dead',
			engine: 'dead',
			lock_pid: 24600,
			lock_port: 58583,
			exit_code: 9,
			reason: null,
			engine_version: null
		});
		const { status, body } = await call(server.port, 'GET', '/api/v1/health');
		assert.equal(status, 200);
		assert.equal(body.engine, 'dead');
		assert.equal(body.status, 'dead');
		assert.equal(body.exit_code, 9);
		assert.match(String(body.checked_at), /\+00:00$/);
	} finally {
		await server.close();
	}
});

test('.engine.shell.json names the port and this pid, owner-only', { skip: POSIX_ONLY('owner-only permission bits (0o600)') }, async () => {
	const dir = scratchDir('shell-json');
	const server = await ShellHealthServer.start(dir, () => '{}');
	try {
		const file = path.join(dir, SHELL_LOCK_FILE);
		assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), { health_port: server.port, shell_pid: process.pid });
		assert.equal(fs.statSync(file).mode & 0o777, 0o600);
	} finally {
		await server.close();
	}
});

test('a relaunch request is accepted once and consumed once', async () => {
	const server = await ShellHealthServer.start(scratchDir('relaunch'), () => '{}');
	try {
		assert.equal(server.takeRelaunchRequest(), false);
		const { status, body } = await call(server.port, 'POST', '/api/v1/relaunch');
		assert.equal(status, 202);
		assert.equal(body.status, 'accepted');
		assert.equal(server.takeRelaunchRequest(), true);
		assert.equal(server.takeRelaunchRequest(), false);
	} finally {
		await server.close();
	}
});

test('the audio routes answer from the output-health callback with the right action', async () => {
	const seen: string[] = [];
	const server = await ShellHealthServer.start(scratchDir('audio'), (action) => {
		seen.push(action);
		return JSON.stringify({ action });
	});
	try {
		assert.deepEqual((await call(server.port, 'GET', '/api/v1/audio/output-health')).body, { action: 'probe' });
		assert.deepEqual((await call(server.port, 'POST', '/api/v1/audio/switch-output')).body, { action: 'switch' });
		assert.deepEqual(seen, ['probe', 'switch']);
	} finally {
		await server.close();
	}
});

test('reconnect-speaker answers from an asynchronous callback (AUDIO-DEVICE-05)', async () => {
	const server = await ShellHealthServer.start(scratchDir('reconnect'), (action) =>
		action === 'reconnect' ? Promise.resolve(JSON.stringify({ reconnected: true })) : '{}'
	);
	try {
		const answer = await call(server.port, 'POST', '/api/v1/audio/reconnect-speaker');
		assert.equal(answer.status, 200, 'if POST reconnect-speaker is not routed then the Electron reconnect is broken');
		assert.deepEqual(answer.body, { reconnected: true });
		const inputs = await call(server.port, 'GET', '/api/v1/audio/input-devices');
		assert.deepEqual(inputs.body, {}, 'if GET input-devices is not routed then the acoustic mic guard is broken');
	} finally {
		await server.close();
	}
});

test('coerceEngineVersionFromHealthJson accepts only a non-empty string version', () => {
	assert.equal(coerceEngineVersionFromHealthJson({ status: 'ok', version: '1.0.0-alpha.2' }), '1.0.0-alpha.2');
	assert.equal(coerceEngineVersionFromHealthJson({ status: 'ok' }), null);
	assert.equal(coerceEngineVersionFromHealthJson({ version: 123 }), null);
	assert.equal(coerceEngineVersionFromHealthJson({ version: '' }), null);
	assert.equal(coerceEngineVersionFromHealthJson('not-an-object'), null);
});

test('engineHealthProbe forwards a string version from engine health JSON', async () => {
	const fake = await jsonHealthServer(200, { status: 'ok', version: '9.9.9-test' });
	try {
		const probe = await engineHealthProbe(fake.port);
		assert.equal(probe.ok, true);
		assert.equal(probe.version, '9.9.9-test');
	} finally {
		await fake.close();
	}
});

test('engineHealthProbe reports null version for malformed identity on HTTP 200', async () => {
	const numeric = await jsonHealthServer(200, { version: 1 });
	try {
		const probe = await engineHealthProbe(numeric.port);
		assert.equal(probe.ok, true);
		assert.equal(probe.version, null);
	} finally {
		await numeric.close();
	}
	const badJson = await jsonHealthServer(200, '{not json');
	try {
		const probe = await engineHealthProbe(badJson.port);
		assert.equal(probe.ok, true);
		assert.equal(probe.version, null);
	} finally {
		await badJson.close();
	}
});

test('the shell health surface includes engine_version when published', async () => {
	const server = await ShellHealthServer.start(scratchDir('engine-version'), () => '{}');
	try {
		server.update({
			status: 'ok',
			engine: 'running',
			lock_pid: 100,
			lock_port: 7700,
			exit_code: null,
			reason: null,
			engine_version: '1.0.0-alpha.2'
		});
		const { status, body } = await call(server.port, 'GET', '/api/v1/health');
		assert.equal(status, 200);
		assert.equal(body.engine, 'running');
		assert.equal(body.engine_version, '1.0.0-alpha.2');
	} finally {
		await server.close();
	}
});

test('the shell health surface reports null engine_version when identity is unknown', async () => {
	const server = await ShellHealthServer.start(scratchDir('engine-version-null'), () => '{}');
	try {
		server.update({
			status: 'ok',
			engine: 'running',
			lock_pid: 100,
			lock_port: 7700,
			exit_code: null,
			reason: null,
			engine_version: null
		});
		const { body } = await call(server.port, 'GET', '/api/v1/health');
		assert.equal(body.engine_version, null);
	} finally {
		await server.close();
	}
});

test('probe-to-update wiring forwards engine version into the shell snapshot', async () => {
	const fake = await jsonHealthServer(200, { status: 'ok', version: '9.9.9-probe-wire' });
	const server = await ShellHealthServer.start(scratchDir('probe-wire'), () => '{}');
	try {
		const probe = await engineHealthProbe(fake.port);
		server.update({
			status: 'ok',
			engine: 'running',
			lock_pid: 42,
			lock_port: fake.port,
			exit_code: null,
			reason: null,
			engine_version: probe.version
		});
		const { body } = await call(server.port, 'GET', '/api/v1/health');
		assert.equal(body.engine_version, '9.9.9-probe-wire');
	} finally {
		await fake.close();
		await server.close();
	}
});

test('wrong methods and unknown paths are 404, and never trigger a relaunch', async () => {
	const server = await ShellHealthServer.start(scratchDir('404'), () => '{}');
	try {
		assert.equal((await call(server.port, 'GET', '/api/v1/relaunch')).status, 404);
		assert.equal((await call(server.port, 'POST', '/api/v1/health')).status, 404);
		assert.equal((await call(server.port, 'GET', '/nope')).status, 404);
		assert.equal(server.takeRelaunchRequest(), false);
	} finally {
		await server.close();
	}
});
