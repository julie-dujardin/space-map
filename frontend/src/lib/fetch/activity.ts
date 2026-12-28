/**
 * When each spacecraft was last talked to, from `{liveUrl}/v1/activity.json`.
 * The poller rewrites the file every few minutes, so it is fetched on demand
 * and kept only briefly. An object no network has seen since its feed started
 * may still be in the curated record of last contacts; absent from both,
 * nothing is known, which is not the same as silence.
 */

import { host } from '#lib/host.ts';
import { fetchWithTimeout } from './fetch-timeout';

export type ActivityNetwork = 'dsn' | 'dsn-bot' | 'estrack';

/** How much of the timestamp the source stands behind: ESTRACK publishes its
 *  schedule by month, so `last_contact` is then a bare `YYYY-MM`, and the
 *  record states a day or a year as often as a time. */
export type ActivityPrecision = 'second' | 'minute' | 'day' | 'month' | 'year';

export interface ActivitySource {
	network: string;
	measures: string;
	precision: ActivityPrecision;
	via: string;
	credit?: string;
	/** When this feed started; nothing before it was seen. */
	since: string | null;
}

export interface ActivityEntry {
	/** The most recent sighting across networks, ISO 8601 at `precision`. */
	last_contact: string;
	precision: ActivityPrecision;
	network: ActivityNetwork;
	/** Every network's own last sighting, since they measure different things. */
	seen: Partial<
		Record<
			ActivityNetwork,
			/** `dish` is the feature id of the DSN dish that heard it last. */
			{ code: string; last_contact: string; dish?: string }
		>
	>;
}

/** A last contact from the curated record, which names no network. */
export interface HistoryEntry {
	last_contact: string;
	precision: ActivityPrecision;
}

export interface ActivityFile {
	generated_at: string;
	sources: Record<ActivityNetwork, ActivitySource> & {
		history: { measures: string; via: string };
	};
	objects: Record<string, ActivityEntry>;
	/** Only objects absent from `objects`: a network that hears a craft is
	 *  more recent than the record. */
	history: Record<string, HistoryEntry>;
}

/** Past this the edge has a newer copy; a reader who keeps a panel open for
 *  an hour still gets the pass that happened meanwhile. */
const MAX_AGE_MS = 5 * 60_000;

let cached: { at: number; promise: Promise<ActivityFile | null> } | null = null;

const isRecord = (value: unknown): value is Record<string, unknown> =>
	typeof value === 'object' && value !== null && !Array.isArray(value);

/** The feed comes from a separately deployed poller, which can lag the site
 *  or write a broken file: a missing table reads as empty, so a page never
 *  fails on it. */
function readActivity(body: unknown): ActivityFile | null {
	if (!isRecord(body)) return null;
	return {
		...(body as unknown as ActivityFile),
		objects: isRecord(body.objects) ? (body.objects as ActivityFile['objects']) : {},
		history: isRecord(body.history) ? (body.history as ActivityFile['history']) : {}
	};
}

/** The feed, refetched once it is a few minutes old. Null when unreachable:
 *  the panel then shows the status without a contact time. */
export function fetchActivity(): Promise<ActivityFile | null> {
	const now = Date.now();
	if (cached && now - cached.at < MAX_AGE_MS) return cached.promise;
	const promise = (async () => {
		try {
			const r = await fetchWithTimeout(`${host().liveUrl}/v1/activity.json`);
			if (!r.ok) {
				console.warn(`activity: fetch failed (${r.status})`);
				return null;
			}
			const file = readActivity(await r.json());
			if (!file) console.warn('activity: not a feed file');
			return file;
		} catch (e) {
			console.warn('activity: fetch failed', e);
			return null;
		}
	})();
	cached = { at: now, promise };
	return promise;
}
