import type { ClientInit, HandleClientError } from '@sveltejs/kit/hooks';
import { getLocale, overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { configureHost } from '#lib/host.ts';
import { KIT_HOST } from '#lib/state/kit-host.ts';
import { setSceneSettings } from '#lib/scene/settings.svelte.ts';
import { getSettings } from '#lib/state/settings.svelte.ts';
import { bodyHref, groupHref } from '#lib/state/page-href.ts';

// The core's view of the app: data origins, language, label links, and the
// persisted display settings. What the map reports back arrives as events.
export const init: ClientInit = () => {
	configureHost({ ...KIT_HOST, bodyHref, groupHref });
	setSceneSettings(getSettings());
};

// Errors from `error()` are expected, so they stay out of the log.
export const handleError: HandleClientError = ({ kind, error }) => {
	if (kind !== 'app') console.error('[sveltekit]', error);
};

// Paraglide re-reads document.cookie on every getLocale() call, and the time
// bar and number formatters call it many times per frame. Locale changes
// reload the page (setLocale defaults to reload), so one value per page load is
// exact.
{
	const resolve = getLocale;
	let cached: ReturnType<typeof getLocale> | undefined;
	overwriteGetLocale(() => (cached ??= resolve()));
}
