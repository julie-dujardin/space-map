/**
 * The chunk window behind `ChebyshevStore` and `ProbeStore`: per zone, the
 * chunk covering the clock plus one neighbour either side. Owners such as
 * visible trails can hold more chunks of a zone (see {@link holdChunks}).
 * Every other chunk is dropped, because each parsed chunk keeps its
 * coefficient buffers.
 *
 * Subclasses supply the fetch and say which chunk indices exist. How a chunk
 * is queried stays theirs.
 */

import { chunkIndexForJd, type ChunkRange } from '#lib/fetch/metadata.ts';
import { RetryBackoff, isLasting } from '#lib/fetch/retry-backoff.ts';

const NEIGHBOR_WINDOW = 1;
/** Most chunks per zone that owners hold past the clock's window. */
export const MAX_HELD_PER_ZONE = 8;

/** Shared across every pass with nothing in flight, of which there is one
 *  per frame. */
const RESOLVED: Promise<void> = Promise.resolve();

/** Cache key for one chunk of one zone. */
export function chunkKey(zone: string, chunkIdx: number): string {
	return `${zone}:${chunkIdx}`;
}

export abstract class ChunkWindow<TChunk, TParams extends ChunkRange> {
	/** `zone → chunkIdx → parsed chunk`. */
	protected readonly chunks = new Map<string, Map<number, TChunk>>();
	/** In-flight loads keyed by {@link chunkKey}, so concurrent passes (one per
	 *  frame, among others) don't kick off duplicate fetches. */
	protected readonly inflight = new Map<string, Promise<void>>();
	/** Chunks whose last load failed. {@link ensure} does not ask for one again
	 *  before its wait is over: it runs every frame. */
	private readonly retries = new RetryBackoff<string>(() => {
		this.retryDue = true;
		this._version++;
	});
	/** A wait ended since the last pass. */
	private retryDue = false;
	/** Last jd of a pass — {@link ensure} skips one when nothing changed. */
	private lastEnsuredJd: number = NaN;
	/** Bumped when the resident set changes (a chunk arrived or left), a load
	 *  fails or a failed chunk can be asked for again. The renderer watches
	 *  it, so a clock that stands still gets a position pass. */
	private _version = 0;
	/** Chunk ranges per zone that each owner holds: `owner → zone → [first, last]`. */
	private readonly ownerHolds = new Map<string, Map<string, [number, number]>>();
	/** Chunks inside an owner's ranges it does not hold: `owner → zone → idx`. */
	private readonly ownerSkips = new Map<string, ReadonlyMap<string, ReadonlySet<number>>>();
	/** Chunks an owner keeps but reads nothing from: no frame waits for them. */
	private readonly ownerLoose = new Map<string, ReadonlyMap<string, ReadonlySet<number>>>();
	/** Owners whose holds are kept while they are not drawn (see
	 *  {@link setHoldShown}). */
	private readonly hiddenOwners = new Set<string>();
	/** Held chunk indices per zone outside the clock's window, capped: `load`
	 *  ranks those of shown owners first, each nearest the clock first, and
	 *  is what is loaded and waited for; `keep` ranks every owner as shown,
	 *  so a hidden owner keeps what it has through its grace. Built on
	 *  demand; null when a hold or a centre moved. */
	private held: Map<string, { load: Set<number>; keep: Set<number> }> | null = null;
	/** Clock chunk per zone at the last pass. */
	private readonly centers = new Map<string, number>();
	/** Settles when the clock's chunks of the last pass are in. Held chunks
	 *  load after them. */
	private clockDone: Promise<void> = RESOLVED;
	/** Keys of the chunks {@link request} asked for: a scene waits on them to
	 *  move the clock there, so they stay until the pass after they land. */
	private readonly waitedFor = new Set<string>();

	constructor(protected readonly zoneParams: Map<string, TParams>) {}

	get version(): number {
		return this._version;
	}

