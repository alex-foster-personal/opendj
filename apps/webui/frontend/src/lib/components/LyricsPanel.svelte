<!--
  Karaoke lyrics inspector (operational-plan option A).

  Answers one question at a glance: can I trust this track's lyrics? The QC
  banner carries the calibrated verdict and its evidence; the words are tinted
  by the INDEPENDENT ASR witness, never by the aligner's own confidence, which
  round 3a proved meaningless once an alignment path detaches.

  Playback drives the highlight from the daemon's Range-capable audio
  endpoint (GET /api/v1/tracks/{stable_id}/audio, apps/webui/server/routes/
  rb_assets.py). Where the audio file cannot be resolved (stale vendor paths
  are common in this library) the player is hidden and the reason is STATED,
  rather than leaving a dead transport on screen.
-->
<script lang="ts">
	import { untrack } from 'svelte';

	import { API_BASE } from '$lib/api';
	import { trackApiPath } from '$lib/rb/track-source';
	import {
		putLyricOverride,
		type KaraokeTrack,
		type LyricVerdictValue
	} from '$lib/api-karaoke';
	import { lyricsCache } from '$lib/lyrics/lyrics-cache.svelte';
	import { pushToast } from '$lib/stores.svelte';
	import LyricsPanelView, { verdictLabel } from './LyricsPanelView.svelte';

	interface Props {
		stableId: string;
	}
	let { stableId }: Props = $props();

	// Reads through the SHARED lyric cache (one fetch per track per session,
	// shared with the deck line and waveform lanes - the track page previously
	// fetched twice). Overrides write back through the cache so every consumer
	// updates at once.
	const entry = $derived(lyricsCache.entry(stableId));
	const data = $derived<KaraokeTrack | null>(
		entry !== null && entry.state === 'loaded' ? entry.track : null
	);
	const loaded = $derived(entry !== null && entry.state !== 'loading');
	const failure = $derived(entry !== null && entry.state === 'error' ? entry.error : null);

	/** Null until probed, so no player flashes before we know it can play. */
	let audioOk = $state<boolean | null>(null);
	/** Why the probe said no, verbatim. A dead player with no reason is the
	 *  failure mode this whole probe exists to avoid. */
	let audioReason = $state<string | null>(null);

	// Spec 4b: a stick id streams from /api/v1/usb/tracks/{id}/audio.
	const audioUrl = $derived(`${API_BASE}${trackApiPath(stableId, '/audio')}`);

	/** Kick the shared load and probe the audio. With preload="none" a 404
	 *  never fires an error event, so an unresolvable file would otherwise
	 *  leave a dead 0:00/0:00 transport on screen with no explanation - and
	 *  stale vendor paths make that the common case in this library. */
	async function _load(id: string, url: string): Promise<void> {
		void lyricsCache.load(id);
		audioOk = null;
		audioReason = null;
		try {
			const r = await fetch(url, { method: 'HEAD' });
			audioOk = r.ok;
			audioReason = r.ok ? null : `the daemon answered HTTP ${r.status} for this track's audio`;
		} catch (exc) {
			// NOT swallowed: the reason is rendered below. A HEAD that cannot
			// even reach the daemon is a different fact from a 404, and the
			// operator needs to be able to tell them apart.
			audioOk = false;
			audioReason = exc instanceof Error ? exc.message : String(exc);
		}
	}

	async function setOverride(v: LyricVerdictValue | null): Promise<void> {
		if (data === null) return;
		try {
			const updated = await putLyricOverride(stableId, v);
			lyricsCache.applyVerdict(stableId, updated);
			pushToast(v === null ? 'Override cleared' : `Marked ${verdictLabel(v)}`);
		} catch (exc) {
			pushToast(`Override failed: ${exc}`, 'error');
		}
	}

	$effect(() => {
		const id = stableId;
		const url = audioUrl;
		// untrack: _load reads the shared cache, so a tracked call would
		// re-enter this effect on every cache write and re-probe the audio
		// three times per track. The identity of the track is the only real
		// dependency.
		untrack(() => void _load(id, url));
	});
</script>

<LyricsPanelView
	{data}
	{loaded}
	{failure}
	{audioOk}
	{audioReason}
	{audioUrl}
	onAudioError={() => {
		audioOk = false;
		audioReason = 'the browser could not decode or stream this file';
	}}
	{setOverride}
/>
