import { Quaternion, type Vector3 } from 'three';
import {
	isExtrasolar,
	isMajorBody,
	ObjectType,
	type BodyData,
	type PositionedBody,
	type Unplaced
} from '#lib/types/objects.ts';
import { kmToScene } from '#lib/math/units.ts';
import {
	applyOrientation,
	applyPointing,
	applySouthTowardParent,
	applyUpVector,
	landedHeadingAt,
	turnToHeading,
	type PointingSpec
} from '#lib/math/orientation.ts';
import { isModelBearing } from '#lib/scene/objects/body/model.ts';
import { EARTH_ID, SSB_ID, SUN_ID } from '#lib/constants.ts';
import { classifyLagrange } from '#lib/math/orbit/lagrange.ts';
import { elementsOffset, existsAt } from '#lib/math/orbit/offset.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { isExtrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { isLandedAt, jdToEt, probeSubPositionKm } from '#lib/fetch/position/probes/propagate.ts';
import { resolveProbePrimary } from '#lib/fetch/position/probes/primary.ts';
import { planRideMarkers } from '#lib/fetch/position/probes/passenger.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { UncoveredPass, type EdgeSide } from '#lib/scene/out-of-range-notice.ts';
import { renderLandedProbe } from './landed-probe';
import { posePlanet } from '#lib/scene/exoplanets/pose.ts';
import { setSpacecraftGlyph } from '#lib/scene/label/factory.ts';
import { setLabelAnnotation } from '#lib/scene/label/annotations.ts';
import { host } from '#lib/host.ts';
import type { PositionDiagnostics } from './diagnostics';
import { SSB_POSITION, setOrbitCenter, setPlaced, setTrailAnchor, setUnplaced } from './placement';

/** Where `jd` falls against sorted `spans`: null inside one. A body with no
 *  span is past them all. */
function outsideSpans(spans: readonly (readonly [number, number])[], jd: number): EdgeSide | null {
	if (spans.length === 0) return 'outside';
	if (jd < spans[0][0]) return 'before';
	if (jd > spans[spans.length - 1][1]) return 'after';
	for (const [start, end] of spans) if (jd >= start && jd <= end) return null;
	return 'outside';
}

/** A moon of a system other than `sysId`, and not the focus: a pass skips it. */
export function outsideFocusedSystem(
	d: BodyData,
	sysId: string | null,
	focusedId: string | undefined
): boolean {
	return d.objectType === ObjectType.MOON && d.parentId !== sysId && d.id !== focusedId;
}

/** An extrasolar object on no orbit stays where its record or its name-tree
 *  row puts it, at every date. */
function fixedPlace(body: PositionedBody): Vec3 | null {
	const at = body.extrasolar?.scene ?? body.rowPlace;
	return at ? setPlaced(body, at[0], at[1], at[2]) : setUnplaced(body, 'never');
}

/** Scratch for the focused probe's attitude quaternion (one body per frame). */
const attitudeQuat = new Quaternion();

/** A hidden probe or minor body moves on every `HIDDEN_STRIDE`th frame only;
 *  nothing on screen reads its position in between. */
const HIDDEN_STRIDE = 4;
let nextStaggerSlot = 0;

/** Last world position per body for `velocity`-target pointing. Only the focused
 *  model carries a pointing spec, so this stays tiny. */
const velCache = new Map<
	string,
	{ jd: number; pos: [number, number, number]; dir: [number, number, number] | null }
>();

function needsVelocity(spec: PointingSpec): boolean {
	return spec.primary.target === 'velocity' || spec.secondary?.target === 'velocity';
}

/** Finite-difference world velocity direction; source-agnostic. Reuses the last
 *  good direction while paused (dt = 0); undefined until two distinct-jd samples
 *  exist. Sign-corrected so reverse playback still yields the prograde heading. */
function estimateVelocity(
	id: string,
	jd: number,
	pos: readonly [number, number, number]
): [number, number, number] | undefined {
	const prev = velCache.get(id);
	let dir = prev?.dir ?? null;
	if (prev && jd !== prev.jd) {
		const s = Math.sign(jd - prev.jd);
		const vx = (pos[0] - prev.pos[0]) * s;
		const vy = (pos[1] - prev.pos[1]) * s;
		const vz = (pos[2] - prev.pos[2]) * s;
		const len = Math.hypot(vx, vy, vz);
		if (len > 1e-12) dir = [vx / len, vy / len, vz / len];
	}
	velCache.set(id, { jd, pos: [pos[0], pos[1], pos[2]], dir });
	return dir ?? undefined;
}

