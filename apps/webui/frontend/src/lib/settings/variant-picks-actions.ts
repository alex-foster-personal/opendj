/**
 * Developer-only export of the local variant pick log (issue #15402).
 */
import { uiPrefs } from '$lib/rb/prefs.svelte';
import { downloadVariantPicksExport, exportVariantPicks } from '$lib/rb/variant-picks';

export async function runVariantPicksExportAction(): Promise<string> {
	const doc = typeof document !== 'undefined' ? document : null;
	if (doc === null) throw new Error('variant picks export needs a browser document');
	const payload = exportVariantPicks(uiPrefs.variant_picks, uiPrefs.variants);
	downloadVariantPicksExport(doc, payload);
	const n = payload.picks.length;
	return `Downloaded variant-picks JSON (${n} ${n === 1 ? 'pick' : 'picks'}, dwell while playing included).`;
}
