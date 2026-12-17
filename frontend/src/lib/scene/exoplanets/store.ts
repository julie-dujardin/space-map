/**
 * The planetary systems the scene holds. The planet index loads once. A
 * system file loads when its system comes into view, or when one of its
 * stars or planets is the target of a navigation. Its planets go into the
 * body index; a host is looked up as a star, and its body places its planets.
 * A host with no place of its own, such as a resolved star system, takes the
 * place that the index gives it.
 */

import {
	extrasolarIdOf,
	extrasolarObjectId,
	planetObjectId,
	planetOfObjectId
} from '#lib/fetch/extrasolar/ids.ts';
import {
	planetCatalogue,
	type PlanetCatalogue,
	type PlanetIndex,
	type PlanetIndexHost,
	type PlanetSystem
} from '#lib/fetch/extrasolar/planets.ts';
import type { ExtrasolarLookupResult } from '#lib/fetch/extrasolar/lookup.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { systemRoot } from '#lib/fetch/extrasolar/systems.ts';
import { holeDiskView, type ExtrasolarView } from '#lib/scene/focus/star-focus.ts';
import { ensureExtrasolarBody } from '#lib/scene/setup/extrasolar.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { PositionedBody, StarAnchor } from '#lib/types/objects.ts';
import {
	NO_ORBIT_AU,
	hostScene,
	makePlanetBodies,
	outerOrbitAU,
	outermostElements
} from './bodies';
import { framedPair, type DrawnPair } from './pair-orbits';
import { holdStarSystem, loadStarSystem, type StarSystemPlan } from './star-system';
import { orbitNormal, poleView, systemView } from './view';

/** System files held past the ones in use. */
const SYSTEMS_KEPT = 16;

export interface HeldSystem {
	file: PlanetSystem;
	/** Planet bodies by host ID. */
	planets: ReadonlyMap<number, readonly PositionedBody[]>;
}

export class ExoplanetStore {
	/** The planet index once it is in; null before, and where the host serves no planets. */
	index: PlanetIndex | null = null;
	/** By system key, least recently used first. */
	private readonly systems = new Map<number, HeldSystem>();
	private readonly loads = new Map<number, Promise<HeldSystem>>();
	/** The plans of star systems by root, least recently used first. */
	private readonly plans = new Map<number, StarSystemPlan>();
	private readonly planLoads = new Map<number, Promise<StarSystemPlan>>();
	/** Systems that are drawn or focused: never dropped. */
	private inUse: ReadonlySet<number> = new Set();

	constructor(
		private readonly ctx: ContextManager,
		private readonly catalogue: PlanetCatalogue = planetCatalogue
	) {}

	/** The catalogue keeps the index, and drops a load that failed. */
	loadIndex(): Promise<PlanetIndex | null> {
		return this.catalogue.index().then((index) => (this.index = index));
	}

	/** Hold the system of the star `hostId` and the star's body. Null when the
	 *  star has no planets. */
	async ensureHost(hostId: number): Promise<HeldSystem | null> {
		const entry = (await this.loadIndex())?.host(hostId);
		if (!entry) return null;
		const [held, found] = await Promise.all([
			this.ensureSystem(entry.system),
			ensureExtrasolarBody(this.ctx, extrasolarObjectId(hostId))
		]);
		this.placeHost(entry);
		await this.ensureStarSystemOf(found);
		return held;
	}

	/** Hold the star system of `root` and its bodies. The index names its held
	 *  hosts; with no index, every point draws as a point. */
	async ensureStarSystem(root: number): Promise<StarSystemPlan> {
		let load = this.planLoads.get(root);
		if (!load) {
			// The lookup holds the rows, so a second load reads no file.
			const index = this.loadIndex().catch(() => null);
			load = Promise.all([loadStarSystem(root), index])
				.then(([plan, hosts]) => holdStarSystem(this.ctx, plan, hosts))
				.then((plan) => this.holdPlan(plan))
				.finally(() => this.planLoads.delete(root));
			this.planLoads.set(root, load);
		}
		return load;
	}