/**
 * Settles where a body is at a date. The frame loop and every other reader go
 * through `place`, so one set of rules decides what has a place.
 *
 * A place is settled into the scene. While the scene stays at the date of the
 * last pass, a reader gets the place for that date: one for the date it asks
 * for would move the body in a scene that shows another date.
 */
/**
 * Turn what the scene draws of a body with a measured spin to its spin at
 * `jd`: its sphere, its shape model, the anchor of its surface names, and its
 * rings. Each pass does it for every body placed.
 */
export function turnBody(body: PositionedBody, bo: BodyObjects, jd: number): void {
	const orientation = body.orientation;
	if (!orientation) return;
	if (bo.mesh) applyOrientation(bo.mesh, orientation, jd, body.nutPrec);
	// Natural-body shape model shares the sphere's IAU spin. Neither its
	// mount nor the overlay carries rotation, so writing the local
	// quaternion is enough. The label anchor co-rotates so surface
	// features stay pinned to the model.
	if (bo.model) applyOrientation(bo.model, orientation, jd, body.nutPrec);
	if (bo.nomenclatureAnchor) applyOrientation(bo.nomenclatureAnchor, orientation, jd, body.nutPrec);
	// Rings inherit the planet's pole orientation (geometry pre-rotated so
	// local +Y is the pole). Re-applied each pass so nutation/precession/spin
	// stay in sync with the planet.
	for (const ring of bo.rings) applyOrientation(ring.mesh, orientation, jd, body.nutPrec);
}

export class Placer {
	/** Placed on every frame, hidden or not. */
	focusedId: string | undefined;
	/** The Sun, planets and moons in view past their kernels at the pass date.
	 *  Other bodies are placed on some frames only while hidden, and would make
	 *  the list flicker. */
	readonly noData = new UncoveredPass();
	private passJd = NaN;
	private frame: number | undefined;
	/** Bodies settled for `passJd`, by id. A body that replaces one under its
	 *  id has no place of its own yet, so the match is on the object. */
	private readonly settled = new Map<string, PositionedBody>();
	/** Bodies being settled now, to stop a parent cycle. */
	private readonly settling = new Set<string>();
	private ride = planRideMarkers([], undefined, () => undefined);
	private rideJd = NaN;
	private rideFocus: string | undefined;

	constructor(
		private readonly ctx: ContextManager,
		private readonly bodyObjects: Map<string, BodyObjects>,
		private readonly diagnostics: PositionDiagnostics,
		/** True while the scene stays at the date of the last pass. */
		private readonly held: () => boolean = () => false
	) {}

	/** The date of the last pass, which the scene shows: the renderer opens
	 *  each pass at the date it then holds as its own. NaN before the first. */
	get jd(): number {
		return this.passJd;
	}

	/** Open a frame pass at `jd`. `frame` absent: no body is skipped. */
	begin(jd: number, focusedId: string | undefined, frame: number | undefined): void {
		this.passJd = jd;
		this.focusedId = focusedId;
		this.frame = frame;
		this.settled.clear();
		this.noData.reset();
	}

	/** Place of the body `id` at `jd`. Null when it has none or is not loaded. */
	at(id: string, jd: number): Vec3 | null {
		if (id === SSB_ID) return SSB_POSITION;
		const body = this.ctx.getBody(id) ?? this.bodyObjects.get(id)?.body;
		return body ? this.place(body, jd) : null;
	}

	/** Radius of the body `id` in scene units; 0 when it has none. */
	private radiusOf(id: string): number {
		const km = (this.ctx.getBody(id) ?? this.bodyObjects.get(id)?.body)?.data.radiusKm;
		return km !== undefined && km !== null && km > 0 ? kmToScene(km) : 0;
	}

	/** Frame-loop entry. A hidden probe or minor body keeps its last place on
	 *  most frames: a reader that needs it calls `place`. */
	placeInPass(body: PositionedBody): void {
		const d = body.data;
		const bo = this.bodyObjects.get(d.id);
		if (
			bo &&
			this.frame !== undefined &&
			d.id !== this.focusedId &&
			!bo.root.visible &&
			!bo.trail?.visible &&
			(d.orbitalSource === OrbitalSource.SPICE_PROBE || !isMajorBody(d.objectType))
		) {
			bo.staggerSlot ??= nextStaggerSlot++ % HIDDEN_STRIDE;
			if (this.frame % HIDDEN_STRIDE !== bo.staggerSlot) return;
		}
		this.place(body, this.passJd);
	}

