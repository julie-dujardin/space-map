import type { Mesh, Scene, WebGLRenderer } from 'three';
import {
	ObjectType,
	isAsteroid,
	isExoplanet,
	isExtrasolar,
	type PositionedBody
} from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { fetchLabels } from '#lib/fetch/position/labels.ts';
import { EARTH_ID, MINOR_PROMOTED_IDS } from '#lib/constants.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { SmallBodyFilter } from '#lib/fetch/groups/registry.ts';
import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
import { buildMajorBodies, disposeMaterial } from '#lib/scene/objects/body/lifecycle.ts';
import { buildTrails } from '#lib/scene/objects/body/bulk.ts';
import { loadBodyLabel, unloadBodyTexture } from '#lib/scene/objects/body/textures.ts';
import { unloadSiblingLayers } from '#lib/scene/objects/body/sibling-layers.ts';
import { unloadBodyModel } from '#lib/scene/objects/body/model.ts';
import { disposeNomenclatureLabels } from '#lib/scene/objects/surface/nomenclature.ts';
import type { PointCloudSystem } from '#lib/scene/pointclouds/system.ts';
import { clockJd } from '#lib/math/orbit/position.ts';
import { withinValidity } from '#lib/math/orbit/offset.ts';

/** Sparse-cloud emphasis: `half` (<50 members) renders halo-only, `full` (<20)
 *  full sphere + trail, `none` plain dots. Counts bodies observable at sim jd,
 *  not total membership, so a young group starts `full` and ramps down. */
export type GroupPromotionMode = 'none' | 'half' | 'full';

const GROUP_HALF_PROMOTE_THRESHOLD = 50;
const GROUP_FULL_PROMOTE_THRESHOLD = 20;

/** Off in a recording that keeps Earth satellites as dots however few. */
export const sparseEmphasis = { on: true };

function computeGroupMode(count: number): GroupPromotionMode {
	if (count <= 0 || !sparseEmphasis.on) return 'none';
	if (count < GROUP_FULL_PROMOTE_THRESHOLD) return 'full';
	if (count < GROUP_HALF_PROMOTE_THRESHOLD) return 'half';
	return 'none';
}

function isCurrentlyValid(body: PositionedBody, jd: number): boolean {
	return withinValidity(body.data, jd);
}

export interface PromotionDeps {
	scene: Scene;
	bodyObjects: Map<string, BodyObjects>;
	ctx: ContextManager;
	clock: SimClock;
	renderer: WebGLRenderer;
	clickables: Mesh[];
	meshToBody: Map<Mesh, PositionedBody>;
	hoveredBodyIds: Set<string>;
	pointClouds: PointCloudSystem;
	/** Called when the user clicks a body's mesh — wired into buildMajorBodies. */
	onBodyClick: (body: PositionedBody) => void;
	/** Called when the user clicks a halo of the view. It has no record: its
	 *  object loads, then takes the focus. */
	onViewClick: (body: PositionedBody) => void;
	/** Called to assign MAP_LAYER to newly-built trails. */
	assignMapLayerToTrails: () => void;
	/** Called to refresh all object positions after a new body is built. */
	repositionAll: () => void;
	/** Whether `id` is in view: the focused body, or the landed probe on it.
	 *  These stay out of clears, counts and teardowns. */
	inFocus: (id: string) => boolean;
	/** Optional callback fired when the clearable user-promoted count changes. */
	onUserPromotedChange?: (count: number) => void;
	/** Called with the bodies of the planetary systems of other stars, once built. */
	onSystemBodies?: (bodies: readonly PositionedBody[]) => void;
}

/**
 * Owns promote/teardown for three sets: "default" (curated ids that auto-promote
 * on load), "user-promoted" (click/URL-promoted, revertable in one shot), and
 * "auto-promoted" (Earth sats from sparse-cloud emphasis, torn down as count or
 * filter changes).
 */
