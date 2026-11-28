// requirement: GUARD-16975
// [if] a unit test sleeps on the real clock over 50 ms and then asserts a timing tolerance
//      [then] it needs an allowlist entry, and the allowlist may only shrink, [else stop].
/**
 * Ratchet (issue #16954): a frontend unit test that awaits a real setTimeout over 50 ms and then
 * asserts a timing tolerance reads the runner's load, not the code. Five such tests turned main
 * red in two days with no code regression. New tests drive the clock instead (driven-clock.mjs:
 * node:test mock timers plus a performance.now() on the same clock). The ones on main when this
 * landed are listed in wall-clock-timing-allowlist.json, `{ file, test, reason }`; an entry whose
 * test no longer matches fails as stale, so the list can only shrink.
 *
 * THE HEURISTIC (a lint, not a proof), per `test(...)` / `it(...)` callback in tests/unit/**:
 *
 *   SLEEPS when it awaits an expression holding `setTimeout(fn, N)`, or a call to a helper named
 *   sleep, delay, wait or pause with `N`, where N is a numeric literal over 50.
 *
 *   ASSERTS A TOLERANCE when, after that await, an `assert(...)` / `assert.ok(...)` argument holds
 *   a comparison (<, <=, >, >=) against a numeric literal whose other side calls Math.abs, reads
 *   performance.now or Date.now, or names a timing quantity (an identifier containing ms, sec,
 *   late, elapsed, drift, error, phase, lag, latency or worst).
 *
 *   DRIVEN, and so never an offender, when the callback or a before/beforeEach hook in the file
 *   calls driveClock(...) or `<x>.timers.enable(...)`.
 *
 * LIMITS: a sleep behind a loop bound or a variable delay (`setTimeout(r, ms)`) is not seen; a
 * helper two calls deep is not seen; a tolerance asserted through a custom helper is not seen; a
 * count asserted after a sleep (`sent.length === 1`) is not a tolerance here. Review owns those.
 */
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { join, relative } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import ts from 'typescript';

const UNIT_DIR = fileURLToPath(new URL('.', import.meta.url));
const ALLOWLIST_PATH = join(UNIT_DIR, 'wall-clock-timing-allowlist.json');
const SLEEP_MS = 50;
const SLEEP_HELPERS = new Set(['sleep', 'delay', 'wait', 'pause']);
const TIMING_NAME = /ms|sec|late|elapsed|drift|error|phase|lag|latency|worst/i;
const RELATIONAL = new Set([
	ts.SyntaxKind.LessThanToken,
	ts.SyntaxKind.LessThanEqualsToken,
	ts.SyntaxKind.GreaterThanToken,
	ts.SyntaxKind.GreaterThanEqualsToken
]);

function testFiles(dir = UNIT_DIR, out = []) {
	for (const entry of readdirSync(dir, { withFileTypes: true })) {
		const p = join(dir, entry.name);
		if (entry.isDirectory()) {
			if (entry.name !== 'node_modules' && entry.name !== 'fixtures') testFiles(p, out);
		} else if (entry.name.endsWith('.test.mjs')) out.push(p);
	}
	return out.sort();
}

function some(node, predicate) {
	if (predicate(node)) return true;
	return ts.forEachChild(node, (child) => (some(child, predicate) ? true : undefined)) === true;
}

const calleeName = (call) =>
	ts.isIdentifier(call.expression)
		? call.expression.text
		: ts.isPropertyAccessExpression(call.expression)
			? call.expression.name.text
			: null;

const isNumberOver = (node, limit) =>
	node !== undefined && ts.isNumericLiteral(node) && Number(node.text) > limit;