	zones(): string[] {
		return Array.from(this.zoneParams.keys());
	}

	/**
	 * Keep the window on `jd`: load the chunks covering it, and warm their
	 * neighbours, for every zone. Idempotent, safe to call every frame.
	 */
	ensure(jd: number): void {
		if (jd === this.lastEnsuredJd && !this.retryDue) return;
		void this.pass(jd, false);
	}

	/**
	 * The chunks covering `jd`, for a caller that waits for them: position
	 * queries at `jd` are good when it resolves. It asks at once for a chunk
	 * that failed, whatever its wait, and rejects when one does not load.
	 *
	 * The wait is for the current chunks only: the neighbours are a warm-up and
	 * must not hold the first frame.
	 */
	load(jd: number): Promise<void> {
		return this.pass(jd, true);
	}

	/** Move the window to `jd`. `now` asks for a failed chunk inside its wait. */
	private pass(jd: number, now: boolean): Promise<void> {
		this.lastEnsuredJd = jd;
		this.retryDue = false;
		for (const key of this.waitedFor) if (!this.inflight.has(key)) this.waitedFor.delete(key);
		const jobs: Promise<void>[] = [];
		const neighbors: [zone: string, params: TParams, idx: number][] = [];
		for (const [zone, params] of this.zoneParams) {
			const center = chunkIndexForJd(params, jd);
			if (this.centers.get(zone) !== center) {
				this.centers.set(zone, center);
				this.held = null;
			}
			if (this.isLoadable(params, center)) {
				const job = this.loadChunk(zone, params, center, 'high', now);
				if (job) jobs.push(job);
			}
			for (let d = -NEIGHBOR_WINDOW; d <= NEIGHBOR_WINDOW; d++) {
				const idx = center + d;
				if (d === 0 || idx < 0 || idx >= params.chunks) continue;
				if (this.isLoadable(params, idx)) neighbors.push([zone, params, idx]);
			}
			this.evictOutsideWindow(zone, center);
		}
		const done = jobs.length > 0 ? Promise.all(jobs).then(() => undefined) : RESOLVED;
		this.clockDone = done.catch(() => {});
		// Neighbours start once the current chunks are in: launched together they
		// share the link, and a boot on a slow one waits for the whole set. The
		// catch also answers for `ensure`, which does not read the outcome.
		void this.clockDone.then(() => {
			for (const [zone, params, idx] of neighbors) {
				this.loadChunk(zone, params, idx, 'low')?.catch(() => {});
			}
			this.loadHeld();
		});
		return done;
	}

	/**
	 * Keep the chunks of `ranges` (`zone → [first, last]` chunk index) while
	 * `owner` holds them, past the clock's window. They load at low priority
	 * after the clock's chunks. Per zone at most {@link MAX_HELD_PER_ZONE} of
	 * all owners' chunks are held: those of shown owners first, each nearest
	 * the clock first. `skip` names chunks inside the ranges the owner does
	 * not hold, `loose` those it keeps but reads nothing from, which no frame
	 * waits for. The owner is shown from here on. Cheap when the ranges are
	 * the ones held already.
	 */
	holdChunks(
		owner: string,
		ranges: Map<string, [number, number]>,
		skip: ReadonlyMap<string, ReadonlySet<number>> = NO_SKIPS,
		loose: ReadonlyMap<string, ReadonlySet<number>> = NO_SKIPS
	): void {
		const had = this.ownerHolds.get(owner);
		if (
			had &&
			sameRanges(had, ranges) &&
			sameSkips(this.ownerSkips.get(owner) ?? NO_SKIPS, skip) &&
			sameSkips(this.ownerLoose.get(owner) ?? NO_SKIPS, loose)
		) {
			return this.setHoldShown(owner, true);
		}
		if (ranges.size === 0) return this.releaseChunks(owner);
		// The caller may reuse its maps.
		const copy = new Map<string, [number, number]>();
		for (const [zone, [a, b]] of ranges) copy.set(zone, [a, b]);
		this.ownerHolds.set(owner, copy);
		setSkips(this.ownerSkips, owner, skip);
		setSkips(this.ownerLoose, owner, loose);
		this.hiddenOwners.delete(owner);
		this.holdsChanged();
	}

