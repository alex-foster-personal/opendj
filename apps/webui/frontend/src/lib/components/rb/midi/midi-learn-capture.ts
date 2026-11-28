/**
 * Learn log -> the controller-probe's observed-wires file (#10117), pure.
 *
 * A user with an unknown controller can share what it sends in the same shape
 * `tools/controller-probe/capture.py sniff` writes, so the file reads like any
 * probe capture: one entry per distinct wire (`"<status>/<data1>"`) with its
 * count, label, first and last time and value range. NO runes here, so the
 * conversion is unit-testable without the component.
 */

import type { LearnLogEntry } from '$lib/rb/midi/midi-types';

export const CAPTURE_HOST = 'Open DJ learn log';

export interface ObservedWire {
	n: number;
	label: string;
	first_utc: string;
	last_utc: string;
	value_min: number;
	value_max: number;
}

export interface ObservedWires {
	device: string;
	/** `<oldest> to <newest>` in ISO UTC to the second, as the probe writes it. */
	captured_utc: string;
	host: string;
	distinct_wires: number;
	wires: Record<string, ObservedWire>;
}

function _utc(ms: number): string {
	return new Date(ms).toISOString().replace('Z', '+00:00');
}

function _utcSeconds(ms: number): string {
	return new Date(ms).toISOString().replace(/\.\d{3}Z$/, 'Z');
}

/** The entries of one device as an observed-wires capture, oldest first.
 * `epochAtPerfZeroMs` is the wall clock at performance.now() == 0
 * (`performance.timeOrigin`), which turns each entry's `ts` into UTC. */
export function toObservedWires(
	entries: readonly LearnLogEntry[],
	options: { device: string; epochAtPerfZeroMs: number }
): ObservedWires {
	const mine = entries
		.filter((entry) => entry.deviceName === options.device)
		.sort((a, b) => a.ts - b.ts);
	const wires: Record<string, ObservedWire> = {};
	for (const entry of mine) {
		const at = _utc(options.epochAtPerfZeroMs + entry.ts);
		const key = `${entry.status}/${entry.data1}`;
		const wire = wires[key];
		if (wire === undefined) {
			wires[key] = {
				n: 1,
				label: entry.mapped ? entry.note : 'unmapped',
				first_utc: at,
				last_utc: at,
				value_min: entry.data2,
				value_max: entry.data2
			};
			continue;
		}
		wire.n += 1;
		wire.last_utc = at;
		wire.value_min = Math.min(wire.value_min, entry.data2);
		wire.value_max = Math.max(wire.value_max, entry.data2);
	}
	const span =
		mine.length === 0
			? ''
			: `${_utcSeconds(options.epochAtPerfZeroMs + mine[0].ts)} to ${_utcSeconds(options.epochAtPerfZeroMs + mine[mine.length - 1].ts)}`;
	return {
		device: options.device,
		captured_utc: span,
		host: CAPTURE_HOST,
		distinct_wires: Object.keys(wires).length,
		wires
	};
}

/** `<port>-<ISO time>.capture.json`, with every character a file name cannot
 * safely carry (`/`, `:`, spaces, ...) replaced by `-`. */
export function captureFileName(port: string, isoTime: string): string {
	const safe = (text: string) => text.replace(/[^A-Za-z0-9._-]+/g, '-');
	return `${safe(port)}-${safe(isoTime)}.capture.json`;
}
