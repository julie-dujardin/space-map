import {
	isAsteroid,
	isExoplanet,
	isExtrasolar,
	ObjectType,
	ZONE_A_RANGE,
	type PositionedBody
} from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { AU_KM, AU_SCALE } from '#lib/math/units.ts';
import { BodyIndex, isTopLevelParent } from '#lib/scene/state/bodies.svelte.ts';
import { EARTH_ID, SSB_ID, SUN_ID } from '#lib/constants.ts';
import { f64dist } from '#lib/scene/animation/math.ts';
import { hillRadiusAU } from '#lib/scene/visibility/hill.ts';
import type { ProbeStore } from '#lib/fetch/position/probes/store.ts';
import { smallBodyCategory, type SmallBodyFilter } from '#lib/fetch/groups/registry.ts';
import { bodyLayer, LayerSet } from '#lib/scene/layers.ts';
import {
	matchesSmallBodyFilter,
	SMALL_BODY_ZONE_PREFIX
} from '#lib/scene/visibility/small-body-filter.ts';
import {
	VISIBILITY,
	REFERENCE_VIEWPORT_HEIGHT,
	PLANETARY_DISTANCE_RATIO_THRESHOLDS,
	SYSTEM_DISTANCE_RATIO_THRESHOLDS,
	FOCUSED_FULL_MULTIPLIER_MOON,
	FOCUSED_FULL_MULTIPLIER_SUN_ORBITING,
	MAX_FULL_MOONS,
	FOCUS_HIDE_MOON_MULTIPLIER,
	MOONLESS_SYSTEM_HILL_FRACTION,
	computeVisibilityFromRatio
} from '#lib/scene/visibility/thresholds.ts';
import { SwitchFade } from '#lib/scene/visibility/switch-fade.ts';
import { ZoneFades } from '#lib/scene/visibility/zone-fade.ts';
import { VisibilityThresholdFades } from '#lib/scene/visibility/threshold-fade.ts';

/** The probes the open page is about: all, a mission's, or none. */
export const ALL_PROBES = 'all';
export type ProbePage = ReadonlySet<string> | typeof ALL_PROBES | null;

/** What a controller built without a map draws: everything. */
const ALL_LAYERS = new LayerSet();

/** NAIF id of the Earth-Moon barycenter, returned by `containingSystemAt` for
 *  any probe inside the Earth system zone (Earth orbiters, lunar orbiters,
 *  mid-flyby probes). */
const EARTH_SYSTEM_NAIF = 3;

/** Declutter reach (AU) for a small-body sub-system, which has no satellite
 *  topology to derive one from. Mirrors the data pipeline's small-bodies zone
 *  radius (4e6 km), inside which probes carry body-relative fits. */
const SMALL_BODY_SYSTEM_REACH_AU = 4.0e6 / AU_KM;

/** Sun-orbiting types that root their own sub-system when focused (declutter,
 *  body-relative probes, moons parented directly on them). Kept as a function
 *  call — inline `A && (B || C)` groupings miscompile in `.svelte.ts`. */
function isSmallBodyType(ot: ObjectType): boolean {
	return isAsteroid(ot) || ot === ObjectType.COMET || ot === ObjectType.DWARF_PLANET;
}

/**
 * Owns focus state and turns camera distance + focus into per-body visibility
 * decisions. Reads body topology from {@link BodyIndex}. Plain mirrors of the
 * reactive fields exist because every `$state` getter trips a reactive-source
 * tag in dev mode, dominating the per-body hot loop.
 */
export class VisibilityController {
	/** Reactive — Svelte consumers read this (attribution bar, popover). */
	focusedBodyId = $state<string>(SUN_ID);
	focusedSystemId = $state<string | null>(null);
	/** Set only when zoomed in — drives hiding of other systems. */
	activeSystemId: string | null = null;
	/** Reactive mirror of `activeSystemId`, for the credits. */
	systemInView = $state<string | null>(null);
	/** Reactive: the key star of the planetary system of another star that
	 *  draws, for the credits. Set by the planet systems each frame. */
	planetSystemInView = $state<string | null>(null);
	isZoomedIn = false;
	/** The main zone and the satellite systems, faded to `activeSystemId`. */
	readonly zones = new ZoneFades();
	/** The sky is being cleared for the constellations. A view state: the
	 *  reader's layers stay as they are, and so does what the open page is
	 *  about. */
	clearSky = false;
	/** How much of the orbit lines and the small bodies' dots shows, 0 to 1:
	 *  a recording fades them out across a cut in time, where they would jump. */
	overlayFade = 1;
	private readonly clearing = new SwitchFade(false);
	private readonly thresholds = new VisibilityThresholdFades();
	private share = 1;
	/** Reactive: false once `systemShare` is 0, for the credits. */
	systemDrawn = $state(true);
	/** Reactive: the focused body draws with no halo, for the credits. Set by
	 *  the visibility pass each frame. */
	focusedAtFullSize = $state(false);
	/** The body an artist's impression draws on with no halo: the focused one,
	 *  else the nearest. Null for none. Set by the visibility pass each frame. */
	impressionInView: string | null = null;
	/** The node of a drawn pair that shows, placed on an orbit that is not of
	 *  measured elements. Null for none. Set by the renderer each frame. */
	placementInView: number | null = null;
	/** The starfield's share of the sky, 0 to 1. Set by the renderer each frame. */
	starShare = 0;
	/** The share of the stars the starfield draws on their own. Set by the
	 *  renderer each frame. */
	exactStarShare = 0;
	/** The share of each planetary system of another star that draws, by its
	 *  host's scene id. Set by the renderer each frame. */
	systemShares: ReadonlyMap<string, number> = new Map();
	/** The largest share of a planetary system or a drawn orbit of another star;
	 *  0 when none draws. Inside one, the other stars are its sky. Set by the
	 *  renderer each frame. */
	insideShare = 0;
	/** The share of the centre of each star system in view that shows, by its
	 *  scene id. A centre has no threshold, as the Sun has none. A node that a
	 *  star takes over has 0, also when it is the focus. Set by the renderer each
	 *  frame. */
	systemCentres: ReadonlyMap<string, number> = new Map();
	/** The share of each halo that the view picked (`view-promotion.ts`), by
	 *  scene id: it fades in when picked and out when let go. A body that the
	 *  view did not pick has none. Set by the renderer each frame. */
	viewShares: ReadonlyMap<string, number> = new Map();
	/** The Sun and the places that hold it, from the bottom up (`ladder.ts`).
	 *  Set by the renderer once they load. */
	ladder: readonly string[] = [SUN_ID];

