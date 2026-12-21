import {
	ObjectType,
	isAsteroid,
	isExoplanet,
	isExtrasolar,
	type BodyData,
	type PositionedBody
} from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { MinorBucket } from '#lib/fetch/position/minor-columns.ts';
import type { LabelMap } from '#lib/fetch/position/labels.ts';
import { EARTH_ID, SSB_ID, SUN_ID, dominantPlanetId } from '#lib/constants.ts';

/** True if parentId is a top-level parent (SSB or Sun), not a planetary system. */
export function isTopLevelParent(parentId: string): boolean {
	return parentId === SSB_ID || parentId === SUN_ID;
}

/** The body whose halo a barycenter's would sit on top of when the two are
 *  too close to tell apart on screen: the dominant planet, or the Sun for the
 *  SSB. Null for anything that isn't a barycenter. */
export function barycenterPrimaryId(id: string): string | null {
	if (id === SSB_ID) return SUN_ID;
	return dominantPlanetId(id);
}

/** The physical body a focused object could clip into: its direct parent,
 *  resolved to dominant planet. Undefined for Sun/SSB orbiters — too far to reach. */
export function collisionParentId(parentId: string): string | undefined {
	if (isTopLevelParent(parentId)) return undefined;
	return dominantPlanetId(parentId) ?? parentId;
}

/** Give `held` the row a loader just read for the same object. The scene keeps
 *  the object it holds: the renderer and the drawer refer to it. */
export function adoptRow(held: PositionedBody, fresh: PositionedBody): void {
	// A stand-in's elements are its own row, and leave with it.
	if (fresh.orbitElements !== undefined || held.orbitElements === held.data) {
		held.orbitElements = fresh.orbitElements;
	}
	held.data = fresh.data;
	held.orbitCenterId = fresh.orbitCenterId ?? held.orbitCenterId;
	held.trailAnchorId = fresh.trailAnchorId;
}

/** Extrasolar objects kept for lookups by id. */
export const EXTRASOLAR_KEPT = 64;

/** Who keeps an object with `pinExtrasolarFor`. */
export type ExtrasolarHolder = 'trip' | 'hole' | 'ladder';

/**
 * The scene's body store: every loaded `PositionedBody` plus the parent/child
 * graph. Loaders write through it; visibility and per-frame loops read from it.
 * It holds one object per id: a second row for an object refreshes the first.
 */
export class BodyIndex {
	/** All major-tier bodies, keyed by object id. */
	readonly bodiesById = new Map<string, PositionedBody>();

	/** Promoted-for-render subset of `bodiesById`, excluding barycenters,
	 *  Lagrange points, and SPICE probes — keeps the renderer's hot loops small. */
	majorBodies: PositionedBody[] = [];

	/** Per-zone asteroid buckets. Each {@link MinorBucket} materializes a
	 *  `PositionedBody` on demand so ~1.3M dots render off the worker SoA
	 *  without allocating objects. `small_body_moons` ride here too. */
	asteroidBodiesByZone = new Map<string, MinorBucket>();

	/** Per-parent spacecraft buckets. Earth sats/debris stay on this AoS path
	 *  (small count, plus ZoneRefresher's hot-reload/group-filter machinery)
	 *  rather than a {@link MinorBucket}. */
	spacecraftByParent = new Map<string, Map<string, PositionedBody>>();

	/** Extrasolar objects looked up for a page, by id and by any alias that led
	 *  to one. Kept off `bodiesById`: they have a
	 *  fixed place and nothing per frame. */
	private readonly extrasolar = new Map<string, PositionedBody>();
	/** Extrasolar objects that planets orbit now: they stay past the LRU. */
	private pinnedExtrasolar: ReadonlySet<string> = new Set();
	/** The objects of each holder: see `pinExtrasolarFor`. */
	private readonly heldExtrasolar = new Map<ExtrasolarHolder, readonly string[]>();

	/** Planets of the loaded planetary systems, by id. Off `bodiesById` too:
	 *  the renderer draws the ones of the focused system. */
	private readonly exoplanets = new Map<string, PositionedBody>();
	/** Alias planet IDs that a navigation named → the live planet ID. By ID, so
	 *  an alias follows its planet when the system drops and loads again. */
	private readonly exoplanetAliases = new Map<string, string>();

