import { dataBase } from '#lib/fetch/data-base.ts';

/** The colo's Cache API store. It is absent outside workerd. */
function edgeCache(): Cache | undefined {
	return (globalThis.caches as unknown as { default?: Cache } | undefined)?.default;
}

/**
 * A file of the export-built sitemap, served from the app origin so every
 * <loc> host matches the sitemap's own. Search Console then needs no
 * cross-host verification. The file changes only on export, so each colo
 * keeps it for the `s-maxage` of its header.
 */
export async function proxySitemap(
	fetch: typeof globalThis.fetch,
	url: URL,
	file: string
): Promise<Response> {
	const cache = edgeCache();
	// The key has no query, so a query string cannot skip the cache.
	const key = new Request(`${url.origin}${url.pathname}`);
	const hit = await cache?.match(key);
	// The handle hook sets headers, and the headers of a cached response are immutable.
	if (hit) return new Response(hit.body, hit);
	const upstream = await fetch(`${dataBase()}/v1/seo/${file}`);
	if (upstream.status === 404) return new Response('not found', { status: 404 });
	if (!upstream.ok) return new Response('sitemap unavailable', { status: 502 });
	const response = new Response(upstream.body, {
		headers: {
			'content-type': 'application/xml; charset=utf-8',
			'cache-control': 'public, max-age=3600, s-maxage=86400'
		}
	});
	await cache?.put(key, response.clone());
	return response;
}
