import {
	PUBLIC_DATA_URL,
	PUBLIC_IMAGES_URL,
	PUBLIC_LIVE_URL,
	PUBLIC_TILES_URL
} from '$app/env/public';
import * as m from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';
import type { HostOverrides } from '#lib/host.ts';

// Images are their own export project, so they follow the data origin only
// when nothing names theirs; unset, the production origins in the host
// defaults stand. In dev all three are proxy prefixes (`/data`, `/images`,
// `/live`).
const IMAGES_URL = PUBLIC_IMAGES_URL || PUBLIC_DATA_URL;

/** The SvelteKit app's side of the core seam, for server and client alike;
 *  the client adds label links and notices on top. The app's bundle carries
 *  the wording the app itself shows; text only the SDK renders keeps the
 *  English the host defaults hold. */
export const KIT_HOST: HostOverrides = {
	...(PUBLIC_DATA_URL ? { dataUrl: PUBLIC_DATA_URL } : {}),
	...(IMAGES_URL ? { imagesUrl: IMAGES_URL } : {}),
	...(PUBLIC_LIVE_URL ? { liveUrl: PUBLIC_LIVE_URL } : {}),
	...(PUBLIC_TILES_URL ? { tilesUrl: PUBLIC_TILES_URL } : {}),
	// Read through the live binding: the client swaps in a cached getLocale.
	locale: () => getLocale(),
	messages: m,
	// spacemap.co is the site the site-only maps are cleared for.
	textures: 'site-only'
};