export class PromotionRegistry {
	/** Curated ids waiting for their body to arrive — probed on every
	 *  {@link onBodiesAdded} and promoted once found. */
	private readonly pendingDefaults = new Set<string>();
	/** Stable curated set: labels-file keys ∪ MINOR_PROMOTED_IDS. */
	private readonly defaults = new Set<string>();
	/** Click/URL-promoted bodies (not in the curated set). */
	private readonly userPromoted = new Set<string>();
	/** Earth sats built by the sparse-cloud emphasis. Kept disjoint from
	 *  `userPromoted` so `clearUserPromoted` leaves them alone. */
	private readonly autoPromoted = new Set<string>();
	/** What a host wants kept in sight, loaded yet or not. */
	private pinned: ReadonlySet<string> = new Set();
	/** Bodies built for a pin, and taken down when the host lets go of it. */
	private readonly pinPromoted = new Set<string>();
	/** The places of the ladder above the Sun (`ladder.ts`): they stay. */
	private readonly ladderPromoted = new Set<string>();
	/** Planets of the drawn planetary systems and their host stars, taken
	 *  down when their system leaves the view. */
	private readonly systemPromoted = new Set<string>();
	/** Stars and galaxies that the view picked (`view-promotion.ts`), taken
	 *  down as it lets go of them. */
	private readonly viewPromoted = new Set<string>();
	/** Active `/g/<slug>` membership filter, or null for the whole Earth-sat zone. */
	private groupTargets: ReadonlySet<string> | null = null;
	private groupMode: GroupPromotionMode = 'none';
	/** Emphasis target: the `small_bodies/<class>` zone for a class filter, null
	 *  otherwise (no emphasis). */
	private smallBodyZone: string | null = null;
	/** jd range (exclusive) the last member count stays valid over. Empty
	 *  initially, so the first sim-time tick always counts. */
	private countStableLo = Infinity;
	private countStableHi = -Infinity;

	constructor(private readonly deps: PromotionDeps) {
		deps.ctx.bodies.onBodiesAdded(() => {
			this.onBodiesAdded();
			this.buildPinned();
			this.autoPromoteAsteroidMoons();
			this.reevaluateEarthSatMode();
			if (this.smallBodyZone !== null) this.refreshSmallBodyEmphasis();
		});
		// An add-free rollover fires no `onBodiesAdded`, yet the valid count shifts.
		deps.ctx.onEarthSatRollover(() => this.reevaluateEarthSatMode());
		// Group filter is applied in MapPage.onMount *before* the scene loads —
		// by the time we exist, the filter may already be set, so seed from the
		// current value rather than waiting for the next change event.
		deps.ctx.onGroupFilterChange((filter) => this.applyGroupFilter(filter));
		this.applyGroupFilter(deps.ctx.earthSatFilter);
		deps.ctx.onSmallBodyFilterChange((f) => this.applySmallBodyFilter(f));
		this.applySmallBodyFilter(deps.ctx.smallBodyFilter);
		// Curated set = labels-file keys ∪ MINOR_PROMOTED_IDS. Fire-and-forget:
		// defaults is empty until labels resolve, so no notifications match yet.
		void fetchLabels().then((labels) => {
			const alreadyLoaded: PositionedBody[] = [];
			const add = (id: string) => {
				if (!this.defaults.add(id)) return;
				if (this.deps.bodyObjects.has(id)) return;
				const body = this.deps.ctx.getBody(id);
				if (!body) {
					this.pendingDefaults.add(id);
					return;
				}
				if (this.shouldAutoPromote(body, id)) alreadyLoaded.push(body);
			};
			for (const id of labels.keys()) add(id);
			// Minor-promoted bodies still need a halo. They may or may not be
			// in the labels file (cheb-covered ones are); add idempotently.
			for (const id of MINOR_PROMOTED_IDS) add(id);
			this.buildBatch(alreadyLoaded);
			// Also catches placeholders flushed before this registry was wired up,
			// which missed the live `onBodiesAdded` notification.
			this.autoPromoteAsteroidMoons();
			// URL navigation that landed before labels resolved may have flagged
			// a curated body as user-promoted; reconcile now.
			let pruned = false;
			for (const id of this.userPromoted) {
				if (this.defaults.has(id)) {
					this.userPromoted.delete(id);
					pruned = true;
				}
			}
			if (pruned) this.emitUserPromotedCount();
		});
	}

