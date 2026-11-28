/**
 * Synthesized USB library wire input for USBPLAY-13 browser coverage.
 *
 * It is intentionally not a captured response from a real stick: the paths,
 * ids and volume identity are fictitious and stay inside the test boundary.
 */

export const USB_BROKEN_VOLUME_UUID = 'BBBBBBBB-0000-4000-8000-00000000000B';
export const USB_BROKEN_VOLUME_ID = `vol:${USB_BROKEN_VOLUME_UUID}`;
export const USB_BROKEN_MISSING_ID = `usb-${USB_BROKEN_VOLUME_UUID}-1`;
export const USB_BROKEN_PLAYED_ID = `usb-${USB_BROKEN_VOLUME_UUID}-2`;
export const USB_BROKEN_UNPLAYED_ID = `usb-${USB_BROKEN_VOLUME_UUID}-3`;

type UsbTrack = {
	id: string;
	pdb_id: number;
	title: string;
	artist: string | null;
	album: string | null;
	genre: string | null;
	key: string | null;
	bpm: number | null;
	duration_s: number | null;
	rating: number;
	play_count: number;
	file_path: string;
	file_present: boolean;
	has_analysis: boolean;
	has_artwork: boolean;
	date_added: string | null;
};

type UsbLibrary = {
	volume_id: string;
	volume_uuid: string;
	name: string;
	mount_path: string;
	tracks: UsbTrack[];
	playlists: Array<{
		id: string;
		pdb_id: number;
		name: string;
		parent_id: string | null;
		is_folder: boolean;
		sort_order: number;
		track_ids: string[];
	}>;
	history: Array<{ id: string; name: string; track_ids: string[] }>;
	counts: {
		tracks: number;
		playlists: number;
		playlist_entries: number;
		history_playlists: number;
	};
	read_ms: number;
	has_pdb: boolean;
	has_onelibrary: boolean;
	browse_source: 'export.pdb';
};

function track(
	pdbId: number,
	id: string,
	title: string,
	playCount: number,
	filePresent: boolean
): UsbTrack {
	return {
		id,
		pdb_id: pdbId,
		title,
		artist: 'USBPLAY-13 Fixture Artist',
		album: 'USBPLAY-13 Fixture Album',
		genre: 'Techno',
		key: '1A',
		bpm: 124,
		duration_s: 200,
		rating: 0,
		play_count: playCount,
		file_path: `/Contents/usbplay-13/${pdbId}.mp3`,
		file_present: filePresent,
		has_analysis: true,
		has_artwork: false,
		date_added: null
	};
}

export const USB_BROKEN_LIBRARY: UsbLibrary = {
	volume_id: USB_BROKEN_VOLUME_ID,
	volume_uuid: USB_BROKEN_VOLUME_UUID,
	name: 'USBPLAY-13 STICK',
	mount_path: '/Volumes/USBPLAY-13-STICK',
	tracks: [
		track(1, USB_BROKEN_MISSING_ID, 'Missing Audio', 0, false),
		track(2, USB_BROKEN_PLAYED_ID, 'Played Export', 7, true),
		track(3, USB_BROKEN_UNPLAYED_ID, 'Unplayed Control', 0, true)
	],
	playlists: [
		{
			id: 'pl-usbplay-13',
			pdb_id: 13,
			name: 'USBPLAY-13 Warmup',
			parent_id: null,
			is_folder: false,
			sort_order: 1,
			track_ids: [USB_BROKEN_MISSING_ID, USB_BROKEN_PLAYED_ID, USB_BROKEN_UNPLAYED_ID]
		}
	],
	history: [
		{
			id: 'hist-usbplay-13',
			name: 'USBPLAY-13 History',
			track_ids: [USB_BROKEN_PLAYED_ID]
		}
	],
	counts: {
		tracks: 3,
		playlists: 1,
		playlist_entries: 3,
		history_playlists: 1
	},
	read_ms: 1.2,
	has_pdb: true,
	has_onelibrary: false,
	browse_source: 'export.pdb'
};

export const USB_BROKEN_VOLUMES_LIST = {
	volumes: [
		{
			id: USB_BROKEN_VOLUME_ID,
			name: 'USBPLAY-13 STICK',
			mount_path: '/Volumes/USBPLAY-13-STICK',
			kind: 'rekordbox',
			present: true,
			simulated: true,
			is_music: true,
			role: 'usb_stick',
			protocol: 'USB',
			hide_reason: null,
			access: 'ok',
			vendor_name: null,
			vendor_source: null,
			has_pdb: true,
			has_onelibrary: false
		}
	],
	scanned_at: 1,
	watching: true
};
