export function kickTrain(samples, sampleRate, bpm = 124) {
	const out = new Float32Array(samples);
	const spb = Math.round((60 / bpm) * sampleRate);
	const hold = Math.max(1, Math.round(0.01 * sampleRate));
	for (let i = 0; i < samples; i += spb) {
		for (let j = 0; j < hold && i + j < samples; j++) out[i + j] = 1;
	}
	return out;
}

export function measureDropDbAtOnset(
	returnSamples,
	outSamples,
	keySamples,
	sampleRate,
	windowMs = 5
) {
	const win = Math.max(1, Math.round((windowMs / 1000) * sampleRate));
	let onset = 0;
	for (let i = 1; i < keySamples.length; i++) {
		if (keySamples[i] > 0.5 && keySamples[i - 1] <= 0.5) {
			onset = i;
			break;
		}
	}
	const before = rmsWindow(returnSamples, Math.max(0, onset - win), onset);
	const after = rmsWindow(outSamples, onset, Math.min(outSamples.length, onset + win));
	return 20 * Math.log10((after + 1e-12) / (before + 1e-12));
}

function rmsWindow(buf, start, end) {
	let s = 0;
	const n = Math.max(0, end - start);
	for (let i = start; i < end; i++) s += buf[i] * buf[i];
	return Math.sqrt(s / Math.max(1, n));
}
