import * as m from '#lib/paraglide/messages.js';
import { readyToRetry } from '#lib/fetch/online.ts';
import { endLastingToast, showLastingToast } from '#lib/lasting-toast.ts';

const TOAST_ID = 'chunk-load-failed';

/** Lazy imports that failed and have not loaded since. The toast stays while any does. */
let failing = 0;

/** Vite's preload helper never fetches a failed stylesheet again, so a retry
 *  would mount the component without its styles. */
function isStylesheetFailure(e: unknown): boolean {
	return e instanceof Error && e.message.startsWith('Unable to preload CSS');
}

/**
 * A lazy import that tries a failed chunk download once more, when the
 * connection is up. `onFailure` runs at the first failure. Chromium keeps a
 * failed module for the life of the page, so there the retry fails too and
 * only a reload recovers.
 */
export async function importWithRetry<T>(
	load: () => Promise<T>,
	onFailure: () => void
): Promise<T> {
	try {
		return await load();
	} catch (e) {
		console.error('[lazy-import] a chunk did not load:', e);
		onFailure();
		if (isStylesheetFailure(e)) throw e;
	}
	await readyToRetry();
	try {
		return await load();
	} catch (e) {
		console.error('[lazy-import] a chunk did not load on retry:', e);
		throw e;
	}
}

/** {@link importWithRetry} that tells a failure in a toast with a reload.
 *  Null when the chunk does not load. */
export async function lazyImport<T>(load: () => Promise<T>): Promise<T | null> {
	let failed = false;
	try {
		const mod = await importWithRetry(load, () => {
			failed = true;
			failing++;
			// Another part of the page is news to a reader who closed the toast.
			endLastingToast(TOAST_ID);
			showLastingToast('error', TOAST_ID, m.page_part_load_failed(), {
				action: { label: m.reload(), onClick: () => location.reload() }
			});
		});
		if (failed && --failing === 0) endLastingToast(TOAST_ID);
		return mod;
	} catch {
		return null;
	}
}