	/** Sweep the asteroid-moon bucket for satellites of a curated host, promoting
	 *  the host too — pre-routed to `bodiesById` as a placeholder, it would
	 *  otherwise stay invisible while its moon renders. Gating on the host leaves
	 *  the hundreds of uncurated TNO and main-belt binaries as plain dots (see
	 *  PROMOTED_TYPES in the exporter for why). Walks the moon bucket (a few
	 *  hundred rows) rather than the arrivals, which run to a million per flush. */
	private autoPromoteAsteroidMoons(): void {
		const moonBucket = this.deps.ctx.bodies.asteroidBodiesByZone.get('small_body_moons');
		if (!moonBucket || moonBucket.size === 0) return;
		const matched: PositionedBody[] = [];
		const seenParents = new Set<string>();
		for (const key of moonBucket.keys()) {
			const body = moonBucket.getKey(key);
			if (!body || body.data.objectType !== ObjectType.MOON) continue;
			// Before getBody: an uncurated host costs an all-zone probe that
			// materializes and permanently caches a body we then discard.
			if (!this.isDefault(body.data.parentId)) continue;
			const parent = this.deps.ctx.getBody(body.data.parentId);
			if (!parent || !isAsteroid(parent.data.objectType)) continue;
			// Parent first: the per-frame loop iterates insertion order, so the
			// moon's parent lookup hits a fresh position, not last frame's. A moon
			// the curated path already built still gets its host here.
			if (!this.deps.bodyObjects.has(parent.data.id) && !seenParents.has(parent.data.id)) {
				seenParents.add(parent.data.id);
				matched.push(parent);
			}
			if (!this.deps.bodyObjects.has(body.data.id)) matched.push(body);
		}
		this.buildBatch(matched);
	}

	/** Notification hook from {@link BodyIndex}: probes each curated body still
	 *  waiting and promotes the ones that have arrived, in one batch. */
	private onBodiesAdded(): void {
		if (this.pendingDefaults.size === 0) return;
		const matched: PositionedBody[] = [];
		for (const id of this.pendingDefaults) {
			const body = this.deps.ctx.getBody(id);
			if (!body) continue;
			this.pendingDefaults.delete(id);
			if (this.shouldAutoPromote(body, id)) matched.push(body);
		}
		this.buildBatch(matched);
	}

	/** Barycenters/Lagrange points share the labels file (needed for URL nav) but
	 *  aren't rendered by default, except MINOR_PROMOTED_IDS ones, which render
	 *  as collapsed halos (SSB, Pluto-Charon offset). */
	private shouldAutoPromote(body: PositionedBody, id: string): boolean {
		if (
			body.data.objectType !== ObjectType.BARYCENTER &&
			body.data.objectType !== ObjectType.LAGRANGE_POINT
		)
			return true;
		return MINOR_PROMOTED_IDS.has(id);
	}

	isDefault(id: string): boolean {
		return this.defaults.has(id);
	}

	/** Build mesh, label, halo, and trail for a body that only existed as a point-cloud dot. */
	ensureBodyObjects(body: PositionedBody): void {
		if (!this.buildBodyInstance(body)) return;
		this.finalizeBuilds();
	}

	/** Build the bodies of the drawn planetary systems, and take down the
	 *  others built for a system. A focused body stays until it is cleared,
	 *  as a focused star does, and a pinned body stays while its pin holds. */
	syncSystemBodies(bodies: readonly PositionedBody[]): void {
		for (const id of this.systemPromoted) {
			if (!this.deps.inFocus(id)) continue;
			this.systemPromoted.delete(id);
			this.userPromoted.add(id);
		}
		const wanted = new Set(bodies.map((b) => b.data.id));
		const dropped = [...this.systemPromoted].filter(
			(id) => !wanted.has(id) && !this.pinned.has(id)
		);
		this.tearDownBodies(dropped, this.systemPromoted);
		let built = false;
		for (const body of bodies) {
			if (this.buildBodyInstance(body, undefined, false, this.systemPromoted)) built = true;
			// A star takes its orbit after the build that its focus asked for.
			else if (body.orbitElements && !this.deps.bodyObjects.get(body.data.id)?.trail) built = true;
		}
		if (built) this.finalizeBuilds();
		this.deps.onSystemBodies?.(bodies);
	}

