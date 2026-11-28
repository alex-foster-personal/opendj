/**
 * The one clipboard helper (CLIP-16556). Fast: no browser, no DOM library.
 * if systemClipboard skips the Electron bridge when present then broken
 * if a refused navigator write is not retried by the textarea copy then broken
 * if a copy every path refused resolves then broken
 * if any source file outside src/lib/clipboard.ts calls navigator.clipboard then broken
 * -Claude
 */
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let clip;
before(async () => {
	clip = await loadTypeScriptModule('src/lib/clipboard.ts');
});

function fakeDocument(copyResult, copied) {
	return {
		body: { appendChild: () => {} },
		createElement: () => ({
			value: '',
			style: {},
			setAttribute: () => {},
			select() {
				copied.push(this.value);
			},
			remove: () => {}
		}),
		execCommand: () => copyResult
	};
}

test('if systemClipboard skips the Electron bridge when present then broken', async () => {
	const viaShell = [];
	const viaNavigator = [];
	const scope = {
		opendjShell: { kind: 'electron', clipboard: { writeText: async (t) => void viaShell.push(t) } },
		navigator: { clipboard: { writeText: async (t) => void viaNavigator.push(t) } }
	};
	await clip.systemClipboard(scope).writeText('report');
	assert.deepEqual(viaShell, ['report']);
	assert.deepEqual(viaNavigator, []);
});

test('if a refused navigator write is not retried by the textarea copy then broken', async () => {
	const copied = [];
	const scope = {
		opendjShell: { kind: 'electron' },
		navigator: {
			clipboard: { writeText: async () => Promise.reject(new Error('Write permission denied.')) }
		},
		document: fakeDocument(true, copied)
	};
	await clip.systemClipboard(scope).writeText('report');
	assert.deepEqual(copied, ['report']);
});

test('if a copy every path refused resolves then broken', async () => {
	const scope = {
		navigator: {
			clipboard: { writeText: async () => Promise.reject(new Error('Write permission denied.')) }
		},
		document: fakeDocument(false, [])
	};
	await assert.rejects(
		() => clip.systemClipboard(scope).writeText('x'),
		/Write permission denied.*textarea copy was refused/
	);
	assert.equal(clip.systemClipboard({}), undefined);
});

test('if any source file outside src/lib/clipboard.ts calls navigator.clipboard then broken', () => {
	const root = fileURLToPath(new URL('../../src', import.meta.url));
	const offenders = [];
	const walk = (dir) => {
		for (const name of readdirSync(dir)) {
			const path = join(dir, name);
			if (statSync(path).isDirectory()) walk(path);
			else if (/\.(ts|svelte|tsx|js)$/.test(name) && !/\.test\./.test(name)) {
				const rel = relative(root, path);
				if (rel === join('lib', 'clipboard.ts')) continue;
				const code = readFileSync(path, 'utf8')
					.replace(/\/\*[\s\S]*?\*\//g, '')
					.replace(/\/\/.*$/gm, '');
				if (/navigator\s*\.\s*clipboard|navigator\?\.clipboard/.test(code)) offenders.push(rel);
			}
		}
	};
	walk(root);
	assert.deepEqual(offenders, [], 'route these copies through systemClipboard() in $lib/clipboard');
});
