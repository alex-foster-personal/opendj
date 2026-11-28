/**
 * LATENCY-03 / Q1: the device floor a press-to-audible row is allowed to claim.
 *
 * `scheduleOffsetStages` models the instant a scheduled sample reaches the
 * audio clock. The instant a DJ actually HEARS it is later than that by the
 * output device's own floor, and this module owns the one question that
 * decides whether a row may add that floor in: is each term a measurement, or
 * is it the absence of one?
 *
 * Extracted under convention D5 (private-path-redacted): the
 * engine keeps the call sites, the arithmetic and its refusal rule live here
 * where a test can reach them. Nothing here awaits, so a Class A control never
 * gains a wait by being measured.
 *
 * MEASURED, Wed 9 Sep 2026, one `AudioContext` per engine, oscillator started,
 * 600ms of real rendering, playwright webkit 26.5 / chromium 149.0.7827.55 on
 * this Mac. Re-run it with
 * `pnpm test:live:device-latency-floor` (tests/live/device-latency-floor.mjs),
 * which is where these readings come from, so the rule below is backed by a
 * command rather than by a number somebody once pasted into a comment:
 *
 * | engine   | baseLatency | outputLatency fresh | outputLatency running |
 * |----------|-------------|---------------------|-----------------------|
 * | WebKit   | 2.902ms     | **0**               | 15.964ms              |
 * | Chromium | 5.805ms     | **0**               | 32.000ms              |
 *
 * That zero is the whole reason this module exists, and it is a NASTIER
 * failure than the missing property it was expected to be. `outputLatency` is
 * present, is a `number`, and is finite, so every guard that asks "can I read
 * this?" says yes. It simply reads 0 until the context has rendered. A row
 * taken before then reports `output_latency_ms: 0` and a reader adding the
 * device floor back gets the press latency UNDERSTATED by 16ms on the shipped
 * engine, silently, with nothing in the row to say so. The first play of a
 * session is exactly such a schedule: `_resumeContext()` runs on that press.
 *
 * And the context's own STATE cannot stand in for the check. Chromium reports
 * `running` while `outputLatency` is still 0 (WebKit reports `suspended`), so
 * a guard that trusted the state would pass exactly one of the two engines
 * shipped against.
 *
 * So the rule is an INVARIANT, not a platform table: a device floor of exactly
 * zero is not a measurement, it is the absence of one. No real output path has
 * zero latency. That stays true on engines nobody has tested here, and it
 * cannot rot the way a recorded per-engine value would.
 */

/** A device-floor stage key a row may have to go without. */
export type LatencyFloorTerm = 'base_latency_ms' | 'output_latency_ms';

/** The ring kind for a schedule NO operator press is behind. */
export const SCHEDULE_KIND = 'transport-schedule';

/**
 * The ring kind for a schedule a press IS behind.
 *
 * A SUFFIX of `SCHEDULE_KIND`, and that is load-bearing twice over. Every
 * existing consumer matches these rows by `startsWith('transport-schedule')`
 * (`_bucketOf`, the probe's python mirror, the e2e console grep), so a suffix
 * keeps all of them whole while `_bucketOf` can still give press rows a budget
 * of their own by testing this longer kind FIRST.
 *
 * The budget is the point. `transport-schedule` is the ring's noisy bucket:
 * PitchFader drives `_scheduleDeck` from an unthrottled pointermove, so one
 * fader drag is roughly 40 rows against a 16-row budget. A DJ starts a track
 * and then reaches for the pitch fader to beatmatch it - that is the standard
 * gesture, not an edge case - so the press row that just measured the thing
 * the whole program is about was reliably evicted, by the operator, within
 * about a second of making it. Same eviction this module's own file header
 * documents being fixed at the ring level, recurring one level down.
 */
export const PRESS_SCHEDULE_KIND = 'transport-schedule-press';

/**
 * The ring kind for a press-behind schedule whose wait spans a deck load.
 *
 * A SUFFIX of `PRESS_SCHEDULE_KIND` (itself a suffix of `SCHEDULE_KIND`), for
 * the same reason: `_bucketOf` matches `startsWith('transport-schedule-press')`
 * before the shorter prefix, so a load-spanning row still spends the press
 * ring's budget rather than the noisy plain one, while an S2 p95 consumer can
 * test this longest kind FIRST to exclude exactly these rows - see
 * `private-path-redacted` S2. Deferred load-play (Space or a direct
 * Load+Play on a still-decoding track) only ever dispatches its play AFTER
 * the load it waited on resolves, so `press_to_schedule_ms` on this kind is
 * never the ordinary schedule-queue wait S2 budgets - it is honestly, and by
 * construction, a number that can run to seconds. Recorded here on the row
 * itself so a reader never has to guess load-spanning from duration.
 */
