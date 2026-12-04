/** Resolves once the browser says it is online: at once where it is, or
 *  where it cannot say. */
export function untilOnline(): Promise<void> {
	if (typeof navigator === 'undefined' || navigator.onLine !== false) return Promise.resolve();
	return new Promise((resolve) =>
		window.addEventListener('online', () => resolve(), { once: true })
	);
}

const RETRY_DELAY_MS = 1_000;

/** Resolves when a failed load is worth one more try: online, a moment on. */
export async function readyToRetry(): Promise<void> {
	await untilOnline();
	await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY_MS));
}
