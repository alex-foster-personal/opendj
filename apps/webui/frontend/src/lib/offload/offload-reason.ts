/**
 * The one sentence every offload surface shows while R2 credentials do not
 * reach the engine (#14909). Its own module so the menu registry (pure) and
 * offload-ops (engine calls) can share it without importing each other.
 */
export const OFFLOAD_NOT_SET_UP_REASON = 'Cloud offload is not set up on this machine';

/** Where the owner sets the credentials; appended to the not-set-up toast. */
export const OFFLOAD_SET_UP_WHERE = 'Set them in Settings > Cloud offload';

/** The menu tooltip: the reason plus where to fix it, so a disabled item is never a dead end. */
export const OFFLOAD_NOT_SET_UP_MENU_REASON = `${OFFLOAD_NOT_SET_UP_REASON}. Set it up in Settings > Cloud offload`;
