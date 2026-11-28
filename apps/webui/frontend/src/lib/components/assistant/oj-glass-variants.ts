/**
 * OJ-16183: OJ's five glasses from "OJ Design Wave 1" (the owner rated them blind as P to T).
 * The owner chose Glass R, Pulp Pixel; OJ_GLASS_VARIANT is the one key that picks the glass
 * everywhere his face is drawn, so a different pick is a one-line change. Drawings are the
 * artifact's own coordinates (viewBox units, 120 wide), with three owner rules applied to all:
 * eyes are never stretched or squashed (a blink swaps to a separate closed-eye drawing), the big
 * smile is an open-mouth grin with a flat top edge, and the ink is currentColor so the face
 * reads on every theme. Juice colours are the artifact's.
 */

export type OjGlassVariantKey = 'pixel' | 'tumbler' | 'straw' | 'line' | 'squish';

/** The owner's pick (Wed 18 Nov 2026): Glass R, Pulp Pixel. */
export const OJ_GLASS_VARIANT: OjGlassVariantKey = 'pixel';

export type OjGlassVariant = {
	name: string;
	/** viewBox x, y, w, h: the glass fills it so the face reads at icon size. */
	box: readonly [number, number, number, number];
	/** Juice surface y at rest, and the rim y. */
	surface: number;
	rim: number;
	/** Bottom of the inside of the glass (the launch gauge fills from here). */
	floor: number;
	/** Pixel art: crisp edges, stepped motion, the juice drawn as columns that tip one by one. */
	pixel: boolean;
	clip: string;
	/** The glass itself; `outline` is its silhouette path (fills the box, see the tests). */
	outline: string;
	glass: string;
	/** Juice for smooth glasses (tilts as one piece); pixel glasses build columns instead. */
	juice: string;
	juiceColor: string;
	juiceTop: string;
	juiceDeep: string;
	back: string;
	front: string;
	eyesOpen: readonly [string, string];
	eyesShut: readonly [string, string];
	mouthRest: string;
	grin: string;
	cheeks: string;
	/** Bubble centres, x and y. */
	bubbles: readonly (readonly [number, number])[];
	/** Face rides in the juice (squish) instead of on the glass. */
	swim: boolean;
};

const INK = 'currentColor';

const wavePath = (y: number, a: number, from = -30, to = 150, step = 15): string => {
	let d = `M${from} ${y} Q${from + step / 2} ${y - a} ${from + step} ${y}`;
	for (let x = from + 2 * step; x <= to; x += step) d += ` T${x} ${y}`;
	return d;
};
const smoothJuice = (y: number, a: number, juice: string, deep: string, crest: string): string =>
	`<path d="${wavePath(y, a)} L150 175 L-30 175 Z" fill="${juice}"/>` +
	`<rect x="-30" y="${y + 44}" width="180" height="70" fill="${deep}" opacity=".55"/>` +
	`<path d="${wavePath(y, a)}" fill="none" stroke="${crest}" stroke-width="2.5"/>`;
const rect = (x: number, y: number, w: number, h: number, fill = INK, extra = ''): string =>
	`<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}"${extra}/>`;
const circle = (cx: number, cy: number, r: number, fill = INK): string =>
	`<circle cx="${cx}" cy="${cy}" r="${r}" fill="${fill}"/>`;
/** A closed eye: a lid line as wide as the open eye, never the open eye squashed. */
const lid = (cx: number, cy: number, w: number, stroke = INK, sw = 2.6): string =>
	`<path d="M${cx - w / 2} ${cy} Q${cx} ${cy + sw} ${cx + w / 2} ${cy}" fill="none" stroke="${stroke}" stroke-width="${sw}" stroke-linecap="round"/>`;
