/**
 * DIALQ: every ramp that is waiting for its start or running (digit keys, the Animate box,
 * agent `ramp` orders) as the controls and waveform rows show it: a ghost of the target,
 * a countdown of beats (seconds without a grid) and a span on the deck's waveform drawn
 * with the transition-plan graphics (WAVEPLAN-7896).
 *
 * `runRamp` (agent-orders.ts) writes an entry when its plan is resolved and removes it in
 * its `finally`. One timer chain refreshes the countdowns, at most every 250 ms and on each
 * beat; it exists only while an entry does, so an idle page schedules nothing.
 *
 * Requirements (mini-PRD):
 *   ✔︎ A queued ramp shows its target and countdown at once, before it starts.
 *     [if] a ramp queued for the next bar shows no ghost until it starts [then ⛔️]
 *   ✔︎ Nothing is scheduled while no ramp is queued or running.
 *     [if] the refresh timer is armed with no entry [then ⛔️]
 */
import type { CommandedMovePresentation } from './commanded-move-presentation';
import type { PlanCurve, PlanDeckOverlay } from './plan-overlay';
import type { PlanKnob } from './plan-knobs';
import {
	beatLengthMs,
	beatsUntil,
	countdownLabel,
	msToNextBeat,
	secondsUntil,
	type DialQueueUnit,
	type GridBeat
} from './dial-queue-timing';

const REFRESH_MAX_MS = 250;
const BEAT_EDGE_SLACK_MS = 4;

export interface RampClockRead {
	position_ms: number;
	beatgrid: readonly GridBeat[];
	/** Track ms per wall ms (effective BPM over track BPM); 1 when unknown. */
	speed: number;
}

export interface ScheduledRampInput {
	/** The animation key, which is also the control's knob id (`1:low`, `2:fader`, `crossfader`). */
	key: string;
	deck: number | null;
	command_type: string;
	/** eq band or stem part, when the command has one. */
	part: string | null;
	from: number;
	to: number;
	unit: DialQueueUnit;
	/** beats: track ms on the clock deck; seconds: performance.now() ms. */
	start_ms: number;
	end_ms: number;
	/** The controlled deck's own track span for the waveform, or null when it cannot be placed. */
	deck_span: { start_ms: number; end_ms: number } | null;
	/** beats only: reads the clock deck live. */
	readClock: (() => RampClockRead) | null;
}

export interface ScheduledRampView {
	/** Whole beats (or seconds) until the start; 0 once running. */
	left: number;
	unit: DialQueueUnit;
	/** Wall ms of one beat (1000 in seconds mode): the countdown ring fills once per beat. */
	period_ms: number;
	progress: number;
}

interface _Entry extends ScheduledRampInput {
	token: symbol;
}

const _entries = new Map<string, _Entry>();
export const rampScheduleView = $state<{
	views: Record<string, ScheduledRampView>;
	entries: Record<string, ScheduledRampInput>;
}>({ views: {}, entries: {} });

let _timer: ReturnType<typeof setTimeout> | null = null;
let _now: () => number = () => performance.now();

function _clamp01(v: number): number {
	return Math.min(1, Math.max(0, v));
}

function _viewOf(entry: _Entry): { view: ScheduledRampView; wakeMs: number } {
	if (entry.unit === 'seconds' || entry.readClock === null) {
		const now = _now();
		const left = secondsUntil(now, entry.start_ms);
		const span = entry.end_ms - entry.start_ms;
		const progress =
			span > 0 ? _clamp01((now - entry.start_ms) / span) : now >= entry.start_ms ? 1 : 0;
		const toSecond = left > 0 ? entry.start_ms - now - (left - 1) * 1000 : REFRESH_MAX_MS;
		return {
			view: { left, unit: 'seconds', period_ms: 1000, progress },
			wakeMs: Math.min(REFRESH_MAX_MS, Math.max(BEAT_EDGE_SLACK_MS, toSecond + BEAT_EDGE_SLACK_MS))
		};
	}
	const clock = entry.readClock();
	const speed = clock.speed > 0 ? clock.speed : 1;
	const left = beatsUntil(clock.beatgrid, clock.position_ms, entry.start_ms);
	const beat = beatLengthMs(clock.beatgrid, clock.position_ms);
	const span = entry.end_ms - entry.start_ms;
	const progress = span > 0 ? _clamp01((clock.position_ms - entry.start_ms) / span) : 0;
	const toBeat = msToNextBeat(clock.beatgrid, clock.position_ms);
	return {
		view: { left, unit: 'beats', period_ms: beat === null ? 500 : beat / speed, progress },
		wakeMs:
			toBeat === null
				? REFRESH_MAX_MS
				: Math.min(REFRESH_MAX_MS, toBeat / speed + BEAT_EDGE_SLACK_MS)
	};
}

