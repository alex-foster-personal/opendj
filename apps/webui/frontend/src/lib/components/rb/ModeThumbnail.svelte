<script lang="ts">
	// The app-mode picture, shared by the start menu, TopBar, LibraryTopBar and
	// the Player bar's AppModePicker (MODES-SAT5, the maintainer, Sat 5 Dec 2026: direction
	// A, "Floorplan"). Each is a hairline plan of the screen the mode opens, with
	// one orange element. Practice is Gig's plan read as a rehearsal: outline-only
	// strips and decks, and orange headphones where Gig's playhead is.
	// Colours come from --mt-skin-* (dark defaults below; the Light skin sets
	// them; the always-dark start menu sets them back).
	import { modeIconClass, type AppModeIconId } from '$lib/rb/app-mode-icons';

	type ThumbnailSize = 'wide' | 'compact' | 'square';

	let { iconId, size = 'compact' }: { iconId: AppModeIconId; size?: ThumbnailSize } = $props();

	/** wide: start menu card (about 179 x 36); compact: mode menu column (52 x 36); square: 32 x 32. */
	const VIEW_BOX: Readonly<Record<ThumbnailSize, string>> = {
		wide: '0 0 180 36',
		compact: '0 0 52 36',
		square: '6 0 40 36'
	};
	const wide = $derived(size === 'wide');
</script>