	private focusedBodyIdPlain: string = SUN_ID;
	private focusedSystemIdPlain: string | null = null;
	/** The landed probe in view on the focused body. */
	private subjectIdPlain: string | undefined;
	/** True while the trajectory scrubber drives the focused system (see
	 *  {@link setTravelSystem}); cleared by any real focus. */
	private travelSystemActive = false;
	private cameraDistThreeJS = 0;
	private lastRecomputeDist = -1;
	/** Latest jd from `updateCamera`. Used by probe annotation lookups so
	 *  per-body callers don't have to thread jd through. */
	private currentJd = 0;
	/** Camera distance (AU) below which the solar system hides so the focused
	 *  planetary system stands out. From the focused body's satellites: 2×a for
	 *  moons, instantaneous distance-to-parent for spacecraft. Zero = never hides. */
	private hideThresholdAU = 0;
	// Cached scaled thresholds — recomputed in updateViewport() on canvas resize.
	private scaledPlanetary = PLANETARY_DISTANCE_RATIO_THRESHOLDS;
	private scaledSystem = SYSTEM_DISTANCE_RATIO_THRESHOLDS;
	/** IDs of moons allowed FULL visibility after the crowding cap is applied. */
	private fullMoonIds = new Set<string>();
	/** Per-frame cache for getMoonVisibility, cleared in updateCamera. */
	private moonVisibilityCache = new Map<string, VISIBILITY>();
	/** Bodies a host wants in sight from however far. */
	private pinned: ReadonlySet<string> = new Set();
	private tripEnds: ReadonlySet<string> = new Set();

	constructor(
		private readonly bodies: BodyIndex,
		private readonly getProbeStore: () => ProbeStore | null = () => null,
		private readonly getEarthSatGroupFilter: () => ReadonlySet<string> | null = () => null,
		private readonly getSmallBodyFilter: () => SmallBodyFilter | null = () => null,
		private readonly getLayers: () => LayerSet = () => ALL_LAYERS,
		private readonly getEarthTypeFilter: () => ReadonlySet<ObjectType> | null = () => null,
		private readonly getProbePage: () => ProbePage = () => null
	) {}

	/** Per-tick mask read by the orbit worker pool to hide non-matching small
	 *  bodies. Zero when the active filter is class-based (or none) — only the
	 *  flag-kind filter carries a non-zero mask. */
	getRequiredFlags(): number {
		const f = this.getSmallBodyFilter();
		return f?.kind === 'flag' ? f.mask : 0;
	}

	/**
	 * Call from resize() in SceneRenderer whenever the canvas dimensions change.
	 * Recomputes scaled thresholds (FULL and FAR scale linearly; CLOSE is geometric and unchanged).
	 */
	updateViewport(height: number): void {
		const sf = (height / REFERENCE_VIEWPORT_HEIGHT) ** 1.5;
		const scale = (base: typeof PLANETARY_DISTANCE_RATIO_THRESHOLDS) => ({
			...base,
			[VISIBILITY.FULL]: base[VISIBILITY.FULL] * sf,
			[VISIBILITY.FAR]: base[VISIBILITY.FAR] * sf
		});
		this.scaledPlanetary = scale(PLANETARY_DISTANCE_RATIO_THRESHOLDS);
		this.scaledSystem = scale(SYSTEM_DISTANCE_RATIO_THRESHOLDS);
	}

