import { browser } from '$app/env';
import { homeSeo } from '#lib/seo/meta.ts';
import type { PageLoad } from './$types';

// The home page is the map on Earth, and the page sends the reader there. The
// server answers with a document all the same, not a redirect: a crawler that
// follows a redirect reads Earth's card in place of the site's.
export const load: PageLoad = async ({ url }) => {
	return { seo: browser ? null : await homeSeo(url) };
};