	/** Drop what `owner` holds. Its chunks go unless another owner or the
	 *  clock's window keeps them. */
	releaseChunks(owner: string): void {
		this.hiddenOwners.delete(owner);
		this.ownerSkips.delete(owner);
		this.ownerLoose.delete(owner);
		if (!this.ownerHolds.delete(owner)) return;
		this.holdsChanged();
	}

	/** Whether `owner` is drawn. A hidden owner keeps its hold, which after a
	 *  move of the clock may lie nearer it than what a shown one reads: under
	 *  the cap what it does not have yet comes after every shown owner, and
	 *  what it has stays. */
	setHoldShown(owner: string, shown: boolean): void {
		if (shown ? !this.hiddenOwners.delete(owner) : this.hiddenOwners.has(owner)) return;
		if (!shown) this.hiddenOwners.add(owner);
		if (this.ownerHolds.has(owner)) this.holdsChanged();
	}

	/** A chunk of another owner that the cap kept out may come in, and a still
	 *  clock runs no pass to ask for it. */
	private holdsChanged(): void {
		this.held = null;
		this.evictUnheld();
		void this.clockDone.then(() => this.loadHeld());
	}

	/** Held chunk indices of `zone` outside the clock's window, to load. */
	private heldIn(zone: string): Set<number> {
		return this.heldSets(zone).load;
	}

	private heldSets(zone: string): { load: Set<number>; keep: Set<number> } {
		this.held ??= new Map();
		let sets = this.held.get(zone);
		if (sets) return sets;
		const load = this.rankHeld(zone, (owner) => this.hiddenOwners.has(owner));
		const anyHidden = [...this.hiddenOwners].some((o) => this.ownerHolds.get(o)?.has(zone));
		sets = { load, keep: anyHidden ? this.rankHeld(zone, () => false) : load };
		this.held.set(zone, sets);
		return sets;
	}

	/** Up to the cap of `zone`'s held chunks, the owners `later` names after
	 *  the rest, each tier nearest the clock first. */
	private rankHeld(zone: string, later: (owner: string) => boolean): Set<number> {
		const params = this.zoneParams.get(zone);
		const center = this.centers.get(zone);
		const want: number[] = [];
		if (params && center !== undefined) {
			for (const tierLater of [false, true]) {
				const from = want.length;
				for (const [owner, ranges] of this.ownerHolds) {
					const r = ranges.get(zone);
					if (!r || later(owner) !== tierLater) continue;
					const skip = this.ownerSkips.get(owner)?.get(zone);
					for (let idx = Math.max(r[0], 0); idx <= Math.min(r[1], params.chunks - 1); idx++) {
						if (Math.abs(idx - center) <= NEIGHBOR_WINDOW || want.includes(idx)) continue;
						if (skip?.has(idx)) continue;
						if (this.isLoadable(params, idx)) want.push(idx);
					}
				}
				const tier = want.splice(from);
				tier.sort((a, b) => Math.abs(a - center) - Math.abs(b - center) || b - a);
				want.push(...tier);
			}
		}
		return new Set(want.slice(0, MAX_HELD_PER_ZONE));
	}

	private loadHeld(): void {
		if (this.ownerHolds.size === 0) return;
		for (const [zone, params] of this.zoneParams) {
			for (const idx of this.heldIn(zone)) {
				this.loadChunk(zone, params, idx, 'low', false, true)?.catch(() => {});
			}
		}
	}

	private evictUnheld(): void {
		for (const [zone, center] of this.centers) this.evictOutsideWindow(zone, center);
	}

