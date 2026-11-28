/**
 * Browser entry for strip-viewport-band.test.mjs: the SHIPPED strip painter
 * (`drawStripWaveform`, with the real section painter when sections are on)
 * plus the shipped viewport band layer (`styleViewportBand`,
 * `placeViewportBand`) over it, in a strip-shaped box.
 */
import { drawStripWaveform } from '$lib/components/rb/deck/strip-waveform-render';
import { drawSectionBands } from '$lib/components/rb/wave/sections';
import type { SectionSpan } from '$lib/components/rb/wave/section-span';
import { placeViewportBand, publishWaveVisibleSpan, readWaveVisibleSpan, styleViewportBand } from '$lib/rb/wave-visible-span';

const W = 400;
const H = 40;
const DURATION_MS = 240_000;
const N = 400;
const PALETTE = { edge: '#2b6cb0', rise: '#b7791f', drop: '#c53030', calm: '#6b46c1', body: '#2f855a', neutral: '#4a5568', text: '#ffffff' };

function spans(): SectionSpan[] {
	const fam = ['calm', 'rise', 'drop', 'body'] as const;
	return fam.map((family, i) => ({ start_s: i * 60, end_s: (i + 1) * 60, label: family, family, ambient: false, labelWidthPx: -1 }));
}

function wave() {
	const col = (k: number) => Array.from({ length: N }, (_, i) => 0.3 + 0.5 * Math.abs(Math.sin(i / k)));
	return { kind: 'tri' as const, preview: { length: N, low: col(7), mid: col(5), high: col(3) } };
}

/** Mount one strip box: canvas painted with sections on or off, and the band at `span` (or none). */
function mount(sectionsOn: boolean, withBand: boolean): void {
	document.body.innerHTML = '';
	document.body.style.margin = '0';
	document.body.style.background = '#000';
	const box = document.createElement('div');
	box.id = 'strip';
	Object.assign(box.style, { position: 'relative', width: `${W}px`, height: `${H}px` });
	const canvas = document.createElement('canvas');
	canvas.width = W;
	canvas.height = H;
	canvas.style.display = 'block';
	box.appendChild(canvas);
	const ctx = canvas.getContext('2d');
	if (ctx === null) throw new Error('no 2d context');
	drawStripWaveform(ctx, {
		widthPx: W,
		heightPx: H,
		durationMs: DURATION_MS,
		waveform: wave(),
		vocals: null,
		loop: null,
		loopCues: [],
		sections: sectionsOn ? { spans: spans(), palette: PALETTE, drawBands: drawSectionBands } : null
	});
	if (withBand) {
		const band = document.createElement('span');
		styleViewportBand(band);
		// The zoomed row shows 60 s..90 s of the 240 s track: x 100..150 px.
		publishWaveVisibleSpan(1, 60_000, 90_000);
		placeViewportBand(band, readWaveVisibleSpan(1), DURATION_MS);
		box.appendChild(band);
	}
	document.body.appendChild(box);
}

const harness = { mount, W, H };
(window as unknown as { stripBandHarness: typeof harness }).stripBandHarness = harness;