	/** Hold the star system of a looked-up star. It brings the star's orbit
	 *  and light, a link to a node frames its pair, and a link to a point that a
	 *  held host took over frames the host's planets. A failed load leaves the
	 *  star on its own: the page still works. */
	async ensureStarSystemOf(found: ExtrasolarLookupResult): Promise<void> {
		if (found.kind !== 'live') return;
		const root = systemRoot(found.record);
		if (root === null) return;
		const plan = await this.ensureStarSystem(root).catch((e) => {
			console.warn(`[systems] the system ${root} did not load:`, e);
			return null;
		});
		const host = plan?.heldHosts.get(found.record.id);
		const entry = host === undefined ? undefined : this.index?.host(host);
		// The plan holds and places the host's body.
		if (!entry) return;
		await this.ensureSystem(entry.system).catch((e) => {
			console.warn(`[planets] the system of ${host} did not load:`, e);
		});
	}

	private holdPlan(plan: StarSystemPlan): StarSystemPlan {
		this.plans.delete(plan.root);
		this.plans.set(plan.root, plan);
		this.ctx.bodies.planeVersion++;
		for (const root of this.plans.keys()) {
			if (this.plans.size <= SYSTEMS_KEPT) break;
			this.plans.delete(root);
		}
		return plan;
	}

	/** Give a host body with no place the index's place. It gets no tree
	 *  place, so the starfield does not draw it as a star. */
	private placeHost(entry: PlanetIndexHost): void {
		const star = this.ctx.getBody(extrasolarObjectId(entry.id))?.extrasolar;
		if (star && !star.scene) {
			star.scene = hostScene(entry);
			this.ctx.bodies.planeVersion++;
		}
	}

	/** Hold the system of the live planet a planet's scene ID leads to, maybe
	 *  through an alias. Nothing when it leads to none. An alias resolves to
	 *  the live body, so that a navigation to it finds its target. */
	async ensurePlanet(objectId: string): Promise<void> {
		const planet = planetOfObjectId(objectId);
		if (!planet) return;
		const live = (await this.loadIndex())?.live(planet.host, planet.n);
		if (!live) return;
		await this.ensureHost(live.host);
		const liveId = planetObjectId(live.host, live.n);
		if (liveId !== objectId) this.ctx.bodies.aliasExoplanet(objectId, liveId);
	}

	/** The held system of the star `hostId`, now. */
	held(hostId: number): HeldSystem | null {
		const entry = this.index?.host(hostId);
		return (entry && this.systems.get(entry.system)) || null;
	}

	/** Keep these systems while they are in use. */
	use(keys: ReadonlySet<number>): void {
		this.inUse = keys;
		for (const key of keys) {
			const held = this.systems.get(key);
			if (!held) continue;
			this.systems.delete(key);
			this.systems.set(key, held);
		}
		this.trim();
	}

	/** The camera place of a link to a host star, one of its planets, a point
	 *  that a held host took over, a node of a star system with a drawn orbit,
	 *  or a black hole of a star system that its disk frames, once its system
	 *  and its place are in. The plane is the planet's own, else the plane of
	 *  the pair, else that of the star's outermost orbit. */
	view(objectId: string): ExtrasolarView | null {
		const body = this.ctx.getBody(objectId);
		const hole = body?.extrasolar;
		// A pulsar can host planets, so a neutron star frames as a star.
		if (hole?.lensRsKm && !hole.neutronStar) {
			const distance = holeDiskView(hole);
			const root = systemRoot(hole.record);
			const plan = root === null ? undefined : this.plans.get(root);
			// Until the plan says which pairs draw, the companion can be on an
			// orbit through the disk's distance: see `extrasolarView`.
			if (distance === null || !plan) return null;
			const pair = plan.pairs.find(({ first, second }) => first === hole.id || second === hole.id);
			if (!pair) return { distance };
			// From near the pair's pole, off the companion's orbit.
			if (!hole.scene) return null;
			return poleView(hole.scene, orbitNormal(pair.orbit.i, pair.orbit.om), distance);
		}
		const frame = this.frameOf(objectId);
		return frame && systemView(frame.at, frame.normal ?? [0, 1, 0], frame.outer || NO_ORBIT_AU);
	}