	/** Call from useTask every frame. */
	updateCamera(dist: number, jd: number): void {
		this.cameraDistThreeJS = dist;
		this.currentJd = jd;
		this.moonVisibilityCache.clear();
		// Refresh focused-system from the live annotation when focused on a
		// probe — captured-at-setFocused state would go stale as jd advances
		// past the flyby window or as chunks settle after an async ensure().
		// While the trajectory scrubber owns the focus, the renderer drives the
		// system instead (setTravelSystem) and any prior probe focus is stale.
		if (!this.travelSystemActive) this.refreshProbeFocusedSystem();
		// Probes move between frames, so the hide threshold is recomputed every
		// frame (iterating direct children of one body is cheap).
		this.hideThresholdAU = this.computeHideThreshold();
		// Derived fresh each frame rather than on zoom edges: the focused system
		// can change while the zoom does not (flyby probe, scrubbed craft), and
		// edge-gating would hold the stale system active.
		this.isZoomedIn = dist / AU_SCALE < this.hideThresholdAU;
		this.setActiveSystem(this.isZoomedIn ? this.focusedSystemIdPlain : null);
		// Only recompute when distance changes by more than 0.5% — avoids a filter+sort every frame
		if (Math.abs(dist - this.lastRecomputeDist) > this.lastRecomputeDist * 0.005 + 0.001) {
			this.lastRecomputeDist = dist;
			this.recomputeFullMoons();
		}
	}

	/** The planetary system's share of the view (`system-fade.ts`): at 0 only
	 *  the Sun draws, and every other body and cloud is hidden. Set by the
	 *  renderer each frame. */
	get systemShare(): number {
		return this.share;
	}

	set systemShare(share: number) {
		this.share = share;
		this.systemDrawn = share > 0;
	}

	private setActiveSystem(sysId: string | null): void {
		this.activeSystemId = sysId;
		this.systemInView = sysId;
	}

	/** Advances after camera visibility selects this frame's targets. */
	stepZones(dtMs: number): void {
		this.zones.step(this.activeSystemId, dtMs);
		this.clearing.step(this.clearSky, dtMs);
		this.thresholds.beginFrame(dtMs);
	}

	haloThresholdShare(id: string, shown: boolean): number {
		return this.thresholds.haloShare(id, shown);
	}

	labelThresholdShare(id: string, shown: boolean): number {
		return this.thresholds.labelShare(id, shown);
	}

	orbitThresholdShare(id: string, shown: boolean): number {
		return this.thresholds.orbitShare(id, shown);
	}

	get fading(): boolean {
		return this.zones.fading || this.thresholds.fading || this.clearing.fading;
	}

	/** Probe focus reads the `systemIntervals` annotation instead of walking
	 *  parentId — a flyby probe's parentId flips per-frame and can be stale
	 *  during chunk-load gaps. No-op for non-probe focus. */
	private refreshProbeFocusedSystem(): void {
		const ps = this.getProbeStore();
		if (!ps) return;
		const focused = this.bodies.bodiesById.get(this.focusedBodyIdPlain);
		if (!focused || focused.data.orbitalSource !== OrbitalSource.SPICE_PROBE) return;
		const sysNaif = ps.containingSystemAt(focused.data.id, this.currentJd);
		// Small-body zones carry no barycentric system; the stamped per-record
		// fit center (Bennu for OSIRIS-REx) is the system instead.
		const sysId =
			sysNaif !== null ? `naif-${sysNaif}` : ps.stampedFitCenterAt(focused.data.id, this.currentJd);
		if (sysId === this.focusedSystemIdPlain) return;
		this.focusedSystemId = sysId;
		this.focusedSystemIdPlain = sysId;
		this.lastRecomputeDist = -1; // force fullMoons recompute against the new system
	}

	/**
	 * The planetary system `body` belongs to (its barycenter's id), or null for
	 * top-level bodies, which are in no system.
	 */
	resolveSystemId(body: PositionedBody): string | null {
		// Another star's system has no barycentre or zone of the solar system.
		if (isExtrasolar(body) || isExoplanet(body)) return null;
		// A planetary barycenter IS the system root (planets/moons are its children),
		// but the SSB (naif-0) is top-level, not a system.
		const isSystemBarycenter =
			body.data.objectType === ObjectType.BARYCENTER &&
			isTopLevelParent(body.data.parentId) &&
			!isTopLevelParent(body.data.id);
		const isTopLevel =
			body.data.objectType === ObjectType.STAR ||
			(!isSystemBarycenter && isTopLevelParent(body.data.parentId));
		if (isSystemBarycenter) return body.data.id;
		if (isTopLevel) {
			// Sun-orbiting small bodies are their own (sub-)system: their moons
			// and body-relative probes parent directly on them, and the zoomed-in
			// declutter must engage near them just like near a planet. Local
			return isSmallBodyType(body.data.objectType) ? body.data.id : null;
		}
		// parentId is either the system barycenter (e.g. Earth's parent is naif-3) or
		// a system member one level deeper (e.g. an Earth satellite's parent is naif-399,
		// whose parent is naif-3). Satellites aren't recorded as barycenter children
		// — too many — so resolve by walking up via bodiesById instead.
		const parent = this.bodies.bodiesById.get(body.data.parentId);
		return parent && !isTopLevelParent(parent.data.parentId)
			? parent.data.parentId
			: body.data.parentId;
	}

