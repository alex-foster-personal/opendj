/**
 * B2B LINK one-step join (the maintainer, Sat 10 Oct 2026): "two sections INVITE - with
 * pre-made invite code there with copy button. and JOIN with text input and
 * 'paste invite code here'". JOIN accepts the other laptop's code AND joins the
 * Link session; LEAVE leaves it. The panel and the agent hook
 * `window.musicDjToolsB2b` call these same functions, which reach the same
 * routes as `opendj b2b_pair` and the b2b_* MCP tools.
 */
import {
	acceptInvite,
	createInvite,
	getPairing,
	type B2bInvite,
	type B2bPairing
} from './b2b-pairing-api';
import { formatTypedCode, codeComplete } from './b2b-pairing-view';
import type { LinkPanelCommand } from './link-commands';
import { linkPanelUi } from './link-panel-ui.svelte';
import type { LinkPanelTab } from './link-tabs';

export type LinkSend = (command: LinkPanelCommand) => unknown;

/** The open invite code, minting one only when none is open (B2BPAIR-08: a code has no timer,
 * so it is new only after it was used, cancelled or burned). Null when already paired. */
export async function readyInviteCode(): Promise<{ code: string } | null> {
	const pairing = await getPairing();
	if (pairing.paired) return null;
	const open = pairing.invite?.open ? pairing.invite : null;
	if (open !== null) return { code: open.code };
	const minted: B2bInvite = await createInvite();
	return { code: minted.code };
}

/** JOIN: pair with `code` (skipped when already paired and no code is given), then join Link. */
export async function joinWithCode(code: string | null, send: LinkSend): Promise<B2bPairing> {
	let pairing: B2bPairing;
	if (code === null || code.trim() === '') {
		pairing = await getPairing();
		if (!pairing.paired)
			throw new Error(
				'No invite code given and this laptop is not paired: paste the code the other laptop shows.'
			);
	} else {
		const formatted = formatTypedCode(code);
		if (!codeComplete(formatted)) throw new Error(`"${code}" is not a 6-character invite code.`);
		pairing = await acceptInvite(formatted);
	}
	await send({ type: 'link_session', enabled: true });
	return pairing;
}

/** LEAVE: leave the Link session; the pairing stays until Forget. */
export async function leaveLink(send: LinkSend): Promise<void> {
	await send({ type: 'link_session', enabled: false });
}

/** Join Link only, with no partner code (a Link-only app such as Ableton or rekordbox). */
export async function joinLinkWithoutPartner(send: LinkSend): Promise<void> {
	await send({ type: 'link_session', enabled: true });
}

export interface B2bWindowHook {
	inviteCode: () => Promise<{ code: string } | null>;
	join: (code?: string | null) => Promise<B2bPairing>;
	joinWithoutPartner: () => Promise<void>;
	leave: () => Promise<void>;
	/** B2BNEAR-01 / B2BDECKS-01: open the B2B LINK panel on the Link, B2B partner or Their decks tab. */
	showTab: (tab: LinkPanelTab) => void;
}

/** Agent parity: `window.musicDjToolsB2b`. Returns the uninstaller. */
export function installB2bWindowHook(send: LinkSend): () => void {
	const hook: B2bWindowHook = {
		inviteCode: readyInviteCode,
		join: (code = null) => joinWithCode(code, send),
		joinWithoutPartner: () => joinLinkWithoutPartner(send),
		leave: () => leaveLink(send),
		showTab: (tab) => {
			linkPanelUi.tab = tab;
			linkPanelUi.open = true;
		}
	};
	(window as unknown as { musicDjToolsB2b?: B2bWindowHook }).musicDjToolsB2b = hook;
	return () => {
		const w = window as unknown as { musicDjToolsB2b?: B2bWindowHook };
		if (w.musicDjToolsB2b === hook) delete w.musicDjToolsB2b;
	};
}