/** The open-mouth grin: flat top edge, rounded bottom, a filled inside and a tongue. */
const openGrin = (
	x0: number,
	x1: number,
	top: number,
	depth: number,
	ink: string,
	inside: string
): string => {
	const mid = (x0 + x1) / 2;
	const shape = `M${x0} ${top} L${x1} ${top} Q${x1} ${top + depth} ${mid} ${top + depth} Q${x0} ${top + depth} ${x0} ${top} Z`;
	return (
		`<path d="${shape}" fill="${inside}" stroke="${ink}" stroke-width="2.4" stroke-linejoin="round"/>` +
		`<ellipse cx="${mid}" cy="${top + depth * 0.72}" rx="${(x1 - x0) * 0.22}" ry="${depth * 0.2}" fill="#ff7a8a"/>`
	);
};

export const OJ_GLASS_VARIANTS: Record<OjGlassVariantKey, OjGlassVariant> = {
	pixel: {
		name: 'Pulp Pixel',
		box: [12, 8, 96, 148],
		surface: 80,
		rim: 16,
		floor: 144,
		pixel: true,
		clip: '<rect x="24" y="16" width="72" height="128"/>',
		outline: 'M16 16 L24 16 L24 144 L96 144 L96 16 L104 16 L104 152 L16 152 Z',
		glass: '',
		juice: '',
		// OJ-16466: a richer orange than Wave 1's (#ff9a1f), resting half full (surface 80 of 16..144).
		juiceColor: '#ff8406',
		juiceTop: '#ffb43c',
		juiceDeep: '#ef6a00',
		back: '',
		front: '',
		eyesOpen: [rect(40, 48, 8, 8), rect(72, 48, 8, 8)],
		eyesShut: [rect(38, 52, 12, 4), rect(70, 52, 12, 4)],
		mouthRest: rect(44, 60, 8, 4) + rect(52, 64, 16, 4) + rect(68, 60, 8, 4),
		// 😃 in pixels: a flat top edge, stepped sides, a dark inside and a pink tongue.
		grin:
			rect(48, 64, 24, 4, '#4a1c06') +
			rect(52, 68, 16, 4, '#4a1c06') +
			rect(56, 68, 8, 4, '#ff7a8a') +
			rect(44, 60, 32, 4) +
			rect(44, 64, 4, 4) +
			rect(72, 64, 4, 4) +
			rect(48, 68, 4, 4) +
			rect(68, 68, 4, 4) +
			rect(52, 72, 16, 4),
		cheeks:
			rect(32, 60, 8, 4, '#ff7a8a', ' opacity=".7"') +
			rect(80, 60, 8, 4, '#ff7a8a', ' opacity=".7"'),
		bubbles: [
			[42, 138],
			[58, 130],
			[74, 138],
			[50, 114],
			[66, 122],
			[34, 126],
			[86, 132],
			[78, 112]
		],
		swim: false
	},
	tumbler: {
		name: 'Sunny Tumbler',
		box: [20, 16, 80, 138],
		surface: 88,
		rim: 22,
		floor: 147,
		pixel: false,
		clip: '<path d="M27 25 L93 25 L86.6 142 Q86 147 81 147 L39 147 Q34 147 33.4 142 Z"/>',
		outline: 'M24 22 L96 22 L89 144 Q88 150 82 150 L38 150 Q32 150 31 144 Z',
		glass: `<path d="M33 32 L38 136" stroke="#fff" stroke-opacity=".22" stroke-width="3" stroke-linecap="round"/>`,
		juice: smoothJuice(88, 3, '#ff9a1f', '#e9790b', '#ffd08a'),
		juiceColor: '#ff9a1f',
		juiceTop: '#ffd08a',
		juiceDeep: '#e9790b',
		back: '',
		front: '',
		eyesOpen: [circle(47, 58, 5.5), circle(73, 58, 5.5)],
		eyesShut: [lid(47, 58, 11), lid(73, 58, 11)],
		mouthRest:
			'<path d="M55 71 Q60 74 65 71" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/>',
		grin: openGrin(49, 71, 68, 13, INK, '#4a1c06'),
		cheeks:
			'<ellipse cx="37" cy="68" rx="5" ry="3" fill="#ff7a8a" opacity=".55"/><ellipse cx="83" cy="68" rx="5" ry="3" fill="#ff7a8a" opacity=".55"/>',
		bubbles: [
			[44, 140],
			[60, 132],
			[75, 142],
			[52, 124],
			[69, 128]
		],
		swim: false
	},
	straw: {
		name: 'Bendy Straw',
		box: [14, 22, 104, 128],
		surface: 75,
		rim: 34,
		floor: 113,
		pixel: false,
		clip: '<path d="M21 37 L99 37 Q99 109 60 113 Q21 109 21 37 Z"/>',
		outline:
			'M18 34 L102 34 Q102 112 60 116 Q18 112 18 34 Z M57.5 116 L62.5 116 L62.5 139 L82 141 L82 149 L38 149 L38 141 L57.5 139 Z',
		glass: '',
		juice: smoothJuice(75, 3.5, '#ff8f1c', '#e57309', '#ffcf8a'),
		juiceColor: '#ff8f1c',
		juiceTop: '#ffcf8a',
		juiceDeep: '#e57309',
		back: '<path d="M74 98 L84 22 Q85 14 93 12 L106 9" fill="none" stroke="#fff1d6" stroke-width="6" stroke-linecap="round"/><path d="M74 98 L84 22 Q85 14 93 12 L106 9" fill="none" stroke="#ff6a3a" stroke-width="6" stroke-dasharray="5 6"/>',
		front:
			'<path d="M84 36 A15 15 0 0 1 114 36 Z" fill="#ffb43a" stroke="#ffe2b0" stroke-width="2"/><path d="M99 36 L99 23 M99 36 L89 27 M99 36 L109 27" stroke="#ffe2b0" stroke-width="1.5"/>',
		eyesOpen: [
			'<ellipse cx="46" cy="54" rx="4.2" ry="6" fill="currentColor"/>',
			'<ellipse cx="70" cy="54" rx="4.2" ry="6" fill="currentColor"/>'
		],
		eyesShut: [lid(46, 55, 9), lid(70, 55, 9)],
		mouthRest:
			'<path d="M54 66 Q58 68 62 66" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>',
		grin: openGrin(48, 68, 62, 12, INK, '#4a1c06'),
		cheeks:
			'<ellipse cx="37" cy="63" rx="4.5" ry="2.8" fill="#ff7a8a" opacity=".55"/><ellipse cx="79" cy="63" rx="4.5" ry="2.8" fill="#ff7a8a" opacity=".55"/>',
		bubbles: [
			[40, 106],
			[56, 102],
			[70, 108],
			[48, 96],
			[64, 92]
		],
		swim: false
	},
	line: {
		name: 'Studio Line',
		box: [26, 16, 68, 136],
		surface: 90,
		rim: 20,
		floor: 146,
		pixel: false,
		clip: '<path d="M32 22 L88 22 L82.2 146 L37.8 146 Z"/>',
		outline: 'M30 20 L90 20 L84 148 L36 148 Z',
		glass: '',
		juice: `<path d="${wavePath(90, 2.5)} L150 175 L-30 175 Z" fill="#ff9a1f" opacity=".82"/><path d="${wavePath(90, 2.5)}" fill="none" stroke="#ffb43a" stroke-width="2"/>`,
		juiceColor: '#ff9a1f',
		juiceTop: '#ffb43a',
		juiceDeep: '#e9790b',
		back: '',
		front: '',
		eyesOpen: [
			rect(45, 51, 3.4, 11, '#ffb43a', ' rx="1.7"'),
			rect(71.6, 51, 3.4, 11, '#ffb43a', ' rx="1.7"')
		],
		eyesShut: [lid(46.7, 58, 8, '#ffb43a', 2.2), lid(73.3, 58, 8, '#ffb43a', 2.2)],
		mouthRest: '<path d="M56 72 L64 72" stroke="#ffb43a" stroke-width="2" stroke-linecap="round"/>',
		grin: openGrin(51, 69, 69, 10, '#ffb43a', '#4a1c06'),
		cheeks: '',
		bubbles: [
			[46, 140],
			[58, 134],
			[72, 141],
			[52, 124],
			[66, 128]
		],
		swim: false
	},
	squish: {
		name: 'Squishy Jar',
		box: [18, 12, 84, 136],
		surface: 84,
		rim: 26,
		floor: 141,
		pixel: false,
		clip: '<rect x="25" y="29" width="70" height="112" rx="23"/>',
		outline:
			'M48 26 L72 26 Q98 26 98 52 L98 118 Q98 144 72 144 L48 144 Q22 144 22 118 L22 52 Q22 26 48 26 Z',
		glass:
			'<path d="M31 44 Q29 70 31 96" stroke="#fff" stroke-opacity=".25" stroke-width="4" stroke-linecap="round" fill="none"/>',
		juice: smoothJuice(84, 5, '#ff9419', '#e26c06', '#ffcf86'),
		juiceColor: '#ff9419',
		juiceTop: '#ffcf86',
		juiceDeep: '#e26c06',
		back: '<rect x="28" y="15" width="64" height="10" rx="5" fill="none" stroke="currentColor" stroke-width="3"/>',
		front: '',
		eyesOpen: [
			circle(48, 104, 9, '#fff8ec') + circle(49.5, 105.5, 4.2, '#1a1206'),
			circle(72, 104, 9, '#fff8ec') + circle(73.5, 105.5, 4.2, '#1a1206')
		],
		eyesShut: [lid(48, 105, 16, '#6b2c00', 3), lid(72, 105, 16, '#6b2c00', 3)],
		mouthRest:
			'<path d="M56 122 Q60 125 64 122" fill="none" stroke="#6b2c00" stroke-width="2.6" stroke-linecap="round"/>',
		grin: openGrin(51, 69, 118, 12, '#6b2c00', '#4a1c06'),
		cheeks:
			'<ellipse cx="37" cy="117" rx="5" ry="3" fill="#ff5a4a" opacity=".55"/><ellipse cx="83" cy="117" rx="5" ry="3" fill="#ff5a4a" opacity=".55"/>',
		bubbles: [
			[40, 136],
			[58, 130],
			[78, 136],
			[46, 118],
			[76, 122]
		],
		swim: true
	}
};