	/**
	 * Names the system the scrubbed trajectory craft is in, or null in
	 * interplanetary space. The craft is nobody's child, so the renderer drives
	 * this every frame from the trip's stops, like a flyby probe's annotation.
	 * Holds until the next real focus; the zoom-hide gate is unaffected.
	 */
	setTravelSystem(sysId: string | null): void {
		this.travelSystemActive = true;
		if (sysId === this.focusedSystemIdPlain) return;
		this.focusedSystemId = sysId;
		this.focusedSystemIdPlain = sysId;
		this.lastRecomputeDist = -1; // force fullMoons recompute against the new system
	}

	/** Whether the reader looks at this body: the focus, or the landed probe on it. */
	inFocus(id: string): boolean {
		return id === this.focusedBodyIdPlain || id === this.subjectIdPlain;
	}

	clearTravelSystem(): void {
		this.travelSystemActive = false;
	}

	/** `subject` is the landed probe in view on `body`. */
	setFocused(body: PositionedBody, subject?: PositionedBody): void {
		this.travelSystemActive = false;
		this.subjectIdPlain = subject?.data.id;
		if (body.data.id === this.focusedBodyIdPlain) return;
		this.focusedBodyId = body.data.id;
		this.focusedBodyIdPlain = body.data.id;
		const sysId = this.resolveSystemId(body);
		this.focusedSystemId = sysId;
		this.focusedSystemIdPlain = sysId;
		// Refresh the hide threshold against the new focus before deciding
		// whether the existing camera distance counts as "zoomed in".
		this.hideThresholdAU = this.computeHideThreshold();
		this.isZoomedIn = this.cameraDistThreeJS / AU_SCALE < this.hideThresholdAU;
		this.setActiveSystem(this.isZoomedIn ? sysId : null);
		this.lastRecomputeDist = -1; // force recompute on next updateCamera
		this.recomputeFullMoons();
	}

	/** Ratio-based visibility for a moon, gated on the focused system — the
	 *  distance ratio alone says nothing about proximity to the parent, so an
	 *  ungated moon pops in whenever the camera zooms close to anything.
	 *  Asteroid moons skip the crowding cap (sparse per parent). */
	getMoonVisibility(moon: PositionedBody): VISIBILITY {
		if (this.systemShare === 0) return VISIBILITY.HIDE;
		if (this.getLayers().hidesBody(moon.data.objectType, moon.data.parentId)) {
			return VISIBILITY.HIDE;
		}
		const cached = this.moonVisibilityCache.get(moon.data.id);
		if (cached !== undefined) return cached;
		let vis: VISIBILITY;
		// Asteroid parents live in `asteroidBodiesByZone`, not `bodiesById`, so go through getBody.
		const parent = this.bodies.getBody(moon.data.parentId);
		const isAsteroidMoon = parent !== undefined && isAsteroid(parent.data.objectType);
		// A focused small body roots its own sub-system (resolveSystemId), so
		// the system gate covers asteroid moons without a focusedBodyId match.
		const inFamily = this.isInFocusedSystem(moon.data.parentId);
		if (!inFamily) {
			vis = VISIBILITY.HIDE;
		} else if (isAsteroidMoon && !this.matchesSmallBodyClass(moon.data.parentId)) {
			// Asteroid moon inherits its parent's class — hide when the parent's
			// zone is filtered out.
			vis = VISIBILITY.HIDE;
		} else {
			const ratio = this.cameraDistThreeJS / AU_SCALE / moon.data.a; // Three.js units → AU
			const isFocused = this.inFocus(moon.data.id);
			vis = computeVisibilityFromRatio(
				ratio,
				this.scaledPlanetary,
				FOCUSED_FULL_MULTIPLIER_MOON,
				isFocused
			);
			// Crowding cap: demote FULL → CAPPED if not in the top-N set
			if (
				!isAsteroidMoon &&
				vis === VISIBILITY.FULL &&
				!this.fullMoonIds.has(moon.data.id) &&
				!isFocused
			)
				vis = VISIBILITY.CAPPED;
		}
		this.moonVisibilityCache.set(moon.data.id, vis);
		return vis;
	}

	/** The share of the planetary system that `body` is in: its star's for a
	 *  planet of another star, its own for a star on a drawn orbit, else the
	 *  Sun's. A pinned planet or star of another system and a system's centre
	 *  show without their system, as a focused star does: from outside, no
	 *  other name marks them. */
	systemShareOf(body: PositionedBody): number {
		const { id } = body.data;
		if (isExtrasolar(body)) {
			const share = this.systemShares.get(id) ?? 0;
			const held = this.pinned.has(id) || this.isCentre(id);
			return held ? Math.max(share, this.exactStarShare) : share;
		}
		if (!isExoplanet(body)) return this.systemShare;
		const share = this.systemShares.get(body.data.parentId) ?? 0;
		return this.pinned.has(body.data.id) ? Math.max(share, this.exactStarShare) : share;
	}

	/** The centre of a system in view has no threshold, as the Sun has none. */
	private isCentre(id: string): boolean {
		return this.systemCentres.get(id) === 1;
	}