	/** Settle `body` for `jd` and return its place. Null when it has none. */
	place(body: PositionedBody, jd: number): Vec3 | null {
		if (jd !== this.passJd && this.held()) jd = this.passJd;
		const id = body.data.id;
		if (jd === this.passJd && this.settled.get(id) === body) return body.position;
		if (this.settling.has(id)) {
			this.diagnostics.warnOnce('parent-cycle', id, () => `place[${id}]: parent chain loops`);
			return null;
		}
		this.settling.add(id);
		const pos =
			isExtrasolar(body) && !body.data.parentId ? fixedPlace(body) : this.settle(body, jd);
		this.settling.delete(id);
		if (jd === this.passJd) this.settled.set(id, body);
		return pos;
	}

	/** Why a body has no place when the body `aboveId` it is placed from has
	 *  none. A load passes down: the body comes back with the data. So does
	 *  `never`. A planet of a star with no place has none at any date. */
	private under(aboveId: string): Unplaced {
		const why = (this.ctx.getBody(aboveId) ?? this.bodyObjects.get(aboveId)?.body)?.unplaced;
		return why === 'loading' || why === 'never' ? why : 'parent';
	}

	private rideAt(jd: number): ReturnType<typeof planRideMarkers> {
		if (jd !== this.rideJd || this.focusedId !== this.rideFocus) {
			this.rideJd = jd;
			this.rideFocus = this.focusedId;
			this.ride = planRideMarkers(
				this.ctx.probeStore?.ridesAt(jd) ?? [],
				this.focusedId,
				(id) => this.ctx.getBody(id)?.data.name
			);
		}
		return this.ride;
	}

	/** Offset from `parentPos` of a body the ephemeris does not reach, from its
	 *  catalogue row. The row can hang off another parent than the ephemeris does. */
	private rowOffset(body: PositionedBody, parentPos: Readonly<Vec3>, jd: number): Vec3 | null {
		const row = this.ctx.bodies.elementRow(body);
		const rowParentPos = row && this.at(row.parentId, jd);
		if (!rowParentPos) return null;
		const offset = elementsOffset(row, jd);
		if (typeof offset === 'string') return null;
		return [
			rowParentPos[0] - parentPos[0] + offset[0],
			rowParentPos[1] - parentPos[1] + offset[1],
			rowParentPos[2] - parentPos[2] + offset[2]
		];
	}

	private settle(body: PositionedBody, jd: number): Vec3 | null {
		const { ctx, diagnostics } = this;
		const d = body.data;
		const bo = this.bodyObjects.get(d.id);
		if (d.pageOnly) return setUnplaced(body, 'never');
		if (d.orbitalSource === OrbitalSource.SPICE_PROBE) return this.settleProbe(body, bo, jd);
		const parentPos = this.at(d.parentId, jd);
		if (!parentPos) {
			const why = this.under(d.parentId);
			if (why === 'parent') {
				diagnostics.warnOnce(
					'missing-parent',
					d.id,
					() => `place[${d.id}]: parent ${d.parentId} has no place`
				);
			}
			return setUnplaced(body, why);
		}
		diagnostics.clear('missing-parent', d.id);
		let offset: Vec3 | Unplaced;
		if (ctx.chebStore?.has(d.id)) {
			// A probe target's ephemeris spans its mission only: its element row
			// carries it the rest of the time. A body with no row has no place
			// then: an extrapolated planet or moon would break eclipse geometry.
			// Discovery is asked first: an undiscovered body is hidden without a word.
			offset = !existsAt(d, jd)
				? 'not-yet'
				: (ctx.chebStore.positionScene(d.id, jd) ??
					this.rowOffset(body, parentPos, jd) ??
					this.chebMiss(body, jd));
		} else {
			offset = elementsOffset(d, jd);
		}
		if (typeof offset === 'string') return setUnplaced(body, offset);
		return this.finish(
			body,
			bo,
			parentPos[0] + offset[0],
			parentPos[1] + offset[1],
			parentPos[2] + offset[2],
			parentPos,
			jd
		);
	}

