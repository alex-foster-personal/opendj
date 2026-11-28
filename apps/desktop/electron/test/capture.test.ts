// Window capture argument checks and the home-folder path guard (`opendj capture`).
// Real directories and real symlinks; the capture itself runs in the e2e against the real shell.
import * as assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as os from 'node:os';
import * as path from 'node:path';
import { test } from 'node:test';

import { frameFileName, guardOutputPath, parseCaptureRequest, runCapture, scaledSize } from '../src/capture';

function scratchHome(): { home: string; outside: string } {
	const root = fs.mkdtempSync(path.join(os.tmpdir(), 'odj-capture-'));
	const home = path.join(root, 'home');
	const outside = path.join(root, 'outside');
	fs.mkdirSync(home);
	fs.mkdirSync(outside);
	return { home, outside };
}

test('[if] a still request names a .png path and a scale [then] it parses as given', () => {
	assert.deepEqual(parseCaptureRequest({ mode: 'still', out_path: '/x/a.png', scale: 2 }), {
		mode: 'still',
		outPath: '/x/a.png',
		scale: 2
	});
	assert.deepEqual(parseCaptureRequest({ mode: 'still', out_path: '/x/a.PNG' }), { mode: 'still', outPath: '/x/a.PNG', scale: null });
});

test('[if] a frames request carries seconds and whole fps [then] it parses; bad numbers are refused', () => {
	assert.deepEqual(parseCaptureRequest({ mode: 'frames', out_dir: '/x/d', seconds: 12, fps: 15 }), {
		mode: 'frames',
		outDir: '/x/d',
		seconds: 12,
		fps: 15,
		scale: null
	});
	assert.throws(() => parseCaptureRequest({ mode: 'frames', out_dir: '/x/d', seconds: 0, fps: 15 }), /seconds/);
	assert.throws(() => parseCaptureRequest({ mode: 'frames', out_dir: '/x/d', seconds: 121, fps: 15 }), /seconds/);
	assert.throws(() => parseCaptureRequest({ mode: 'frames', out_dir: '/x/d', seconds: 5, fps: 12.5 }), /fps/);
	assert.throws(() => parseCaptureRequest({ mode: 'frames', out_dir: '/x/d', seconds: 5, fps: 31 }), /fps/);
	assert.throws(() => parseCaptureRequest({ mode: 'frames', out_dir: '/x/d', seconds: Number.NaN, fps: 5 }), /seconds/);
});

test('[if] the request is malformed [then] it is refused with the reason', () => {
	assert.throws(() => parseCaptureRequest(null), /object/);
	assert.throws(() => parseCaptureRequest({ mode: 'video', out_path: '/x/a.png' }), /still or frames/);
	assert.throws(() => parseCaptureRequest({ mode: 'still', out_path: '/x/a.jpg' }), /\.png/);
	assert.throws(() => parseCaptureRequest({ mode: 'still', out_path: '' }), /out_path/);
	assert.throws(() => parseCaptureRequest({ mode: 'still', out_path: '/x/a.png', scale: 9 }), /scale/);
	assert.throws(() => parseCaptureRequest({ mode: 'still', out_path: '/x/a.png', scale: '2' }), /scale/);
});

test('[if] the path is inside home [then] the guard returns it resolved', () => {
	const { home } = scratchHome();
	assert.equal(guardOutputPath(path.join(home, 'shots', 'a.png'), home), path.join(home, 'shots', 'a.png'));
	assert.equal(guardOutputPath(path.join(home, 'shots', '..', 'b.png'), home), path.join(home, 'b.png'));
});

test('[if] the path is relative, outside home, or home itself [then] the guard refuses it', () => {
	const { home, outside } = scratchHome();
	assert.throws(() => guardOutputPath('shots/a.png', home), /absolute/);
	assert.throws(() => guardOutputPath(path.join(outside, 'a.png'), home), /outside the home folder/);
	assert.throws(() => guardOutputPath(path.join(home, '..', 'outside', 'a.png'), home), /outside the home folder/);
	assert.throws(() => guardOutputPath(home, home), /outside the home folder/);
	assert.throws(() => guardOutputPath('/etc/a.png', home), /outside the home folder/);
});

test('[if] a folder inside home is a symlink that leads out [then] the guard refuses it', () => {
	const { home, outside } = scratchHome();
	fs.symlinkSync(outside, path.join(home, 'escape'));
	assert.throws(() => guardOutputPath(path.join(home, 'escape', 'a.png'), home), /resolves to/);
});

test('[if] a scale is asked [then] the size is points times scale; else the captured size is kept', () => {
	assert.deepEqual(scaledSize({ width: 1728, height: 1117 }, { width: 3456, height: 2234 }, null), { width: 3456, height: 2234, scale: 2 });
	assert.deepEqual(scaledSize({ width: 1728, height: 1117 }, { width: 3456, height: 2234 }, 1), { width: 1728, height: 1117, scale: 1 });
	assert.throws(() => scaledSize({ width: 0, height: 0 }, { width: 1, height: 1 }, null), /content area/);
});

test('[if] frames are numbered [then] the names sort in capture order', () => {
	assert.equal(frameFileName(0), 'frame-00001.png');
	assert.equal(frameFileName(179), 'frame-00180.png');
});

test('[if] runCapture is asked to write outside home [then] it refuses before touching the window', async () => {
	const { home, outside } = scratchHome();
	let touched = false;
	const target = {
		capturePage: () => {
			touched = true;
			throw new Error('must not capture');
		},
		contentSize: () => ({ width: 1, height: 1 })
	};
	const outcome = await runCapture(target, { mode: 'still', out_path: path.join(outside, 'a.png') }, home);
	assert.equal(outcome.kind, 'refused');
	assert.equal(touched, false);
	assert.equal(fs.existsSync(path.join(outside, 'a.png')), false);
});

test('[if] the frames directory already holds files [then] runCapture refuses and writes nothing', async () => {
	const { home } = scratchHome();
	const dir = path.join(home, 'clip');
	fs.mkdirSync(dir);
	fs.writeFileSync(path.join(dir, 'keep.txt'), 'x');
	const target = { capturePage: () => Promise.reject(new Error('must not capture')), contentSize: () => ({ width: 1, height: 1 }) };
	const outcome = await runCapture(target, { mode: 'frames', out_dir: dir, seconds: 1, fps: 1 }, home);
	assert.deepEqual(outcome, { kind: 'refused', reason: `${dir} is not empty` });
	assert.deepEqual(fs.readdirSync(dir), ['keep.txt']);
});
