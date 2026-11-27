import { sequence } from '@sveltejs/kit/hooks';
import type { Handle, ServerInit } from '@sveltejs/kit';
import { configureHost } from '#lib/host.ts';
import { KIT_HOST } from '#lib/state/kit-host.ts';
import { paraglideMiddleware } from '#lib/paraglide/server.js';
import { getTextDirection } from '#lib/paraglide/runtime.js';
import { configureSeoPages } from '#lib/seo/meta.ts';

// Data origins and language for the core's server-side callers (SEO meta).
export const init: ServerInit = () => {
	configureHost(KIT_HOST);
};

// The build puts the SEO page records into the Worker's static assets.
const handleSeoPages: Handle = ({ event, resolve }) => {
	const assets = event.platform?.env.ASSETS;
	if (assets) configureSeoPages((path) => assets.fetch(new URL(path, event.url)));
	return resolve(event);
};

// Resolve the request locale (cookie → Accept-Language) and stamp it onto the
// shell so the server-rendered <html> ships the right lang/dir. Without this
// RTL users get an LTR first paint and crawlers see the wrong language.
const handleParaglide: Handle = ({ event, resolve }) =>
	paraglideMiddleware(event.request, ({ request, locale }) => {
		event.request = request;
		return resolve(event, {
			transformPageChunk: ({ html }) =>
				html
					.replace('%paraglide.lang%', locale)
					.replace('%paraglide.dir%', getTextDirection(locale))
		});
	});

// Cloudflare Pages applies _headers only to static assets, so worker-rendered
// HTML needs its security headers set here. frame-ancestors ships via kit.csp.
const handleHeaders: Handle = async ({ event, resolve }) => {
	const response = await resolve(event);
	response.headers.set('X-Frame-Options', 'DENY');
	response.headers.set('X-Content-Type-Options', 'nosniff');
	response.headers.set('Referrer-Policy', 'strict-origin-when-cross-origin');
	response.headers.set('Strict-Transport-Security', 'max-age=31536000');
	response.headers.set(
		'Permissions-Policy',
		'geolocation=(self), camera=(), microphone=(), payment=(), usb=()'
	);
	// Without an explicit policy browsers heuristic-cache the shell, which can
	// outlive its hashed /_app/immutable/* chunks after a redeploy → white screen.
	const type = response.headers.get('Content-Type');
	if (type?.includes('text/html') && !response.headers.has('Cache-Control')) {
		response.headers.set('Cache-Control', 'no-cache');
	}
	return response;
};

export const handle = sequence(handleSeoPages, handleParaglide, handleHeaders);
