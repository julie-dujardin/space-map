import { defineEnvVars } from '@sveltejs/kit/env';

// The Worker reads these at run time, from the Cloudflare dashboard. Each one
// can be unset: the code that reads it has a default or turns its feature off.
const optional = (value: string | undefined) => value;

export const variables = defineEnvVars({
	PUBLIC_DATA_URL: { public: true, schema: optional },
	PUBLIC_IMAGES_URL: { public: true, schema: optional },
	PUBLIC_LIVE_URL: { public: true, schema: optional },
	PUBLIC_TILES_URL: { public: true, schema: optional },
	PUBLIC_MEILI_URL: { public: true, schema: optional },
	PUBLIC_MEILI_SEARCH_KEY: { public: true, schema: optional },
	PUBLIC_TURNSTILE_SITEKEY: { public: true, schema: optional },
	MEILI_SEARCH_KEY: { schema: optional },
	MEILI_SEARCH_KEY_UID: { schema: optional },
	TURNSTILE_SECRET: { schema: optional },
	TURNSTILE_REQUIRE: { schema: optional }
});