export const PRESS_SCHEDULE_LOAD_SPAN_KIND = 'transport-schedule-press-load-span';

/**
 * The ring kind for a press behind an ARMED trigger, not an immediate one.
 *
 * A SUFFIX of `PRESS_SCHEDULE_KIND`, for the same `_bucketOf`/S2 reason as
 * `PRESS_SCHEDULE_LOAD_SPAN_KIND` above. BeatSyncMax can defer a hot-cue jump
 * to the next downbeat instead of firing it immediately (`planHotCueTrigger`'s
 * `armed` plan); that wait is honestly, by construction, a number an S2 p95/p99
 * consumer must exclude rather than read as a Class A schedule-latency spike.
 */
export const PRESS_SCHEDULE_ARMED_KIND = 'transport-schedule-press-armed';

/**
 * LATENCY-10437: why a press row's schedule landed when it did. `sync-join`
 * means the press joined Beat Sync and waited for the group's shared launch
 * time (a product choice the S2 p99 excludes); `immediate` means it was
 * scheduled as soon as the engine could. Only press rows carry it.
 */
export type ScheduleReason = 'sync-join' | 'immediate';

export function scheduleReasonLabel(
	pressToScheduleMs: number | undefined,
	syncJoin: boolean
): { schedule_reason: ScheduleReason } | Record<string, never> {
	if (pressToScheduleMs === undefined) return {};
	return { schedule_reason: syncJoin ? 'sync-join' : 'immediate' };
}

/** Every kind ``scheduleRowKind`` may return for a perf ring row. */
export type ScheduleRowKind =
	| typeof SCHEDULE_KIND
	| typeof PRESS_SCHEDULE_KIND
	| typeof PRESS_SCHEDULE_LOAD_SPAN_KIND
	| typeof PRESS_SCHEDULE_ARMED_KIND;

/** Which ring kind this schedule's row belongs under. */
export function scheduleRowKind(
	pressToScheduleMs: number | undefined,
	loadSpanning: boolean,
	armed = false
): ScheduleRowKind {
	if (pressToScheduleMs === undefined) return SCHEDULE_KIND;
	if (loadSpanning) return PRESS_SCHEDULE_LOAD_SPAN_KIND;
	if (armed) return PRESS_SCHEDULE_ARMED_KIND;
	return PRESS_SCHEDULE_KIND;
}

/**
 * True when a device-floor reading is a real measurement.
 *
 * Non-finite covers the platform that never implemented the property.
 * Exactly-zero covers the platform that implemented it and has not filled it
 * in yet, which is the case actually observed on both engines above.
 */
export function isMeasuredLatencyFloor(seconds: number | undefined): boolean {
	if (typeof seconds !== 'number') return false;
	if (!Number.isFinite(seconds)) return false;
	if (seconds <= 0) return false;
	return true;
}

/**
 * Whether this engine has a real audio output device behind its context.
 *
 * A context with no device still renders, into a fallback sink, and that sink
 * reports a NONZERO `outputLatency`: Chromium 141 headless on a Linux box with
 * no `/dev/snd` read baseLatency 10ms and outputLatency 32ms (Fri 9 Oct 2026,
 * /mnt/project-files/electron-vs-tauri/cloud-press/NOTES.txt). The zero
 * invariant above cannot catch that, and no value check can: a real Mac's
 * Chromium reads the same 32ms (table above). The only honest signal is
 * whether the platform lists an output device at all.
 *
 * - `present`: the engine lists at least one `audiooutput` device.
 * - `absent`: the engine CAN list output devices (it implements
 *   `AudioContext.setSinkId`, so `enumerateDevices` covers outputs) and lists
 *   none. The output term is then the fallback sink's figure, not a floor.
 * - `unverified`: the engine cannot answer (WebKit lists no outputs whether or
 *   not one exists). Rows keep today's rule, because treating "cannot tell"
 *   as "absent" would refuse every WebKit row.
 * - `pending`: the current probe has not answered yet, before the first probe
 *   or while a re-probe after a devicechange is in flight. Treated like
 *   `absent`: the output term is withheld until the probe says `present` or
 *   `unverified`, so a fallback sink's figure never passes as a floor while
 *   the answer is unknown, and a removed device never reads `present` in the
 *   gap before its re-probe lands.
 * - `probe-failed`: the engine should be able to answer and the probe did not
 *   (`enumerateDevices` threw, or `navigator.mediaDevices` is missing, as in an
 *   insecure context). Treated like `absent`, because a box whose probe failed
 *   is exactly where the fallback sink's figure would otherwise pass as a
 *   floor; the cause rides on the row as `output_device_error`.
 *
 * Every row carries the answer as `output_device`, so no state is silent.
 */