	/** Whether `id` was built for the view, and no other holder built its
	 *  object since. */
	heldForView(id: string): boolean {
		return this.viewPromoted.has(id);
	}

	/** Build the bodies that the view picked, and take down the others built
	 *  for it. A pinned body stays while its pin holds. */
	syncViewBodies(bodies: readonly PositionedBody[]): void {
		const wanted = new Set(bodies.map((b) => b.data.id));
		const dropped = [...this.viewPromoted].filter((id) => !wanted.has(id) && !this.pinned.has(id));
		this.tearDownBodies(dropped, this.viewPromoted);
		let built = false;
		for (const body of bodies) {
			if (this.buildBodyInstance(body, undefined, false, this.viewPromoted)) built = true;
		}
		if (built) this.finalizeBuilds();
	}

	/** Build mesh, label, halo, and dirty markers for one body. Returns false
	 *  if the body was already promoted (caller can skip `finalizeBuilds`).
	 *  `halfPromoteIds`, when non-null, asks `buildMajorBodies` to render the
	 *  body as a halo-only minor entry — used for half-promotion. `auto` tracks
	 *  the build in `autoPromoted` rather than `userPromoted`; `tracker` in a
	 *  set of the caller's. */
	private buildBodyInstance(
		body: PositionedBody,
		halfPromoteIds?: ReadonlySet<string>,
		auto = false,
		tracker?: Set<string>
	): boolean {
		const { bodyObjects, ctx, clock, scene, clickables, meshToBody, renderer } = this.deps;
		const view = tracker === this.viewPromoted;
		if (bodyObjects.has(body.data.id)) {
			// A halo of the view stands in for its object until another holder builds it.
			if (view || !this.viewPromoted.has(body.data.id)) return false;
			this.tearDownBodies([body.data.id], this.viewPromoted);
		}
		// Minor bodies from chunks lack orbitElements; populate so trails can build.
		// Skip probes (data is all-zero, state comes from sub-chunk dispatch) and
		// page-only stand-ins (data is NaN): elements from either would draw
		// nothing and defeat the drawer's own guards.
		if (
			!body.orbitElements &&
			!body.data.pageOnly &&
			!isExtrasolar(body) &&
			!isExoplanet(body) &&
			body.data.orbitalSource !== OrbitalSource.SPICE_PROBE
		) {
			body.orbitElements = body.data;
			body.orbitCenterId = body.data.parentId;
		}
		// A point-cloud row has no place until something asks: settle it, so the
		// mesh, halo and trail start where the dot is.
		ctx.place(body, clock.jd);
		buildMajorBodies(
			[body],
			scene,
			clickables,
			meshToBody,
			bodyObjects,
			renderer.domElement,
			view ? this.deps.onViewClick : this.deps.onBodyClick,
			(id, hovered) =>
				hovered ? this.deps.hoveredBodyIds.add(id) : this.deps.hoveredBodyIds.delete(id),
			halfPromoteIds
		);
		// A minor body starts unnamed, and a star with its global name: the
		// bundle names them later. The view names its bodies from the name trees.
		const bo = bodyObjects.get(body.data.id);
		if (bo && !view) void loadBodyLabel(bo);
		// Mark the body's point-cloud group dirty so its dot disappears on the
		// next `rebuildMinor` pass.
		if (body.data.objectType === ObjectType.SPACECRAFT) {
			ctx.bodies.dirtySpacecraftGroups.add(body.data.parentId);
		} else if (isAsteroid(body.data.objectType) || body.data.objectType === ObjectType.COMET) {
			const zone = this.deps.ctx.bodies.findAsteroidZone(body.data.id);
			if (zone) ctx.bodies.dirtyAsteroidZones.add(zone);
		}
		const id = body.data.id;
		if (this.defaults.has(id)) {
			// Curated default — no extra tracking.
		} else if (tracker) {
			tracker.add(id);
		} else if (isExoplanet(body)) {
			this.systemPromoted.add(id);
		} else if (auto) {
			this.autoPromoted.add(id);
		} else {
			this.userPromoted.add(id);
			this.emitUserPromotedCount();
		}
		return true;
	}