	/** The share of a star of another system that its halo and name show with.
	 *  The focused star and the hosts of the drawn systems show with their
	 *  planets, before the rest of the sky is in. */
	starShareOf(id: string, focused: boolean): number {
		return focused || this.systemShares.has(id) ? this.exactStarShare : this.starShare;
	}

	setPinned(ids: Iterable<string>): void {
		this.pinned = new Set(ids);
	}

	/** The planner is about these, so a cleared sky leaves them. */
	setTripEnds(ids: Iterable<string>): void {
		this.tripEnds = new Set(ids);
	}

	isPinned(id: string): boolean {
		return this.pinned.has(id);
	}

	/** {@link ratioVisibility}, except that a pinned body and a system's centre
	 *  are never let drop out: neither its distance nor a hidden layer takes its
	 *  halo and orbit away. */
	getPlanetVisibility(body: PositionedBody, camDistThreeJS: number): VISIBILITY {
		if (isExtrasolar(body) && this.isCentre(body.data.id)) return VISIBILITY.FULL;
		// Only the star is left: a pin does not keep a body of its system either.
		if (this.systemShareOf(body) === 0 && body.data.objectType !== ObjectType.STAR) {
			return VISIBILITY.HIDE;
		}
		const pinned = this.pinned.has(body.data.id);
		const vis = this.ratioVisibility(body, camDistThreeJS, pinned);
		return pinned && vis !== VISIBILITY.CLOSE ? VISIBILITY.FULL : vis;
	}

	/** Distance-ratio based visibility for non-moon, non-star bodies. Probes and
	 *  other planet-orbiters get moon-style ratio gating (against distance-to-
	 *  parent, or planet-relative `a`); bodies that orbit the Sun or another
	 *  star use the ratio to their semi-major axis about the star. A star on a
	 *  drawn orbit uses the one of its pair. */
	private ratioVisibility(
		body: PositionedBody,
		camDistThreeJS: number,
		pinned: boolean
	): VISIBILITY {
		if (!pinned && this.getLayers().hidesBody(body.data.objectType, body.data.parentId)) {
			return VISIBILITY.HIDE;
		}
		if (this.bodyUnclearedShare(body) === 0) return VISIBILITY.HIDE;
		// Check SPICE_PROBE before isSystemBody — Mars-zone probes carry parentId=naif-499,
		// which would otherwise satisfy isSystemBody and short-circuit to FULL.
		if (body.data.orbitalSource === OrbitalSource.SPICE_PROBE) {
			return this.getProbeVisibility(body, camDistThreeJS);
		}

		// Earth-sat group focus: hide any earth-orbiting non-member, including
		// promoted ones (URL-loaded sats, labels-file auto-promotes) that don't
		// go through the chunk-time filter.
		const earthFilter = this.getEarthSatGroupFilter();
		if (earthFilter && body.data.parentId === EARTH_ID && !earthFilter.has(body.data.id)) {
			return VISIBILITY.HIDE;
		}

		// Small-body class focus: promoted asteroids/comets and dwarf planets
		// bypass the point-cloud render-time mask, so apply the zone check
		// here. Local hoist sidesteps a svelte `.svelte.ts` miscompile of
		// `(A || B) && C`.
		const ot = body.data.objectType;
		const isClassFiltered =
			isAsteroid(ot) || ot === ObjectType.COMET || ot === ObjectType.DWARF_PLANET;
		if (isClassFiltered && !this.matchesSmallBodyClass(body.data.id)) {
			return VISIBILITY.HIDE;
		}

		if (this.bodies.isSystemBody(body)) {
			if (!this.isInFocusedSystem(body.data.parentId)) return VISIBILITY.HIDE;
			const refA = body.data.a;
			if (!refA || refA <= 0) return VISIBILITY.FULL;
			const isFocused = this.inFocus(body.data.id);
			return computeVisibilityFromRatio(
				camDistThreeJS / AU_SCALE / refA,
				this.scaledPlanetary,
				FOCUSED_FULL_MULTIPLIER_MOON,
				isFocused
			);
		}

		// A planet of the Sun has its `a` about its barycentre, and the
		// barycentre has the one about the Sun.
		let refA = body.extrasolar?.pairAxis ?? body.data.a;
		if (!isTopLevelParent(body.data.parentId)) {
			const parent = this.bodies.bodiesById.get(body.data.parentId);
			if (parent?.data.a) refA = parent.data.a;
		}
		if (!refA || refA < 0) {
			// e < 0.9 → not a comet, so a zero/missing a is a data problem worth surfacing.
			if (refA === 0 && body.data.e < 0.9) {
				console.warn(
					`No semi-major axis available for body ${body.data.id} (${body.data.name}), falling back to FULL visibility`
				);
			}
			return VISIBILITY.FULL;
		}
		const isFocused = this.inFocus(body.data.id);
		// A star on no orbit has no line to mark it: its halo is all there is.
		const noLine = isExtrasolar(body) && !body.orbitElements;
		const tier = computeVisibilityFromRatio(
			camDistThreeJS / AU_SCALE / refA,
			this.scaledSystem,
			FOCUSED_FULL_MULTIPLIER_SUN_ORBITING,
			isFocused || noLine
		);
		// `refA` is the heliocentric orbit (Pluto borrows its barycenter's ~39 AU
		// a), so this ratio reaches CLOSE while a small body's disc is still
		// sub-pixel — dropping the halo with nothing to replace it. The disc-vs-halo
		// handoff belongs to applyLabelDisplay's pixel test; keep a halo here.
		return tier === VISIBILITY.CLOSE ? VISIBILITY.FULL : tier;
	}

