/**
 * The start menu's moving backdrop (MONTAGE-TUE17): a muted, looping montage of the app in
 * use, behind the four choices. The menu never waits for it.
 *
 * Rules, each pinned by tests/unit/start-menu-montage.test.mjs:
 * - the <video> is created only after the menu has painted, with preload="none";
 * - it stays transparent until `canplay`, then fades in to MONTAGE_OPACITY;
 * - it takes no pointer input and is hidden from assistive tech;
 * - on any error (or no playable source) the slot stays empty and one client log line is written;
 * - under reduced motion no video is created at all;
 * - it pauses while the window is hidden and is removed, decoder released, when the menu closes.
 *
 * The files are static assets served from /start-menu-montage/ (apps/webui/frontend/static,
 * git-ignored), never imported into a JS chunk and never committed: the montage shows the
 * owner's own library. A build without the files ships an empty slot, by design.
 */

export const MONTAGE_SOURCES = [
	{ src: '/start-menu-montage/montage.mp4', type: 'video/mp4' },
	{ src: '/start-menu-montage/montage.webm', type: 'video/webm' }
] as const;

/** Final opacity: the choices must stay readable over a busy frame. */
export const MONTAGE_OPACITY = 0.5;
export const MONTAGE_FADE_MS = 700;

type MontageVideo = Pick<
	HTMLVideoElement,
	| 'style'
	| 'muted'
	| 'loop'
	| 'playsInline'
	| 'preload'
	| 'src'
	| 'setAttribute'
	| 'removeAttribute'
	| 'canPlayType'
	| 'addEventListener'
	| 'removeEventListener'
	| 'play'
	| 'pause'
	| 'load'
	| 'remove'
>;

export interface MontageEnv {
	reducedMotion: () => boolean;
	/** Run once the menu has painted (and the main thread is idle); returns a cancel. */
	afterPaint: (run: () => void) => () => void;
	createVideo: () => MontageVideo;
	document: Pick<Document, 'hidden' | 'addEventListener' | 'removeEventListener'>;
	log: (message: string) => void;
}

/** Mount the montage into the slot; returns the cleanup the menu runs when it closes. */
export function mountStartMenuMontage(
	slot: Pick<HTMLElement, 'appendChild'>,
	env: MontageEnv
): () => void {
	if (env.reducedMotion()) return () => {};
	let video: MontageVideo | null = null;
	let failed = false;

	const onCanPlay = (): void => {
		if (video === null || failed) return;
		video.style.opacity = String(MONTAGE_OPACITY);
		void video.play().catch(() => {});
	};
	const onError = (): void => {
		if (failed || video === null) return;
		failed = true;
		video.style.opacity = '0';
		video.remove();
		env.log(
			`start menu montage: could not play ${video.src || 'any source'}; showing the still backdrop`
		);
	};
	const onVisibility = (): void => {
		if (video === null || failed) return;
		if (env.document.hidden) video.pause();
		else void video.play().catch(() => {});
	};

	const cancelPaint = env.afterPaint(() => {
		const created = env.createVideo();
		video = created;
		created.muted = true;
		created.loop = true;
		created.playsInline = true;
		created.preload = 'none';
		created.setAttribute('aria-hidden', 'true');
		Object.assign(created.style, {
			position: 'absolute',
			inset: '0',
			width: '100%',
			height: '100%',
			objectFit: 'cover',
			pointerEvents: 'none',
			opacity: '0',
			transition: `opacity ${MONTAGE_FADE_MS}ms ease-out`
		});
		created.addEventListener('canplay', onCanPlay);
		created.addEventListener('error', onError);
		env.document.addEventListener('visibilitychange', onVisibility);
		const source = MONTAGE_SOURCES.find((candidate) => created.canPlayType(candidate.type) !== '');
		if (source === undefined) {
			onError();
			return;
		}
		created.src = source.src;
		slot.appendChild(created as unknown as Node);
		void created.play().catch(() => {});
	});

	return () => {
		cancelPaint();
		env.document.removeEventListener('visibilitychange', onVisibility);
		if (video === null) return;
		video.removeEventListener('canplay', onCanPlay);
		video.removeEventListener('error', onError);
		video.pause();
		video.removeAttribute('src');
		video.load();
		video.remove();
		video = null;
	};
}
