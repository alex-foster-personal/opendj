<script lang="ts">
	import type { OjMotion } from './oj-motion-policy';
	import type { OjGlassState } from './oj-glass-gestures';
	import {
		OJ_GESTURE_SLOSH_AMP,
		OJ_SLOSH_MS,
		OJ_SLOSH_FRAMES,
		ojPixelSurfacePath,
		ojSurfaceFrames,
		type OjSloshDir
	} from './oj-slosh';
	import {
		OJ_FIZZ_RISE_PX,
		OJ_GLASS_VARIANT,
		OJ_GLASS_VARIANTS,
		OJ_PIXEL_FIZZ,
		OJ_PIXEL_PULP,
		ojJuiceOffsetForLevel,
		type OjGlassVariantKey
	} from './oj-glass-variants';

	let {
		classes,
		state,
		bubbles,
		effective,
		size,
		clipId,
		variant = OJ_GLASS_VARIANT,
		level = null,
		sloshDir = 1,
		sloshing = false,
		sloshAmp = 1
	}: {
		classes: string;
		state: OjGlassState;
		bubbles: boolean;
		effective: OjMotion;
		/** Height in px; the width follows the glass's own shape. */
		size: number;
		clipId: string;
		variant?: OjGlassVariantKey;
		/** Launch gauge: how full the glass is (0..1). Null keeps the juice at its resting level. */
		level?: number | null;
		/** Which way the glass last travelled; the surface tips the other way. */
		sloshDir?: OjSloshDir;
		/** A physical slosh is playing (OjGlassClient arms and clears it). */
		sloshing?: boolean;
		/** OJ-16466: how hard the glass moved (OJ_SLOSH_MIN_AMP..1); scales the pixel surface. */
		sloshAmp?: number;
	} = $props();

	const v = $derived(OJ_GLASS_VARIANTS[variant]);
	const surfacePath = $derived(v.pixel ? ojPixelSurfacePath(null, v.surface, 24, 96, 168) : '');
	/** A mood or idle-gesture slosh (no travel), unless the policy has stilled the glass. */
	const moodSlosh = $derived(/\bslosh\b/.test(classes) && !/\bstill\b/.test(classes));
	/**
	 * OJ-16466: the moving surface, precomputed once per kick and played by CSS: each in-between
	 * frame is a path shown for one 50 ms step, so a slosh runs no JavaScript per frame. The first
	 * and last frames are level, which is the resting path.
	 */
	const framePaths = $derived.by(() => {
		if (!v.pixel) return [];
		const frames = sloshing
			? ojSurfaceFrames(sloshDir, sloshAmp)
			: moodSlosh
				? ojSurfaceFrames(1, OJ_GESTURE_SLOSH_AMP)
				: null;
		if (frames === null) return [];
		return frames.slice(1, -1).map((f) => ojPixelSurfacePath(f, v.surface, 24, 96, 168));
	});
	const frameMs = OJ_SLOSH_MS / OJ_SLOSH_FRAMES;
	const juiceOffset = $derived(level === null ? 0 : ojJuiceOffsetForLevel(v, level));
	const width = $derived(Math.round(((size * v.box[2]) / v.box[3]) * 10) / 10);
	const rootClass = $derived(
		[
			classes,
			`v-${variant}`,
			v.pixel ? 'px' : 'smooth',
			sloshing ? 'sloshing' : '',
			framePaths.length ? 'surface-moving' : ''
		]
			.filter(Boolean)
			.join(' ')
	);
</script>

<!-- OJ-16183: Glass R (Pulp Pixel) by default, any of the five Wave 1 glasses by key. The face
     sits on the clear glass above the juice in currentColor; eyes are never scaled (the blink
     swaps to closed-eye drawings), the smile state is an open-mouth grin, and the juice tips
     against the glass's travel and settles (a damped spring, oj-slosh.ts). -->
<svg
	class={rootClass}
	role="img"
	aria-label="OJ"
	{width}
	height={size}
	viewBox={v.box.join(' ')}
	data-oj-state={state}
	data-oj-variant={variant}
	data-oj-sloshing={sloshing ? sloshDir : null}
	style="--dir:{sloshDir};--sy:{v.surface}px"
