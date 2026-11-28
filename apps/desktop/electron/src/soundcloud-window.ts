// The SoundCloud window OJ drives (SC-16798): the Electron side of soundcloud-browser.ts.
//
// Thin-shell rule, as the Spotify side player: this owns a window and nothing else.
// One BrowserWindow in its own persistent partition (the sign-in survives restarts),
// sandboxed, no preload and no bridge, so SoundCloud's page can never call the shell.
// Navigation, redirects and popups are pinned to SoundCloud hosts; anything else is
// refused and logged. The main app window is never this browser (#6871).

import { BrowserWindow } from 'electron';

import { appendShellLog } from './shell-log';
import { type BrowserSurface, SOUNDCLOUD_PARTITION, isSoundcloudUrl } from './soundcloud-browser';

const WINDOW_TITLE = 'SoundCloud (OJ)';
const CDP_VERSION = '1.3';

export class SoundcloudWindow implements BrowserSurface {
	private window: BrowserWindow | null = null;

	isOpen(): boolean {
		return this.window !== null && !this.window.isDestroyed();
	}

	async open(url: string): Promise<void> {
		if (!this.isOpen()) this.window = this.create();
		await this.load(url);
		this.window?.show();
	}

	async load(url: string): Promise<void> {
		if (!isSoundcloudUrl(url)) throw new Error(`refusing a non-SoundCloud URL: ${url}`);
		await this.live().loadURL(url);
	}

	currentUrl(): string | null {
		return this.isOpen() ? this.live().webContents.getURL() : null;
	}

	title(): string | null {
		return this.isOpen() ? this.live().webContents.getTitle() : null;
	}

	exec(script: string): Promise<unknown> {
		return this.live().webContents.executeJavaScript(script, true);
	}

	async setFileInput(selector: string, filePath: string): Promise<void> {
		const cdp = this.live().webContents.debugger;
		cdp.attach(CDP_VERSION);
		try {
			const { root } = (await cdp.sendCommand('DOM.getDocument', { depth: 0 })) as { root: { nodeId: number } };
			const { nodeId } = (await cdp.sendCommand('DOM.querySelector', { nodeId: root.nodeId, selector })) as {
				nodeId: number;
			};
			if (nodeId === 0) throw new Error(`no file input matches ${selector}`);
			await cdp.sendCommand('DOM.setFileInputFiles', { nodeId, files: [filePath] });
		} finally {
			cdp.detach();
		}
	}

	close(): void {
		if (this.isOpen()) this.live().close();
		this.window = null;
	}

	private live(): BrowserWindow {
		if (this.window === null || this.window.isDestroyed()) throw new Error('the SoundCloud window is not open');
		return this.window;
	}

	private create(): BrowserWindow {
		const win = new BrowserWindow({
			width: 1200,
			height: 860,
			title: WINDOW_TITLE,
			show: false,
			webPreferences: {
				partition: SOUNDCLOUD_PARTITION,
				sandbox: true,
				contextIsolation: true,
				nodeIntegration: false,
				webviewTag: false
			}
		});
		const pin = (event: { preventDefault(): void }, url: string): void => {
			if (isSoundcloudUrl(url)) return;
			event.preventDefault();
			appendShellLog('WARN', `soundcloud window: refused navigation to ${url}`);
		};
		win.webContents.on('will-navigate', pin);
		win.webContents.on('will-redirect', pin);
		win.webContents.setWindowOpenHandler(({ url }) => {
			if (isSoundcloudUrl(url)) void win.loadURL(url);
			else appendShellLog('WARN', `soundcloud window: refused popup to ${url}`);
			return { action: 'deny' };
		});
		win.on('closed', () => {
			if (this.window === win) this.window = null;
		});
		return win;
	}
}