	/** Load the chunks covering `jd` and leave the window where it is: a scene
	 *  that waits for them still reads the date it shows. The scene waits, so
	 *  a chunk that failed is asked for at once, whatever its wait. */
	request(jd: number): void {
		for (const [zone, params] of this.zoneParams) {
			const idx = chunkIndexForJd(params, jd);
			if (!this.isLoadable(params, idx)) continue;
			this.waitedFor.add(chunkKey(zone, idx));
			this.loadChunk(zone, params, idx, 'high', true)?.catch(() => {});
		}
	}

	/** True while a chunk that covers `jd` is on its way: of `zone`, or of any
	 *  zone. A chunk nobody asked for is not on its way. */
	loadingAt(jd: number, zone?: string): boolean {
		if (this.inflight.size === 0) return false;
		for (const [name, params] of this.zoneParams) {
			if (zone !== undefined && name !== zone) continue;
			if (this.inflight.has(chunkKey(name, chunkIndexForJd(params, jd)))) return true;
		}
		return false;
	}

	/** True while a chunk that covers `jd` is not there yet and is still to
	 *  come: on its way, or waiting to be asked for again after a failure. Its
	 *  bodies have no place for now, which is not the same as no data. */
	awaitedAt(jd: number, zone?: string): boolean {
		for (const [name, params] of this.zoneParams) {
			if (zone !== undefined && name !== zone) continue;
			const key = chunkKey(name, chunkIndexForJd(params, jd));
			if (this.inflight.has(key) || this.retries.waiting(key)) return true;
		}
		return false;
	}

	/**
	 * True while a chunk the window keeps is still to come: one of the clock's
	 * window, one an owner holds, or one a scene waits for, which is not there
	 * and not given up on. A frame that must show what a settled load shows
	 * waits for this, through a failed chunk's wait and next try; a chunk given
	 * up on is not waited for, or a missing file would hold it for good.
	 * `shown` names the owners the frame draws: a hidden one keeps its chunks
	 * for a while, and nothing it holds is waited for.
	 */
	loadsPending(shown: (owner: string) => boolean = () => true): boolean {
		const awaited = (zone: string, idx: number) =>
			!this.isResident(zone, idx) && !this.retries.gaveUp(chunkKey(zone, idx));
		for (const [zone, params] of this.zoneParams) {
			const center = this.centers.get(zone);
			if (center === undefined) continue;
			for (let d = -NEIGHBOR_WINDOW; d <= NEIGHBOR_WINDOW; d++) {
				const idx = center + d;
				if (idx < 0 || idx >= params.chunks || !this.isLoadable(params, idx)) continue;
				if (awaited(zone, idx)) return true;
			}
			if (this.ownerHolds.size > 0) {
				for (const idx of this.heldIn(zone)) {
					if (awaited(zone, idx) && this.heldByShown(zone, idx, shown)) return true;
				}
			}
		}
		for (const key of this.waitedFor) {
			if (this.inflight.has(key) && !this.retries.gaveUp(key)) return true;
		}
		return false;
	}

	/**
	 * Keys of the chunks {@link loadsPending} would wait for but for having
	 * given up on them: a frame drawn now lacks them, and a later try may
	 * still bring them.
	 */
	givenUp(shown: (owner: string) => boolean = () => true): string[] {
		const out: string[] = [];
		if (this.retries.size === 0) return out;
		const lacks = (zone: string, idx: number) =>
			!this.isResident(zone, idx) && this.retries.gaveUp(chunkKey(zone, idx));
		for (const [zone, params] of this.zoneParams) {
			const center = this.centers.get(zone);
			if (center === undefined) continue;
			for (let d = -NEIGHBOR_WINDOW; d <= NEIGHBOR_WINDOW; d++) {
				const idx = center + d;
				if (idx < 0 || idx >= params.chunks || !this.isLoadable(params, idx)) continue;
				if (lacks(zone, idx)) out.push(chunkKey(zone, idx));
			}
			if (this.ownerHolds.size > 0) {
				for (const idx of this.heldIn(zone)) {
					if (lacks(zone, idx) && this.heldByShown(zone, idx, shown)) out.push(chunkKey(zone, idx));
				}
			}
		}
		for (const key of this.waitedFor) {
			if (this.retries.gaveUp(key) && !out.includes(key)) out.push(key);
		}
		return out;
	}