function isRealSleep(node) {
	if (!ts.isAwaitExpression(node)) return false;
	return some(node.expression, (n) => {
		if (!ts.isCallExpression(n)) return false;
		const name = calleeName(n);
		if (name === 'setTimeout' && ts.isIdentifier(n.expression))
			return isNumberOver(n.arguments[1], SLEEP_MS);
		return (
			ts.isIdentifier(n.expression) &&
			SLEEP_HELPERS.has(name) &&
			isNumberOver(n.arguments[0], SLEEP_MS)
		);
	});
}

function readsTiming(node) {
	return some(node, (n) => {
		if (ts.isCallExpression(n) && ts.isPropertyAccessExpression(n.expression)) {
			const owner = n.expression.expression;
			const name = n.expression.name.text;
			if (ts.isIdentifier(owner) && owner.text === 'Math' && name === 'abs') return true;
			if (ts.isIdentifier(owner) && ['performance', 'Date'].includes(owner.text) && name === 'now')
				return true;
		}
		return ts.isIdentifier(n) && TIMING_NAME.test(n.text);
	});
}

function isToleranceAssert(node) {
	if (!ts.isCallExpression(node)) return false;
	const callee = node.expression;
	const isAssert =
		(ts.isIdentifier(callee) && callee.text === 'assert') ||
		(ts.isPropertyAccessExpression(callee) &&
			ts.isIdentifier(callee.expression) &&
			callee.expression.text === 'assert' &&
			callee.name.text === 'ok');
	if (!isAssert || node.arguments.length === 0) return false;
	return some(node.arguments[0], (n) => {
		if (!ts.isBinaryExpression(n) || !RELATIONAL.has(n.operatorToken.kind)) return false;
		const literalLeft = ts.isNumericLiteral(n.left) || ts.isPrefixUnaryExpression(n.left);
		const literalRight = ts.isNumericLiteral(n.right) || ts.isPrefixUnaryExpression(n.right);
		if (literalRight) return readsTiming(n.left);
		if (literalLeft) return readsTiming(n.right);
		return false;
	});
}

const drives = (node) =>
	some(node, (n) => {
		if (!ts.isCallExpression(n)) return false;
		if (ts.isIdentifier(n.expression) && n.expression.text === 'driveClock') return true;
		const c = n.expression;
		return (
			ts.isPropertyAccessExpression(c) &&
			c.name.text === 'enable' &&
			ts.isPropertyAccessExpression(c.expression) &&
			c.expression.name.text === 'timers'
		);
	});

function testName(arg) {
	if (arg && (ts.isStringLiteral(arg) || ts.isNoSubstitutionTemplateLiteral(arg))) return arg.text;
	return '<dynamic name>';
}

/** Offending test names in one source text. */
export function wallClockTimingOffenders(source, file = 'synthetic.test.mjs') {
	const sf = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
	const tests = [];
	let hookDrives = false;
	const visit = (node) => {
		if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)) {
			const name = node.expression.text;
			const body = node.arguments.at(-1);
			const isFn = body && (ts.isArrowFunction(body) || ts.isFunctionExpression(body));
			if ((name === 'before' || name === 'beforeEach') && isFn && drives(body)) hookDrives = true;
			if ((name === 'test' || name === 'it') && isFn)
				tests.push({ name: testName(node.arguments[0]), body });
		}
		ts.forEachChild(node, visit);
	};
	visit(sf);
	if (hookDrives) return [];
	const offenders = [];
	for (const { name, body } of tests) {
		if (drives(body)) continue;
		let sleptAt = null;
		let tolerance = false;
		const walk = (n) => {
			if (tolerance) return;
			if (sleptAt === null && isRealSleep(n)) sleptAt = n.end;
			else if (sleptAt !== null && n.pos >= sleptAt && isToleranceAssert(n)) tolerance = true;
			ts.forEachChild(n, walk);
		};
		walk(body);
		if (tolerance) offenders.push(name);
	}
	return offenders;
}

function scanTree() {
	const found = [];
	for (const path of testFiles()) {
		const file = relative(UNIT_DIR, path);
		for (const name of wallClockTimingOffenders(readFileSync(path, 'utf8'), file))
			found.push({ file, test: name });
	}
	return found;
}