	/** A flyby or cruise probe has a heliocentric fit. It is gated like a
	 *  Sun-orbiting body and shows in the solar view.
	 *  A captured probe has no such fit. It shows only in the focused system,
	 *  and only while its distance to its parent is large on screen.
	 *  `camDistThreeJS` is the camera distance to the probe. */
	private getProbeVisibility(body: PositionedBody, camDistThreeJS: number): VISIBILITY {
		const ps = this.getProbeStore();
		const inSysNaif = ps ? ps.containingSystemAt(body.data.id, this.currentJd) : null;

		// Earth-sat group focus: clear the whole Earth system zone of probes
		// (Earth orbiters, lunar orbiters, mid-flyby) so they don't crowd the
		// focused group.
		if (inSysNaif === EARTH_SYSTEM_NAIF && this.getEarthSatGroupFilter()) {
			return VISIBILITY.HIDE;
		}

		const isFocused = this.inFocus(body.data.id);

		// Flyby/cruise probes keep a heliocentric fit even mid-encounter; only a
		// captured orbiter is bound and takes the moon-style hidden-in-solar gate.
		const captured = ps ? !ps.hasHeliocentricFit(body.data.id, this.currentJd) : false;

		if (!captured) {
			const sun = this.bodies.bodiesById.get(SUN_ID);
			const helioDist =
				sun?.position && body.position ? f64dist(body.position, sun.position) / AU_SCALE : 0;
			if (helioDist === 0) return VISIBILITY.FULL;
			const ratio = this.cameraDistThreeJS / AU_SCALE / helioDist;
			const tier = computeVisibilityFromRatio(
				ratio,
				this.scaledSystem,
				FOCUSED_FULL_MULTIPLIER_SUN_ORBITING,
				isFocused
			);
			// Probes are point-like — no mesh disc to take over from the icon, so the
			// CLOSE tier would hide the icon with nothing to replace it.
			return tier === VISIBILITY.CLOSE ? VISIBILITY.FULL : tier;
		}

		if (!this.isProbeInFocusedSystem(body)) return VISIBILITY.HIDE;
		const parent = this.bodies.bodiesById.get(body.data.parentId);
		if (!parent?.position || !body.position) return VISIBILITY.FULL;
		const distToParent = f64dist(body.position, parent.position) / AU_SCALE;
		if (distToParent === 0) return VISIBILITY.FULL;
		// The parent can be far from the focus, so measure from the camera to the probe.
		const ratio = camDistThreeJS / AU_SCALE / distToParent;
		const fullThreshold =
			this.scaledPlanetary[VISIBILITY.FULL] * (isFocused ? FOCUSED_FULL_MULTIPLIER_MOON : 1);
		return ratio <= fullThreshold ? VISIBILITY.FULL : VISIBILITY.HIDE;
	}

	/** True when the probe is in the focused planetary system. Checks `parentId`
	 *  first, then falls back to the `systemIntervals` annotation so flyby probes
	 *  whose parent hasn't flipped yet still count as in-system. */
	private isProbeInFocusedSystem(body: PositionedBody): boolean {
		const parentId = body.data.parentId;
		if (!isTopLevelParent(parentId) && this.isInFocusedSystem(parentId)) return true;
		const ps = this.getProbeStore();
		if (!ps) return false;
		const sysNaif = ps.containingSystemAt(body.data.id, this.currentJd);
		return sysNaif !== null && this.isInFocusedSystem(`naif-${sysNaif}`);
	}

	/** Full rendering = halo + trail. */
	hasFullRendering(body: PositionedBody): boolean {
		return this.fullRenderingShare(body) > 0;
	}

	/** Combines overlapping zones; probe intervals bridge parent-ID load gaps. */
	fullRenderingShare(body: PositionedBody): number {
		return this.zoneRenderingShare(body) * this.bodyUnclearedShare(body);
	}

	private zoneRenderingShare(body: PositionedBody): number {
		const main = this.zones.mainShare;
		if (main === 1 || this.pinned.has(body.data.id)) return 1;
		const home = isTopLevelParent(body.data.parentId) ? body.data.id : body.data.parentId;
		const probeSystem = this.probeSystemId(body);
		let share = main;
		for (const { id, fade } of this.zones.systems) {
			if (
				this.bodies.isInSystem(home, id) ||
				(probeSystem !== null && this.bodies.isInSystem(probeSystem, id))
			) {
				share += fade.share;
			}
		}
		return Math.min(share, 1);
	}