	private heldByShown(zone: string, idx: number, shown: (owner: string) => boolean): boolean {
		for (const [owner, ranges] of this.ownerHolds) {
			const r = ranges.get(zone);
			if (!r || idx < r[0] || idx > r[1] || !shown(owner)) continue;
			if (this.ownerSkips.get(owner)?.get(zone)?.has(idx)) continue;
			if (!this.ownerLoose.get(owner)?.get(zone)?.has(idx)) return true;
		}
		return false;
	}

	/** Chunk `idx` of `zone` is not here but still to come: the window keeps
	 *  it or a load of it is in flight, and it is not given up on. What it
	 *  holds is unknown until then, which is not the same as no data. */
	protected toCome(zone: string, idx: number): boolean {
		const params = this.zoneParams.get(zone);
		if (!params || idx < 0 || idx >= params.chunks || !this.isLoadable(params, idx)) return false;
		const key = chunkKey(zone, idx);
		if (this.isResident(zone, idx) || this.retries.gaveUp(key)) return false;
		return this.inflight.has(key) || this.wanted(zone, this.centers.get(zone), idx);
	}

	/** The clock's window of `zone` at the last pass holds chunk `idx`. */
	protected inClockWindow(zone: string, idx: number): boolean {
		const center = this.centers.get(zone);
		return center !== undefined && Math.abs(idx - center) <= NEIGHBOR_WINDOW;
	}

	protected isResident(zone: string, chunkIdx: number): boolean {
		return this.chunks.get(zone)?.has(chunkIdx) ?? false;
	}

	private evictOutsideWindow(zone: string, center: number): void {
		const zoneMap = this.chunks.get(zone);
		if (!zoneMap) return;
		for (const idx of zoneMap.keys()) {
			if (this.wanted(zone, center, idx)) continue;
			zoneMap.delete(idx);
			this._version++;
		}
	}

	/** The clock's window, an owner or a waiting scene keeps the chunk. */
	private wanted(zone: string, center: number | undefined, idx: number): boolean {
		if (center !== undefined && Math.abs(idx - center) <= NEIGHBOR_WINDOW) return true;
		if (this.ownerHolds.size > 0) {
			const { load, keep } = this.heldSets(zone);
			if (load.has(idx) || keep.has(idx)) return true;
		}
		return this.waitedFor.size > 0 && this.waitedFor.has(chunkKey(zone, idx));
	}

	/** The load of a chunk, in flight or started here. Null when there is none
	 *  to wait on: the chunk is resident, or it failed and waits for its retry
	 *  (`now` starts it all the same). */
	protected loadChunk(
		zone: string,
		params: TParams,
		chunkIdx: number,
		priority: RequestPriority,
		now = false,
		forHold = false
	): Promise<void> | null {
		if (this.isResident(zone, chunkIdx)) return null;
		const key = chunkKey(zone, chunkIdx);
		const existing = this.inflight.get(key);
		if (existing) return existing;
		if (!now && this.retries.waiting(key)) return null;
		return this.track(key, this.fetchAndStore(zone, params, chunkIdx, priority, forHold));
	}

