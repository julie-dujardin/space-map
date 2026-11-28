// Deploys the live tree whenever the tracking poller changes it. The
// poller rewrites the file only when its content changes, so an unchanged
// tree has nothing to deploy.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync } from 'node:fs';
import { setTimeout as sleep } from 'node:timers/promises';

const WRANGLER = 'wrangler@4.148.0';
const SITE = 'site';
const ACTIVITY = 'v1/activity.json';
const CHECK_URL = 'https://live.spacemap.co/' + ACTIVITY;
const POLL = 60_000;
// A bad token or an outage then costs a deploy every few minutes instead
// of every minute.
const BACKOFF = 600_000;

if (!process.env.CLOUDFLARE_API_TOKEN || !process.env.CLOUDFLARE_ACCOUNT_ID) {
	throw new Error('CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID must be set');
}

// wrangler keeps its state next to its config, and /config is read-only.
// Not in the home directory itself: wrangler takes a ~/.wrangler it finds
// there for its global config.
mkdirSync('live', { recursive: true });
process.chdir('live');
cpSync('/config/wrangler.jsonc', 'wrangler.jsonc');

// A copy, so that the poller cannot replace a file between the upload and
// the check. Returns a digest of the copy.
function snapshot() {
	rmSync(SITE, { recursive: true, force: true });
	cpSync('/live/v1', SITE + '/v1', {
		recursive: true,
		// The poller's half-written file, before its rename.
		filter: (src) => !src.endsWith('.tmp')
	});
	cpSync('/config/_headers', SITE + '/_headers');
	const files = readdirSync(SITE, { recursive: true, withFileTypes: true })
		.filter((entry) => entry.isFile())
		.map((entry) => entry.parentPath + '/' + entry.name)
		.sort();
	const hash = createHash('sha256');
	for (const file of files) hash.update(file + '\0').update(readFileSync(file));
	return hash.digest('hex');
}

// The query string keeps the edge's cached copy out of the check. A new
// version takes a few seconds to reach every location, so a mismatch is
// retried like a failed fetch.
async function check(expected) {
	for (let attempt = 0; attempt < 5; attempt++) {
		try {
			const response = await fetch(CHECK_URL + '?deploy-check=' + Date.now());
			if (response.ok && Buffer.from(await response.arrayBuffer()).equals(expected)) return;
		} catch {
			// Retried below.
		}
		await sleep(3000);
	}
	throw new Error('activity.json unreachable or differs from the uploaded copy');
}

// Not recorded until a deploy passes its check, so a failed one is retried.
let deployed = '';
for (;;) {
	try {
		// Deploying without it is worse than not deploying, since the page
		// states an age in days from it.
		if (!existsSync('/live/' + ACTIVITY)) {
			throw new Error('no activity.json in /live — is the tracking service running?');
		}
		const digest = snapshot();
		if (digest !== deployed) {
			execFileSync('npx', ['--yes', WRANGLER, 'deploy'], { stdio: 'inherit' });
			await check(readFileSync(SITE + '/' + ACTIVITY));
			deployed = digest;
			console.log('live deploy verified: activity.json matches the uploaded copy');
		}
		await sleep(POLL);
	} catch (e) {
		console.error('live deploy failed: ' + e.message);
		await sleep(BACKOFF);
	}
}
