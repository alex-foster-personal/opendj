import { expect, waitFor } from 'storybook/test';

/**
 * BrandLaunch UI contract (OPS-10 / OPS-33 amended Mon 16 Nov 2026).
 *
 * The launch screen is driven by $lib/launch/launch-state.svelte.ts; a story
 * pins it to the end frame of beat 3 (closed mark, "oDj" on it, "open Dj"
 * below, the glass) so a capture never catches a moving frame. The React twin
 * was retired with the once-per-install behaviour; this contract is the
 * Svelte original's only.
 */

type Ctx = { canvasElement: HTMLElement };

const overlay = (root: HTMLElement): HTMLElement | null =>
	root.ownerDocument.querySelector<HTMLElement>('[aria-label="Open DJ launch animation"]');

export const contracts = {
	/** The pinned end frame: closed two-shade mark, both words, the glass, no animation running. */
	Pinned: {
		args: { pinned: 'fill' as const },
		play: async ({ canvasElement }: Ctx) => {
			await waitFor(() => expect(overlay(canvasElement)).not.toBeNull());
			const el = overlay(canvasElement)!;
			await expect(el).toHaveClass('brand-launch--pinned');
			const dark = el.querySelector('[data-testid="brand-launch-half-dark"]');
			const light = el.querySelector('[data-testid="brand-launch-half-light"]');
			await expect(dark).toHaveAttribute('fill', '#9c4b34');
			await expect(light).toHaveAttribute('fill', '#D97757');
			await expect(el.querySelector('[data-testid="launch-word-mark"]')).toHaveTextContent('oDj');
			await expect(el.querySelector('[data-testid="launch-word-name"]')).toHaveTextContent(
				'open Dj'
			);
			await expect(el.querySelector('.launch-glass')).not.toBeNull();
			await expect((dark as SVGElement | null)?.getAnimations().length).toBe(0);
		}
	}
};