	/** Zones/groups that received new data since last rebuild. Cleared by the consumer. */
	dirtyAsteroidZones = new Set<string>();
	dirtySpacecraftGroups = new Set<string>();

	/** True while the phase-2 minor-chunk stream is in flight, throttling
	 *  point-cloud full-zone repacks ({@link PointCloudSystem.rebuildMinor}). */
	minorStreaming = false;

	/** Bumped when a body arrives, or takes a new row, its spin or a model: the
	 *  position pass runs again, also while the clock stands still. */
	dataVersion = 0;

	/** Incremented on each minor-body data flush; read by Scene.svelte to trigger point cloud rebuilds. */
	minorBodyVersion = $state(0);

	/** Bumped when a body takes its `orientation`, which is not reactive: the
	 *  consumers of it (compass-north list) derive again. */
	orientationVersion = $state(0);

	/** Bumped when the planets or the star-system plan of an extrasolar system
	 *  land, giving its plane: the compass-north list derives again. */
	planeVersion = $state(0);

	/** Bodies whose record has been read for a spin: one of these with no
	 *  `orientation` has none to be given. */
	readonly orientationRead = new Set<string>();

	/** The bodies whose spin waits on the nutation angles of a global.json
	 *  that has not loaded (`nutPrecAwaited`): their frame turns once it does. */
	readonly nutationAwaited = new Map<string, PositionedBody>();

	/** Parent → children index (object ids only), for O(1) system-membership checks. */
	private readonly childrenByParent = new Map<string, Set<string>>();

	/** Max semi-major axis (AU) of moons per parent body id. Used to size the
	 *  shadow camera frustum and to gate point-cloud visibility. */
	private readonly moonMaxAByParent = new Map<string, number>();

	/** Subscribers notified after any bucket gains new ids — drives promotion
	 *  matching without per-frame zone scans. */
	private readonly addListeners = new Set<() => void>();

	/** Subscribe to bulk additions across any bucket. Fires with freshly-added
	 *  ids only; updates to existing entries aren't announced. */
	onBodiesAdded(cb: () => void): () => void {
		this.addListeners.add(cb);
		return () => this.addListeners.delete(cb);
	}

	/** Fire `onBodiesAdded` listeners; also called directly by loaders that
	 *  mutate zone buckets outside `addBodies`. */
	notifyBodiesAdded(): void {
		this.dataVersion++;
		for (const cb of this.addListeners) cb();
	}

	/** Look up any body by ID. Pass `zone` to skip the linear bucket scan when
	 *  it's already known. */
	getBody(id: string, zone?: string): PositionedBody | undefined {
		const major = this.bodiesById.get(id);
		if (major) return major;
		const star =
			this.extrasolar.get(id) ?? this.exoplanets.get(this.exoplanetAliases.get(id) ?? id);
		if (star) return star;
		if (zone !== undefined) {
			return (
				this.spacecraftByParent.get(zone)?.get(id) ?? this.asteroidBodiesByZone.get(zone)?.get(id)
			);
		}
		for (const byId of this.spacecraftByParent.values()) {
			const hit = byId.get(id);
			if (hit) return hit;
		}
		for (const byId of this.asteroidBodiesByZone.values()) {
			const hit = byId.get(id);
			if (hit) return hit;
		}
		return undefined;
	}

	/** Keep an extrasolar object, under `ids` too (the aliases that named it).
	 *  The oldest go past a few dozen, but for the pinned ones. */
	addExtrasolar(body: PositionedBody, ids: readonly string[] = []): void {
		for (const id of [body.data.id, ...ids]) {
			this.extrasolar.delete(id);
			this.extrasolar.set(id, body);
		}
		this.trimExtrasolar();
		this.notifyBodiesAdded();
	}

	/** Keep these extrasolar objects past the LRU: the hosts of the planets
	 *  drawn and the stars of the focused star system. */
	pinExtrasolar(ids: ReadonlySet<string>): void {
		this.pinnedExtrasolar = ids;
		this.trimExtrasolar();
	}

