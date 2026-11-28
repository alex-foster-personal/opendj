// requirement: CRASH-16130
// [if] a shell, renderer, GPU, child or engine crash is recorded [then] one JSON line lands in
//   logs/crashes.jsonl with kind, time, build, mode and the last engine log lines [else stop]
// [if] the crash log is not installed [then] recording says so on stderr and throws nothing [else stop]
import * as assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { afterEach, test } from 'node:test';

import {
	CRASH_LOG_TAIL_LINES,
	buildCrashRecord,
	installCrashLog,
	readAppMode,
	readCrashBuild,
	recordCrash,
	resetCrashLogForTest
} from '../src/crash-log';
import { scratchDir } from './helpers';

afterEach(() => resetCrashLogForTest());

test('a crash record carries kind, time, build, mode and the log tail', () => {
	const record = buildCrashRecord(
		{ kind: 'renderer-gone', reason: 'crashed', detail: 'exitCode=11' },
		{
			now: () => new Date('2026-11-18T10:00:00.000Z'),
			build: () => ({ app_version: '1.0.0-alpha.2', git_sha: 'abc123', git_branch: 'af--x' }),
			mode: () => 'performance',
			logTail: () => ['line a', 'line b']
		}
	);
	assert.equal(record.schema, 1);
	assert.equal(record.kind, 'renderer-gone');
	assert.equal(record.at, '2026-11-18T10:00:00.000Z');
	assert.equal(record.build?.git_sha, 'abc123');
	assert.equal(record.mode, 'performance');
	assert.deepEqual(record.log_tail, ['line a', 'line b']);
	assert.match(record.id, /^[0-9a-f]{16}$/);
});

test('recordCrash appends one JSON line per crash under logs/', () => {
	const dir = scratchDir('crash-log');
	const engineLog = path.join(dir, 'logs', 'engine.log');
	fs.mkdirSync(path.dirname(engineLog), { recursive: true });
	fs.writeFileSync(engineLog, Array.from({ length: 50 }, (_, i) => `engine ${i}`).join('\n') + '\n');
	installCrashLog({ dataDir: dir, engineLogPath: engineLog, payloadDir: null });
	recordCrash({ kind: 'main-exception', reason: 'uncaughtException', detail: 'TypeError: x' });
	recordCrash({ kind: 'engine-exit', reason: 'exit code 1', detail: '' });
	const lines = fs.readFileSync(path.join(dir, 'logs', 'crashes.jsonl'), 'utf8').trim().split('\n');
	assert.equal(lines.length, 2);
	const first = JSON.parse(lines[0] as string);
	assert.equal(first.kind, 'main-exception');
	assert.equal(first.log_tail.length, CRASH_LOG_TAIL_LINES);
	assert.equal(first.log_tail.at(-1), 'engine 49');
	assert.equal(first.build, null, 'no payload manifest in a dev run: build is null, never guessed');
	assert.equal(JSON.parse(lines[1] as string).kind, 'engine-exit');
});

test('the build comes from the payload manifest and the mode from ui-prefs', () => {
	const dir = scratchDir('crash-build');
	fs.writeFileSync(path.join(dir, 'manifest.json'), JSON.stringify({ git_sha: 'deadbeef', git_branch: 'main', app_version: '1.2' }));
	assert.deepEqual(readCrashBuild(dir), { app_version: '1.2', git_sha: 'deadbeef', git_branch: 'main' });
	fs.mkdirSync(path.join(dir, 'state'));
	fs.writeFileSync(path.join(dir, 'state', 'ui-prefs.json'), JSON.stringify({ app_mode: { id: 'library' } }));
	assert.equal(readAppMode(dir), 'library');
	assert.equal(readAppMode(scratchDir('no-prefs')), null);
});

test('recording before install does not throw', () => {
	assert.doesNotThrow(() => recordCrash({ kind: 'main-exception', reason: 'early', detail: '' }));
});