function _refresh(): void {
	_timer = null;
	if (_entries.size === 0) return;
	let wake = REFRESH_MAX_MS;
	for (const entry of _entries.values()) {
		const { view, wakeMs } = _viewOf(entry);
		const prior = rampScheduleView.views[entry.key];
		if (
			prior === undefined ||
			prior.left !== view.left ||
			Math.abs(prior.progress - view.progress) > 0.001 ||
			Math.abs(prior.period_ms - view.period_ms) > 1
		) {
			rampScheduleView.views[entry.key] = view;
		}
		wake = Math.min(wake, wakeMs);
	}
	_timer = setTimeout(_refresh, wake);
}

/** Register a resolved ramp; returns the token `endScheduledRamp` needs. A newer ramp on the key replaces the entry. */
export function beginScheduledRamp(input: ScheduledRampInput): symbol {
	const token = Symbol(input.key);
	_entries.set(input.key, { ...input, token });
	rampScheduleView.entries[input.key] = input;
	if (_timer !== null) clearTimeout(_timer);
	_refresh();
	return token;
}

export function endScheduledRamp(key: string, token: symbol): void {
	if (_entries.get(key)?.token !== token) return;
	_entries.delete(key);
	delete rampScheduleView.views[key];
	delete rampScheduleView.entries[key];
	if (_entries.size === 0 && _timer !== null) {
		clearTimeout(_timer);
		_timer = null;
	}
}

/** Ghost presentation for a control a ramp drives or will drive, or null. */
export function scheduledRampPresentation(key: string): CommandedMovePresentation | null {
	const entry = rampScheduleView.entries[key];
	const view = rampScheduleView.views[key];
	if (entry === undefined || view === undefined) return null;
	return { from: _clamp01(entry.from), target: _clamp01(entry.to), progress: view.progress };
}

/** The countdown next to a ghost while the ramp waits for its start, or null. */
export function scheduledRampCountdown(
	key: string
): { label: string; left: number; unit: DialQueueUnit; period_ms: number } | null {
	const view = rampScheduleView.views[key];
	if (view === undefined || view.left <= 0) return null;
	return {
		label: countdownLabel(view.left, view.unit),
		left: view.left,
		unit: view.unit,
		period_ms: view.period_ms
	};
}

function _planKnobOf(entry: ScheduledRampInput): PlanKnob | null {
	if (entry.command_type === 'fader') return 'fader';
	if (entry.command_type === 'filter') return 'filter';
	if (
		entry.command_type === 'eq' &&
		(entry.part === 'low' || entry.part === 'mid' || entry.part === 'high')
	) {
		return `eq_${entry.part}`;
	}
	return null;
}

/**
 * The queued and running ramps on `deck` as one transition-plan overlay (the incoming,
 * green band): one span from the earliest start to the latest end, one curve per ramp.
 */
export function scheduledRampDeckOverlay(deck: number): PlanDeckOverlay | null {
	let start: number | null = null;
	let end: number | null = null;
	const curves: PlanCurve[] = [];
	for (const entry of Object.values(rampScheduleView.entries)) {
		if (entry.deck !== deck || entry.deck_span === null) continue;
		const span = entry.deck_span;
		start = start === null ? span.start_ms : Math.min(start, span.start_ms);
		end = end === null ? span.end_ms : Math.max(end, span.end_ms);
		const knob = _planKnobOf(entry);
		if (knob !== null) {
			curves.push({
				name: knob,
				points: [
					[span.start_ms, _clamp01(entry.from)],
					[span.end_ms, _clamp01(entry.to)]
				]
			});
		}
	}
	if (start === null || end === null) return null;
	return {
		deck,
		role: 'incoming',
		stable_id: '',
		start_ms: start,
		end_ms: end,
		curves,
		unavailable: null
	};
}

/** Agent read: every queued or running ramp with its countdown. */
export function scheduledRamps(): Array<ScheduledRampInput & { view: ScheduledRampView | null }> {
	return Object.values(rampScheduleView.entries).map((entry) => ({
		...entry,
		readClock: null,
		view: rampScheduleView.views[entry.key] ?? null
	}));
}

/** Test-only: true while the refresh timer is armed. */
export function _rampScheduleTimerArmedForTests(): boolean {
	return _timer !== null;
}

export function _setRampScheduleNowForTests(now: (() => number) | null): void {
	_now = now ?? (() => performance.now());
}

export function _resetRampScheduleForTests(): void {
	if (_timer !== null) clearTimeout(_timer);
	_timer = null;
	_entries.clear();
	rampScheduleView.views = {};
	rampScheduleView.entries = {};
	_now = () => performance.now();
}