	/** Hold `job` as the load in flight for `key`, and keep its outcome for
	 *  the retry wait. */
	protected track(key: string, job: Promise<void>): Promise<void> {
		this.inflight.set(key, job);
		this.retries.trying(key);
		const settle = (ok: boolean, lasting = false): void => {
			if (this.inflight.get(key) === job) this.inflight.delete(key);
			if (ok) this.retries.clear(key);
			else {
				this.retries.fail(key, lasting);
				// A chunk given up on reads as no data from here on.
				this._version++;
			}
		};
		job.then(
			() => settle(true),
			(error: unknown) => {
				// The frame loop reads no outcome: without this line a chunk that
				// never loads is asked for again and again with nothing to show.
				console.warn(`[position] chunk ${key} did not load:`, error);
				settle(false, isLasting(error));
			}
		);
		return job;
	}

	/** `forHold`: loaded for an owner, so dropped on arrival when nothing
	 *  wants it any more; a paused clock runs no pass to evict it. A chunk
	 *  dropped so is no longer still to come, which a reader that stopped at
	 *  it learns from the version. */
	private async fetchAndStore(
		zone: string,
		params: TParams,
		chunkIdx: number,
		priority: RequestPriority,
		forHold: boolean
	): Promise<void> {
		const chunk = await this.fetchChunk(zone, params, chunkIdx, priority);
		this.landed?.(zone, chunkIdx, chunk);
		if (forHold && !this.wanted(zone, this.centers.get(zone), chunkIdx)) {
			this._version++;
			return;
		}
		this.keep(zone, chunkIdx, chunk);
	}

	/** A chunk the window loaded has arrived, whether or not it keeps it: a
	 *  subclass that waited on that load takes what it waited for. */
	protected landed?(zone: string, chunkIdx: number, chunk: TChunk): void;

	/** Keep a chunk a subclass loaded for itself, if the window wants it now:
	 *  a pass that found that load in flight waited on it instead of its own. */
	protected adopt(zone: string, chunkIdx: number, chunk: TChunk): void {
		if (this.wanted(zone, this.centers.get(zone), chunkIdx)) this.keep(zone, chunkIdx, chunk);
	}

	private keep(zone: string, chunkIdx: number, chunk: TChunk): void {
		let zoneMap = this.chunks.get(zone);
		if (!zoneMap) this.chunks.set(zone, (zoneMap = new Map()));
		zoneMap.set(chunkIdx, chunk);
		this._version++;
	}

	/** Whether a file exists for `chunkIdx`, consulted before any GET. */
	protected abstract isLoadable(params: TParams, chunkIdx: number): boolean;

	/** `priority` is high for a chunk the current frame needs, low for a
	 *  neighbour warmed behind it. */
	protected abstract fetchChunk(
		zone: string,
		params: TParams,
		chunkIdx: number,
		priority: RequestPriority
	): Promise<TChunk>;
}

const NO_SKIPS: ReadonlyMap<string, ReadonlySet<number>> = new Map();

/** `owner`'s entry in `into`: a copy of `sets`, none where it is empty. */
function setSkips(
	into: Map<string, ReadonlyMap<string, ReadonlySet<number>>>,
	owner: string,
	sets: ReadonlyMap<string, ReadonlySet<number>>
): void {
	if (sets.size === 0) {
		into.delete(owner);
		return;
	}
	const copy = new Map<string, ReadonlySet<number>>();
	for (const [zone, s] of sets) copy.set(zone, new Set(s));
	into.set(owner, copy);
}

function sameSkips(
	a: ReadonlyMap<string, ReadonlySet<number>>,
	b: ReadonlyMap<string, ReadonlySet<number>>
): boolean {
	if (a.size !== b.size) return false;
	for (const [zone, s] of b) {
		const q = a.get(zone);
		if (!q || q.size !== s.size) return false;
		for (const idx of s) if (!q.has(idx)) return false;
	}
	return true;
}

function sameRanges(a: Map<string, [number, number]>, b: Map<string, [number, number]>): boolean {
	if (a.size !== b.size) return false;
	for (const [zone, r] of b) {
		const q = a.get(zone);
		if (!q || q[0] !== r[0] || q[1] !== r[1]) return false;
	}
	return true;
}
