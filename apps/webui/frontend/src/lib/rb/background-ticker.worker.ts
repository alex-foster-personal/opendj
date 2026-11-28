/**
 * B2BROOM-05: the ticking half of `background-ticker.ts`. Told a period, it posts 'tick' that
 * often; a hidden tab does not slow a worker's timer the way it slows the page's own.
 */
let timer: ReturnType<typeof setInterval> | null = null;
self.onmessage = (event: MessageEvent<{ ms: number }>) => {
	if (timer !== null) clearInterval(timer);
	timer = event.data.ms > 0 ? setInterval(() => self.postMessage('tick'), event.data.ms) : null;
};
