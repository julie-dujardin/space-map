import type { RequestHandler } from './$types';
import { proxySitemap } from '#lib/seo/sitemap.ts';

export const prerender = false;

/** The sitemap index. Its files are `sitemap-<n>.xml`. */
export const GET: RequestHandler = ({ fetch, url }) => proxySitemap(fetch, url, 'sitemap.xml');
