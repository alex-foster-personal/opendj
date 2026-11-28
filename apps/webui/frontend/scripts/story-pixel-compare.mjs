import pixelmatch from 'pixelmatch';
import { PNG } from 'pngjs';

/** True when every pixel of a PNG is identical (incl. alpha). */
export function blank(png) {
	const d = png.data;
	for (let i = 4; i < d.length; i += 4) {
		if (d[i] !== d[0] || d[i + 1] !== d[1] || d[i + 2] !== d[2] || d[i + 3] !== d[3]) return false;
	}
	return true;
}

/** Pixel diff of two same-sized PNGs; ratio is differing pixels / total pixels. */
export function diffPngs(a, b, { threshold = 0.1 } = {}) {
	if (a.width !== b.width || a.height !== b.height) return { ratio: 1, png: null };
	const out = new PNG({ width: a.width, height: a.height });
	const n = pixelmatch(a.data, b.data, out.data, a.width, a.height, { threshold });
	return { ratio: n / (a.width * a.height), png: out };
}
