/**
 * WEBUI-16160: pure helpers for the Sessions / REC segment waveform player.
 * The owner's standing rule: audio always gets a waveform player with
 * click-to-seek, never a bare browser `<audio controls>`.
 */

/** Max absolute sample per bucket, 0..1, `buckets` long. */
export function computePeaks(samples: Float32Array, buckets: number): number[] {
	if (!Number.isInteger(buckets) || buckets <= 0) {
		throw new Error(`computePeaks: buckets must be a positive integer, got ${buckets}`);
	}
	const peaks = new Array<number>(buckets).fill(0);
	if (samples.length === 0) return peaks;
	const per = samples.length / buckets;
	for (let b = 0; b < buckets; b++) {
		const start = Math.floor(b * per);
		const end = Math.max(start + 1, Math.floor((b + 1) * per));
		let max = 0;
		for (let i = start; i < end && i < samples.length; i++) {
			const v = Math.abs(samples[i]);
			if (v > max) max = v;
		}
		peaks[b] = Math.min(1, max);
	}
	return peaks;
}

/** The time a click at `offsetX` on a `width`-wide waveform seeks to, clamped to the track. */
export function seekTimeForClick(offsetX: number, width: number, duration: number): number {
	if (!(width > 0) || !Number.isFinite(duration) || duration <= 0) return 0;
	const fraction = Math.min(1, Math.max(0, offsetX / width));
	return fraction * duration;
}

/** m:ss for the player readout. */
export function formatClock(seconds: number): string {
	if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
	const whole = Math.floor(seconds);
	return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}