export type OutputDevicePresence = 'present' | 'absent' | 'unverified' | 'pending' | 'probe-failed';

let outputDevice: OutputDevicePresence = 'pending';
let outputDeviceError: string | null = null;

// Each probe takes a number; only the newest one may publish, so a slow probe from before a
// devicechange cannot overwrite the answer of the probe that change started.
let probeSeq = 0;

function noteProbe(seq: number, value: OutputDevicePresence, error: string | null = null): OutputDevicePresence {
	if (seq !== probeSeq) return value;
	outputDevice = value;
	outputDeviceError = error;
	if (error !== null) console.warn(`[press-audible] output device probe failed: ${error}`);
	return value;
}

/** True when the output term must not be read as a floor. */
function outputTermRefused(): boolean {
	return outputDevice === 'absent' || outputDevice === 'probe-failed' || outputDevice === 'pending';
}

interface DeviceProbeEnv {
	mediaDevices?: (Pick<MediaDevices, 'enumerateDevices'> & Partial<Pick<MediaDevices, 'addEventListener'>>) | undefined;
	canListOutputs: boolean;
}

function defaultProbeEnv(): DeviceProbeEnv {
	const ctor = (globalThis as { AudioContext?: { prototype: object } }).AudioContext;
	return {
		mediaDevices: (globalThis as { navigator?: Navigator }).navigator?.mediaDevices,
		canListOutputs: ctor !== undefined && 'setSinkId' in ctor.prototype
	};
}

/**
 * Ask the platform once whether an output device exists, and remember it.
 *
 * Async and OFF the press path: the engine starts it when the context is
 * created, and a schedule only ever reads the remembered answer, so no Class A
 * control waits on it. A failed probe is recorded as `probe-failed` with its
 * cause, never folded into `unverified`.
 */
export async function probeOutputDevice(env: DeviceProbeEnv = defaultProbeEnv()): Promise<OutputDevicePresence> {
	const seq = ++probeSeq;
	if (!env.canListOutputs) return noteProbe(seq, 'unverified');
	// Withdraw the previous answer while this probe is in flight: it described a device list that has
	// since changed (or no list at all), so the output term is withheld until this probe answers.
	noteProbe(seq, 'pending');
	if (env.mediaDevices === undefined) {
		return noteProbe(seq, 'probe-failed', 'navigator.mediaDevices is unavailable (insecure context?)');
	}
	try {
		const devices = await env.mediaDevices.enumerateDevices();
		return noteProbe(seq, devices.some((device) => device.kind === 'audiooutput') ? 'present' : 'absent');
	} catch (error) {
		return noteProbe(seq, 'probe-failed', `enumerateDevices threw: ${error instanceof Error ? error.message : String(error)}`);
	}
}

let watching = false;

/** Probe now and again whenever the device list changes (headphones in or out). */
export function watchOutputDevice(env: DeviceProbeEnv = defaultProbeEnv()): void {
	void probeOutputDevice(env);
	if (watching) return;
	watching = true;
	env.mediaDevices?.addEventListener?.('devicechange', () => void probeOutputDevice(env));
}

/**
 * The output term a row may use: the context's reading, or nothing when the
 * platform has said there is no device for it to describe, the probe that
 * would have said so failed, or that probe has not answered yet.
 */
export function outputLatencyIfDevice(seconds: number | undefined): number | undefined {
	return outputTermRefused() ? undefined : seconds;
}