const key = ({ file, test }) => `${file} :: ${test}`;

test('no new unit test sleeps on the real clock and asserts a timing tolerance (#16954)', () => {
	const allow = JSON.parse(readFileSync(ALLOWLIST_PATH, 'utf8'));
	for (const entry of allow) assert.ok(entry.reason?.trim(), `${key(entry)} needs a reason`);
	const allowed = new Set(allow.map(key));
	const found = scanTree();
	const fresh = found.filter((o) => !allowed.has(key(o)));
	assert.deepEqual(
		fresh.map(key),
		[],
		'drive the clock instead (tests/unit/driven-clock.mjs); do not grow wall-clock-timing-allowlist.json'
	);
	const seen = new Set(found.map(key));
	const stale = allow.filter((e) => !seen.has(key(e)));
	assert.deepEqual(
		stale.map(key),
		[],
		'fixed or renamed: delete these entries from wall-clock-timing-allowlist.json'
	);
});

test('the detector sees a real sleep then a tolerance, and lets driven or tolerance-free tests pass', () => {
	const slept = `test('x', async () => {
		const at = performance.now();
		await new Promise((r) => setTimeout(r, 2500));
		assert.ok(Math.abs(follower - 8) < 3, 'walked');
	});`;
	assert.deepEqual(wallClockTimingOffenders(slept), ['x']);
	assert.deepEqual(
		wallClockTimingOffenders(`it('y', async () => { await sleep(90); assert.ok(lateMs < 60); });`),
		['y']
	);
	assert.deepEqual(
		wallClockTimingOffenders(
			slept.replace('const at', 'const clock = driveClock();\n\t\tconst at')
		),
		[]
	);
	assert.deepEqual(
		wallClockTimingOffenders(
			`beforeEach(() => { mock.timers.enable({ apis: ['setTimeout'] }); });\n${slept}`
		),
		[]
	);
	assert.deepEqual(
		wallClockTimingOffenders(slept.replace('2500', '25')),
		[],
		'a 25 ms yield is not a sleep'
	);
	assert.deepEqual(
		wallClockTimingOffenders(
			slept.replace(
				"assert.ok(Math.abs(follower - 8) < 3, 'walked')",
				'assert.equal(sent.length, 1)'
			)
		),
		[],
		'a count after a sleep is not a tolerance'
	);
	assert.deepEqual(
		wallClockTimingOffenders(
			`test('z', async () => { assert.ok(Math.abs(e) < 3); await new Promise((r) => setTimeout(r, 500)); });`
		),
		[],
		'a tolerance before the sleep does not count'
	);
});

test('the tests issue #16954 named run on a driven clock, lost their todo, and are not allowlisted', () => {
	const allowed = new Set(JSON.parse(readFileSync(ALLOWLIST_PATH, 'utf8')).map(key));
	const named = {
		'rust-sync.test.mjs':
			'an armed hot cue fires on the page clock and seeks the exact cue, not a snapped one',
		'link-beat-sync-follow.test.mjs':
			'a drag nudge on a held follower moves its own held phase, not the master',
		'fader-shift-select.test.mjs':
			'group nudges and absolute registry writes preserve an existing follower anchor',
		'fader-ghost.test.mjs':
			'indirect moves preserve the first anchor, idle deadline and visible guidance'
	};
	for (const [file, name] of Object.entries(named)) {
		const source = readFileSync(join(UNIT_DIR, file), 'utf8');
		assert.ok(
			source.includes(`test('${name}', async () => {`) ||
				source.includes(`test('${name}', () => {`),
			`${file}: '${name}' runs, with no todo`
		);
		assert.match(source, /driveClock\(/, `${file} drives the clock`);
		assert.ok(!allowed.has(key({ file, test: name })), `${file}: '${name}' is not allowlisted`);
	}
});