	/** Why the ephemeris has nothing for `body` at `jd`: the date is outside its
	 *  kernels, or the chunk for the date is still to come. A chunk that failed
	 *  and waits for another try is still to come: "no data at this date" would
	 *  be false of it. */
	private chebMiss(body: PositionedBody, jd: number): Unplaced {
		const store = this.ctx.chebStore!;
		const d = body.data;
		const spans = store.coverage(d.id);
		const side = spans ? outsideSpans(spans, jd) : null;
		if (side === null && store.isAwaited(d.id, jd)) return 'loading';
		if (
			spans &&
			side !== null &&
			jd === this.passJd &&
			isMajorBody(d.objectType) &&
			this.concernsView(body)
		) {
			const edge =
				side === 'before' ? spans[0][0] : side === 'after' ? spans[spans.length - 1][1] : NaN;
			const zone = store.zoneCoverage(d.id);
			const ephemerisEdge = edge === zone?.start || edge === zone?.end;
			this.noData.add(d.id, d.name ?? d.id, side, edge, ephemerisEdge);
		}
		this.diagnostics.warnOnce('cheb-null', d.id, () => {
			const cov = spans?.map(([a, b]) => `[${a.toFixed(1)},${b.toFixed(1)}]`).join('') || 'none';
			return `chebStore.positionScene[${d.id}] returned null at jd=${jd.toFixed(3)} (coverage=${cov})`;
		});
		return 'no-data';
	}

	/** The reader misses `body` when it has no data. The Sun counts in every
	 *  view of the Solar System: it lights them all. */
	private concernsView(body: PositionedBody): boolean {
		const { id, objectType } = body.data;
		if (id === this.focusedId) return true;
		if (this.focusedId !== undefined && isExtrasolarObjectId(this.focusedId)) return false;
		if (objectType === ObjectType.STAR) return true;
		const { visibility } = this.ctx;
		const sysId = visibility.activeSystemId;
		return sysId === null ? objectType !== ObjectType.MOON : visibility.isBodyInSystem(body, sysId);
	}

	/** Write the place, the orbit centre and the attitude of a body. */
	private finish(
		body: PositionedBody,
		bo: BodyObjects | undefined,
		x: number,
		y: number,
		z: number,
		parentPos: Readonly<Vec3>,
		jd: number
	): Vec3 | null {
		const d = body.data;
		const pos = setPlaced(body, x, y, z);
		if (!pos) {
			this.diagnostics.warnOnce(
				'non-finite',
				d.id,
				() => `place[${d.id}] non-finite: pos=[${x},${y},${z}] parentId=${d.parentId}`
			);
			return null;
		}
		const centerId = body.orbitCenterId;
		if (centerId !== undefined) {
			setOrbitCenter(body, centerId === d.parentId ? parentPos : this.at(centerId, jd));
			if (body.probeTrail) body.orbitCenterRadius = this.radiusOf(centerId);
		}
		if (body.trailAnchorId !== undefined) {
			const anchor = this.at(body.trailAnchorId, jd);
			if (anchor) setTrailAnchor(body, anchor);
		}

		if (!bo) return pos;
		if (bo.trail && body.orbitCenter) {
			const oc = bo.trail.userData.orbitCenter as Vector3 | undefined;
			if (oc) oc.set(body.orbitCenter[0], body.orbitCenter[1], body.orbitCenter[2]);
		}
		if (body.orientation) turnBody(body, bo, jd);
		else if (body.exoplanet && bo.mesh) {
			posePlanet(bo.mesh, d, body.exoplanet.planet, pos, parentPos);
		} else if (isModelBearing(body)) {
			// Sats/probes have no IAU data. Priority: debug override > CK attitude
			// track (within coverage) > pointing spec > nadir at the parent. Sphere
			// and overlay model share the attitude.
			const track = body.attitudeTrack;
			if (!body.pointingOverride && track && track.orientationAt(jd, attitudeQuat)) {
				if (bo.mesh) bo.mesh.quaternion.copy(attitudeQuat);
				if (bo.model) bo.model.quaternion.copy(attitudeQuat);
			} else {
				const spec = body.pointingOverride ?? body.pointing;
				if (spec) {
					const velocity = needsVelocity(spec) ? estimateVelocity(d.id, jd, pos) : undefined;
					const pctx = {
						bodyPos: pos,
						parentPos,
						sunPos: this.at(SUN_ID, jd) ?? undefined,
						velocity
					};
					if (bo.mesh) applyPointing(bo.mesh, spec, pctx);
					if (bo.model) applyPointing(bo.model, spec, pctx);
				} else {
					if (bo.mesh) applySouthTowardParent(bo.mesh, pos, parentPos);
					if (bo.model) applySouthTowardParent(bo.model, pos, parentPos);
				}
			}
		}
		return pos;
	}