/**
 * The device-floor terms this row cannot state, in stage-key order.
 *
 * Empty means the floor is fully known and `input_to_output_ms` is earned.
 *
 * DELIBERATELY UNIT-NEUTRAL. Only presence and sign are read, never
 * magnitude, so a caller may pass the seconds it got from the AudioContext or
 * the milliseconds already rounded into the row's stages and get the same
 * answer. `press-stamp.ts` passes the stages, precisely so the absences
 * reported here are the SAME absences the row reports rather than a second
 * opinion about them.
 */
export function unavailableLatencyTerms(input: {
	base: number | undefined;
	output: number | undefined;
}): readonly LatencyFloorTerm[] {
	const missing: LatencyFloorTerm[] = [];
	if (!isMeasuredLatencyFloor(input.base)) missing.push('base_latency_ms');
	if (!isMeasuredLatencyFloor(input.output)) missing.push('output_latency_ms');
	return missing;
}

/**
 * Non-numeric facts the row carries beside its stages.
 *
 * `latency_floor` is `complete` or `partial`, never absent, because a reader
 * has to be able to tell "this row says the floor is whole" from "this row
 * predates the field". When it is `partial`, `latency_unavailable` NAMES the
 * terms, so the row says which number is missing rather than leaving a total
 * that quietly means something smaller than it looks.
 *
 * `audio_context_state` rides along as CONTEXT for a partial floor, not as
 * its explanation. On WebKit a `suspended` state does explain the zero. On
 * Chromium it does not -- the state reads `running` and the floor is still
 * unfilled -- so the label tells a reader what the context was, and nothing
 * downstream may infer the floor from it.
 */
export function latencyFloorLabels(input: {
	unavailable: readonly LatencyFloorTerm[];
	contextState: string;
}): Record<string, string> {
	const device: Record<string, string> = { output_device: outputDevice };
	if (outputDeviceError !== null) device.output_device_error = outputDeviceError;
	// A caller that passed the raw outputLatency still cannot claim a complete
	// floor with no device behind it: the label never contradicts output_device.
	const unavailable =
		outputTermRefused() && !input.unavailable.includes('output_latency_ms')
			? [...input.unavailable, 'output_latency_ms' as const]
			: input.unavailable;
	if (unavailable.length === 0) {
		return { latency_floor: 'complete', audio_context_state: input.contextState, ...device };
	}
	return {
		latency_floor: 'partial',
		latency_unavailable: unavailable.join(','),
		audio_context_state: input.contextState,
		...device
	};
}

/**
 * Input event to sound leaving the output, in ms, or nothing.
 *
 * The sum `input_to_audible_ms` stops one term short of: it adds the device
 * floor the sample still has to cross after the scheduled start time. That is
 * the number the operator's ears actually measure.
 *
 * Returns `undefined` rather than a partial sum whenever ANY term is missing,
 * and that refusal is the whole contract. A press-to-output figure with the
 * output stage quietly dropped is not a smaller version of this number, it is
 * a wrong one, and it is wrong in the flattering direction - which is the one
 * direction a budget instrument must never fail in. The row still carries
 * `input_to_audible_ms` and the labels above, so a reader loses the total and
 * is TOLD they lost it, instead of being handed a total that lies.
 */
export function inputToOutputMs(input: {
	pressToScheduleMs: number | undefined;
	scheduledOffsetMs: number;
	baseLatencySec: number | undefined;
	outputLatencySec: number | undefined;
	/** CUEOUT-14: the room delay line, added on top of the device floor. It is
	 * a SETTING, not a measurement, so unlike the floor it is never optional:
	 * an absent value means 0 and a bad value throws. */
	masterDelayMs?: number;
}): number | undefined {
	const masterDelayMs = input.masterDelayMs ?? 0;
	if (!Number.isFinite(masterDelayMs) || masterDelayMs < 0) {
		throw new RangeError(`master delay must be a finite non-negative number of ms, got ${masterDelayMs}`);
	}
	if (input.pressToScheduleMs === undefined) return undefined;
	if (!isMeasuredLatencyFloor(input.baseLatencySec)) return undefined;
	if (!isMeasuredLatencyFloor(input.outputLatencySec)) return undefined;
	if (!Number.isFinite(input.scheduledOffsetMs)) return undefined;
	const floorMs = ((input.baseLatencySec as number) + (input.outputLatencySec as number)) * 1000;
	return input.pressToScheduleMs + input.scheduledOffsetMs + floorMs + masterDelayMs;
}
