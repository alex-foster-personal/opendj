/**
 * The jog wheel's pointer geometry: face or edge ring, and the angle unwrap.
 *
 * Issue #15783 (split from #10097): scratch only while the hand is on the jog
 * face, never on the edge ring, and unwrap the hand's angle across the 0/2pi
 * seam so a drag through 12 o'clock does not read as a full reverse spin.
 *
 * Regression lines:
 * - if jogZone stops separating face, edge ring and outside then a touch on the
 *   edge ring scratches, or a touch on the face nudges
 * - if unwrapAngleDelta stops taking the shortest way round then a drag through
 *   the 0/2pi seam reads as a full spin the other way
 * - if pointerAngle returns NaN at the centre then NaN leaks into rate math
 * - if bad input stops throwing then a NaN pointer is silently treated as a move
 */
import assert from 'node:assert/strict';
import { before, describe, it } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

let geo;
before(async () => {
	geo = await loadTypeScriptModule('src/lib/rb/jog-face-geometry.ts');
});

const CX = 100;
const CY = 100;
const FACE = 40;
const OUTER = 50;
const EPS = 1e-9;

describe('jogZone', () => {
	it('returns face, edge and null at distance 39, 41 and 60', () => {
		const { jogZone } = geo;
		assert.equal(jogZone(CX + 39, CY, CX, CY, FACE, OUTER), 'face');
		assert.equal(jogZone(CX + 41, CY, CX, CY, FACE, OUTER), 'edge');
		assert.equal(jogZone(CX + 60, CY, CX, CY, FACE, OUTER), null);
	});

	it('measures distance on diagonals too (3-4-5 scaling)', () => {
		const { jogZone } = geo;
		// 3*7.8, 4*7.8 is distance 39; 3*8.2, 4*8.2 is 41; 3*12, 4*12 is 60.
		assert.equal(jogZone(CX + 23.4, CY - 31.2, CX, CY, FACE, OUTER), 'face');
		assert.equal(jogZone(CX - 24.6, CY + 32.8, CX, CY, FACE, OUTER), 'edge');
		assert.equal(jogZone(CX - 36, CY - 48, CX, CY, FACE, OUTER), null);
	});

	it('keeps both boundaries inclusive', () => {
		const { jogZone } = geo;
		assert.equal(jogZone(CX + FACE, CY, CX, CY, FACE, OUTER), 'face');
		assert.equal(jogZone(CX, CY + OUTER, CX, CY, FACE, OUTER), 'edge');
	});

	it('puts the exact centre on the face', () => {
		assert.equal(geo.jogZone(CX, CY, CX, CY, FACE, OUTER), 'face');
	});

	it('throws on non-finite input or an outer radius inside the face', () => {
		const { jogZone } = geo;
		assert.throws(() => jogZone(Number.NaN, CY, CX, CY, FACE, OUTER), RangeError);
		assert.throws(() => jogZone(CX, CY, CX, CY, FACE, Number.POSITIVE_INFINITY), RangeError);
		assert.throws(() => jogZone(CX, CY, CX, CY, FACE, FACE - 1), RangeError);
		assert.throws(() => jogZone(CX, CY, CX, CY, -1, OUTER), RangeError);
	});
});

describe('pointerAngle', () => {
	it('returns exactly 0 at the centre, never NaN', () => {
		const angle = geo.pointerAngle(CX, CY, CX, CY);
		assert.equal(Number.isNaN(angle), false);
		assert.equal(angle, 0);
		assert.equal(Object.is(angle, -0), false);
	});

	it('reads screen quadrants clockwise from +x in [0, 2pi)', () => {
		const { pointerAngle, TAU } = geo;
		assert.equal(pointerAngle(CX + 10, CY, CX, CY), 0);
		assert.ok(Math.abs(pointerAngle(CX, CY + 10, CX, CY) - Math.PI / 2) < EPS);
		assert.ok(Math.abs(pointerAngle(CX - 10, CY, CX, CY) - Math.PI) < EPS);
		assert.ok(Math.abs(pointerAngle(CX, CY - 10, CX, CY) - (3 * Math.PI) / 2) < EPS);
		for (let i = 0; i < 64; i++) {
			const t = (i / 64) * TAU;
			const angle = pointerAngle(CX + 30 * Math.cos(t), CY + 30 * Math.sin(t), CX, CY);
			assert.ok(angle >= 0 && angle < TAU, `angle ${angle} is outside [0, 2pi)`);
		}
	});

	it('throws on non-finite input', () => {
		assert.throws(() => geo.pointerAngle(Number.NaN, CY, CX, CY), RangeError);
	});
});

describe('unwrapAngleDelta', () => {
	it('crosses the seam forwards: 6.2 to 0.1 is about +0.183', () => {
		const { unwrapAngleDelta, TAU } = geo;
		const delta = unwrapAngleDelta(6.2, 0.1);
		assert.ok(Math.abs(delta - (0.1 - 6.2 + TAU)) < EPS, `got ${delta}`);
		assert.ok(Math.abs(delta - 0.183) < 1e-3, `got ${delta}`);
	});

	it('crosses the seam backwards: 0.1 to 6.2 is about -0.183', () => {
		const { unwrapAngleDelta, TAU } = geo;
		const delta = unwrapAngleDelta(0.1, 6.2);
		assert.ok(Math.abs(delta - (6.2 - 0.1 - TAU)) < EPS, `got ${delta}`);
		assert.ok(Math.abs(delta + 0.183) < 1e-3, `got ${delta}`);
	});

	it('passes small deltas through unchanged', () => {
		const { unwrapAngleDelta } = geo;
		assert.ok(Math.abs(unwrapAngleDelta(1.0, 1.3) - 0.3) < EPS);
		assert.ok(Math.abs(unwrapAngleDelta(1.3, 1.0) + 0.3) < EPS);
		assert.equal(unwrapAngleDelta(2, 2), 0);
	});

	it('stays in (-pi, pi]: a half turn either way reads as +pi', () => {
		const { unwrapAngleDelta } = geo;
		assert.equal(unwrapAngleDelta(0, Math.PI), Math.PI);
		assert.ok(Math.abs(unwrapAngleDelta(Math.PI, 0) - Math.PI) < EPS);
		for (let prev = 0; prev < 7; prev += 0.37) {
			for (let next = 0; next < 7; next += 0.41) {
				const delta = unwrapAngleDelta(prev, next);
				assert.ok(delta > -Math.PI && delta <= Math.PI, `delta ${delta} is outside (-pi, pi]`);
			}
		}
	});

	it('sums a drag through the 0/2pi seam to a small total, not a full spin', () => {
		const { pointerAngle, unwrapAngleDelta } = geo;
		// pointerAngle puts its seam on +x (3 o'clock on screen), so drag clockwise
		// across it from just above to just below.
		const samples = [-0.3, -0.2, -0.1, 0, 0.1, 0.2, 0.3].map((t) =>
			pointerAngle(CX + 30 * Math.cos(t), CY + 30 * Math.sin(t), CX, CY)
		);
		let total = 0;
		for (let i = 1; i < samples.length; i++) total += unwrapAngleDelta(samples[i - 1], samples[i]);
		assert.ok(Math.abs(total - 0.6) < EPS, `total ${total} is not the 0.6 rad dragged`);
	});

	it('throws on non-finite input', () => {
		assert.throws(() => geo.unwrapAngleDelta(Number.POSITIVE_INFINITY, 0), RangeError);
		assert.throws(() => geo.unwrapAngleDelta(0, Number.NaN), RangeError);
	});
});