/**
 * OJ-16466: pulp flecks in the pixel juice, [x, y below the surface, light]. Deep enough and
 * near enough the middle that the slosh never lifts the surface past them.
 */
export const OJ_PIXEL_PULP: readonly (readonly [number, number, boolean])[] = [
	[36, 28, true],
	[48, 40, false],
	[60, 26, true],
	[72, 36, false],
	[84, 30, true],
	[40, 52, true],
	[56, 48, false],
	[68, 56, true],
	[80, 46, false]
];

/** OJ-16466: fizz specks that rise slowly through the pixel juice, [x, y below the surface, delay s]. */
export const OJ_PIXEL_FIZZ: readonly (readonly [number, number, number])[] = [
	[30, 60, 0],
	[44, 58, -0.9],
	[52, 62, -2.1],
	[62, 56, -0.4],
	[70, 60, -1.6],
	[78, 62, -2.7],
	[88, 58, -1.2],
	[38, 62, -3.1]
];

/** How far (art px) a fizz speck rises before it fades; it stays below the sloshed surface. */
export const OJ_FIZZ_RISE_PX = 24;

/** Juice offset (viewBox units, down positive) that shows `level` (0..1) of the glass full. */
export function ojJuiceOffsetForLevel(variant: OjGlassVariant, level: number): number {
	const clamped = Math.max(0, Math.min(1, level));
	const top = variant.floor - clamped * (variant.floor - variant.rim);
	const raw = top - variant.surface;
	return variant.pixel ? Math.round(raw / 8) * 8 : raw;
}