	/** Shared post-processing for a batch — walks every bodyObject, so calling
	 *  once per batch instead of per body keeps bulk promotions cheap. */
	private finalizeBuilds(): void {
		buildTrails(
			this.deps.bodyObjects,
			this.deps.scene,
			this.deps.pointClouds.basis(),
			this.deps.clock.jd
		);
		this.deps.assignMapLayerToTrails();
		this.deps.repositionAll();
		this.deps.pointClouds.rebuildMinor();
	}

	/** Build a batch of bodies with a single shared post-processing pass. */
	private buildBatch(
		bodies: Iterable<PositionedBody>,
		halfPromoteIds?: ReadonlySet<string>,
		auto = false
	): void {
		let built = false;
		for (const body of bodies) {
			if (this.buildBodyInstance(body, halfPromoteIds, auto)) built = true;
		}
		if (built) this.finalizeBuilds();
	}

	/** Filter change from `ctx.applyGroupFilter`: update targets (null = whole
	 *  Earth-sat zone), then re-evaluate the mode against the current sim-time
	 *  count. */
	private applyGroupFilter(filter: ReadonlySet<string> | null): void {
		this.groupTargets = filter;
		this.reevaluateEarthSatMode();
	}

	/** Only `class` filters drive size/brightness emphasis — they hide every other
	 *  zone, so the ramp's count matches the screen. A `flag` filter (NEO/PHA)
	 *  leaves the whole field visible, so emphasizing would embiggen bodies
	 *  against a count that doesn't match; re-enable once its mask narrows clouds. */
	private applySmallBodyFilter(f: SmallBodyFilter | null): void {
		this.smallBodyZone = f?.kind === 'class' ? `small_bodies/${f.className}` : null;
		this.refreshSmallBodyEmphasis();
	}

	/** Push the emphasized class zone's live bucket size (moves as chunks land) to
	 *  the point-cloud system, or clear when no class is emphasized. */
	private refreshSmallBodyEmphasis(): void {
		const zone = this.smallBodyZone;
		if (zone === null) {
			this.deps.pointClouds.setEmphasizedSmallBodyZone(null, null);
			return;
		}
		const count = this.deps.ctx.bodies.asteroidBodiesByZone.get(zone)?.size ?? 0;
		this.deps.pointClouds.setEmphasizedSmallBodyZone(zone, count);
	}

	/** Recount when the clock leaves the counted range. The valid member count
	 *  changes with sim time alone. No data event follows that change. */
	onSimTimeChanged(): void {
		const jd = this.deps.clock.jd;
		if (jd > this.countStableLo && jd < this.countStableHi) return;
		this.reevaluateEarthSatMode();
	}

	/** Recompute count + mode and reconcile auto-promoted bodies. Runs on filter
	 *  swap, chunk flush, and clock leaving the counted bracket. */
	private reevaluateEarthSatMode(): void {
		const bucket = this.deps.ctx.bodies.spacecraftByParent.get(EARTH_ID);
		const count = this.currentMemberCount(bucket);
		const newMode = computeGroupMode(count);
		this.deps.pointClouds.setEarthSatEmphasis(count);
		const modeChanged = newMode !== this.groupMode;
		this.teardownAutoPromoted(modeChanged);
		this.groupMode = newMode;
		if (newMode === 'none' || !bucket) return;

		// Promote currently-valid, currently-loaded targets that aren't yet built.
		const jd = this.deps.clock.jd;
		const matched: PositionedBody[] = [];
		for (const body of bucket.values()) {
			if (this.groupTargets && !this.groupTargets.has(body.data.id)) continue;
			if (!isCurrentlyValid(body, jd)) continue;
			if (this.deps.bodyObjects.has(body.data.id)) continue;
			matched.push(body);
		}
		if (matched.length === 0) return;
		const halfIds = newMode === 'half' ? new Set(matched.map((b) => b.data.id)) : undefined;
		this.buildBatch(matched, halfIds, true);
	}

