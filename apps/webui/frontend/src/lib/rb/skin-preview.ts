/**
 * Skin preview: apply a skin on hover without persisting it, put the saved
 * skin back afterwards, and warm each skin once so a hover paints at once.
 * The right-click skin menu stays a thin view over this module.
 *
 * Requirements (mini-PRD):
 *   ? preview(skin): applies the skin's tokens, never touches prefs.
 *     [if] preview('light') changes what saved() returns [then ⛔️]
 *   ? restore(): re-applies saved().
 *   ? warmAll(): runs warm once per UI_SKIN_CHOICES entry across repeated calls;
 *     a rejected warm is swallowed and does not stop the others.
 *     [if] a second warmAll() calls warm again [then ⛔️]
 */

import { applyUiSkinDom, UI_SKIN_CHOICES, type UiSkin } from './ui-skin';

export type SkinPreviewDeps = {
	saved: () => UiSkin;
	apply?: (skin: UiSkin) => void;
	warm: (skin: UiSkin) => Promise<void>;
};

export type SkinPreview = {
	preview: (skin: UiSkin) => void;
	restore: () => void;
	warmAll: () => Promise<void>;
};

export function createSkinPreview({
	saved,
	apply = applyUiSkinDom,
	warm
}: SkinPreviewDeps): SkinPreview {
	const warmed = new Map<UiSkin, Promise<void>>();

	function warmOnce(skin: UiSkin): Promise<void> {
		let pending = warmed.get(skin);
		if (pending === undefined) {
			pending = Promise.resolve()
				.then(() => warm(skin))
				.catch(() => undefined);
			warmed.set(skin, pending);
		}
		return pending;
	}

	return {
		preview: (skin) => apply(skin),
		restore: () => apply(saved()),
		warmAll: async () => {
			await Promise.all(UI_SKIN_CHOICES.map(warmOnce));
		}
	};
}
