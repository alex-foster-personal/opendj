/**
 * B2BCURSOR-03: smooth multiplayer-cursor motion from sparse updates.
 *
 * A port of `perfect-cursors` 1.0.5 by Steve Ruiz (tldraw), MIT license,
 * https://github.com/steveruizok/perfect-cursors. Same algorithm: each new point
 * extends a Catmull-Rom spline, and the cursor animates along the newest segment
 * over the time that elapsed between the two updates, so a 10 Hz feed reads as
 * continuous motion.
 *
 * Why a port and not the npm package: its `getSplinePoint` returns a new array
 * every animation frame, and its spline point list grows without bound while the
 * cursor keeps moving (it is only trimmed after a 300 ms pause). The render path
 * here must not allocate per frame (private-path-redacted), so this
 * version keeps the spline in a fixed Float64Array ring, bounds the animation
 * queue, reuses one frame callback, and hands the caller numbers, not arrays.
 *
 * MIT license text of the original:
 *   Copyright (c) 2021 Stephen Ruiz Ltd
 *   Permission is hereby granted, free of charge, to any person obtaining a copy
 *   of this software and associated documentation files (the "Software"), to deal
 *   in the Software without restriction, including without limitation the rights
 *   to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 *   copies of the Software, and to permit persons to whom the Software is
 *   furnished to do so, subject to the following conditions: The above copyright
 *   notice and this permission notice shall be included in all copies or
 *   substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS IS",
 *   WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.
 */

/** Spline points kept (ring). The animation only reads the newest few. */
const RING = 64;
/** Pending segments kept; older ones are dropped so the cursor never lags further behind. */
const QUEUE = 8;

type State = 'stopped' | 'idle' | 'animating';

export interface PerfectCursorClock {
	now: () => number;
	requestFrame: (cb: () => void) => number;
	cancelFrame: (id: number) => void;
	setTimer: (cb: () => void, ms: number) => ReturnType<typeof setTimeout>;
	clearTimer: (id: ReturnType<typeof setTimeout>) => void;
}

const browserClock = (): PerfectCursorClock => ({
	now: () => performance.now(),
	requestFrame: (cb) => requestAnimationFrame(cb),
	cancelFrame: (id) => cancelAnimationFrame(id),
	setTimer: (cb, ms) => setTimeout(cb, ms),
	clearTimer: (id) => clearTimeout(id)
});

export class PerfectCursor {
	/** A gap longer than this is not animated across: the cursor settles and the next move restarts the spline. */
	static readonly MAX_INTERVAL_MS = 300;

	private readonly xs = new Float64Array(RING);
	private readonly ys = new Float64Array(RING);
	private count = 0;
	private hasSplinePrev = false;
	private splinePrevX = 0;
	private splinePrevY = 0;

	private readonly qStart = new Int32Array(QUEUE);
	private readonly qDuration = new Float64Array(QUEUE);
	private qHead = 0;
	private qLength = 0;

	private curStart = 0;
	private curDuration = 1;
	private curT0 = 0;

	private state: State = 'idle';
	private timestamp: number;
	private hasPrev = false;
	private prevX = 0;
	private prevY = 0;
	private frameId = 0;
	private timerId: ReturnType<typeof setTimeout> | null = null;
	private readonly frame: () => void;
	private readonly settle: () => void;

	constructor(
		private readonly onPoint: (x: number, y: number) => void,
		private readonly clock: PerfectCursorClock = browserClock()
	) {
		this.timestamp = clock.now();
		this.frame = () => this.step();
		this.settle = () => {
			this.state = 'stopped';
		};
	}

	/** Feed one received position (screen px). Jumps instead of animating when `instant` (reduced motion). */
	addPoint(x: number, y: number, instant = false): void {
		if (this.timerId !== null) this.clock.clearTimer(this.timerId);
		this.timerId = null;
		const now = this.clock.now();
		const duration = Math.min(now - this.timestamp, PerfectCursor.MAX_INTERVAL_MS);
		if (!this.hasPrev || instant) {
			this.cancelAnimation();
			this.splineClear();
			this.setPrev(x, y);
			this.splineAdd(x, y);
			this.timestamp = now;
			this.onPoint(x, y);
			this.state = 'stopped';
			return;
		}
		if (this.state === 'stopped') {
			if (Math.hypot(x - this.prevX, y - this.prevY) < 4) {
				// Small step: no animation, but it is the new baseline, so several small
				// steps cannot add up and make the next glide start from a stale point.
				this.setPrev(x, y);
				this.timestamp = now;
				this.onPoint(x, y);
				return;
			}
			this.splineClear();
			this.splineAdd(this.prevX, this.prevY);
			this.splineAdd(this.prevX, this.prevY);
			this.splineAdd(x, y);
			this.state = 'idle';
		} else {
			this.splineAdd(x, y);
		}
		this.setPrev(x, y);
		this.timestamp = now;
		if (duration < 16) {
			this.onPoint(x, y);
			return;
		}
		const start = this.count - 3;
		if (this.state === 'idle') {
			this.state = 'animating';
			this.begin(start, duration);
		} else {
			this.enqueue(start, duration);
		}
	}