	/** Uses probe intervals because parent IDs can lag during chunk loads. */
	private probeSystemId(body: PositionedBody): string | null {
		if (body.data.orbitalSource !== OrbitalSource.SPICE_PROBE) return null;
		const sysNaif = this.getProbeStore()?.containingSystemAt(body.data.id, this.currentJd);
		return sysNaif === null || sysNaif === undefined ? null : `naif-${sysNaif}`;
	}

	/**
	 * Whether to show the point-cloud for a moon group (by parent ID).
	 * Gated on the focused system and ratio to outermost moon (no zoom threshold).
	 */
	isMoonGroupVisible(parentId: string): boolean {
		if (this.systemShare === 0) return false;
		if (!this.getLayers().isVisible('moons')) return false;
		if (!this.isInFocusedSystem(parentId)) return false;
		const maxA = this.bodies.maxMoonA(parentId);
		if (!maxA) return false;
		const ratio = this.cameraDistThreeJS / AU_SCALE / maxA;
		return ratio <= this.scaledPlanetary[VISIBILITY.FAR];
	}

	isSpacecraftGroupVisible(groupParentId: string): boolean {
		return this.spacecraftGroupShare(groupParentId) > 0;
	}

	/** Returns the share of the cloud's solar or satellite zone. */
	spacecraftGroupShare(groupParentId: string): number {
		const share = this.spacecraftZoneShare(groupParentId);
		const asked =
			groupParentId === EARTH_ID
				? this.getEarthSatGroupFilter() || this.getEarthTypeFilter()
				: this.getProbePage();
		return asked ? share : share * this.unclearedShare;
	}

	private get unclearedShare(): number {
		return 1 - this.clearing.share;
	}

	/** The share of a body that a cleared sky leaves. Probes, asteroids and
	 *  comets go, promoted or not, except what the reader is looking at and what
	 *  the open page is about. A flyby probe's parent flips, so the source
	 *  decides as well as the layer. */
	private bodyUnclearedShare(body: PositionedBody): number {
		if (this.clearing.share === 0) return 1;
		const { id, objectType, parentId, orbitalSource } = body.data;
		const looked = this.inFocus(id) || id === this.focusedSystemIdPlain;
		if (looked || this.pinned.has(id) || this.tripEnds.has(id)) return 1;
		const layer = bodyLayer(objectType, parentId);
		if (layer === 'spacecraft' || orbitalSource === OrbitalSource.SPICE_PROBE) {
			const page = this.getProbePage();
			return page === ALL_PROBES || page?.has(id) ? 1 : this.unclearedShare;
		}
		if (layer !== 'asteroids' && layer !== 'comets') return 1;
		return this.getSmallBodyFilter() ? 1 : this.unclearedShare;
	}

	private zoneUnclearedShare(zone: string): number {
		const asked = this.getSmallBodyFilter() && zone.startsWith(SMALL_BODY_ZONE_PREFIX);
		return asked ? 1 : this.unclearedShare;
	}

	private spacecraftZoneShare(groupParentId: string): number {
		if (this.systemShare === 0) return 0;
		if (this.getLayers().hidesSpacecraftGroup(groupParentId)) return 0;
		const parent = this.bodies.bodiesById.get(groupParentId);
		// A cloud is drawn about its parent. With no place for the parent, there
		// is nowhere to draw it.
		if (groupParentId !== SSB_ID && !parent?.position) return 0;
		if (isTopLevelParent(groupParentId)) return this.zones.mainShare;
		if (parent?.data.objectType === ObjectType.STAR) return this.zones.mainShare;
		for (const { id, fade } of this.zones.systems) {
			if (this.bodies.isInSystem(groupParentId, id)) return fade.share;
		}
		return 0;
	}

	/** Asteroids fade with the main zone while their ordinary gates pass. */
	asteroidGroupShare(zone: string): number {
		return this.isAsteroidGroupVisible(zone)
			? this.zones.mainShare * this.zoneUnclearedShare(zone)
			: 0;
	}

	/** Whether an asteroid zone's point-cloud is visible: camera distance vs. the
	 *  zone's `a` range (undefined range = always visible). A `class` filter
	 *  hides non-matching zones here; a `flag` filter (NEO/PHA) leaves every
	 *  zone visible and masks points via `requiredFlags` in the worker instead. */
	isAsteroidGroupVisible(zone: string): boolean {
		if (this.systemShare === 0) return false;
		if (this.getLayers().hidesZone(zone)) return false;
		if (this.zones.mainShare === 0 || this.zoneUnclearedShare(zone) === 0) return false;
		// The asteroid clouds are drawn about the Sun.
		if (!this.bodies.bodiesById.get(SUN_ID)?.position) return false;
		const filter = this.getSmallBodyFilter();
		if (filter && zone.startsWith(SMALL_BODY_ZONE_PREFIX)) {
			const className = zone.slice(SMALL_BODY_ZONE_PREFIX.length);
			if (filter.kind === 'class' && className !== filter.className) return false;
			if (filter.kind === 'category' && smallBodyCategory(className) !== filter.category) {
				return false;
			}
		}
		const range = ZONE_A_RANGE[zone];
		if (!range) return true;
		const camDistAU = this.cameraDistThreeJS / AU_SCALE;
		const ratio = camDistAU / range.maxA;
		// reduce clutter by lowering threshold a bit
		return ratio <= this.scaledSystem[VISIBILITY.FAR] / 3;
	}

