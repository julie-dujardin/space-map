import { error } from '@sveltejs/kit';
import type { RequestHandler } from './$types';
import { proxySitemap } from '#lib/seo/sitemap.ts';

export const prerender = false;

/** A file of the sitemap index. */
export const GET: RequestHandler = ({ fetch, params, url }) => {
	if (!/^[1-9]\d*$/.test(params.n)) error(404, 'Not found');
	return proxySitemap(fetch, url, `sitemap-${params.n}.xml`);
};
