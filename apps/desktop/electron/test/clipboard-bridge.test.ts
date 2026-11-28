// The page's copies go through the main process (CLIP-16556). Source checks,
// like second-screen.test.ts: the bridge and its handler cannot drift apart.
// if preload stops exposing clipboard.writeText then broken
// if main stops answering opendj:clipboard-write with clipboard.writeText then broken
// -Claude
import * as assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { test } from 'node:test';

const SRC = path.join(__dirname, '..', '..', 'src');

test('if preload stops exposing clipboard.writeText then broken', () => {
	const source = fs.readFileSync(path.join(SRC, 'preload.ts'), 'utf8');
	const version = Number(/version: (\d+),/.exec(source)?.[1]);
	assert.ok(version >= 5, `bridge version ${version} predates the clipboard`);
	assert.match(source, /clipboard: \{\s*writeText: \(text: string\): Promise<void> => ipcRenderer\.invoke\('opendj:clipboard-write'/);
});

test('if main stops answering opendj:clipboard-write with clipboard.writeText then broken', () => {
	const source = fs.readFileSync(path.join(SRC, 'main.ts'), 'utf8');
	const handler = source.slice(source.indexOf("ipcMain.handle('opendj:clipboard-write'"));
	assert.ok(handler.length > 0, 'no opendj:clipboard-write handler');
	const body = handler.slice(0, handler.indexOf('});'));
	assert.match(body, /if \(!trusted\(event\)\) return refuse\(\);/);
	assert.match(body, /clipboard\.writeText\(text\)/);
});
