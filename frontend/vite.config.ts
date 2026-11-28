/// <reference types="vitest/config" />
import adapter from '@sveltejs/adapter-cloudflare';
import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { paraglideVitePlugin } from '@inlang/paraglide-js';
import { paraglideLocaleSplit } from './paraglide-locale-split';
import { thirdPartyNotices } from './third-party-notices';
import { defineConfig, type Plugin, type ProxyOptions } from 'vite';
import { fileURLToPath } from 'node:url';
import { createReadStream, readFileSync, statSync } from 'node:fs';
import { join, normalize, resolve, sep } from 'node:path';
import { parseEnv } from 'node:util';

// Vite restarts this config in-process when .env or this file changes. By then
// process.env holds the proxy's rewrites and the adapter's copy of .env, so a
// restart reads the shell's values from this stash of the first load.
const STASH = 'SM_DEV_PROXY_ORIGINAL_ENV';
const REWRITTEN = ['PUBLIC_DATA_URL', 'PUBLIC_IMAGES_URL', 'PUBLIC_LIVE_URL'] as const;
const STASHED = [...REWRITTEN, 'DATA_SERVER_URL', 'LIVE_DIR'];
const stashed: Record<string, string | null> = JSON.parse(process.env[STASH] ?? '{}');

// satellite.js's optional WASM runtime: nothing calls it, and bundled it is a
// 310 kB chunk with a top-level await.
const noWasm = fileURLToPath(new URL('./src/lib/math/orbit/no-wasm.ts', import.meta.url));
const appStyles = fileURLToPath(new URL('./src/app.css', import.meta.url));

// Cloudflare serves the Turnstile script and its frame from here only.
const TURNSTILE = 'https://challenges.cloudflare.com';
// Cloudflare Web Analytics: performance metrics reporting.
const WEB_ANALYTICS = 'https://static.cloudflareinsights.com';