	/** Count members observable at the current sim jd, gated by validity and (under
	 *  a filter) membership. Also records validity edges for {@link onSimTimeChanged}. */
	private currentMemberCount(bucket: Map<string, PositionedBody> | undefined): number {
		this.countStableLo = -Infinity;
		this.countStableHi = Infinity;
		if (!bucket) return 0;
		const jd = this.deps.clock.jd;
		let n = 0;
		for (const body of bucket.values()) {
			if (this.groupTargets && !this.groupTargets.has(body.data.id)) continue;
			// The edges are times of the clock.
			const validityStart = clockJd(body.data, body.data.validityStart);
			const validityEnd = clockJd(body.data, body.data.validityEnd);
			if (validityStart <= jd) {
				if (validityStart > this.countStableLo) this.countStableLo = validityStart;
			} else if (validityStart < this.countStableHi) {
				this.countStableHi = validityStart;
			}
			if (validityEnd < jd) {
				if (validityEnd > this.countStableLo) this.countStableLo = validityEnd;
			} else if (validityEnd < this.countStableHi) {
				this.countStableHi = validityEnd;
			}
			if (isCurrentlyValid(body, jd)) n++;
		}
		return n;
	}

	/** Tear down auto-promoted bodies that no longer belong: dropped from the
	 *  filter, validity expired, or `forceAll`. Skips the focused body — ripping
	 *  its mesh out mid-frame breaks the focus pipeline. */
	private teardownAutoPromoted(forceAll: boolean): void {
		if (this.autoPromoted.size === 0) return;
		const jd = this.deps.clock.jd;
		const toRemove: string[] = [];
		for (const id of this.autoPromoted) {
			if (this.deps.inFocus(id)) continue;
			if (forceAll || (this.groupTargets && !this.groupTargets.has(id))) {
				toRemove.push(id);
				continue;
			}
			const body = this.deps.bodyObjects.get(id)?.body;
			if (body && !isCurrentlyValid(body, jd)) toRemove.push(id);
		}
		if (toRemove.length === 0) return;
		this.tearDownBodies(toRemove, this.autoPromoted);
	}

	/** Build the pinned bodies that are dots of a point cloud, now and as they
	 *  load, and take down the ones built for a pin the host has let go of. */
	setPinned(ids: readonly string[]): void {
		this.pinned = new Set(ids);
		const dropped = [...this.pinPromoted].filter((id) => !this.pinned.has(id));
		// The ones being looked at stay, as the reader's own from here on.
		const kept = dropped.filter(this.deps.inFocus);
		for (const id of kept) {
			this.pinPromoted.delete(id);
			this.userPromoted.add(id);
		}
		if (kept.length > 0) this.emitUserPromotedCount();
		this.tearDownBodies(
			dropped.filter((id) => !this.deps.inFocus(id)),
			this.pinPromoted
		);
		this.buildPinned();
	}

	/** Build the places of the ladder above the Sun, and keep them: one built
	 *  for another reason moves over, so that its teardown leaves it. */
	buildLadder(bodies: readonly PositionedBody[]): void {
		let built = false;
		const others = [this.userPromoted, this.pinPromoted, this.systemPromoted, this.autoPromoted];
		for (const body of bodies) {
			const id = body.data.id;
			if (this.buildBodyInstance(body, undefined, false, this.ladderPromoted)) built = true;
			else if (others.map((held) => held.delete(id)).some(Boolean)) this.ladderPromoted.add(id);
		}
		this.emitUserPromotedCount();
		if (built) this.finalizeBuilds();
	}

	private buildPinned(): void {
		let built = false;
		for (const id of this.pinned) {
			const body = this.deps.ctx.getBody(id);
			// A moon outside the focused system is not placed, so not drawn.
			if (!body || body.data.objectType === ObjectType.MOON) continue;
			if (!this.buildBodyInstance(body)) continue;
			built = true;
			if (this.userPromoted.delete(id)) this.pinPromoted.add(id);
		}
		if (!built) return;
		this.emitUserPromotedCount();
		this.finalizeBuilds();
	}

