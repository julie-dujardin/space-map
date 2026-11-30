/**
 * Per-zone cache of probe chunks: one zone per Hill-sphere-2× region
 * (`probes/interplanetary`, `probes/mercury`, …), each shipping
 * `position/probes/{zone}/{chunkIdx}.bin.gz`.
 *
 * Unlike chebyshev, a probe can appear in multiple zone files at once — a
 * flyby lives in both its planet zone (over the encounter) and interplanetary
 * (the whole flying phase). When zones overlap at a jd, the optional
 * `isPreferred` predicate picks the caller's zone, falling back to metadata
 * order (interplanetary first) when nothing matches.
 *
 * Chunk loading is the shared {@link ChunkWindow}, plus a second cache for
 * dates away from the clock — see {@link ProbeStore.warmAt}.
 */

import { fetchProbes, type FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import {
	findSubChunkIndex,
	isLandedAt,
	jdToEt,
	probePositionKm,
	probePositionScene
} from '#lib/fetch/position/probes/propagate.ts';
import type { Probe } from '#lib/fetch/position/probes/parse.ts';
import { IdType, PROBE_METHOD_UNCOVERABLE } from '#lib/fetch/position/format.ts';
import { getGmKm3s2 } from '#lib/fetch/systems-global.ts';
import { resolveProbePrimary, spkidPrimary } from '#lib/fetch/position/probes/primary.ts';
import { SECONDS_PER_DAY, etToTdbJd, tdbJdToEt, tdbToUtc } from '#lib/time/jd.ts';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import type { PassengerGraft } from '#lib/fetch/position/probes/passenger.ts';
import { ChunkWindow, chunkKey } from '#lib/fetch/position/chunk-window.ts';

/** How many off-clock chunks to keep. A trip refines against two or three dates
 *  and each may pull one chunk per zone, so this holds a whole refinement. */
const WARMED_CHUNKS = 24;

/** Set `key` in `map`, the oldest out past {@link WARMED_CHUNKS}: a planner
 *  asks about a handful of dates and then stops, and nothing here is on the
 *  render path to miss them. */
function capped<V>(map: Map<string, V>, key: string, value: V): void {
	map.set(key, value);
	while (map.size > WARMED_CHUNKS) {
		const oldest = map.keys().next().value;
		if (oldest === undefined) break;
		map.delete(oldest);
	}
}

/** Per-zone params from `metadata.position.zones[zone]`. `fit_center_naif_id`
 *  is the body each probe's position is relative to, handed back to callers
 *  to look up world position and GM via systems-global.
 *
 *  `present` lists every chunk index a `.bin.gz` actually exists for, as
 *  sorted non-overlapping ranges — probe zones are sparse (Pluto = a single
 *  New Horizons flyby chunk), so the store consults this before any GET. */
export interface ProbeZoneParams {
	chunks: number;
	chunk_days: number;
	start_jd: number;
	end_jd: number;
	float64_coeffs: boolean;
	fit_center_naif_id: number;
	present: [number, number][];
}

/** True iff `idx` falls inside any range in `present`. Ranges are sorted
 *  ascending and non-overlapping; once `idx < range.start` we can return early. */
function isPresent(present: [number, number][], idx: number): boolean {
	for (const [s, e] of present) {
		if (idx < s) return false;
		if (idx <= e) return true;
	}
	return false;
}

/** Yielded by `probesAt` so the scene loader can build PositionedBody for
 *  each probe alive at jd. The chunk's JD validity bounds let downstream
 *  visibility code hide probes outside their window without re-querying. */
export interface ProbeWithWindow {
	zone: string;
	zoneCenterNaifId: number;
	/** Identity to build under: its own, except for a craft riding another,
	 *  where `probe` is the carrier's record supplying the ephemeris. */
	id: string;
	probe: Probe;
	startJd: number;
	endJd: number;
}

/** A craft riding another one at some date, as {@link ProbeStore.ridesAt}
 *  reports it. `attached` is false through the handover below — the craft has
 *  let go, but the archive's first fit for it has not started yet. */
export interface Ride {
	passengerId: string;
	carrierId: string;
	carrierName?: string;
	attached: boolean;
}

/** How long past separation a craft keeps reading its carrier's position.
 *  Archives publish fits on the sub-chunk grid, so a solution that begins at
 *  separation is packed from the next slot up — a day out in the planetary
 *  zones, a week in interplanetary. Without this the craft is unplaceable over
 *  its own first hours of flight, which draws as a hole in its trail. The two
 *  drift apart over that stretch (Huygens is ~1000 km off Cassini by the time
 *  its own fits start, against 1.2 million km to Saturn), which is far less
 *  than a pixel wrong at any range the gap is visible from. */
const DETACH_GRACE_DAYS = 7;

interface ProbeLocation {
	zone: string;
	probe: Probe;
	params: ProbeZoneParams;
}

/** A record of a probe fit against a given frame body. */
export interface FrameRecord {
	probe: Probe;
	/** GM of the frame body, km³/s². */
	mu: number;
	/** Precedence where records overlap: lower wins. */
	rank: number;
	/** ET range the record may answer for. A carrier's record answers only
	 *  over the ride. */
	fromEt: number;
	toEt: number;
	/** Chunk length of the record's zone, seconds. */
	chunkS: number;
	zone: string;
}

/** The record that answers for a probe at a date in a frame. */
export interface FrameFix {
	record: FrameRecord;
	subIdx: number;
}

/** A held record with the chunk it came from. */
interface HeldRecord extends FrameRecord {
	params: ProbeZoneParams;
	idx: number;
	/** NAIF id of the frame body, whose GM is `mu`. */
	naifId: number;
	/** The SPK id stamp the GM was read by, which tries two keys; absent for
	 *  a NAIF id. */
	spkid?: number;
}

interface FramedEntry {
	records: HeldRecord[];
	/** Fit centres asked about, and whether each was usable. */
	fitCenters: Map<string, boolean>;
	/** Frame bodies with no GM yet. */
	missingGm: HeldRecord[];
}

/** The GM of a record's frame body, read as it was when the record was
 *  held. */
function gmOf(r: HeldRecord): number {
	return r.spkid !== undefined ? spkidPrimary(r.spkid).muKm3S2 : (getGmKm3s2(r.naifId) ?? 0);
}

/** The record has coverage in `[fromEt, toEt]`, within its own range, in a
 *  chunk that holds part of it. */
function inRange(r: HeldRecord, fromEt: number, toEt: number): boolean {
	const lo = Math.max(fromEt, r.fromEt);
	const hi = Math.min(toEt, r.toEt);
	if (lo > hi) return false;
	const first = Number.isFinite(lo) ? chunkIndexForEt(r.params, lo) : 0;
	if (r.idx < first || r.idx > chunkIndexForEt(r.params, hi)) return false;
	const { subStartEt, subEndEt } = r.probe;
	return subEndEt[subEndEt.length - 1] > lo && subStartEt[0] <= hi;
}

/** Chunk index of `zone` whose dates hold ET `et`, outside the zone's
 *  chunks for a date outside it. */
function chunkAtEt(params: ProbeZoneParams, et: number): number {
	return Math.floor((etToTdbJd(et) - params.start_jd) / params.chunk_days);
}

/** Chunk index of `zone` holding ET `et`, or its nearest chunk. */
function chunkIndexForEt(params: ProbeZoneParams, et: number): number {
	return Math.max(0, Math.min(params.chunks - 1, chunkAtEt(params, et)));
}

export class ProbeStore extends ChunkWindow<FetchedProbes, ProbeZoneParams> {
	/** Whether a record's stamped fit-center body can currently be composed
	 *  against (chebyshev-tracked or live in the scene). Records whose fit
	 *  center fails this are skipped by `resolve`/`probesAt` — their offsets
	 *  are relative to that body, so any fallback anchor misplaces the probe
	 *  by the body's full heliocentric distance. The small-bodies zone
	 *  (Ryugu, 67P, …) resurfaces once its target is promoted; until then the
	 *  probe falls through to its interplanetary fit. Unset = no gating. */
	fitCenterUsable: ((id: string) => boolean) | null = null;

	/** Chunks held for dates away from the clock, keyed by {@link chunkKey} —
	 *  see {@link warmAt}. */
	private readonly warmed = new Map<string, FetchedProbes>();
	/** Chunks the window had or loaded when {@link warmAt} asked, kept for the
	 *  planner apart from {@link warmed}: they do not take its far dates'
	 *  places, and only the planner's reads see them ({@link probeForPlanner}).
	 *  The scene reads what the window keeps of them, so what the planner
	 *  asked never changes where a craft is drawn or whether it is. */
	private readonly pinned = new Map<string, FetchedProbes>();
	/** Keys of window loads a {@link warmAt} waits on. */
	private readonly warmWaits = new Set<string>();
	/** The loads {@link warmAt} started itself, which keep what they bring. */
	private readonly warmJobs = new WeakSet<Promise<void>>();
	/** Passenger object id → the ride it is on. See {@link registerCarried}. */
	private readonly carried = new Map<string, PassengerGraft>();
	/** Bumped when the warmed chunks or the rides change. */
	private heldGen = 0;
	/** Held records per `objectId|frameKey`, for {@link framedRecords}. */
	private readonly framed = new Map<string, FramedEntry>();
	/** Generation the entries of {@link framed} were built at. */
	private framedGen = NaN;
	/** {@link frameZones} per frame key and head zone. */
	private readonly zonesByFrame = new Map<string, string[]>();
	/** Chunk ranges of a {@link holdTrail}, with and without the slack,
	 *  reused. */
	private readonly holdRanges = new Map<string, [number, number]>();
	private readonly readRanges = new Map<string, [number, number]>();
	/** Per owner, the chunk ranges its last {@link holdTrail} asked for, with
	 *  and without the slack, and the resident set and rides it saw: a trail
	 *  asks every frame, mostly for the same. */
	private readonly lastHolds = new Map<
		string,
		{
			asked: Map<string, [number, number]>;
			read: Map<string, [number, number]>;
			version: number;
			gen: number;
		}
	>();
	/** Ids with rows in each chunk seen, by {@link chunkKey}: a chunk that
	 *  has none of a trail's craft is not held for it once it has been read. */
	private readonly idsByChunk = new Map<string, ReadonlySet<string>>();
	zoneCenter(zone: string): number | undefined {
		return this.zoneParams.get(zone)?.fit_center_naif_id;
	}

	/** Probe zones are sparse — Pluto is one New Horizons flyby chunk — so the
	 *  manifest's `present` ranges decide before any GET. */
	protected isLoadable(params: ProbeZoneParams, chunkIdx: number): boolean {
		return isPresent(params.present, chunkIdx);
	}

	protected fetchChunk(
		zone: string,
		params: ProbeZoneParams,
		chunkIdx: number,
		priority: RequestPriority
	): Promise<FetchedProbes> {
		return fetchProbes(zone, chunkIdx, params.float64_coeffs, priority);
	}

	/** Load whatever covers `jd` for the trip planner, off to one side. The
	 *  window above belongs to the clock (one date, drops the rest); a planner
	 *  query years away would evict the clock's own chunks, so these are kept
	 *  apart and capped instead. A load is shared with the window, so one the
	 *  window comes to want while it is in flight lands in both. A chunk the
	 *  window has, or loads for it, the planner keeps too ({@link pinned}):
	 *  the window may drop it before the planner reads. */
	async warmAt(jd: number): Promise<void> {
		const jobs: Promise<void>[] = [];
		for (const [zone, params] of this.zoneParams) {
			const idx = chunkIndexForJd(params, jd);
			if (idx < 0 || idx >= params.chunks) continue;
			if (!isPresent(params.present, idx)) continue;
			const key = chunkKey(zone, idx);
			if (this.warmed.has(key)) continue;
			const resident = this.chunks.get(zone)?.get(idx);
			if (resident) {
				this.pin(key, resident);
				continue;
			}
			if (this.pinned.has(key)) {
				this.pin(key, this.pinned.get(key)!);
				continue;
			}
			const shared = this.inflight.get(key);
			if (shared && !this.warmJobs.has(shared)) {
				this.warmWaits.add(key);
				const settled = () => this.warmWaits.delete(key);
				shared.then(settled, settled);
			}
			let job = shared;
			if (!job) {
				job = this.track(key, this.fetchAndWarm(key, zone, idx, params));
				this.warmJobs.add(job);
			}
			jobs.push(job);
		}
		await Promise.all(jobs);
	}

	private async fetchAndWarm(
		key: string,
		zone: string,
		chunkIdx: number,
		params: ProbeZoneParams
	): Promise<void> {
		const chunk = await this.fetchChunk(zone, params, chunkIdx, 'low');
		this.adopt(zone, chunkIdx, chunk);
		this.keepWarm(key, chunk);
	}

	protected landed(zone: string, chunkIdx: number, chunk: FetchedProbes): void {
		const key = chunkKey(zone, chunkIdx);
		if (this.warmWaits.delete(key)) this.pin(key, chunk);
	}

	private keepWarm(key: string, chunk: FetchedProbes): void {
		capped(this.warmed, key, chunk);
		this.heldGen++;
	}

	private pin(key: string, chunk: FetchedProbes): void {
		this.pinned.delete(key);
		capped(this.pinned, key, chunk);
	}

	/** The chunk at `idx` of `zone` for a query: the window's, the planner's
	 *  far-date loads, and for the planner (`planner`) the copies it pinned. */
	private chunkFor(zone: string, idx: number, planner = false): FetchedProbes | undefined {
		const key = chunkKey(zone, idx);
		const held = this.chunks.get(zone)?.get(idx) ?? this.warmed.get(key);
		return held ?? (planner ? this.pinned.get(key) : undefined);
	}

	private fitCenterCovered(probe: Probe): boolean {
		const fc = probe.fitCenter;
		if (!fc || !this.fitCenterUsable) return true;
		return this.fitCenterUsable(fc.id);
	}

	/** Iterate every probe whose chunk for `jd` is loaded, deduped to one entry
	 *  per `probe.id` — `isPreferred`'s zone wins if supplied, else metadata
	 *  order. Sub-chunk coverage isn't checked here; use `resolve` /
	 *  `probeWithCenter` for that. Callers must `await load(jd)` first. */
	*probesAt(
		jd: number,
		isPreferred?: (fitCenterNaif: number) => boolean
	): IterableIterator<ProbeWithWindow> {
		const best = new Map<string, ProbeWithWindow>();
		const preferred = new Set<string>();
		for (const [zone, params] of this.zoneParams) {
			const chunkIdx = chunkIndexForJd(params, jd);
			const chunk = this.chunkFor(zone, chunkIdx);
			if (!chunk) continue;
			const zonePreferred = isPreferred?.(params.fit_center_naif_id) ?? false;
			for (let i = 0; i < chunk.probes.length; i++) {
				const probe = chunk.probes[i];
				const id = probe.id;
				if (!id) continue;
				if (preferred.has(id)) continue;
				if (!this.fitCenterCovered(probe)) continue;
				const entry: ProbeWithWindow = {
					zone,
					zoneCenterNaifId: params.fit_center_naif_id,
					id,
					probe,
					startJd: chunk.startJd,
					endJd: chunk.endJd
				};
				if (zonePreferred) {
					best.set(id, entry);
					preferred.add(id);
				} else if (!best.has(id)) {
					best.set(id, entry);
				}
			}
		}
		yield* this.withPassengers(best, jd).values();
	}

	/**
	 * Hand each riding craft its carrier's record under its own identity, so a
	 * craft with no fits of its own still enters the scene. Both stay in: which
	 * of the two is drawn while they share a position is a per-frame call the
	 * renderer makes from {@link ridesAt}, and the pair has to be in the scene
	 * for either to be the one shown after they part.
	 */
	private withPassengers(
		best: Map<string, ProbeWithWindow>,
		jd: number
	): Map<string, ProbeWithWindow> {
		if (this.carried.size === 0) return best;
		const rides: [string, ProbeWithWindow][] = [];
		for (const [id, { carriedFrom: ride }] of this.carried) {
			if (jd < ride.start_jd || jd >= ride.end_jd || best.has(id)) continue;
			const carrier = best.get(ride.object_id);
			if (carrier) rides.push([id, carrier]);
		}
		for (const [id, carrier] of rides) best.set(id, { ...carrier, id });
		return best;
	}

	/**
	 * Note the craft rides another one over `carriedFrom`'s window: {@link probesAt}
	 * emits it off the carrier's record, and every lookup for it inside that
	 * window falls through to the carrier. Registered from the focused probe's
	 * `coverage.position_from`; unknown craft are simply never carried.
	 */
	registerCarried(passenger: PassengerGraft): void {
		this.carried.set(passenger.id, passenger);
		this.heldGen++;
	}

	/**
	 * The craft whose records answer for `objectId` at `jd` once its own have come
	 * up empty, or null when it flies under its own power. A passenger is bolted
	 * to its carrier, so every question about it — where it is, which system it is
	 * in, whether its fit is heliocentric — has the carrier's answer. Callers try
	 * their own lookup first: a record of its own wins, since a lander's descent
	 * kernel starts at separation.
	 */
	private carrierAt(objectId: string, jd: number): string | null {
		if (this.carried.size === 0) return null;
		const ride = this.carried.get(objectId)?.carriedFrom;
		if (!ride || jd < ride.start_jd || jd >= ride.end_jd + DETACH_GRACE_DAYS) return null;
		return ride.object_id;
	}

	/**
	 * The rides live at `jd`, passenger and carrier both named. The renderer
	 * draws one marker for the pair — they are far closer together than a pixel
	 * — and captions it with the carrier while `attached`.
	 *
	 * A ride outlives separation for as long as the archive has nothing of the
	 * craft's own, where the carrier's position beats no position at all. It
	 * ends the moment the craft's own record answers.
	 */
	ridesAt(jd: number): Ride[] {
		const out: Ride[] = [];
		for (const [id, passenger] of this.carried) {
			const ride = passenger.carriedFrom;
			if (jd < ride.start_jd || jd >= ride.end_jd + DETACH_GRACE_DAYS) continue;
			const attached = jd < ride.end_jd;
			if (!attached && this.resolveOwn(id, jd)) continue;
			out.push({
				passengerId: id,
				carrierId: ride.object_id,
				carrierName: passenger.carrierName,
				attached
			});
		}
		return out;
	}

	private resolve(
		objectId: string,
		jd: number,
		isPreferred?: (fitCenterNaif: number) => boolean,
		planner = false
	): ProbeLocation | null {
		const own = this.resolveOwn(objectId, jd, isPreferred, planner);
		if (own) return own;
		const carrier = this.carrierAt(objectId, jd);
		return carrier ? this.resolveOwn(carrier, jd, isPreferred, planner) : null;
	}

	/** Iterate zones in metadata order, returning the first record for
	 *  `objectId` whose sub-chunks cover `jd`. Falls through zones with no
	 *  covering record — handles cross-zone transitions (cruise → captured
	 *  orbit) so the renderer follows the live zone without a hidden frame. A
	 *  covering record in a preferred zone (`isPreferred`) always wins, e.g. a
	 *  Mars-flyby probe gets its Mars-relative fit when zoomed into Mars. */
	private resolveOwn(
		objectId: string,
		jd: number,
		isPreferred?: (fitCenterNaif: number) => boolean,
		planner = false
	): ProbeLocation | null {
		const et = jdToEt(jd);
		let firstMatch: ProbeLocation | null = null;
		for (const [zone, params] of this.zoneParams) {
			const chunkIdx = chunkIndexForJd(params, jd);
			const chunk = this.chunkFor(zone, chunkIdx, planner);
			if (!chunk) continue;
			for (const i of rowsFor(chunk, objectId)) {
				const probe = chunk.probes[i];
				if (!this.fitCenterCovered(probe)) break;
				const hasFlying = findSubChunkIndex(probe, et) >= 0;
				const landed = probe.landed;
				const hasLanded = landed !== undefined && et >= landed.startEt && et < landed.endEt;
				// Either path matches — the renderer dispatches between flying
				// sub-chunks (kepler/chebyshev) and the trailing landed record.
				if (!hasFlying && !hasLanded) continue;
				const loc: ProbeLocation = { zone, probe, params };
				if (isPreferred?.(params.fit_center_naif_id)) return loc;
				firstMatch ??= loc;
				break;
			}
		}
		return firstMatch;
	}

	/**
	 * Records of `objectId` fit against `frameKey` in the chunks held now (the
	 * clock's window and the planner's), with any coverage in `[fromEt, toEt]`,
	 * best first. This is the one rule the placer and the trail both pick
	 * records by: own records by zone in metadata order, then row; a carrier's
	 * records after them, over the ride only.
	 */
	framedRecords(objectId: string, frameKey: string, fromEt: number, toEt: number): FrameRecord[] {
		return this.framedAll(objectId, frameKey).filter((r) => inRange(r, fromEt, toEt));
	}

	/** {@link framedRecords} over every date: one list, the same object while
	 *  what it is built from holds, so a caller can key a cache on it. */
	framedHeld(objectId: string, frameKey: string): readonly FrameRecord[] {
		return this.framedAll(objectId, frameKey);
	}

	/**
	 * Hold the chunks of each zone over the ET range a trail reads there,
	 * past the clock's window. `owner` names the trail and its craft;
	 * `releaseChunks(owner)` drops the hold. A chunk known to hold no row of
	 * the craft (or of its carrier) is left out, at an end of a range or inside
	 * it: a stretch with no data asks for every zone of the frame, and most of
	 * them never had the craft.
	 *
	 * Where a range reaches past the clock's window, an end that moves inwards
	 * keeps the chunk it leaves until the range has moved
	 * {@link HOLD_SLACK_SHARE} of a chunk past it, so a clock scrubbed over the
	 * date where the window's start crosses a chunk edge does not fetch and
	 * drop that chunk on every pass. The chunk lies outside what the trail
	 * reads, so what it draws is the same either way, and no frame waits for
	 * it. A range inside the clock's window (a Sun-frame trail's) keeps
	 * nothing past it.
	 */
	holdTrail(owner: string, spans: ReadonlyMap<string, readonly [number, number]>): void {
		const asked = this.holdRanges;
		const read = this.readRanges;
		asked.clear();
		read.clear();
		const last = this.lastHolds.get(owner);
		for (const [zone, [fromEt, toEt]] of spans) {
			const params = this.zoneParams.get(zone);
			if (!params) continue;
			let lo = chunkIndexForEt(params, fromEt);
			let hi = chunkIndexForEt(params, toEt);
			read.set(zone, [lo, hi]);
			const had = last?.asked.get(zone);
			const shrinks = had !== undefined && (had[0] < lo || had[1] > hi);
			if (shrinks && (!this.inClockWindow(zone, lo) || !this.inClockWindow(zone, hi))) {
				const slack = HOLD_SLACK_SHARE * params.chunk_days * SECONDS_PER_DAY;
				if (had![0] < lo) lo = Math.max(had![0], chunkIndexForEt(params, fromEt - slack));
				if (had![1] > hi) hi = Math.min(had![1], chunkIndexForEt(params, toEt + slack));
			}
			asked.set(zone, [lo, hi]);
		}
		// Which chunks hold no row of the craft changes only when a chunk comes
		// or goes, or a ride (which adds the carrier's rows) or a warmed chunk
		// does.
		if (
			last &&
			last.version === this.version &&
			last.gen === this.heldGen &&
			sameRanges(last.asked, asked) &&
			sameRanges(last.read, read)
		) {
			return;
		}
		const carrier = this.carried.get(owner)?.carriedFrom.object_id;
		const lacks = (zone: string, idx: number) => {
			const ids = this.idsOf(zone, idx);
			return ids !== undefined && !ids.has(owner) && !(carrier && ids.has(carrier));
		};
		const ranges = new Map<string, [number, number]>();
		const skips = new Map<string, Set<number>>();
		const loose = new Map<string, Set<number>>();
		for (const [zone, [first, final]] of asked) {
			let lo = first;
			let hi = final;
			while (lo <= hi && lacks(zone, lo)) lo++;
			while (hi >= lo && lacks(zone, hi)) hi--;
			if (lo > hi) continue;
			ranges.set(zone, [lo, hi]);
			let skip: Set<number> | undefined;
			for (let idx = lo + 1; idx < hi; idx++) {
				if (lacks(zone, idx)) (skip ??= new Set()).add(idx);
			}
			if (skip) skips.set(zone, skip);
			// What the slack keeps, the trail does not read.
			const [rLo, rHi] = read.get(zone)!;
			let slack: Set<number> | undefined;
			for (let idx = lo; idx <= hi; idx++) {
				if (idx < rLo || idx > rHi) (slack ??= new Set()).add(idx);
			}
			if (slack) loose.set(zone, slack);
		}
		this.holdChunks(owner, ranges, skips, loose);
		this.lastHolds.set(owner, {
			asked: copyRanges(asked),
			read: copyRanges(read),
			version: this.version,
			gen: this.heldGen
		});
	}

	releaseChunks(owner: string): void {
		this.lastHolds.delete(owner);
		super.releaseChunks(owner);
	}

	/** Ids with rows in chunk `idx` of `zone`, once a chunk of it has been
	 *  read; a chunk the manifest lacks has none. */
	private idsOf(zone: string, idx: number): ReadonlySet<string> | undefined {
		const key = chunkKey(zone, idx);
		let ids = this.idsByChunk.get(key);
		if (ids) return ids;
		const params = this.zoneParams.get(zone);
		const chunk = this.chunkFor(zone, idx);
		if (chunk) ids = new Set(chunk.ids);
		else if (params && !this.isLoadable(params, idx)) ids = NO_IDS;
		else return undefined;
		this.idsByChunk.set(key, ids);
		return ids;
	}

	/** Zones that may hold a record of a probe in the frame of `frameKey`,
	 *  whether or not a chunk of it is held: those fit against the frame body,
	 *  and those fit against the same body as `headZone`, where a record is
	 *  stamped to the frame as the head's is (Vesta in both Sun-centred zones). */
	frameZones(frameKey: string, headZone: string): readonly string[] {
		const key = `${frameKey}|${headZone}`;
		let zones = this.zonesByFrame.get(key);
		if (!zones) {
			zones = [];
			const center = this.zoneParams.get(headZone)?.fit_center_naif_id;
			for (const [zone, params] of this.zoneParams) {
				const c = params.fit_center_naif_id;
				if (`naif-${c}` === frameKey || c === center) zones.push(zone);
			}
			this.zonesByFrame.set(key, zones);
		}
		return zones;
	}

	/** Of `zones`, those whose chunk at `et` is still to come, with its ET
	 *  start: a date no held record answers may be answered once it is in. */
	pendingAt(zones: readonly string[], et: number): PendingChunk[] {
		const out: PendingChunk[] = [];
		for (const zone of zones) {
			const params = this.zoneParams.get(zone);
			if (!params) continue;
			// Unclamped: a date outside the zone's chunks has none to come.
			const idx = chunkAtEt(params, et);
			if (this.chunkFor(zone, idx) || !this.toCome(zone, idx)) continue;
			out.push({ zone, fromEt: tdbJdToEt(params.start_jd + idx * params.chunk_days) });
		}
		return out;
	}

	/**
	 * The latest date in `[fromEt, toEt]` where `objectId` (or its carrier, over
	 * the ride) has a record not fit against `frameKey`, and its zone: where
	 * the craft has no data in the frame, that tells a craft elsewhere from a
	 * hole in its data. Reads the held chunks only.
	 */
	lastElsewhere(
		objectId: string,
		frameKey: string,
		fromEt: number,
		toEt: number
	): { et: number; zone: string } | null {
		const inFrame = new Set(this.framedAll(objectId, frameKey).map((r) => r.probe));
		const ride = this.carried.get(objectId)?.carriedFrom;
		const ids: [string, number, number][] = [[objectId, -Infinity, Infinity]];
		if (ride) {
			ids.push([ride.object_id, jdToEt(ride.start_jd), jdToEt(ride.end_jd + DETACH_GRACE_DAYS)]);
		}
		let best: { et: number; zone: string } | null = null;
		for (const [zone, params] of this.zoneParams) {
			const lo = Math.max(0, chunkIndexForEt(params, fromEt));
			const hi = Math.min(params.chunks - 1, chunkIndexForEt(params, toEt));
			for (let idx = lo; idx <= hi; idx++) {
				const chunk = this.chunkFor(zone, idx);
				if (!chunk) continue;
				for (const [id, rideFrom, rideTo] of ids) {
					const top = Math.min(toEt, rideTo);
					for (const row of rowsFor(chunk, id)) {
						const probe = chunk.probes[row];
						if (inFrame.has(probe)) continue;
						const at = latestCovered(probe, top);
						if (at >= Math.max(fromEt, rideFrom) && !(best && best.et >= at))
							best = { et: at, zone };
					}
				}
			}
		}
		return best;
	}

	/** The record and sub-chunk that answer for `objectId` at `et` in
	 *  `frameKey`, by the rule of {@link framedRecords}. */
	probeInFrame(objectId: string, et: number, frameKey: string): FrameFix | null {
		for (const record of this.framedAll(objectId, frameKey)) {
			if (et < record.fromEt || et >= record.toEt || !inRange(record, et, et)) continue;
			const subIdx = findSubChunkIndex(record.probe, et);
			if (subIdx >= 0) return { record, subIdx };
		}
		return null;
	}

	/** Every held record of `objectId` in `frameKey`, best first. Kept until
	 *  the held chunks, the rides, a fit centre's usability or a missing GM
	 *  change. */
	private framedAll(objectId: string, frameKey: string): HeldRecord[] {
		const gen = this.version + this.heldGen;
		if (gen !== this.framedGen) {
			this.framed.clear();
			this.framedGen = gen;
		}
		const key = `${objectId}|${frameKey}`;
		const hit = this.framed.get(key);
		if (hit && this.stillHolds(hit)) return hit.records;
		const entry: FramedEntry = { records: [], fitCenters: new Map(), missingGm: [] };
		this.collectFramed(objectId, frameKey, 0, -Infinity, Infinity, entry);
		const ride = this.carried.get(objectId)?.carriedFrom;
		if (ride) {
			const rideFrom = jdToEt(ride.start_jd);
			const rideTo = jdToEt(ride.end_jd + DETACH_GRACE_DAYS);
			this.collectFramed(ride.object_id, frameKey, 1e9, rideFrom, rideTo, entry);
		}
		entry.records.sort((a, b) => a.rank - b.rank);
		for (const r of entry.records) if (r.mu === 0) entry.missingGm.push(r);
		this.framed.set(key, entry);
		return entry.records;
	}

	private stillHolds(entry: FramedEntry): boolean {
		for (const [id, usable] of entry.fitCenters) {
			if ((this.fitCenterUsable?.(id) ?? true) !== usable) return false;
		}
		for (const r of entry.missingGm) if (gmOf(r) > 0) return false;
		return true;
	}

	private collectFramed(
		objectId: string,
		frameKey: string,
		rankBase: number,
		validFrom: number,
		validTo: number,
		entry: FramedEntry
	): void {
		let zoneNo = 0;
		for (const [zone, params] of this.zoneParams) {
			zoneNo++;
			for (const idx of this.heldIndices(zone)) {
				const chunk = this.chunks.get(zone)?.get(idx) ?? this.warmed.get(chunkKey(zone, idx));
				if (!chunk) continue;
				const rows = rowsFor(chunk, objectId);
				for (let r = 0; r < rows.length; r++) {
					const probe = chunk.probes[rows[r]];
					const fc = probe.fitCenter?.id;
					if (fc && this.fitCenterUsable) {
						const usable = this.fitCenterUsable(fc);
						entry.fitCenters.set(fc, usable);
						if (!usable) break;
					}
					if (probe.subStartEt.length === 0) continue;
					const jd = tdbToUtc(etToTdbJd(probe.subStartEt[0]));
					const primary = resolveProbePrimary(
						probe,
						jd,
						params.fit_center_naif_id,
						null,
						(id) => id === frameKey
					);
					if (primary?.id !== frameKey) continue;
					entry.records.push({
						probe,
						mu: primary.muKm3S2,
						rank: rankBase + (zoneNo * 1e4 + idx) * 64 + r,
						fromEt: validFrom,
						toEt: validTo,
						chunkS: params.chunk_days * SECONDS_PER_DAY,
						zone,
						params,
						idx,
						naifId: primary.naifId,
						spkid:
							fc === primary.id && probe.fitCenter?.idType === IdType.SPKID
								? probe.fitCenter.idValue
								: undefined
					});
				}
			}
		}
	}

	/** Indices of the held chunks of `zone`. */
	private heldIndices(zone: string): Set<number> {
		const out = new Set<number>(this.chunks.get(zone)?.keys() ?? []);
		const prefix = chunkKey(zone, 0).slice(0, -1);
		for (const key of this.warmed.keys()) {
			if (key.startsWith(prefix)) out.add(Number(key.slice(prefix.length)));
		}
		return out;
	}

	/** Stamped fit-center id of the record that would win for `objectId` at
	 *  `jd` were its body placeable, or null (no record / no stamp). Ungated
	 *  on purpose: it tells the scene which body to promote so the precise
	 *  fit can take over (Ryugu when Hayabusa2 is focused). */
	stampedFitCenterAt(objectId: string, jd: number): string | null {
		const own = this.stampedFitCenterAtOwn(objectId, jd);
		if (own !== null) return own;
		const carrier = this.carrierAt(objectId, jd);
		return carrier ? this.stampedFitCenterAtOwn(carrier, jd) : null;
	}

	private stampedFitCenterAtOwn(objectId: string, jd: number): string | null {
		const et = jdToEt(jd);
		for (const [zone, params] of this.zoneParams) {
			const chunkIdx = chunkIndexForJd(params, jd);
			const chunk = this.chunkFor(zone, chunkIdx);
			if (!chunk) continue;
			for (const i of rowsFor(chunk, objectId)) {
				const probe = chunk.probes[i];
				if (findSubChunkIndex(probe, et) < 0) break;
				return probe.fitCenter?.id ?? null;
			}
		}
		return null;
	}

	/** The body `objectId` stands on at `jd`. Null when it flies, or when no
	 *  loaded chunk holds it at that date. */
	landingBodyAt(objectId: string, jd: number): string | null {
		const probe = this.probe(objectId, jd);
		return probe?.landed && isLandedAt(probe, jd) ? `naif-${probe.landed.bodyNaifId}` : null;
	}

	/** Parsed probe record for `objectId` at `jd`, across every loaded zone.
	 *  Returns null if no zone's chunk for jd lists this probe. */
	probe(
		objectId: string,
		jd: number,
		isPreferred?: (fitCenterNaif: number) => boolean
	): Probe | null {
		return this.resolve(objectId, jd, isPreferred)?.probe ?? null;
	}

	/** Parsed probe record + zone fit-center NAIF ID at `jd`. Use this when the
	 *  caller needs to follow cross-zone transitions (e.g. cruise → captured
	 *  orbit changes the fit center from Sun to a planet, and Kepler-pure mean
	 *  motion `sqrt(mu/a³)` is mu-sensitive). */
	probeWithCenter(
		objectId: string,
		jd: number,
		isPreferred?: (fitCenterNaif: number) => boolean
	): { probe: Probe; fitCenterNaifId: number } | null {
		const loc = this.resolve(objectId, jd, isPreferred);
		if (!loc) return null;
		return { probe: loc.probe, fitCenterNaifId: loc.params.fit_center_naif_id };
	}

	/** {@link probeWithCenter} for the trip planner, which also reads the
	 *  chunks it pinned: the window may have dropped them since it asked. */
	probeForPlanner(objectId: string, jd: number): { probe: Probe; fitCenterNaifId: number } | null {
		const loc = this.resolve(objectId, jd, undefined, true);
		if (!loc) return null;
		return { probe: loc.probe, fitCenterNaifId: loc.params.fit_center_naif_id };
	}

	/** Parent-relative probe position in km at `jd`, with `mu` (km³/s²) of the
	 *  zone's fit center supplied by the caller. Returns null if the probe
	 *  isn't loaded or jd is outside any sub-chunk's window. */
	positionKm(
		objectId: string,
		jd: number,
		muKm3S2: number,
		isPreferred?: (fitCenterNaif: number) => boolean
	): [number, number, number] | null {
		const loc = this.resolve(objectId, jd, isPreferred);
		if (!loc) return null;
		return probePositionKm(loc.probe, jd, muKm3S2);
	}

	/** Parent-relative probe position in Three.js scene units. */
	positionScene(
		objectId: string,
		jd: number,
		muKm3S2: number,
		isPreferred?: (fitCenterNaif: number) => boolean
	): [number, number, number] | null {
		const loc = this.resolve(objectId, jd, isPreferred);
		if (!loc) return null;
		return probePositionScene(loc.probe, jd, muKm3S2);
	}

	/**
	 * Planetary-system barycenter NAIF the probe is inside, or `null` for
	 * heliocentric cruise / unknown. An interplanetary record covering `jd`
	 * decides by its `systemIntervals`, a miss meaning cruise. Where none
	 * covers it (an orbiter past the end of its cruise record, in the chunk of
	 * its arrival year), the planet zones decide, the barycenter being
	 * `floor(fit_center_naif_id / 100)` (199→1, 499→4, …).
	 */
	containingSystemAt(probeId: string, jd: number): number | null {
		const own = this.containingSystemAtOwn(probeId, jd);
		if (own !== null) return own;
		const carrier = this.carrierAt(probeId, jd);
		return carrier ? this.containingSystemAtOwn(carrier, jd) : null;
	}

	private containingSystemAtOwn(probeId: string, jd: number): number | null {
		const et = jdToEt(jd);
		const interParams = this.zoneParams.get(INTERPLANETARY_ZONE);
		if (interParams) {
			const chunkIdx = chunkIndexForJd(interParams, jd);
			const chunk = this.chunks.get(INTERPLANETARY_ZONE)?.get(chunkIdx);
			if (chunk) {
				for (const i of rowsFor(chunk, probeId)) {
					const probe = chunk.probes[i];
					for (const iv of probe.systemIntervals) {
						if (et >= iv.startEt && et < iv.endEt) return iv.systemNaifId;
					}
					if (findSubChunkIndex(probe, et) >= 0) return null;
				}
			}
		}
		for (const [zone, params] of this.zoneParams) {
			// Sun-centered zones (small-bodies) have no containing planetary system.
			if (zone === INTERPLANETARY_ZONE || params.fit_center_naif_id === 10) continue;
			const chunkIdx = chunkIndexForJd(params, jd);
			const chunk = this.chunks.get(zone)?.get(chunkIdx);
			if (!chunk) continue;
			for (const i of rowsFor(chunk, probeId)) {
				return Math.floor(params.fit_center_naif_id / 100);
			}
		}
		return null;
	}

	/**
	 * True when the probe has a heliocentric (interplanetary) fit covering `jd` —
	 * flyby and cruise probes do (Sun-relative fit even inside a planet's Hill
	 * sphere); a captured orbiter, emitted only to its planet zone, does not.
	 */
	hasHeliocentricFit(objectId: string, jd: number): boolean {
		if (this.hasHeliocentricFitOwn(objectId, jd)) return true;
		const carrier = this.carrierAt(objectId, jd);
		return carrier !== null && this.hasHeliocentricFitOwn(carrier, jd);
	}

	private hasHeliocentricFitOwn(objectId: string, jd: number): boolean {
		const params = this.zoneParams.get(INTERPLANETARY_ZONE);
		if (!params) return false;
		const chunkIdx = chunkIndexForJd(params, jd);
		const chunk = this.chunks.get(INTERPLANETARY_ZONE)?.get(chunkIdx);
		if (!chunk) return false;
		const et = jdToEt(jd);
		for (const i of rowsFor(chunk, objectId)) {
			if (findSubChunkIndex(chunk.probes[i], et) >= 0) return true;
		}
		return false;
	}
}

/** The latest date at or before `et` that `probe`'s sub-chunks with a place
 *  to give cover, or -Infinity: an uncoverable one is a hole there too. */
function latestCovered(probe: Probe, et: number): number {
	const { subStartEt: starts, subEndEt: ends } = probe;
	const subs = probe.subChunks;
	for (let i = ends.length - 1; i >= 0; i--) {
		if (starts[i] > et || subs[i].method === PROBE_METHOD_UNCOVERABLE) continue;
		return Math.min(et, ends[i]);
	}
	return -Infinity;
}

/** A chunk still to come ({@link ProbeStore.pendingAt}). */
export interface PendingChunk {
	zone: string;
	fromEt: number;
}

/** The best record of `records` (sorted by rank) whose sub-chunks cover `et`. */
export function pickFrameFix(records: readonly FrameRecord[], et: number): FrameFix | null {
	for (const record of records) {
		if (et < record.fromEt || et >= record.toEt) continue;
		const subIdx = findSubChunkIndex(record.probe, et);
		if (subIdx >= 0) return { record, subIdx };
	}
	return null;
}

function sameRanges(
	a: ReadonlyMap<string, readonly [number, number]>,
	b: ReadonlyMap<string, readonly [number, number]>
): boolean {
	if (a.size !== b.size) return false;
	for (const [zone, r] of b) {
		const q = a.get(zone);
		if (!q || q[0] !== r[0] || q[1] !== r[1]) return false;
	}
	return true;
}

function copyRanges(
	m: ReadonlyMap<string, readonly [number, number]>
): Map<string, [number, number]> {
	const out = new Map<string, [number, number]>();
	for (const [zone, [a, b]] of m) out.set(zone, [a, b]);
	return out;
}

/** Share of a zone's chunk a hold's end keeps the chunk it moved off for
 *  ({@link ProbeStore.holdTrail}). */
const HOLD_SLACK_SHARE = 1 / 16;

/** Heliocentric catch-all zone. Its records carry the `systemIntervals`
 *  annotation that drives flyby focus + visibility. */
const INTERPLANETARY_ZONE = 'probes/interplanetary';

const NO_ROWS: readonly number[] = [];
const NO_IDS: ReadonlySet<string> = new Set();
/** Per-chunk id → rows index, built on first use. A probe can hold several
 *  records in one chunk, so callers walk the rows in file order. */
const rowIndex = new WeakMap<FetchedProbes, Map<string, number[]>>();
function rowsFor(chunk: FetchedProbes, id: string): readonly number[] {
	let index = rowIndex.get(chunk);
	if (!index) {
		index = new Map();
		for (let i = 0; i < chunk.ids.length; i++) {
			const rows = index.get(chunk.ids[i]);
			if (rows) rows.push(i);
			else index.set(chunk.ids[i], [i]);
		}
		rowIndex.set(chunk, index);
	}
	return index.get(id) ?? NO_ROWS;
}