<span class={`mode-thumbnail ${modeIconClass(iconId)} ${size}`} aria-hidden="true">
	<svg viewBox={VIEW_BOX[size]} preserveAspectRatio="xMidYMid meet" focusable="false">
		<rect x="-200" y="-200" width="600" height="600" style="fill:var(--mt-gnd)" />
		{#if wide}
			{#if iconId === 'practice'}
				<rect
					x="4.5"
					y="3.5"
					width="171"
					height="6"
					style="fill:none;stroke:var(--mt-soft);stroke-width:0.8;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.6"
				/>
				<rect
					x="4.5"
					y="10"
					width="171"
					height="6"
					style="fill:none;stroke:var(--mt-soft);stroke-width:0.8;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.6"
				/>
				<path
					d="M6 4.79h1v3.41h-1zM8 4.53h1v3.95h-1zM10 5.52h1v1.96h-1zM12 5.58h1v1.83h-1zM14 4.61h1v3.78h-1zM16 4.99h1v3.01h-1zM18 5.34h1v2.32h-1zM20 5.53h1v1.93h-1zM22 4.74h1v3.52h-1zM24 5.25h1v2.5h-1zM26 4.61h1v3.78h-1zM28 5.13h1v2.74h-1zM30 5.61h1v1.78h-1zM32 4.33h1v4.34h-1zM34 4.87h1v3.27h-1zM36 5.04h1v2.92h-1zM38 5.04h1v2.92h-1zM40 5.3h1v2.39h-1zM42 4.55h1v3.9h-1zM44 4.88h1v3.24h-1zM46 5.39h1v2.22h-1zM48 4.51h1v3.97h-1zM50 5.25h1v2.5h-1zM52 4.69h1v3.63h-1zM54 5.31h1v2.39h-1zM56 5.72h1v1.56h-1zM58 4.94h1v3.13h-1zM60 4.34h1v4.31h-1zM62 5.68h1v1.63h-1zM64 4.85h1v3.3h-1zM66 5.4h1v2.21h-1zM68 4.68h1v3.64h-1zM70 5.19h1v2.62h-1zM72 4.91h1v3.17h-1zM74 5.32h1v2.36h-1zM76 5.03h1v2.95h-1zM78 5.54h1v1.91h-1zM80 5.29h1v2.42h-1zM82 5.41h1v2.18h-1zM84 5.36h1v2.28h-1zM86 5.08h1v2.83h-1zM88 5.46h1v2.09h-1zM90 5.05h1v2.89h-1zM92 5.36h1v2.28h-1zM94 4.81h1v3.39h-1zM96 5.36h1v2.28h-1zM98 5.14h1v2.71h-1zM100 5.3h1v2.39h-1zM102 5.06h1v2.88h-1zM104 4.68h1v3.63h-1zM106 4.97h1v3.06h-1zM108 5.22h1v2.56h-1zM110 5.07h1v2.85h-1zM112 4.71h1v3.59h-1zM114 5.36h1v2.28h-1zM116 4.7h1v3.6h-1zM118 5.3h1v2.4h-1zM120 4.79h1v3.42h-1zM122 5.2h1v2.61h-1zM124 5.6h1v1.8h-1zM126 5.08h1v2.83h-1zM128 4.65h1v3.69h-1zM130 5.71h1v1.58h-1zM132 5.58h1v1.85h-1zM134 4.39h1v4.21h-1zM136 4.38h1v4.24h-1zM138 5.63h1v1.74h-1zM140 5.48h1v2.03h-1zM142 5.33h1v2.34h-1zM144 4.33h1v4.34h-1zM146 5.68h1v1.63h-1zM148 5.49h1v2.02h-1zM150 5.69h1v1.61h-1zM152 4.6h1v3.81h-1zM154 5.13h1v2.75h-1zM156 5.37h1v2.27h-1zM158 4.78h1v3.44h-1zM160 4.79h1v3.42h-1zM162 4.41h1v4.19h-1zM164 5.22h1v2.56h-1zM166 5.41h1v2.18h-1zM168 4.43h1v4.13h-1zM170 4.66h1v3.68h-1zM172 5.38h1v2.25h-1zM174 5.51h1v1.98h-1z"
					style="fill:var(--mt-soft);fill-opacity:0.45"
				/>
				<path
					d="M6 11.01h1v3.99h-1zM8 12.19h1v1.61h-1zM10 11.88h1v2.23h-1zM12 11.16h1v3.68h-1zM14 11.08h1v3.83h-1zM16 11.38h1v3.24h-1zM18 11.97h1v2.07h-1zM20 12.22h1v1.56h-1zM22 10.91h1v4.19h-1zM24 11.69h1v2.61h-1zM26 12.17h1v1.66h-1zM28 11.7h1v2.6h-1zM30 11.69h1v2.61h-1zM32 10.88h1v4.23h-1zM34 12.16h1v1.68h-1zM36 12.21h1v1.58h-1zM38 11.66h1v2.68h-1zM40 11.22h1v3.55h-1zM42 11.8h1v2.41h-1zM44 11.59h1v2.81h-1zM46 11.09h1v3.81h-1zM48 11.43h1v3.14h-1zM50 11.15h1v3.7h-1zM52 11.86h1v2.28h-1zM54 11.9h1v2.2h-1zM56 11.16h1v3.67h-1zM58 10.95h1v4.1h-1zM60 11.93h1v2.14h-1zM62 12.18h1v1.64h-1zM64 11.38h1v3.24h-1zM66 11.46h1v3.08h-1zM68 12.01h1v1.97h-1zM70 12.09h1v1.82h-1zM72 11.73h1v2.53h-1zM74 11.01h1v3.98h-1zM76 11.2h1v3.59h-1zM78 12.11h1v1.79h-1zM80 11.8h1v2.4h-1zM82 11.17h1v3.66h-1zM84 11.91h1v2.19h-1zM86 12.14h1v1.71h-1zM88 12.21h1v1.59h-1zM90 11.46h1v3.07h-1zM92 11.1h1v3.8h-1zM94 12.08h1v1.84h-1zM96 12.02h1v1.97h-1zM98 11.36h1v3.28h-1zM100 11.07h1v3.86h-1zM102 11.81h1v2.38h-1zM104 12.08h1v1.85h-1zM106 11.51h1v2.98h-1zM108 11.6h1v2.79h-1zM110 11.77h1v2.47h-1zM112 11.97h1v2.07h-1zM114 11h1v4.01h-1zM116 11.25h1v3.5h-1zM118 11.47h1v3.07h-1zM120 12.16h1v1.69h-1zM122 11.86h1v2.28h-1zM124 12h1v2.01h-1zM126 12.08h1v1.84h-1zM128 11.45h1v3.09h-1zM130 11.48h1v3.04h-1zM132 11.93h1v2.15h-1zM134 11.25h1v3.5h-1zM136 11.74h1v2.52h-1zM138 11.93h1v2.14h-1zM140 11.76h1v2.47h-1zM142 11.93h1v2.15h-1zM144 12.16h1v1.68h-1zM146 12.05h1v1.91h-1zM148 11.3h1v3.39h-1zM150 10.8h1v4.4h-1zM152 12.14h1v1.72h-1zM154 11.67h1v2.67h-1zM156 11.89h1v2.23h-1zM158 11.75h1v2.5h-1zM160 11.35h1v3.3h-1zM162 12.03h1v1.93h-1zM164 12h1v2h-1zM166 11.13h1v3.75h-1zM168 11.01h1v3.99h-1zM170 11.98h1v2.05h-1zM172 12.02h1v1.97h-1zM174 11.53h1v2.94h-1z"
					style="fill:var(--mt-soft);fill-opacity:0.45"
				/>
				<line
					x1="90"
					y1="2"
					x2="90"
					y2="17.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.2;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="82.5" y="1.5" width="15" height="16" style="fill:var(--mt-gnd)" />
				<path
					d="M85 9.5v-2.5a5 5 0 0 1 10 0v2.5"
					style="fill:none;stroke:var(--mt-brand);stroke-width:1.63;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="83.5" y="8.25" width="3.25" height="5.5" rx="1" style="fill:var(--mt-brand)" />
				<rect x="93.25" y="8.25" width="3.25" height="5.5" rx="1" style="fill:var(--mt-brand)" />
				<circle
					cx="18"
					cy="26.5"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:2.2 1.8"
				/>
				<circle cx="18" cy="26.5" r="1.2" style="fill:var(--mt-soft)" />
				<circle
					cx="42"
					cy="26.5"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:2.2 1.8"
				/>
				<circle cx="42" cy="26.5" r="1.2" style="fill:var(--mt-soft)" />
				<circle
					cx="138"
					cy="26.5"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:2.2 1.8"
				/>
				<circle cx="138" cy="26.5" r="1.2" style="fill:var(--mt-soft)" />
				<circle
					cx="162"
					cy="26.5"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:2.2 1.8"
				/>
				<circle cx="162" cy="26.5" r="1.2" style="fill:var(--mt-soft)" />
				<rect
					x="70.5"
					y="19.5"
					width="39"
					height="14"
					rx="1.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<line
					x1="78"
					y1="22.5"
					x2="78"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="76" y="25" width="4" height="2" style="fill:var(--mt-ink);fill-opacity:0.9" />
				<line
					x1="86"
					y1="22.5"
					x2="86"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="84" y="23" width="4" height="2" style="fill:var(--mt-ink);fill-opacity:0.9" />
				<line
					x1="94"
					y1="22.5"
					x2="94"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="92" y="26" width="4" height="2" style="fill:var(--mt-ink);fill-opacity:0.9" />
				<line
					x1="102"
					y1="22.5"
					x2="102"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="100" y="24" width="4" height="2" style="fill:var(--mt-ink);fill-opacity:0.9" />
				<line
					x1="82"
					y1="31"
					x2="98"
					y2="31"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="88" y="29.6" width="4" height="2.8" style="fill:var(--mt-ink)" />
			{:else if iconId === 'gig'}
				<rect x="4.5" y="3.5" width="171" height="6" style="fill:var(--mt-line)" />
				<rect x="4.5" y="10" width="171" height="6" style="fill:var(--mt-line)" />
				<path
					d="M6 4.79h1v3.41h-1zM8 4.53h1v3.95h-1zM10 5.52h1v1.96h-1zM12 5.58h1v1.83h-1zM14 4.61h1v3.78h-1zM16 4.99h1v3.01h-1zM18 5.34h1v2.32h-1zM20 5.53h1v1.93h-1zM22 4.74h1v3.52h-1zM24 5.25h1v2.5h-1zM26 4.61h1v3.78h-1zM28 5.13h1v2.74h-1zM30 5.61h1v1.78h-1zM32 4.33h1v4.34h-1zM34 4.87h1v3.27h-1zM36 5.04h1v2.92h-1zM38 5.04h1v2.92h-1zM40 5.3h1v2.39h-1zM42 4.55h1v3.9h-1zM44 4.88h1v3.24h-1zM46 5.39h1v2.22h-1zM48 4.51h1v3.97h-1zM50 5.25h1v2.5h-1zM52 4.69h1v3.63h-1zM54 5.31h1v2.39h-1zM56 5.72h1v1.56h-1zM58 4.94h1v3.13h-1zM60 4.34h1v4.31h-1zM62 5.68h1v1.63h-1zM64 4.85h1v3.3h-1zM66 5.4h1v2.21h-1zM68 4.68h1v3.64h-1zM70 5.19h1v2.62h-1zM72 4.91h1v3.17h-1zM74 5.32h1v2.36h-1zM76 5.03h1v2.95h-1zM78 5.54h1v1.91h-1zM80 5.29h1v2.42h-1zM82 5.41h1v2.18h-1zM84 5.36h1v2.28h-1zM86 5.08h1v2.83h-1zM88 5.46h1v2.09h-1zM90 5.05h1v2.89h-1zM92 5.36h1v2.28h-1zM94 4.81h1v3.39h-1zM96 5.36h1v2.28h-1zM98 5.14h1v2.71h-1zM100 5.3h1v2.39h-1zM102 5.06h1v2.88h-1zM104 4.68h1v3.63h-1zM106 4.97h1v3.06h-1zM108 5.22h1v2.56h-1zM110 5.07h1v2.85h-1zM112 4.71h1v3.59h-1zM114 5.36h1v2.28h-1zM116 4.7h1v3.6h-1zM118 5.3h1v2.4h-1zM120 4.79h1v3.42h-1zM122 5.2h1v2.61h-1zM124 5.6h1v1.8h-1zM126 5.08h1v2.83h-1zM128 4.65h1v3.69h-1zM130 5.71h1v1.58h-1zM132 5.58h1v1.85h-1zM134 4.39h1v4.21h-1zM136 4.38h1v4.24h-1zM138 5.63h1v1.74h-1zM140 5.48h1v2.03h-1zM142 5.33h1v2.34h-1zM144 4.33h1v4.34h-1zM146 5.68h1v1.63h-1zM148 5.49h1v2.02h-1zM150 5.69h1v1.61h-1zM152 4.6h1v3.81h-1zM154 5.13h1v2.75h-1zM156 5.37h1v2.27h-1zM158 4.78h1v3.44h-1zM160 4.79h1v3.42h-1zM162 4.41h1v4.19h-1zM164 5.22h1v2.56h-1zM166 5.41h1v2.18h-1zM168 4.43h1v4.13h-1zM170 4.66h1v3.68h-1zM172 5.38h1v2.25h-1zM174 5.51h1v1.98h-1z"
					style="fill:var(--mt-soft);fill-opacity:0.9"
				/>
				<path
					d="M6 11.01h1v3.99h-1zM8 12.19h1v1.61h-1zM10 11.88h1v2.23h-1zM12 11.16h1v3.68h-1zM14 11.08h1v3.83h-1zM16 11.38h1v3.24h-1zM18 11.97h1v2.07h-1zM20 12.22h1v1.56h-1zM22 10.91h1v4.19h-1zM24 11.69h1v2.61h-1zM26 12.17h1v1.66h-1zM28 11.7h1v2.6h-1zM30 11.69h1v2.61h-1zM32 10.88h1v4.23h-1zM34 12.16h1v1.68h-1zM36 12.21h1v1.58h-1zM38 11.66h1v2.68h-1zM40 11.22h1v3.55h-1zM42 11.8h1v2.41h-1zM44 11.59h1v2.81h-1zM46 11.09h1v3.81h-1zM48 11.43h1v3.14h-1zM50 11.15h1v3.7h-1zM52 11.86h1v2.28h-1zM54 11.9h1v2.2h-1zM56 11.16h1v3.67h-1zM58 10.95h1v4.1h-1zM60 11.93h1v2.14h-1zM62 12.18h1v1.64h-1zM64 11.38h1v3.24h-1zM66 11.46h1v3.08h-1zM68 12.01h1v1.97h-1zM70 12.09h1v1.82h-1zM72 11.73h1v2.53h-1zM74 11.01h1v3.98h-1zM76 11.2h1v3.59h-1zM78 12.11h1v1.79h-1zM80 11.8h1v2.4h-1zM82 11.17h1v3.66h-1zM84 11.91h1v2.19h-1zM86 12.14h1v1.71h-1zM88 12.21h1v1.59h-1zM90 11.46h1v3.07h-1zM92 11.1h1v3.8h-1zM94 12.08h1v1.84h-1zM96 12.02h1v1.97h-1zM98 11.36h1v3.28h-1zM100 11.07h1v3.86h-1zM102 11.81h1v2.38h-1zM104 12.08h1v1.85h-1zM106 11.51h1v2.98h-1zM108 11.6h1v2.79h-1zM110 11.77h1v2.47h-1zM112 11.97h1v2.07h-1zM114 11h1v4.01h-1zM116 11.25h1v3.5h-1zM118 11.47h1v3.07h-1zM120 12.16h1v1.69h-1zM122 11.86h1v2.28h-1zM124 12h1v2.01h-1zM126 12.08h1v1.84h-1zM128 11.45h1v3.09h-1zM130 11.48h1v3.04h-1zM132 11.93h1v2.15h-1zM134 11.25h1v3.5h-1zM136 11.74h1v2.52h-1zM138 11.93h1v2.14h-1zM140 11.76h1v2.47h-1zM142 11.93h1v2.15h-1zM144 12.16h1v1.68h-1zM146 12.05h1v1.91h-1zM148 11.3h1v3.39h-1zM150 10.8h1v4.4h-1zM152 12.14h1v1.72h-1zM154 11.67h1v2.67h-1zM156 11.89h1v2.23h-1zM158 11.75h1v2.5h-1zM160 11.35h1v3.3h-1zM162 12.03h1v1.93h-1zM164 12h1v2h-1zM166 11.13h1v3.75h-1zM168 11.01h1v3.99h-1zM170 11.98h1v2.05h-1zM172 12.02h1v1.97h-1zM174 11.53h1v2.94h-1z"
					style="fill:var(--mt-soft);fill-opacity:0.9"
				/>
				<line
					x1="90"
					y1="2"
					x2="90"
					y2="17.5"
					style="fill:none;stroke:var(--mt-brand);stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle
					cx="18"
					cy="26.5"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="18" cy="26.5" r="1.2" style="fill:var(--mt-soft)" />
				<circle
					cx="42"
					cy="26.5"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="42" cy="26.5" r="1.2" style="fill:var(--mt-soft)" />
				<circle
					cx="138"
					cy="26.5"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="138" cy="26.5" r="1.2" style="fill:var(--mt-soft)" />
				<circle
					cx="162"
					cy="26.5"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="162" cy="26.5" r="1.2" style="fill:var(--mt-soft)" />
				<rect
					x="70.5"
					y="19.5"
					width="39"
					height="14"
					rx="1.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<line
					x1="78"
					y1="22.5"
					x2="78"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="76" y="25" width="4" height="2" style="fill:var(--mt-ink);fill-opacity:0.9" />
				<line
					x1="86"
					y1="22.5"
					x2="86"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="84" y="23" width="4" height="2" style="fill:var(--mt-ink);fill-opacity:0.9" />
				<line
					x1="94"
					y1="22.5"
					x2="94"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="92" y="26" width="4" height="2" style="fill:var(--mt-ink);fill-opacity:0.9" />
				<line
					x1="102"
					y1="22.5"
					x2="102"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="100" y="24" width="4" height="2" style="fill:var(--mt-ink);fill-opacity:0.9" />
				<line
					x1="82"
					y1="31"
					x2="98"
					y2="31"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="88" y="29.6" width="4" height="2.8" style="fill:var(--mt-ink)" />
			{:else if iconId === 'library'}
				<line
					x1="8"
					y1="8"
					x2="30"
					y2="8"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="8"
					y1="13"
					x2="34"
					y2="13"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="12"
					y1="18"
					x2="32"
					y2="18"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="12"
					y1="23"
					x2="28"
					y2="23"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="8"
					y1="28"
					x2="32"
					y2="28"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="42.5"
					y1="4"
					x2="42.5"
					y2="32"
					style="fill:none;stroke:var(--mt-line);stroke-width:1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<line
					x1="48"
					y1="7"
					x2="172"
					y2="7"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.2;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.5"
				/>
				<rect
					x="49"
					y="10.9"
					width="3.4"
					height="3.4"
					rx="0.6"
					style="fill:var(--mt-soft);fill-opacity:0.6"
				/>
				<line
					x1="56"
					y1="12.6"
					x2="108"
					y2="12.6"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round"
				/>
				<line
					x1="130"
					y1="12.6"
					x2="146"
					y2="12.6"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<line
					x1="156"
					y1="12.6"
					x2="168"
					y2="12.6"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<rect
					x="46"
					y="14.9"
					width="128"
					height="4.4"
					rx="1"
					style="fill:var(--mt-brand);fill-opacity:0.22"
				/>
				<rect x="46" y="14.9" width="1.6" height="4.4" style="fill:var(--mt-brand)" />
				<rect x="49" y="15.7" width="3.4" height="3.4" rx="0.6" style="fill:var(--mt-brand)" />
				<line
					x1="56"
					y1="17.4"
					x2="100"
					y2="17.4"
					style="fill:none;stroke:var(--mt-ink);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round"
				/>
				<line
					x1="130"
					y1="17.4"
					x2="146"
					y2="17.4"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<line
					x1="156"
					y1="17.4"
					x2="168"
					y2="17.4"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<rect
					x="49"
					y="20.5"
					width="3.4"
					height="3.4"
					rx="0.6"
					style="fill:var(--mt-soft);fill-opacity:0.6"
				/>
				<line
					x1="56"
					y1="22.2"
					x2="116"
					y2="22.2"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round"
				/>
				<line
					x1="130"
					y1="22.2"
					x2="146"
					y2="22.2"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<line
					x1="156"
					y1="22.2"
					x2="168"
					y2="22.2"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<rect
					x="49"
					y="25.3"
					width="3.4"
					height="3.4"
					rx="0.6"
					style="fill:var(--mt-soft);fill-opacity:0.6"
				/>
				<line
					x1="56"
					y1="27"
					x2="94"
					y2="27"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round"
				/>
				<line
					x1="130"
					y1="27"
					x2="146"
					y2="27"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<line
					x1="156"
					y1="27"
					x2="168"
					y2="27"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<rect
					x="49"
					y="30.1"
					width="3.4"
					height="3.4"
					rx="0.6"
					style="fill:var(--mt-soft);fill-opacity:0.6"
				/>
				<line
					x1="56"
					y1="31.8"
					x2="104"
					y2="31.8"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round"
				/>
				<line
					x1="130"
					y1="31.8"
					x2="146"
					y2="31.8"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
				<line
					x1="156"
					y1="31.8"
					x2="168"
					y2="31.8"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.7"
				/>
			{:else if iconId === 'trackify'}
				<rect x="8" y="4" width="28" height="28" rx="2" style="fill:var(--mt-line)" />
				<circle
					cx="22"
					cy="18"
					r="9"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.8"
				/>
				<circle cx="22" cy="18" r="2" style="fill:var(--mt-soft)" />
				<rect x="44" y="9" width="62" height="3" rx="1.5" style="fill:var(--mt-ink)" />
				<rect
					x="44"
					y="15"
					width="40"
					height="2.4"
					rx="1.2"
					style="fill:var(--mt-soft);fill-opacity:0.8"
				/>
				<line
					x1="44"
					y1="27"
					x2="172"
					y2="27"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.6"
				/>
				<line
					x1="44"
					y1="27"
					x2="112"
					y2="27"
					style="fill:none;stroke:var(--mt-brand);stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="112" cy="27" r="2.4" style="fill:var(--mt-brand)" />
				<path
					d="M148 7l0 8M150 11l5 -4v8z"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<path d="M159.5 6.5l7 4.5 -7 4.5z" style="fill:var(--mt-ink)" />
				<path
					d="M176 7l0 8M174 11l-5 -4v8z"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1;stroke-linecap:round;stroke-linejoin:round"
				/>
			{/if}
		{:else}
			{#if iconId === 'practice'}
				<rect
					x="6"
					y="4"
					width="40"
					height="8"
					style="fill:none;stroke:var(--mt-soft);stroke-width:0.8;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.6"
				/>
				<path
					d="M7 5.82h1v4.36h-1zM9 5.77h1v4.45h-1zM11 7.02h1v1.97h-1zM13 6.9h1v2.21h-1zM15 5.54h1v4.91h-1zM17 6.26h1v3.48h-1zM19 6.91h1v2.19h-1zM21 6.95h1v2.1h-1zM23 5.65h1v4.7h-1zM25 6.49h1v3.01h-1zM27 6h1v4.01h-1zM29 6.75h1v2.51h-1zM31 6.63h1v2.73h-1zM33 5.4h1v5.2h-1zM35 6.24h1v3.51h-1zM37 6.63h1v2.75h-1zM39 5.93h1v4.14h-1zM41 6.43h1v3.14h-1zM43 5.81h1v4.39h-1zM45 6.41h1v3.18h-1z"
					style="fill:var(--mt-soft);fill-opacity:0.45"
				/>
				<rect x="20.5" y="1" width="11" height="13" style="fill:var(--mt-gnd)" />
				<path
					d="M22 7.5v-2a4 4 0 0 1 8 0v2"
					style="fill:none;stroke:var(--mt-brand);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="20.8" y="6.5" width="2.6" height="4.4" rx="0.8" style="fill:var(--mt-brand)" />
				<rect x="28.6" y="6.5" width="2.6" height="4.4" rx="0.8" style="fill:var(--mt-brand)" />
				<circle
					cx="13"
					cy="25"
					r="7"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:2.2 1.8"
				/>
				<circle cx="13" cy="25" r="1.4" style="fill:var(--mt-soft)" />
				<circle
					cx="39"
					cy="25"
					r="7"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:2.2 1.8"
				/>
				<circle cx="39" cy="25" r="1.4" style="fill:var(--mt-soft)" />
				<line
					x1="23.5"
					y1="19"
					x2="23.5"
					y2="30"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.2;stroke-linecap:round;stroke-linejoin:round"
				/>
				<line
					x1="28.5"
					y1="19"
					x2="28.5"
					y2="30"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.2;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="21.5" y="22" width="4" height="2.4" style="fill:var(--mt-ink)" />
				<rect x="26.5" y="25" width="4" height="2.4" style="fill:var(--mt-ink)" />
			{:else if iconId === 'gig'}
				<rect x="6" y="4" width="40" height="8" style="fill:var(--mt-line)" />
				<path
					d="M7 5.82h1v4.36h-1zM9 5.77h1v4.45h-1zM11 7.02h1v1.97h-1zM13 6.9h1v2.21h-1zM15 5.54h1v4.91h-1zM17 6.26h1v3.48h-1zM19 6.91h1v2.19h-1zM21 6.95h1v2.1h-1zM23 5.65h1v4.7h-1zM25 6.49h1v3.01h-1zM27 6h1v4.01h-1zM29 6.75h1v2.51h-1zM31 6.63h1v2.73h-1zM33 5.4h1v5.2h-1zM35 6.24h1v3.51h-1zM37 6.63h1v2.75h-1zM39 5.93h1v4.14h-1zM41 6.43h1v3.14h-1zM43 5.81h1v4.39h-1zM45 6.41h1v3.18h-1z"
					style="fill:var(--mt-soft)"
				/>
				<line
					x1="26"
					y1="2.5"
					x2="26"
					y2="13.5"
					style="fill:none;stroke:var(--mt-brand);stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle
					cx="13"
					cy="25"
					r="7"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="13" cy="25" r="1.4" style="fill:var(--mt-soft)" />
				<circle
					cx="39"
					cy="25"
					r="7"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="39" cy="25" r="1.4" style="fill:var(--mt-soft)" />
				<line
					x1="23.5"
					y1="19"
					x2="23.5"
					y2="30"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.2;stroke-linecap:round;stroke-linejoin:round"
				/>
				<line
					x1="28.5"
					y1="19"
					x2="28.5"
					y2="30"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.2;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect x="21.5" y="22" width="4" height="2.4" style="fill:var(--mt-ink)" />
				<rect x="26.5" y="25" width="4" height="2.4" style="fill:var(--mt-ink)" />
			{:else if iconId === 'library'}
				<line
					x1="7"
					y1="7"
					x2="13"
					y2="7"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="7"
					y1="12"
					x2="11"
					y2="12"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="7"
					y1="17"
					x2="13"
					y2="17"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="7"
					y1="22"
					x2="10"
					y2="22"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.3;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.75"
				/>
				<line
					x1="16.5"
					y1="4"
					x2="16.5"
					y2="32"
					style="fill:none;stroke:var(--mt-line);stroke-width:1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect
					x="22"
					y="6"
					width="4"
					height="4"
					rx="0.6"
					style="fill:var(--mt-soft);fill-opacity:0.6"
				/>
				<line
					x1="29"
					y1="8"
					x2="45"
					y2="8"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect
					x="19"
					y="11.6"
					width="30"
					height="5.6"
					rx="1"
					style="fill:var(--mt-brand);fill-opacity:0.22"
				/>
				<rect x="19" y="11.6" width="1.6" height="5.6" style="fill:var(--mt-brand)" />
				<rect x="22" y="12.4" width="4" height="4" rx="0.6" style="fill:var(--mt-brand)" />
				<line
					x1="29"
					y1="14.4"
					x2="42"
					y2="14.4"
					style="fill:none;stroke:var(--mt-ink);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect
					x="22"
					y="18.8"
					width="4"
					height="4"
					rx="0.6"
					style="fill:var(--mt-soft);fill-opacity:0.6"
				/>
				<line
					x1="29"
					y1="20.8"
					x2="46"
					y2="20.8"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round"
				/>
				<rect
					x="22"
					y="25.2"
					width="4"
					height="4"
					rx="0.6"
					style="fill:var(--mt-soft);fill-opacity:0.6"
				/>
				<line
					x1="29"
					y1="27.2"
					x2="40"
					y2="27.2"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round"
				/>
			{:else if iconId === 'trackify'}
				<rect x="8" y="5" width="20" height="20" rx="2" style="fill:var(--mt-line)" />
				<circle
					cx="18"
					cy="15"
					r="6.5"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="18" cy="15" r="1.5" style="fill:var(--mt-soft)" />
				<path d="M34 9l9 6 -9 6z" style="fill:var(--mt-ink)" />
				<line
					x1="8"
					y1="31"
					x2="44"
					y2="31"
					style="fill:none;stroke:var(--mt-soft);stroke-width:1.4;stroke-linecap:round;stroke-linejoin:round;stroke-opacity:.6"
				/>
				<line
					x1="8"
					y1="31"
					x2="26"
					y2="31"
					style="fill:none;stroke:var(--mt-brand);stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round"
				/>
				<circle cx="26" cy="31" r="2.2" style="fill:var(--mt-brand)" />
			{/if}
		{/if}
	</svg>
</span>

<style>
	.mode-thumbnail {
		--mt-gnd: var(--mt-skin-gnd, #141920);
		--mt-line: var(--mt-skin-line, #2b313a);
		--mt-ink: var(--mt-skin-ink, #e9edf1);
		--mt-soft: var(--mt-skin-soft, #7d8590);
		--mt-brand: var(--mt-skin-brand, #d97757);
		display: block;
		height: 36px;
		overflow: hidden;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		background-color: var(--mt-gnd);
	}
	.mode-thumbnail.square {
		width: 32px;
		height: 32px;
	}
	.mode-thumbnail svg {
		display: block;
		width: 100%;
		height: 100%;
	}
	:global(html[data-skin='light']) {
		--mt-skin-gnd: #e4e4e4;
		--mt-skin-line: #c9c9c9;
		--mt-skin-ink: #222222;
		--mt-skin-soft: #7a7a7a;
		--mt-skin-brand: #c0603f;
	}
</style>