	/** Keep `ids` past the LRU for `holder` in place of the ones it kept. Each
	 *  holder draws its objects every frame without looking them up: a trip the
	 *  object it is drawn about, the black hole layer the hole it draws on once
	 *  the focus has left it, the ladder the places that hold the Sun. Evicted,
	 *  an object would lose its line, label or pick, and a new lookup would
	 *  make a second body. */
	pinExtrasolarFor(holder: ExtrasolarHolder, ids: readonly string[]): void {
		this.heldExtrasolar.set(holder, ids);
	}

	private trimExtrasolar(): void {
		const held = new Set([...this.heldExtrasolar.values()].flat());
		for (const id of this.extrasolar.keys()) {
			if (this.extrasolar.size - this.pinnedExtrasolar.size <= EXTRASOLAR_KEPT) break;
			if (!held.has(id) && !this.pinnedExtrasolar.has(id)) this.extrasolar.delete(id);
		}
	}

	/** Hold the bodies of planets, refreshing the ones held under the same id. */
	addExoplanets(bodies: readonly PositionedBody[]): void {
		for (const body of bodies) {
			const held = this.exoplanets.get(body.data.id);
			if (!held) {
				this.exoplanets.set(body.data.id, body);
				continue;
			}
			adoptRow(held, body);
			held.exoplanet = body.exoplanet;
		}
		this.notifyBodiesAdded();
	}

	/** Resolve the planet ID `aliasId` to the live planet `liveId`. */
	aliasExoplanet(aliasId: string, liveId: string): void {
		this.exoplanetAliases.set(aliasId, liveId);
	}

	dropExoplanets(ids: Iterable<string>): void {
		for (const id of ids) this.exoplanets.delete(id);
	}

	/** Register a batch of bodies: updates `bodiesById`, the parent/child index,
	 *  and the moon-max-a tracker. A row for a body the scene holds refreshes
	 *  that body. Orbit-source attribution is the caller's job (see
	 *  CreditsStore.recordOrbitSources). */
	addBodies(bodies: PositionedBody[]): void {
		let added = false;
		for (const b of bodies) {
			const held = this.bodiesById.get(b.data.id);
			if (held) adoptRow(held, b);
			else {
				added = true;
				this.bodiesById.set(b.data.id, b);
			}

			const set = this.childrenByParent.get(b.data.parentId) ?? new Set<string>();
			set.add(b.data.id);
			this.childrenByParent.set(b.data.parentId, set);
			if (b.data.objectType === ObjectType.MOON) {
				const prev = this.moonMaxAByParent.get(b.data.parentId) ?? 0;
				if (b.data.a > prev) this.moonMaxAByParent.set(b.data.parentId, b.data.a);
			}
		}
		this.dataVersion++;
		if (added) this.notifyBodiesAdded();
	}

	/**
	 * Give the scene a spacecraft row, in the bucket of its parent. A row for a
	 * body the scene holds refreshes that body and moves it there: a stand-in
	 * for an object with no elements becomes the object. True when it is new.
	 */
	putSpacecraft(fresh: PositionedBody): boolean {
		const id = fresh.data.id;
		const bucket = this.spacecraftBucket(fresh.data.parentId);
		let held = bucket.get(id) ?? this.bodiesById.get(id);
		if (!held) {
			for (const other of this.spacecraftByParent.values()) {
				held = other.get(id);
				if (held) {
					other.delete(id);
					break;
				}
			}
		}
		this.dataVersion++;
		if (!held) {
			bucket.set(id, fresh);
			return true;
		}
		adoptRow(held, fresh);
		this.bodiesById.delete(id);
		bucket.set(id, held);
		return false;
	}

	/** Zone bucket for asteroids/comets, created on demand. Ingest adds in place;
	 *  the outer Map is re-wrapped by {@link flushMinor} for reactivity. */
	asteroidBucket(zone: string, labels: LabelMap): MinorBucket {
		let bucket = this.asteroidBodiesByZone.get(zone);
		if (!bucket) this.asteroidBodiesByZone.set(zone, (bucket = new MinorBucket(labels)));
		return bucket;
	}

	/** Spacecraft bucket for a parent id, created on demand — Earth sats/debris
	 *  stay on this AoS per-id path. */
	spacecraftBucket(key: string): Map<string, PositionedBody> {
		let bucket = this.spacecraftByParent.get(key);
		if (!bucket) this.spacecraftByParent.set(key, (bucket = new Map()));
		return bucket;
	}

