// The Worker bindings that the app reads. wrangler.toml declares them.
declare module 'cloudflare:workers' {
	export const env: {
		/** The Worker's static assets, which hold the SEO page records. */
		ASSETS?: { fetch: (url: URL) => Promise<Response> };
	};
}