export default defineConfig(({ command, mode }) => {
	// Vite's own loadEnv lets process.env shadow the .env files; parse them off
	// disk so the stash above is the only source of shadowing.
	const fileEnv: Record<string, string> = {};
	for (const file of ['.env', '.env.local', `.env.${mode}`, `.env.${mode}.local`]) {
		try {
			Object.assign(fileEnv, parseEnv(readFileSync(file, 'utf8')));
		} catch {
			// No such .env file.
		}
	}
	const envVar = (key: string) =>
		(key in stashed ? (stashed[key] ?? undefined) : process.env[key]) ?? fileEnv[key];

	// An absolute PUBLIC_DATA_URL (e.g. https://static.spacemap.co) goes through
	// the dev proxy: the browser keeps hitting /data (same-origin, no preflight)
	// while the proxy fetches from the remote without forwarding Origin.
	const configuredDataUrl = envVar('PUBLIC_DATA_URL') ?? '/data';
	const isRemoteDataUrl = /^https?:\/\//i.test(configuredDataUrl);
	const localDataTarget = envVar('DATA_SERVER_URL') ?? 'http://localhost:8080';
	const dataTarget = isRemoteDataUrl ? configuredDataUrl : localDataTarget;

	// Images are their own export project on their own origin, so a remote data
	// origin does not carry them; they get a proxy of their own rather than
	// following /data to a host that would 404 every file.
	const configuredImagesUrl =
		envVar('PUBLIC_IMAGES_URL') ??
		(isRemoteDataUrl ? 'https://images.spacemap.co' : configuredDataUrl);
	const isRemoteImagesUrl = /^https?:\/\//i.test(configuredImagesUrl);

	// The live feed is a third origin. Unset in dev it is the sibling directory
	// the tracking poller writes, served straight off disk; a build keeps the
	// host default.
	const configuredLiveUrl = envVar('PUBLIC_LIVE_URL');
	const isRemoteLiveUrl =
		configuredLiveUrl !== undefined && /^https?:\/\//i.test(configuredLiveUrl);
	const localLiveDir = envVar('LIVE_DIR') ?? resolve('../../space-map-live');

	// Only the dev server has a proxy to point at; a build must bake the real
	// origins into the bundle or every fetch 404s once deployed.
	const rewrites: Record<(typeof REWRITTEN)[number], string | undefined> = {
		PUBLIC_DATA_URL: isRemoteDataUrl ? '/data' : undefined,
		PUBLIC_IMAGES_URL: isRemoteImagesUrl ? '/images' : undefined,
		PUBLIC_LIVE_URL: isRemoteLiveUrl || configuredLiveUrl === undefined ? '/live' : undefined
	};
	if (command === 'serve') {
		const originals = Object.fromEntries(STASHED.map((k) => [k, process.env[k] ?? null]));
		process.env[STASH] = JSON.stringify({ ...originals, ...stashed });
	}
	// SvelteKit reads process.env after the config hooks. This hook runs after the
	// adapter's sync of .env, which can delete a rewrite or keep a stale one.
	const rewriteEnv: Plugin = {
		name: 'space-map-dev-proxy-env',
		apply: 'serve',
		config: {
			order: 'post',
			handler() {
				for (const key of REWRITTEN) {
					const value = rewrites[key] ?? envVar(key);
					if (value === undefined) delete process.env[key];
					else process.env[key] = value;
				}
			}
		}
	};

	return {
		resolve: {
			alias: {
				'#wasm-single-thread': noWasm,
				'#wasm-multi-thread': noWasm
			}
		},
		test: {
			include: ['src/**/*.test.ts'],
			// Lock TZ so date formatting tests are deterministic across machines.
			env: { TZ: 'UTC' }
		},
		worker: {
			format: 'es'
		},
		plugins: [
			sveltekit({
				// The adapter's Cloudflare plugin refuses the resolve options that Vitest sets.
				adapter: process.env.VITEST ? undefined : adapter(),
				// SvelteKit sends the CSP as a header on the pages that it renders. The
				// other security headers are set in hooks.server.ts.
				csp: {
					mode: 'hash',
					directives: {
						'default-src': ['self'],
						'frame-ancestors': ['none'],
						// SvelteKit hashes its own inline script. The two scripts in app.html
						// are pinned here. They read the env from a meta, so their hashes do
						// not change with it. Edit a script and you must update its hash.
						// wasm-unsafe-eval is for Three.js.
						'script-src': [
							'self',
							'wasm-unsafe-eval',
							TURNSTILE,
							WEB_ANALYTICS,
							'sha256-mg6IYqmA0xC7I2Z4xXIVtigfGr/JSY1F9ljnfL/z9xQ=',
							'sha256-3GkLjh8hUINKAQM1DYGLTD5hrwnZc1a0cFwUcKJaKSs='
						],
						// Svelte and Tailwind write inline styles. Styles do not run code.
						'style-src': ['self', 'unsafe-inline'],
						'img-src': ['self', 'data:', 'blob:', 'https:'],
						'font-src': ['self', 'data:'],
						// `https:` covers the production endpoints without their host names.
						// blob: is GLTFLoader fetching embedded textures. The dev server adds
						// Vite HMR and Meili on any port, because a worktree can run its own.
						'connect-src': [
							'self',
							'https:',
							'blob:',
							...(command === 'serve'
								? (['http://127.0.0.1:*', 'http://localhost:*', 'ws:', 'wss:'] as const)
								: [])
						],
						'worker-src': ['self', 'blob:'],
						'frame-src': [TURNSTILE],
						'object-src': ['none'],
						'base-uri': ['self']
					}
				}
			}),
			rewriteEnv,
			tailwindcss(),
			paraglideVitePlugin({
				project: './project.inlang',
				outdir: './src/lib/paraglide',
				// Cookie before preferredLanguage so the settings menu can override the
				// browser-detected language. With the reverse order, setLocale() writes
				// the cookie but preferredLanguage still wins on every getLocale call.
				strategy: ['cookie', 'preferredLanguage', 'baseLocale'],
				emitTsDeclarations: true,
				// One module per locale so the client can load just the active one.
				outputStructure: 'locale-modules'
			}),
			paraglideLocaleSplit('en'),
			thirdPartyNotices([appStyles]),
			...(isRemoteLiveUrl ? [] : [serveDirectory('/live', localLiveDir)])
		],
		server: {
			allowedHosts: ['space.ilus.pw'],
			host: '0.0.0.0',
			proxy: {
				'/data': exportProxy(dataTarget, '/data'),
				// Only stood up for a remote images origin; otherwise /data covers it.
				...(isRemoteImagesUrl ? { '/images': exportProxy(configuredImagesUrl, '/images') } : {}),
				...(isRemoteLiveUrl ? { '/live': exportProxy(configuredLiveUrl, '/live') } : {})
			}
		}
	};
});

/** A dev proxy onto one export origin. Origin and Referer are stripped so the
 *  remote answers as it would a plain GET, with no CORS preflight in the way. */
function exportProxy(target: string, prefix: string): ProxyOptions {
	return {
		target,
		changeOrigin: true,
		rewrite: (path) => path.slice(prefix.length),
		configure: (proxy) => {
			proxy.on('proxyReq', (proxyReq) => {
				proxyReq.removeHeader('origin');
				proxyReq.removeHeader('referer');
			});
		}
	};
}

/** Files of one directory under a URL prefix, uncached: the live feed is
 *  rewritten in place, and a heuristic cache would hold yesterday's copy. */
function serveDirectory(prefix: string, dir: string): Plugin {
	const root = resolve(dir);
	return {
		name: 'space-map-serve-directory',
		configureServer(server) {
			server.middlewares.use(prefix, (req, res, next) => {
				const path = normalize(join(root, decodeURIComponent(req.url?.split('?')[0] ?? '/')));
				if (!path.startsWith(root + sep)) return next();
				let size: number;
				try {
					const stat = statSync(path);
					if (!stat.isFile()) return next();
					size = stat.size;
				} catch {
					return next();
				}
				res.setHeader('Content-Type', 'application/json');
				res.setHeader('Content-Length', size);
				res.setHeader('Cache-Control', 'no-store');
				createReadStream(path).pipe(res);
			});
		}
	};
}