	/** Publish minor-body ingest: re-wrap the outer Maps so reactive observers
	 *  see a new ref (inner bucket refs stay stable), then announce additions so
	 *  the promotion registry gives the new bodies a visual. */
	flushMinor(addedAny: boolean): void {
		this.asteroidBodiesByZone = new Map(this.asteroidBodiesByZone);
		this.spacecraftByParent = new Map(this.spacecraftByParent);
		this.minorBodyVersion++;
		this.dataVersion++;
		if (addedAny) this.notifyBodiesAdded();
	}

	/** Children of `parentId` (object ids), or undefined if none registered. */
	getChildren(parentId: string): Set<string> | undefined {
		return this.childrenByParent.get(parentId);
	}

	/** Zone holding an asteroid/comet body, or undefined for non-belt bodies.
	 *  Linear scan — fine at promoted-body cardinality. */
	findAsteroidZone(id: string): string | undefined {
		for (const [zone, byId] of this.asteroidBodiesByZone) {
			if (byId.has(id)) return zone;
		}
		return undefined;
	}

	/** Catalogue elements of `body`: its own data, or the belt's row when the
	 *  body was built from the ephemeris. Undefined for a body the ephemeris
	 *  alone carries (planets, moons, perturbers). */
	elementRow(body: PositionedBody): BodyData | undefined {
		const d = body.data;
		if (d.orbitalSource !== OrbitalSource.SPICE) return d;
		const zone = this.findAsteroidZone(d.id);
		return zone === undefined ? undefined : this.asteroidBodiesByZone.get(zone)?.get(d.id)?.data;
	}

	/** Max moon-orbit semi-major axis (AU) under `parentId`, or undefined. */
	maxMoonA(parentId: string): number | undefined {
		return this.moonMaxAByParent.get(parentId);
	}

	/** Max moon semi-major axis (AU) in a system, floored for moonless systems.
	 *  Sizes the shadow camera frustum. */
	getSystemExtent(sysId: string): number {
		return this.moonMaxAByParent.get(sysId) ?? 0.01;
	}

	/** True if a body orbits within a planetary system, not directly around a star. */
	isSystemBody(body: PositionedBody): boolean {
		if (isTopLevelParent(body.data.parentId)) return false;
		if (isExoplanet(body) || isExtrasolar(body)) return false;
		const parent = this.bodiesById.get(body.data.parentId);
		return parent?.data.objectType !== ObjectType.BARYCENTER;
	}

	/** True if `parentId` belongs to `sysId` — the barycenter itself or a direct child. */
	isInSystem(parentId: string, sysId: string | null): boolean {
		if (!sysId) return false;
		if (parentId === sysId) return true;
		return this.childrenByParent.get(sysId)?.has(parentId) ?? false;
	}

	/** Live bucket counts for the debug menu. */
	getObjectCounts(): {
		planets: number;
		moons: number;
		probes: number;
		earthSatellites: number;
		smallBodies: number;
	} {
		let planets = 0;
		let moons = 0;
		let probes = 0;
		for (const b of this.bodiesById.values()) {
			const t = b.data.objectType;
			if (t === ObjectType.PLANET || t === ObjectType.DWARF_PLANET) planets++;
			else if (t === ObjectType.MOON) moons++;
			else if (t === ObjectType.SPACECRAFT) probes++;
		}
		let earthSatellites = this.spacecraftByParent.get(EARTH_ID)?.size ?? 0;
		earthSatellites += this.asteroidBodiesByZone.get('earth')?.size ?? 0;
		for (const [parentId, bucket] of this.spacecraftByParent) {
			if (parentId === EARTH_ID) continue;
			probes += bucket.size;
		}
		let smallBodies = 0;
		for (const [zone, bucket] of this.asteroidBodiesByZone) {
			if (zone === 'earth') continue;
			smallBodies += bucket.size;
		}
		// Fold in standalones that arrived through bodiesById (e.g. Bennu).
		for (const b of this.bodiesById.values()) {
			if (isAsteroid(b.data.objectType) || b.data.objectType === ObjectType.COMET) smallBodies++;
		}
		return { planets, moons, probes, earthSatellites, smallBodies };
	}
}