>
	<title>OJ</title>
	<defs>
		<clipPath id={clipId}>{@html v.clip}</clipPath>
	</defs>
	<g class="body">
		{@html v.back}
		<g clip-path="url(#{clipId})">
			<rect
				class="glass-tint"
				x="0"
				y="0"
				width="120"
				height="160"
				fill="currentColor"
				opacity="0.07"
			/>
			<g class="juice-level" style={juiceOffset ? `transform: translateY(${juiceOffset}px)` : null}>
				{#if v.pixel}
					<!-- OJ-16466: one stepped path over a few spring-driven control points (oj-slosh.ts),
					     its crest the same path drawn 8 px higher, then pulp and slow fizz. -->
					<g class="juice" data-oj-juice="surface">
						<g class="rest">
							<path class="crest" data-oj-crest d={surfacePath} fill={v.juiceTop} />
							<path d={surfacePath} transform="translate(0 8)" fill={v.juiceColor} />
						</g>
						{#each framePaths as d, i (i)}
							<g
								class="frame"
								data-oj-frame-delay-ms={Math.round((i + 1) * frameMs)}
								style="animation-delay:{Math.round((i + 1) * frameMs)}ms"
							>
								<path {d} fill={v.juiceTop} />
								<path {d} transform="translate(0 8)" fill={v.juiceColor} />
							</g>
						{/each}
						<rect x="0" y={v.surface + 64} width="120" height="120" fill={v.juiceDeep} />
						<g class="pulp" aria-hidden="true">
							{#each OJ_PIXEL_PULP as [x, y, light] (`${x}-${y}`)}
								<rect
									data-oj-pulp
									x={x - 2}
									y={v.surface + y}
									width="4"
									height="4"
									fill={light ? '#ffd27a' : '#d95a00'}
									opacity="0.7"
								/>
							{/each}
						</g>
						{#if effective.bubbles}
							<g class="fizz" aria-hidden="true" style="--rise:-{OJ_FIZZ_RISE_PX}px">
								{#each OJ_PIXEL_FIZZ as [x, y, delay] (`${x}-${y}`)}
									<rect
										data-oj-fizz
										class="speck"
										x={x - 1}
										y={v.surface + y}
										width="2"
										height="2"
										fill="#fff4dc"
										style="animation-delay:{delay}s"
									/>
								{/each}
							</g>
						{/if}
					</g>
				{:else}
					<g class="juice" data-oj-juice="tilt">{@html v.juice}</g>
				{/if}
			</g>
			{#if bubbles && effective.bubbles}
				<g class="bubbles" aria-hidden="true">
					{#each v.bubbles as [x, y], i (i)}
						{#if v.pixel}
							<rect
								data-oj-glass-bubble
								class="bubble"
								style="animation-delay:-{(i * 0.37).toFixed(2)}s"
								x={x - 2}
								y={y - 2}
								width="4"
								height="4"
								fill="#fff1d6"
							/>
						{:else}
							<circle
								data-oj-glass-bubble
								class="bubble"
								style="animation-delay:-{(i * 0.37).toFixed(2)}s"
								cx={x}
								cy={y}
								r="2.6"
								fill="none"
								stroke="#fff1d6"
								stroke-width="1.4"
							/>
						{/if}
					{/each}
				</g>
			{/if}
		</g>
		{#if v.pixel}
			<path class="outline" d={v.outline} fill="currentColor" />
		{:else}
			<path
				class="outline"
				d={v.outline}
				fill="none"
				stroke="currentColor"
				stroke-width="3"
				stroke-linejoin="round"
			/>
		{/if}
		{@html v.glass}
		<g class="face" class:swim={v.swim}>
			<g class="cheeks" aria-hidden="true">{@html v.cheeks}</g>
			<g class="eyes">
				<g class="eye open" data-oj-eye="open">{@html v.eyesOpen[0]}</g>
				<g class="eye open" data-oj-eye="open">{@html v.eyesOpen[1]}</g>
				<g class="eye shut" data-oj-eye="shut">{@html v.eyesShut[0]}</g>
				<g class="eye shut" data-oj-eye="shut">{@html v.eyesShut[1]}</g>
			</g>
			<g class="mouth" data-oj-mouth="rest">{@html v.mouthRest}</g>
			<g class="grin" data-oj-mouth="grin">{@html v.grin}</g>
		</g>
		{@html v.front}
	</g>
	<g class="think-dots" aria-hidden="true">
		{#each [88, 98, 108] as x, i (x)}
			{#if v.pixel}
				<rect
					class="dot d{i + 1}"
					x={x - 3}
					y={v.box[1] - 2}
					width="6"
					height="6"
					fill="currentColor"
					opacity="0.7"
				/>
			{:else}
				<circle
					class="dot d{i + 1}"
					cx={x}
					cy={v.box[1] + 2}
					r="3"
					fill="currentColor"
					opacity="0.7"
				/>
			{/if}
		{/each}
	</g>
</svg>

<style>
	.oj-glass {
		color: var(--fg);
		display: inline-block;
		flex: none;
		overflow: visible;
	}

	.px {
		shape-rendering: crispEdges;
	}

	.oj-glass .grin,
	.oj-glass .eye.shut,
	.oj-glass .think-dots {
		opacity: 0;
	}

	/* The rest smile is always on; the smile state swaps it for the open grin. */
	.oj-glass.smile .grin {
		opacity: 1;
	}

	.oj-glass.smile .mouth {
		opacity: 0;
	}

	/* Thinking: OJ looks up toward the dots (a move, never a resize). */
	.oj-glass.think .eyes {
		transform: translate(4px, -4px);
	}

	.oj-glass.think .think-dots {
		opacity: 1;
	}

	.oj-glass .body {
		transform-box: view-box;
		transform-origin: 60px 150px;
	}

	.oj-glass .juice,
	.oj-glass .face.swim {
		transform-box: view-box;
		transform-origin: 60px var(--sy);
	}

	.oj-glass.idle .body {
		animation: oj-bob 3s ease-in-out infinite;
	}

	.oj-glass.px.idle .body {
		animation: oj-bob-px 3s steps(1) infinite;
	}

	/* Blink: the open eyes hide and the closed-eye drawings show for one beat. */
	.oj-glass.idle .eye.open {
		animation: oj-blink 4.8s steps(1) infinite;
	}

	.oj-glass.idle .eye.shut {
		animation: oj-blink-shut 4.8s steps(1) infinite;
	}

	.oj-glass.gesture-smile .grin {
		animation: oj-smile 1.2s ease forwards;
	}

	.oj-glass.gesture-smile .mouth {
		animation: oj-smile-rest 1.2s ease forwards;
	}

	/* Slosh (mood, idle gesture or a physical move): one damped spring, then rest. The pixel
	   glass draws its surface from OjGlassClient's precomputed frames (OJ-16466), not CSS. */
	.oj-glass.smooth.slosh .juice,
	.oj-glass.smooth.gesture-slosh .juice,
	.oj-glass.smooth.sloshing .juice,
	.oj-glass.smooth.slosh .face.swim,
	.oj-glass.smooth.gesture-slosh .face.swim,
	.oj-glass.smooth.sloshing .face.swim {
		animation: oj-spring-tilt 1.2s linear both;
	}

	.oj-glass.think .dot.d1 {
		animation: oj-think 1.2s ease-in-out infinite;
	}

	.oj-glass.think .dot.d2 {
		animation: oj-think 1.2s ease-in-out 0.2s infinite;
	}

	.oj-glass.think .dot.d3 {
		animation: oj-think 1.2s ease-in-out 0.4s infinite;
	}

	.oj-glass .bubble {
		transform-box: fill-box;
		opacity: 0;
		animation: oj-rise 2.6s linear infinite;
	}

	.oj-glass.px .bubble {
		animation-timing-function: steps(6);
	}

	/* OJ-16466: the surface frames. The resting path hides while the in-between frames play, each
	   shown for exactly one step; if animation is off (still, Reduce Motion) the frames stay
	   hidden and the resting path stays drawn, so the juice is never lost. */
	.oj-glass .frame {
		opacity: 0;
		animation: oj-frame 50ms step-end;
	}

	.oj-glass.surface-moving .rest {
		animation: oj-rest-hide 1.2s step-end both;
	}

	/* OJ-16466: fizz rises slowly through the juice at rest, transform and opacity only. */
	.oj-glass .speck {
		transform-box: fill-box;
		opacity: 0;
		animation: oj-fizz 3.6s steps(9) infinite;
	}

	.oj-glass.still,
	.oj-glass.still :global(*) {
		animation: none !important;
	}

	@keyframes oj-bob {
		0%,
		100% {
			transform: translateY(0);
		}
		50% {
			transform: translateY(-3px);
		}
	}

	@keyframes oj-bob-px {
		0%,
		49% {
			transform: translateY(0);
		}
		50%,
		100% {
			transform: translateY(-4px);
		}
	}

	@keyframes oj-blink {
		0%,
		93%,
		97%,
		100% {
			opacity: 1;
		}
		94% {
			opacity: 0;
		}
	}

	@keyframes oj-blink-shut {
		0%,
		93%,
		97%,
		100% {
			opacity: 0;
		}
		94% {
			opacity: 1;
		}
	}

	@keyframes oj-smile {
		0% {
			opacity: 0;
		}
		20%,
		80% {
			opacity: 1;
		}
		100% {
			opacity: 0;
		}
	}

	@keyframes oj-smile-rest {
		0% {
			opacity: 1;
		}
		20%,
		80% {
			opacity: 0;
		}
		100% {
			opacity: 1;
		}
	}

	@keyframes oj-think {
		0%,
		100% {
			opacity: 0.2;
		}
		50% {
			opacity: 1;
		}
	}

	@keyframes oj-rise {
		0% {
			transform: translateY(0);
			opacity: 0;
		}
		15% {
			opacity: 0.9;
		}
		80% {
			opacity: 0.9;
		}
		100% {
			transform: translateY(-40px);
			opacity: 0;
		}
	}

	@keyframes oj-frame {
		0%,
		100% {
			opacity: 1;
		}
	}

	@keyframes oj-rest-hide {
		0% {
			opacity: 1;
		}
		4.17% {
			opacity: 0;
		}
		95.83%,
		100% {
			opacity: 1;
		}
	}

	@keyframes oj-fizz {
		0% {
			transform: translateY(0);
			opacity: 0;
		}
		20%,
		70% {
			opacity: 0.85;
		}
		100% {
			transform: translateY(var(--rise));
			opacity: 0;
		}
	}

	/* Written out from ojSloshFrames() in oj-slosh.ts; oj-glass-r.test.mjs fails if they drift. */
	@keyframes oj-spring-tilt {
		0% {
			transform: rotate(calc(var(--dir) * 0deg));
		}
		4.17% {
			transform: rotate(calc(var(--dir) * 9deg));
		}
		8.33% {
			transform: rotate(calc(var(--dir) * 12deg));
		}
		12.5% {
			transform: rotate(calc(var(--dir) * 8deg));
		}
		16.67% {
			transform: rotate(calc(var(--dir) * 0deg));
		}
		20.83% {
			transform: rotate(calc(var(--dir) * -6deg));
		}
		25% {
			transform: rotate(calc(var(--dir) * -8deg));
		}
		29.17% {
			transform: rotate(calc(var(--dir) * -5deg));
		}
		33.33% {
			transform: rotate(calc(var(--dir) * 0deg));
		}
		37.5% {
			transform: rotate(calc(var(--dir) * 4deg));
		}
		41.67% {
			transform: rotate(calc(var(--dir) * 5deg));
		}
		45.83% {
			transform: rotate(calc(var(--dir) * 3deg));
		}
		50% {
			transform: rotate(calc(var(--dir) * 0deg));
		}
		54.17% {
			transform: rotate(calc(var(--dir) * -3deg));
		}
		58.33% {
			transform: rotate(calc(var(--dir) * -3deg));
		}
		62.5% {
			transform: rotate(calc(var(--dir) * -2deg));
		}
		66.67% {
			transform: rotate(calc(var(--dir) * 0deg));
		}
		70.83% {
			transform: rotate(calc(var(--dir) * 2deg));
		}
		75% {
			transform: rotate(calc(var(--dir) * 2deg));
		}
		79.17% {
			transform: rotate(calc(var(--dir) * 1deg));
		}
		83.33% {
			transform: rotate(calc(var(--dir) * 0deg));
		}
		87.5% {
			transform: rotate(calc(var(--dir) * -1deg));
		}
		91.67% {
			transform: rotate(calc(var(--dir) * -1deg));
		}
		95.83% {
			transform: rotate(calc(var(--dir) * -1deg));
		}
		100% {
			transform: rotate(calc(var(--dir) * 0deg));
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.oj-glass,
		.oj-glass :global(*) {
			animation: none !important;
		}
	}
</style>
