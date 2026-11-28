/** OJ-16261b: pure words for the duty line; no fetch, so a storied component may import it. */

/** "checked 3 s ago" from the duty's last heartbeat. */
export function checkedAgo(lastCheckAt: string | null, nowMs: number): string {
	if (lastCheckAt === null) return 'not checked yet';
	const seconds = Math.max(0, Math.round((nowMs - Date.parse(lastCheckAt)) / 1000));
	return `checked ${seconds} s ago`;
}