	isInActiveSystem(parentId: string): boolean {
		return this.bodies.isInSystem(parentId, this.activeSystemId);
	}

	/** Dump every visibility signal for one body id (test + console diagnostic). */
	debugBody(id: string): Record<string, unknown> | null {
		const body = this.bodies.getBody(id);
		if (!body) return { id, found: false };
		const ot = body.data.objectType;
		const isMoon = ot === ObjectType.MOON;
		const ps = this.getProbeStore();
		const vis = isMoon
			? this.getMoonVisibility(body)
			: this.getPlanetVisibility(body, this.cameraDistThreeJS);
		return {
			id,
			name: body.data.name,
			objectType: ObjectType[ot],
			orbitalSource: body.data.orbitalSource,
			parentId: body.data.parentId,
			a: body.data.a,
			jd: this.currentJd,
			isMoon,
			isSystemBody: this.bodies.isSystemBody(body),
			isInFocusedSystem_parent: this.isInFocusedSystem(body.data.parentId),
			focusedBodyId: this.focusedBodyIdPlain,
			focusedSystemId: this.focusedSystemIdPlain,
			activeSystemId: this.activeSystemId,
			isZoomedIn: this.isZoomedIn,
			hideThresholdAU: this.hideThresholdAU,
			containingSystemAt: ps ? ps.containingSystemAt(body.data.id, this.currentJd) : null,
			camDistAU: this.cameraDistThreeJS / AU_SCALE,
			visibility: VISIBILITY[vis],
			hasFullRendering: this.hasFullRendering(body)
		};
	}

	/** True if `body` (the body itself or by parentage) belongs to `sysId`. */
	isBodyInSystem(body: PositionedBody, sysId: string): boolean {
		return body.data.id === sysId || this.bodies.isInSystem(body.data.parentId, sysId);
	}

	private isInFocusedSystem(parentId: string): boolean {
		return this.bodies.isInSystem(parentId, this.focusedSystemIdPlain);
	}

	/** True when no small-body filter is active or the body satisfies it.
	 *  Asteroid moons are gated via parent-id lookup in getMoonVisibility. */
	private matchesSmallBodyClass(id: string): boolean {
		const filter = this.getSmallBodyFilter();
		// Nothing filtered: every body is on-class.
		if (filter === null) return true;
		return matchesSmallBodyFilter(this.bodies, id, filter);
	}

	/**
	 * Recomputes which moons qualify for FULL visibility, capped at MAX_FULL_MOONS.
	 * Among moons that pass the ratio threshold, only the closest to their parent (smallest a) win.
	 * Called every frame from updateCamera and on focus change from setFocused.
	 */
	private recomputeFullMoons(): void {
		this.fullMoonIds.clear();
		const sysId = this.focusedSystemIdPlain;
		if (!sysId) return;
		const camDistAU = this.cameraDistThreeJS / AU_SCALE;
		const children: PositionedBody[] = [];
		for (const id of this.bodies.getChildren(sysId) ?? []) {
			const b = this.bodies.bodiesById.get(id);
			if (
				b &&
				b.data.objectType === ObjectType.MOON &&
				camDistAU / b.data.a <= this.scaledPlanetary[VISIBILITY.FULL]
			)
				children.push(b);
		}
		children
			.sort((a, b) => a.data.a - b.data.a)
			.slice(0, MAX_FULL_MOONS)
			.forEach((m) => this.fullMoonIds.add(m.data.id));
	}

	/** Camera distance (AU) below which the solar system is decluttered.
	 *  Infinity when no system is focused — nothing to declutter for. */
	private computeHideThreshold(): number {
		const sysId = this.focusedSystemIdPlain;
		if (!sysId) return Infinity;
		return this.systemReachAU(sysId);
	}

	/** How far `sysId` reaches, AU — the declutter radius, and what the scrubbed
	 *  trajectory craft measures itself against. Twice the outermost moon's
	 *  semi-major axis; only natural satellites count, so the reach is fixed in
	 *  time — a probe's distance to its parent moves every frame and would drag
	 *  the threshold along with it. A moonless system falls back to a slice of
	 *  its Hill sphere. */
	systemReachAU(sysId: string): number {
		const maxA = this.bodies.maxMoonA(sysId);
		if (maxA) return FOCUS_HIDE_MOON_MULTIPLIER * maxA;
		const root = this.bodies.getBody(sysId);
		if (!root) return 0;
		// Small-body sub-system (Bennu, 67P, Ceres…): members live outside
		// `bodiesById`, so `maxMoonA` sees nothing — use the fixed zone reach.
		if (isSmallBodyType(root.data.objectType)) return SMALL_BODY_SYSTEM_REACH_AU;
		const hill = hillRadiusAU(root.data);
		return hill ? hill * MOONLESS_SYSTEM_HILL_FRACTION : 0;
	}
}