	dispose(): void {
		this.cancelAnimation();
		if (this.timerId !== null) this.clock.clearTimer(this.timerId);
		this.timerId = null;
	}

	// ---------------------------------------------------------------- spline

	private setPrev(x: number, y: number): void {
		this.hasPrev = true;
		this.prevX = x;
		this.prevY = y;
	}

	private splineClear(): void {
		if (this.hasSplinePrev) {
			this.xs[0] = this.splinePrevX;
			this.ys[0] = this.splinePrevY;
			this.count = 1;
		} else {
			this.count = 0;
		}
	}

	private splineAdd(x: number, y: number): void {
		if (this.hasSplinePrev) {
			this.xs[this.count % RING] = x;
			this.ys[this.count % RING] = y;
			this.count += 1;
		}
		this.hasSplinePrev = true;
		this.splinePrevX = x;
		this.splinePrevY = y;
	}

	/** Catmull-Rom at absolute spline position `rt`, written straight to the callback. */
	private emitSplinePoint(rt: number): void {
		const last = this.count - 1;
		const d = Math.trunc(rt);
		const p1 = Math.min(d + 1, last);
		const p2 = Math.min(p1 + 1, last);
		const p3 = Math.min(p2 + 1, last);
		const p0 = Math.max(0, p1 - 1);
		const t = rt - d;
		const tt = t * t;
		const ttt = tt * t;
		const q1 = -ttt + 2 * tt - t;
		const q2 = 3 * ttt - 5 * tt + 2;
		const q3 = -3 * ttt + 4 * tt + t;
		const q4 = ttt - tt;
		const i0 = p0 % RING;
		const i1 = p1 % RING;
		const i2 = p2 % RING;
		const i3 = p3 % RING;
		this.onPoint(
			(this.xs[i0] * q1 + this.xs[i1] * q2 + this.xs[i2] * q3 + this.xs[i3] * q4) / 2,
			(this.ys[i0] * q1 + this.ys[i1] * q2 + this.ys[i2] * q3 + this.ys[i3] * q4) / 2
		);
	}

	// ---------------------------------------------------------------- animation

	private enqueue(start: number, duration: number): void {
		if (this.qLength === QUEUE) {
			this.qHead = (this.qHead + 1) % QUEUE;
			this.qLength -= 1;
		}
		const slot = (this.qHead + this.qLength) % QUEUE;
		this.qStart[slot] = start;
		this.qDuration[slot] = duration;
		this.qLength += 1;
	}

	private begin(start: number, duration: number): void {
		this.curStart = start;
		this.curDuration = duration;
		this.curT0 = this.clock.now();
		this.step();
	}

	private step(): void {
		const t = (this.clock.now() - this.curT0) / this.curDuration;
		if (t <= 1 && this.count > 0) {
			this.emitSplinePoint(t + this.curStart);
			this.frameId = this.clock.requestFrame(this.frame);
			return;
		}
		// Land exactly on the segment's end point. The original stops at the last frame
		// with t <= 1, which leaves a resting cursor a few px short of where the peer is.
		if (this.count > 0) this.emitSplinePoint(this.curStart + 1);
		if (this.qLength > 0) {
			const slot = this.qHead;
			this.qHead = (this.qHead + 1) % QUEUE;
			this.qLength -= 1;
			this.state = 'animating';
			this.begin(this.qStart[slot], this.qDuration[slot]);
			return;
		}
		this.state = 'idle';
		this.timerId = this.clock.setTimer(this.settle, PerfectCursor.MAX_INTERVAL_MS);
	}

	private cancelAnimation(): void {
		if (this.frameId !== 0) this.clock.cancelFrame(this.frameId);
		this.frameId = 0;
		this.qLength = 0;
		if (this.state === 'animating') this.state = 'idle';
	}
}