	/** A probe: its fit centre comes from the zone that covers `jd`, so the
	 *  parent can change between two dates. */
	private settleProbe(body: PositionedBody, bo: BodyObjects | undefined, jd: number): Vec3 | null {
		const { ctx, bodyObjects, diagnostics } = this;
		const d = body.data;
		const ride = this.rideAt(jd);
		if (bo) {
			// The other half of a carried pair: the marker of the carrier is both of them.
			bo.carried = ride.hidden.has(d.id);
			const carrier = ride.credits.get(d.id);
			setLabelAnnotation(
				bo,
				'carrier',
				carrier ? host().messages.carried_by_scene_label({ carrier }) : null
			);
		}
		// When zoomed into a planet, prefer its zone over interplanetary so flyby
		// probes take the planet-relative fit and flip parentId to the planet.
		const activeSysId = ctx.visibility.activeSystemId;
		const zonePref = activeSysId
			? (fitCenterNaif: number) => ctx.bodies.isInSystem(`naif-${fitCenterNaif}`, activeSysId)
			: undefined;
		// The record that answers at `jd` sets the frame, every frame: the
		// parent can change between two dates.
		const located = ctx.probeStore?.probeWithCenter(d.id, jd, zonePref) ?? null;
		if (!located) {
			// A chunk that is still to come can hold the craft.
			if (ctx.probeStore?.awaitedAt(jd)) return setUnplaced(body, 'loading');
			setUnplaced(body, 'no-data');
			diagnostics.warnOnce('probe-unavailable', d.id, () => {
				const reason = !ctx.probeStore
					? 'no ProbeStore'
					: 'no zone has both a loaded chunk and a sub-chunk covering this jd';
				return `probe ${d.id} (${d.name ?? 'unnamed'}): hidden — ${reason}`;
			});
			return null;
		}
		// Landed branch: place at lat/lng on the landing body's surface,
		// applying its IAU orientation. Skip the flying-fit path entirely.
		const probeLanded = located.probe.landed;
		if (probeLanded && isLandedAt(located.probe, jd)) {
			const landedRender = renderLandedProbe(
				d,
				located.probe,
				probeLanded,
				jd,
				(id) => this.at(id, jd),
				ctx,
				bodyObjects
			);
			if (!landedRender) {
				return setUnplaced(body, this.under(`naif-${probeLanded.bodyNaifId}`));
			}
			diagnostics.clear('probe-unavailable', d.id);
			// The trail ends at touchdown, in the frame of the body it stands on.
			body.landedFromEt = probeLanded.startEt;
			if (bo) {
				const crashed = probeLanded.isDestroyed;
				if (!bo.isLanded) {
					setSpacecraftGlyph(bo.labelHalo, 'landed');
					bo.isLanded = true;
				}
				bo.isCrashed = crashed;
				// A crash site has no intact craft to stand on it.
				if (bo.model) bo.model.visible = !crashed;
			}
			const pos = setPlaced(body, landedRender.x, landedRender.y, landedRender.z);
			if (!pos) return null;
			body.orbitCenterId = d.parentId;
			setOrbitCenter(body, landedRender.parentPos);
			if (body.probeTrail) body.orbitCenterRadius = this.radiusOf(d.parentId);
			const oc = bo?.trail?.userData.orbitCenter as Vector3 | undefined;
			oc?.set(landedRender.parentPos[0], landedRender.parentPos[1], landedRender.parentPos[2]);
			// Stand the lander on the terrain slope (seat facet's normal); radial
			// nadir until the seat resolves, then turn it to its stated heading.
			// Camera-north stays radial either way (bodyNorthVector), only the
			// model tilts.
			const up = landedRender.up;
			if (bo?.mesh) {
				if (up) applyUpVector(bo.mesh, up);
				else applySouthTowardParent(bo.mesh, pos, landedRender.parentPos);
			}
			if (bo?.model) {
				if (up) applyUpVector(bo.model, up);
				else applySouthTowardParent(bo.model, pos, landedRender.parentPos);
				const heading = landedHeadingAt(body.landedHeadings, jd);
				if (heading !== undefined) turnToHeading(bo.model, landedRender.north, heading);
			}
			return pos;
		}
		// Resolve the probe's stamped primary (Moon for lunar orbiters,
		// Ryugu for Hayabusa2, …) or the zone center. Sub-chunks are fit
		// against THAT body, so the propagator's mu must match; a primary
		// that can't be placed this frame means hide, not fall back.
		const primary = resolveProbePrimary(
			located.probe,
			jd,
			located.fitCenterNaifId,
			ctx.chebStore ?? null,
			(id) => this.at(id, jd) !== null
		);
		if (!primary) {
			const center = located.probe.fitCenter?.id;
			setUnplaced(body, center ? this.under(center) : 'parent');
			diagnostics.warnOnce(
				'probe-unavailable',
				d.id,
				() =>
					`probe ${d.id} (${d.name ?? 'unnamed'}): hidden — stamped fit center ` +
					'is not placeable this frame'
			);
			return null;
		}
		// The record the trail draws from at this date: the same rule picks the
		// head and every sample behind it.
		const probeParentKey = primary.id;
		const et = jdToEt(jd);
		const fix = ctx.probeStore?.probeInFrame(d.id, et, probeParentKey) ?? null;
		const probeOffsetKm =
			fix && probeSubPositionKm(fix.record.probe, fix.subIdx, et, fix.record.mu);
		if (!probeOffsetKm) {
			setUnplaced(body, 'no-data');
			diagnostics.warnOnce(
				'probe-unavailable',
				d.id,
				() =>
					`probe ${d.id} (${d.name ?? 'unnamed'}): hidden — sub-chunk evaluation returned ` +
					'null (uncoverable, non-finite fit, or missing mu for kepler_pure)'
			);
			return null;
		}
		diagnostics.clear('probe-unavailable', d.id);
		if (bo?.isLanded) {
			setSpacecraftGlyph(bo.labelHalo, 'flying');
			bo.isLanded = false;
			if (bo.isCrashed) {
				bo.isCrashed = false;
				if (bo.model) bo.model.visible = true;
				if (!bo.noPhysical) setLabelAnnotation(bo, 'missing', null);
			}
		}
		// Sun–Earth L1/L2 is decided from the live geometry, so a probe gets
		// its halo trail when it arrives and loses it when it leaves. The
		// envelope is wide enough that a halo never wanders across the edge.
		const earthPos = this.at(EARTH_ID, jd);
		const sunPos = this.at(SUN_ID, jd);
		const lagrangeTrail =
			probeParentKey === EARTH_ID &&
			earthPos !== null &&
			sunPos !== null &&
			classifyLagrange(
				[kmToScene(probeOffsetKm[0]), kmToScene(probeOffsetKm[2]), -kmToScene(probeOffsetKm[1])],
				[sunPos[0] - earthPos[0], sunPos[1] - earthPos[1], sunPos[2] - earthPos[2]]
			) !== null;
		body.lagrangeTrail = lagrangeTrail;
		body.landedFromEt = undefined;
		d.parentId = probeParentKey;
		// The fit center must be placed first: without it the probe would land
		// at the scene origin, which reads as a jump to the barycentre.
		const probeParentPos = this.at(probeParentKey, jd);
		if (!probeParentPos) {
			setUnplaced(body, this.under(probeParentKey));
			diagnostics.warnOnce(
				'probe-unavailable',
				d.id,
				() =>
					`probe ${d.id} (${d.name ?? 'unnamed'}): hidden — fit center ${probeParentKey} ` +
					'has no position this frame'
			);
			return null;
		}
		const parentPos = probeParentPos;
		const probeOffsetX = kmToScene(probeOffsetKm[0]);
		const probeOffsetY = kmToScene(probeOffsetKm[2]);
		const probeOffsetZ = -kmToScene(probeOffsetKm[1]);
		const x = parentPos[0] + probeOffsetX;
		const y = parentPos[1] + probeOffsetY;
		const z = parentPos[2] + probeOffsetZ;
		body.orbitCenterId = d.parentId;
		return this.finish(body, bo, x, y, z, parentPos, jd);
	}
}