	/** The unit normal of the plane that {@link view} looks at. Null where it
	 *  looks at none: it has no view, it frames a black hole by its disk, or
	 *  no orbit gives a plane, and the ecliptic it then looks at is no plane
	 *  of the system. */
	planeNormal(objectId: string): Vec3 | null {
		return this.frameOf(objectId)?.normal ?? null;
	}

	private frameOf(
		objectId: string
	): { at: Readonly<Vec3>; normal: Vec3 | null; outer: number } | null {
		const planet = planetOfObjectId(objectId);
		const asked = planet?.host ?? extrasolarIdOf(objectId);
		if (asked === null) return null;
		const hostId = planet ? asked : this.planetHostOf(asked);
		const held = this.held(hostId);
		const star = this.ctx.getBody(extrasolarObjectId(hostId))?.extrasolar;
		const pair = planet ? null : this.pairOf(star);
		const at = star?.scene;
		if ((!held && !pair) || !at) return null;
		const planets = held?.file.planets.filter((p) => p.host === hostId) ?? [];
		const own = planets.find((p) => p.number === planet?.n)?.elements;
		const plane = own ?? pair?.orbit ?? outermostElements(planets);
		const normal = plane ? orbitNormal(plane.i, plane.om) : null;
		return { at, normal, outer: Math.max(pair?.orbit.a ?? 0, outerOrbitAU(planets) ?? 0) };
	}

	/** The star whose planets a link to the star `id` means: itself when it has
	 *  planets, else the held host that took over its point. */
	planetHostOf(id: number): number {
		return this.index?.host(id) ? id : (this.heldHostOf(id) ?? id);
	}

	/** The held host that took over the point `id`, once its plan is in. */
	heldHostOf(id: number): number | undefined {
		const record = this.ctx.getBody(extrasolarObjectId(id))?.extrasolar?.record;
		const root = record && systemRoot(record);
		return root ? this.plans.get(root)?.heldHosts.get(id) : undefined;
	}

	/** The pair that a page of the node `star` frames. Null for a star. */
	private pairOf(star: StarAnchor | undefined): DrawnPair | null {
		const root = star && systemRoot(star.record);
		const plan = root ? this.plans.get(root) : undefined;
		return plan ? framedPair(star!.id, plan.nodes, plan.pairs) : null;
	}

	private ensureSystem(key: number): Promise<HeldSystem> {
		const held = this.systems.get(key);
		if (held) return Promise.resolve(held);
		let load = this.loads.get(key);
		if (!load) {
			load = this.catalogue
				.system(key)
				.then((file) => this.hold(key, file))
				.finally(() => this.loads.delete(key));
			this.loads.set(key, load);
		}
		return load;
	}

	private hold(key: number, file: PlanetSystem): HeldSystem {
		const bodies = makePlanetBodies(file);
		this.ctx.bodies.addExoplanets(bodies);
		const planets = new Map<number, PositionedBody[]>();
		for (const body of bodies) {
			const host = body.exoplanet!.host;
			planets.set(host, [...(planets.get(host) ?? []), body]);
		}
		const held: HeldSystem = { file, planets };
		this.systems.set(key, held);
		this.ctx.bodies.planeVersion++;
		this.trim();
		return held;
	}

	private trim(): void {
		for (const [key, held] of this.systems) {
			if (this.systems.size <= SYSTEMS_KEPT + this.inUse.size) break;
			if (this.inUse.has(key)) continue;
			this.systems.delete(key);
			for (const bodies of held.planets.values()) {
				this.ctx.bodies.dropExoplanets(bodies.map((b) => b.data.id));
			}
		}
	}
}