	/** Tear down every user-promoted body not in focus, reverting them to point-cloud dots. */
	clearUserPromoted(): void {
		const toRemove = [...this.userPromoted].filter((id) => !this.deps.inFocus(id));
		this.tearDownBodies(toRemove, this.userPromoted);
		this.emitUserPromotedCount();
	}

	/** Reverse a batch of promotions: remove scene objects, dispose GPU resources,
	 *  mark the parent point-cloud dirty. Caller skips the bodies in focus; `tracker`
	 *  drops bookkeeping alongside the scene objects. */
	private tearDownBodies(ids: string[], tracker: Set<string>): void {
		if (ids.length === 0) return;
		const { bodyObjects, ctx, scene, clickables, meshToBody, pointClouds } = this.deps;
		const dirtySpacecraftParents = new Set<string>();
		const dirtyAsteroidZones = new Set<string>();
		for (const id of ids) {
			const bo = bodyObjects.get(id);
			if (!bo) {
				tracker.delete(id);
				continue;
			}
			// CSS2DRenderer doesn't remove the DOM node when its object leaves
			// the scene graph, so it stays clickable in place. Detach manually.
			if (bo.label) {
				bo.label.element.remove();
				bo.label.removeFromParent();
			}
			// A removed label fires no mouseleave.
			if (this.deps.hoveredBodyIds.delete(id)) document.body.style.cursor = '';
			bo.loadingEl?.remove();
			// A previously-focused body can still carry its model, surface
			// textures, and feature labels — scene.remove alone would leak them.
			unloadBodyModel(bo);
			unloadBodyTexture(bo);
			unloadSiblingLayers(bo);
			disposeNomenclatureLabels(bo);
			// The root holds the label group, the mesh and the star extras.
			scene.remove(bo.root);
			if (bo.trail) scene.remove(bo.trail);
			if (bo.mesh) {
				bo.mesh.geometry.dispose();
				disposeMaterial(bo.mesh.material);
				const idx = clickables.indexOf(bo.mesh);
				if (idx >= 0) clickables.splice(idx, 1);
				meshToBody.delete(bo.mesh);
			}
			if (bo.atmosphere) {
				bo.atmosphere.mesh.geometry.dispose();
				disposeMaterial(bo.atmosphere.mesh.material);
				bo.atmosphere = null;
			}
			if (bo.trail) {
				bo.trail.geometry.dispose();
				disposeMaterial(bo.trail.material);
			}
			// Nothing refreshes a torn-down trail again to release its chunks.
			bo.body.probeTrail?.drop();
			if (bo.planetDot) {
				bo.planetDot.geometry.dispose();
				disposeMaterial(bo.planetDot.material);
			}
			const objectType = bo.body.data.objectType;
			if (objectType === ObjectType.SPACECRAFT) {
				dirtySpacecraftParents.add(bo.body.data.parentId);
			} else if (isAsteroid(objectType) || objectType === ObjectType.COMET) {
				const zone = this.deps.ctx.bodies.findAsteroidZone(id);
				if (zone) dirtyAsteroidZones.add(zone);
			}
			bodyObjects.delete(id);
			tracker.delete(id);
		}
		for (const p of dirtySpacecraftParents) ctx.bodies.dirtySpacecraftGroups.add(p);
		for (const z of dirtyAsteroidZones) ctx.bodies.dirtyAsteroidZones.add(z);
		if (dirtySpacecraftParents.size > 0 || dirtyAsteroidZones.size > 0) {
			pointClouds.rebuildMinor();
		}
	}

	/** Emit the clearable user-promoted count. The bodies in focus are not
	 *  clearable: the camera would look at a torn-down mesh. */
	emitUserPromotedCount(): void {
		if (!this.deps.onUserPromotedChange) return;
		let count = 0;
		for (const id of this.userPromoted) if (!this.deps.inFocus(id)) count++;
		this.deps.onUserPromotedChange(count);
	}
}
