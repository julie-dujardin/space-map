import { sceneSettings } from '#lib/scene/settings.svelte.ts';
import { Quaternion, Vector3 } from 'three';
import type { PerspectiveCamera, PointsMaterial, ShaderMaterial, WebGLRenderer } from 'three';
import type { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { ObjectType, isExoplanet, isExtrasolar, isMajorBody } from '#lib/types/objects.ts';
import { sceneToKm } from '#lib/math/units.ts';
import { isNebula } from '#lib/fetch/extrasolar/nebulae.ts';
import { hasCentredLabel } from '#lib/fetch/extrasolar/lookup.ts';
import { host } from '#lib/host.ts';
import { setLabelAnnotation } from '../label/annotations';
import {
	ellipsoidCameraAxes,
	ellipsoidAnchorOffset,
	setSphereOccluder,
	setEllipsoidOccluder
} from './ellipsoid';
import { VISIBILITY } from './thresholds';
import { barycenterPrimaryId, collisionParentId } from '#lib/scene/state/bodies.svelte.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import {
	applyLabelDisplay,
	keepsCloseLabel,
	isScreenOccluded,
	cullOverlappingLabels,
	labelScreenRect,
	makeScreenOccluder,
	refreshVisibleBodyLabelRects,
	type LabelScreenRect,
	type ScreenOccluder
} from '../label/culling';
import { poolSlot } from '../pool';
import { HALO_RADIUS_PX, HIDE_LABEL_BODY_HALO_FACTOR, isDrawn, type BodyObjects } from '../types';
import { moonVisFlags, bodyVisFlags } from './flags';
import {
	updateNomenclatureVisibility,
	cullOverlappingNomenclatureLabels
} from '../objects/surface/nomenclature';
import { f64dist, type Vec3 } from '../animation/math';
import { behindGround } from './horizon';
import { reliefRadiiKm } from './camera-limits';
import { AU_SCALE, kmToScene } from '#lib/math/units.ts';
import { modelUnitScene, type OccluderSphere } from '../objects/body/model';
import { hasOwnNames } from '../objects/body/surface-choice';
import { updateStarTransition } from '../objects/sun';
import { PC_SCENE } from '../starfield/tree';
import { shadowRadius } from '#lib/scene/black-hole/hole.ts';

/** Orbit-centre distance (from focus) past which a trail counts as
 *  heliocentric for tight-far suppression: 0.1 AU clears every planetary
 *  system's own orbits, while the nearest Sun-centred one (Mercury) is
 *  0.39 AU out. */
const HELIO_CENTER_DIST_SQ = (0.1 * AU_SCALE) ** 2;
// Scratch for the orbit-centre distance test.
const _focusV3 = new Vector3();

// Pooled occluder array — reused across frames; trimmed to active prefix via
// `.length = active` so existing iter/`for-of` consumers keep working. Empty
// frames cost zero allocations (vs. `const x = []` + N pushes the old way).
const _occluderPool: ScreenOccluder[] = [];
/** The pool, readable by overlays whose markers hide behind a body the way
 *  labels do. Rebuilt in place each visibility pass, so a reader running
 *  earlier in the frame sees the previous frame's — off by one frame at most. */
export const liveScreenOccluders: readonly ScreenOccluder[] = _occluderPool;
function ensureOccluder(idx: number): ScreenOccluder {
	return poolSlot(_occluderPool, idx, makeScreenOccluder);
}

// Scratch for the occlusion test's projected label anchor.
const _occlusionRect: LabelScreenRect = { x: 0, y: 0, left: 0, right: 0, h: 0 };

// Scratch for reading a mesh's world orientation when building ellipsoid occluders.
const _meshQuat = new Quaternion();
const _anchorOut = { ox: 0, oy: 0 };
// Scratch for the focused model's per-sphere occluder centers.
const _modelSphereCenter = new Vector3();
// Scratch for projecting a label anchor to NDC (off-screen-center test).
const _anchorProj = new Vector3();

/** Whether a sphere at camera-space `c` reaches into the view. The side
 *  planes of the frustum pass through the camera. */
function sphereInView(c: Vector3, r: number, projScale: number, halfW: number, halfH: number) {
	if (c.z >= r) return false;
	const outX = (projScale * Math.abs(c.x) + halfW * c.z) / Math.hypot(projScale, halfW);
	const outY = (projScale * Math.abs(c.y) + halfH * c.z) / Math.hypot(projScale, halfH);
	return outX <= r && outY <= r;
}

/** The radius (scene units) of the disc that takes over from the halo: a
 *  lens body's lensed disc, a body's, else a place's. */
function discRadiusScene(bo: BodyObjects): number {
	if (bo.noPhysical) return 0;
	const rsKm = bo.body.extrasolar?.lensRsKm;
	if (rsKm) return shadowRadius(kmToScene(rsKm), bo.cachedDist, bo.radiusScene);
	if (bo.radiusScene > 0) return bo.radiusScene;
	return (bo.body.placeRadiusPc ?? 0) * PC_SCENE;
}

/** Whether `bo` stands on ground whose map hides what is on it. */
function onOwnNames(bo: BodyObjects, bodyObjects: Map<string, BodyObjects>): boolean {
	const hostId = bo.isLanded && collisionParentId(bo.body.data.parentId);
	const ground = hostId ? bodyObjects.get(hostId) : undefined;
	return !!ground && hasOwnNames(ground);
}

/** The share of each rung of the ladder that the halo of the rung above
 *  leaves, by id. Rebuilt in place each pass. */
const _ladderLeft = new Map<string, number>();

/** Avoids redundant label style writes. */
function fadeLabel(label: CSS2DObject, share: number): void {
	if (label.userData.systemShare === share) return;
	label.userData.systemShare = share;
	label.element.style.opacity = share < 1 ? String(share) : '';
}

/**
 * Per-frame visibility update for all bodies, point clouds, labels, and trails.
 * Returns the updated cull frame counter and screen occluders (for shadow logic).
 */
export function updateBodyVisibility(
	bodyObjects: Map<string, BodyObjects>,
	camera: PerspectiveCamera,
	ctx: ContextManager,
	focusTruePos: Vec3,
	focusedBodyId: string | undefined,
	hideCappedMoonLabels: boolean,
	hoveredBodyIds: Set<string>,
	cullFrameCounter: number,
	renderer: WebGLRenderer,
	tmpV3: Vector3,
	forceCull: boolean,
	suppressHeliocentricTrails: boolean
): number {
	const layers = ctx.layers;
	ctx.visibility.impressionInView = null;
	let impressionDist = Infinity;
	const hideOrbits = !layers.isVisible('orbits');
	const systemShare = ctx.visibility.systemShare;
	const insideShare = ctx.visibility.insideShare;
	const showNomenclature = layers.isVisible('nomenclature');
	const fovRad = (camera.fov * Math.PI) / 180;
	const screenW = renderer.domElement.clientWidth;
	const screenH = renderer.domElement.clientHeight;
	const projScale = screenH / (2 * Math.tan(fovRad / 2));

	// Camera true world position for Float64 distance calculations
	const camTrue: Vec3 = [
		focusTruePos[0] + camera.position.x,
		focusTruePos[1] + camera.position.y,
		focusTruePos[2] + camera.position.z
	];

	// Pre-pass: offset each body's label to its silhouette-disc center on
	// screen, not the projected body center — off by tens of px for close
	// off-axis bodies (LEO sat seeing Earth). Sphere case uses β = Bz²/(Bz²−r²);
	// oblate bodies use the exact ellipsoid center (see ellipsoidAnchorOffset).
	const fp = focusTruePos;
	const cameraInverse = camera.matrixWorldInverse;
	for (const bo of bodyObjects.values()) {
		const pos = bo.body.position;
		// Not drawn: the main loop below hides it.
		if (!pos || bo.carried) {
			bo.cachedDist = Infinity;
			continue;
		}
		bo.cachedDist = f64dist(camTrue, pos);
		// Note pops in once close enough that a body would be expected: 100 m for
		// spacecraft (no model, or a wreck), 1 km for natural bodies (no measured size).
		if (bo.isCrashed || bo.noPhysical) {
			const isModel = bo.noPhysical === 'model';
			const near = sceneToKm(bo.cachedDist) < (bo.isCrashed || isModel ? 0.1 : 1);
			let text: string | null = null;
			if (near) {
				const m = host().messages;
				text = bo.isCrashed
					? m.body_note_crash_site()
					: isModel
						? m.body_note_no_model()
						: m.body_note_no_radius();
			}
			setLabelAnnotation(bo, 'missing', text);
		}
		const label = bo.label;
		if (!label) continue;
		bo.labelAnchorOffscreen = false;
		bo.labelLimbPx = 0;
		const r = discRadiusScene(bo);
		const record = bo.body.extrasolar?.record;
		if (!r || (record && hasCentredLabel(record))) {
			label.position.set(0, 0, 0);
			continue;
		}
		const [bx, by, bz] = pos;
		tmpV3.set(bx - fp[0], by - fp[1], bz - fp[2]).applyMatrix4(cameraInverse);
		const camX = tmpV3.x,
			camY = tmpV3.y,
			camZ = tmpV3.z;
		const camZ2 = camZ * camZ;
		const r2 = r * r;
		// Bounding-sphere limb crosses the camera plane ⇒ the body engulfs the
		// view; nothing sensible to anchor, so drop (applyLabelDisplay gate).
		if (camZ2 <= r2) {
			label.position.set(0, 0, 0);
			bo.labelAnchorOffscreen = true;
			continue;
		}
		const screenRpx = (r / bo.cachedDist) * projScale;
		// Sub-pixel bodies: silhouette center and body center differ by < 1px, so
		// the offset is invisible — skip the per-body solve.
		if (screenRpx < 1) {
			label.position.set(0, 0, 0);
			continue;
		}
		if (screenRpx >= HALO_RADIUS_PX) {
			// The disc has replaced the halo. The name sits to the right, or to the
			// left where a trip label holds the right, so anchor it on that limb —
			// the silhouette point in the camera ±X direction — rather than the disc
			// centre. ĉ tilted toward ±X by the tangent half-angle α (sin α = r/d);
			// may run off screen, which is fine.
			const d = bo.cachedDist;
			const inv = 1 / d;
			const cx = camX * inv,
				cy = camY * inv,
				cz = camZ * inv; // ĉ, unit body direction
			const sinA = r * inv;
			const cosA = Math.sqrt(Math.max(1 - sinA * sinA, 0));
			// t̂: camera +X with its ĉ component removed — the rightward tangent.
			// Degenerate only if the body lies along ±X (never, for a visible body).
			let tx = 1 - cx * cx,
				ty = -cx * cy,
				tz = -cx * cz;
			let tl = Math.hypot(tx, ty, tz);
			if (tl < 1e-4) {
				tx = -cy * cx;
				ty = 1 - cy * cy;
				tz = -cy * cz;
				tl = Math.hypot(tx, ty, tz);
			}
			const tinv = ((bo.labelLeft ? -1 : 1) * sinA) / tl;
			// d = ĉ cosα ± t̂ sinα — the tangent ray on the name's side.
			const nx = cx * cosA + tx * tinv;
			const ny = cy * cosA + ty * tinv;
			const nz = cz * cosA + tz * tinv;
			tmpV3.set(nx * d - camX, ny * d - camY, nz * d - camZ).applyQuaternion(camera.quaternion);
			label.position.copy(tmpV3);
			bo.labelLimbPx = screenRpx;
			// The limb off the viewport ⇒ the name would be off screen anyway
			// (body fills the view or sits past the edge); drop it.
			_anchorProj
				.set(bx - fp[0] + tmpV3.x, by - fp[1] + tmpV3.y, bz - fp[2] + tmpV3.z)
				.project(camera);
			bo.labelAnchorOffscreen = Math.abs(_anchorProj.x) > 1 || Math.abs(_anchorProj.y) > 1;
			continue;
		}
		// Small disc (1–16px): keep the label at the exact silhouette centre.
		if (bo.semiAxesScene && bo.mesh) {
			const ax = ellipsoidCameraAxes(
				bo.mesh.getWorldQuaternion(_meshQuat),
				cameraInverse,
				bo.semiAxesScene
			);
			ellipsoidAnchorOffset(camX, camY, camZ, ax, projScale, _anchorOut);
			tmpV3.set(_anchorOut.ox, _anchorOut.oy, 0).applyQuaternion(camera.quaternion);
		} else {
			const beta1 = r2 / (camZ2 - r2); // β − 1
			tmpV3.set(beta1 * camX, beta1 * camY, 0).applyQuaternion(camera.quaternion);
		}
		label.position.copy(tmpV3);
	}

	// Screen occluders: bodies large enough on-screen to hide labels behind them,
	// stored as tangent cones (see ScreenOccluder) so the silhouette test stays
	// valid even when the limb crosses the camera plane (Bz² ≤ r²).
	const screenOccluders = _occluderPool;
	const halfW = screenW * 0.5,
		halfH = screenH * 0.5;
	let occluderCount = 0;
	for (const bo of bodyObjects.values()) {
		// No disc → can't occlude other labels. Neither can a body that is not drawn.
		// A lens body occludes with its lensed disc.
		const r = bo.body.extrasolar?.lensRsKm
			? discRadiusScene(bo)
			: bo.noPhysical
				? 0
				: bo.radiusScene;
		const pos = bo.body.position;
		if (!r || !pos || bo.carried) continue;
		const dist = bo.cachedDist;
		const [bx, by, bz] = pos;

		const modelSpheres = bo.model?.userData.occluderSpheres as OccluderSphere[] | undefined;
		if (bo.model && modelSpheres?.length) {
			// Focused body rendered as an overlay model: occlude with the sphere
			// chain fitted at load, so labels can peek through bent/elongated
			// shapes instead of one bounding ellipsoid. No body-level bail: up
			// close the camera is routinely inside the bounding sphere while
			// lobes still occlude, so each sphere gates itself.
			const s = modelUnitScene(bo);
			const mp = bo.model.position;
			for (const sphere of modelSpheres) {
				const rSphere = sphere.r * s;
				_modelSphereCenter
					.copy(sphere.center)
					.applyQuaternion(bo.model.quaternion)
					.add(mp)
					.multiplyScalar(s);
				tmpV3
					.set(
						bx - fp[0] + _modelSphereCenter.x,
						by - fp[1] + _modelSphereCenter.y,
						bz - fp[2] + _modelSphereCenter.z
					)
					.applyMatrix4(cameraInverse);
				// Skip only when the whole sphere is behind the camera plane — near a
				// surface the center can sit behind the camera while the sphere still
				// fills half the screen (e.g. looking up at a landed probe).
				if (tmpV3.z >= rSphere) continue;
				const dSq = tmpV3.lengthSq();
				if (dSq <= rSphere * rSphere) continue; // camera inside this blob
				const z2 = tmpV3.z * tmpV3.z;
				const sphereGateOk =
					z2 <= rSphere * rSphere ||
					(rSphere * projScale) / Math.sqrt(z2 - rSphere * rSphere) >= HALO_RADIUS_PX;
				if (!sphereGateOk) continue;
				const so = ensureOccluder(occluderCount++);
				setSphereOccluder(
					so,
					tmpV3.x,
					tmpV3.y,
					tmpV3.z,
					rSphere,
					projScale,
					halfW,
					halfH,
					bo.body.data.id,
					dist
				);
			}
			continue;
		}

		tmpV3.set(bx - fp[0], by - fp[1], bz - fp[2]).applyMatrix4(cameraInverse);
		const camX = tmpV3.x,
			camY = tmpV3.y,
			camZ = tmpV3.z;
		// Skip only when the whole body is behind the camera plane — a camera just
		// above a surface looking away from the center (below a landed probe) has
		// camZ > 0 while the body still fills half the screen; the tangent-cone
		// test handles that limb-crossing regime, so keep the occluder.
		if (camZ >= r) continue;
		const bz2 = camZ * camZ;
		// Gate on the bounding-sphere tangential screen radius ≥ halo size (over-
		// includes oblate bodies, which the exact cone test below then refines);
		// bz² ≤ r² means the body engulfs the view, so it's always an occluder.
		const gateOk = bz2 <= r * r || (r * projScale) / Math.sqrt(bz2 - r * r) >= HALO_RADIUS_PX;
		if (!gateOk) continue;
		if (bo.semiAxesScene && bo.mesh) {
			const occ = ensureOccluder(occluderCount++);
			const ax = ellipsoidCameraAxes(
				bo.mesh.getWorldQuaternion(_meshQuat),
				cameraInverse,
				bo.semiAxesScene
			);
			setEllipsoidOccluder(
				occ,
				camX,
				camY,
				camZ,
				ax,
				projScale,
				halfW,
				halfH,
				bo.body.data.id,
				dist
			);
		} else {
			const occ = ensureOccluder(occluderCount++);
			setSphereOccluder(occ, camX, camY, camZ, r, projScale, halfW, halfH, bo.body.data.id, dist);
		}
	}
	// Trim the pool view to the active prefix so .length-based iteration is
	// correct in downstream consumers (cullOverlappingLabels, this function's
	// later isScreenOccluded call). Slots past occluderCount keep their last
	// values but are invisible to length-bounded iteration; no per-frame alloc.
	screenOccluders.length = occluderCount;

	// When the focused body is an asteroid moon, the parent asteroid becomes the
	// focused-system root. Treating it as "focused" for visibility keeps its trail
	// from being suppressed by the CLOSE-and-not-focused gate in bodyVisFlags.
	const focusedSystemId = ctx.visibility.focusedSystemId;

	// A rung leaves as the halo of the rung above appears: when that place
	// shrinks to a halo.
	_ladderLeft.clear();
	const ladder = ctx.visibility.ladder;
	for (let i = 0; i < ladder.length; i++) {
		const above = i + 1 < ladder.length ? bodyObjects.get(ladder[i + 1]) : undefined;
		const r = above && isDrawn(above) ? discRadiusScene(above) : 0;
		const halo =
			above && r > 0
				? ctx.visibility.haloThresholdShare(
						ladder[i + 1],
						(r / above.cachedDist) * projScale < HALO_RADIUS_PX
					)
				: 0;
		_ladderLeft.set(ladder[i], 1 - halo);
	}

	// Set when a label flips hidden→visible this frame: forces the cull below so
	// freshly-shown labels render already-culled instead of flashing maximized
	// for the 1–2 frames until the throttled (every-3rd-frame) cull would run.
	let newlyShownLabel = false;

	for (const bo of bodyObjects.values()) {
		const { body, group, trail } = bo;
		const dist = bo.cachedDist;
		const discR = discRadiusScene(bo);
		const screenR = discR > 0 ? (discR / dist) * projScale : 0;
		const ladderLeft = _ladderLeft.get(body.data.id);
		const onLadder = ladderLeft !== undefined;
		const isFocused = ctx.visibility.inFocus(body.data.id);
		// The one gate for everything the body draws in the main scene.
		bo.hiddenByMap = !isFocused && onOwnNames(bo, bodyObjects);
		const drawn = isDrawn(bo);
		bo.root.visible = drawn;

		let showLabel: boolean;
		const isSystemRoot = focusedSystemId !== null && body.data.id === focusedSystemId;
		const centreShare = ctx.visibility.systemCentres.get(body.data.id);
		// A star that the reader asked for keeps its halo and name in any sky, and
		// so does the centre of a system in view.
		const isHeldStar = isFocused || ctx.visibility.isPinned(body.data.id) || centreShare === 1;
		// A star on a drawn orbit takes the gates of a planet of another star.
		// A star on no orbit in a drawn system takes the same tiers, by its distance.
		const onOrbit =
			isExtrasolar(body) &&
			(body.orbitElements !== undefined || body.extrasolar?.pairAxis !== undefined);
		let zoneShare = 1;
		let labelThresholdShare = 1;
		let orbitThresholdShare = 1;

		// Major bodies and planets of other stars take the mesh path's type-aware
		// gates even when meshless, or they would skip the moon-label cap and the
		// distance tiers and show every halo unbounded.
		if (isExtrasolar(body) && !onOrbit) {
			// A host that is not the focus shows with its planetary system. Inside
			// a system the other stars are its sky, with no halo or name, as the
			// stars are in the solar system. A place of the ladder shows from
			// anywhere, as a planet does.
			zoneShare =
				isHeldStar || onLadder
					? 1
					: (centreShare ?? ctx.visibility.systemShares.get(body.data.id) ?? 1 - insideShare);
			const visible =
				onLadder || (ctx.visibility.starShareOf(body.data.id, isHeldStar) > 0 && zoneShare > 0);
			group.visible = visible;
			// A nebula has its own label: a halo would mark it as a point. A place
			// that fills the view has no name, as a planet's disc has none.
			const record = body.extrasolar?.record;
			const fills =
				body.placeRadiusPc !== undefined && screenR >= HALO_RADIUS_PX * HIDE_LABEL_BODY_HALO_FACTOR;
			showLabel = visible && !(record && isNebula(record)) && !fills;
		} else if (
			bo.mesh === null &&
			!isMajorBody(body.data.objectType) &&
			!isExoplanet(body) &&
			!onOrbit
		) {
			// Barycenters/Lagrange points: navigational aids, visible once built,
			// except a barycenter sitting within a halo of its primary on screen —
			// unseparated it reads as a stray marker over the planet (most
			// planetary barycenters are inside their own planet).
			// Auto-promoted asteroids/comets/probes: same distance-ratio + active-
			// system gate as the mesh path, so they fade with the point clouds they replace.
			const ot = body.data.objectType;
			if (ot === ObjectType.BARYCENTER || ot === ObjectType.LAGRANGE_POINT) {
				let visible = systemShare > 0;
				const primaryId = !isFocused ? barycenterPrimaryId(body.data.id) : undefined;
				if (primaryId) {
					const primary = bodyObjects.get(primaryId)?.body ?? ctx.getBody(primaryId);
					if (primary?.position && body.position) {
						const sepWorld = f64dist(body.position, primary.position);
						const camToPrimary = f64dist(camTrue, primary.position);
						const pxSep = (sepWorld / camToPrimary) * projScale;
						if (pxSep < HALO_RADIUS_PX) visible = false;
					}
				}
				group.visible = visible;
				if (trail) trail.visible = visible;
				showLabel = visible;
			} else {
				const vis = ctx.visibility.getPlanetVisibility(body, dist);
				zoneShare = ctx.visibility.fullRenderingShare(body);
				const visible = vis !== VISIBILITY.HIDE && zoneShare > 0;
				group.visible = visible;
				if (trail) trail.visible = visible;
				showLabel = visible;
			}
		} else {
			// Moons, planets, spacecraft, asteroids, comets, dwarf planets
			const isMoon = body.data.objectType === ObjectType.MOON;
			const vis = isMoon
				? ctx.visibility.getMoonVisibility(body)
				: ctx.visibility.getPlanetVisibility(body, dist);
			if (!isMoon) zoneShare = ctx.visibility.fullRenderingShare(body);
			const vf = isMoon
				? moonVisFlags(vis, hideCappedMoonLabels, isFocused)
				: bodyVisFlags(vis, zoneShare > 0, isFocused || isSystemRoot);
			group.visible = vf.groupVisible;
			if (trail) trail.visible = vf.orbitVisible;
			// Decided here so that the threshold fade below follows it.
			showLabel = vf.showLabel || (vf.isClose && keepsCloseLabel(isFocused, screenR));
		}

		if (focusedSystemId !== null && ctx.visibility.isBodyInSystem(body, focusedSystemId)) {
			labelThresholdShare = ctx.visibility.labelThresholdShare(body.data.id, showLabel);
			orbitThresholdShare = ctx.visibility.orbitThresholdShare(body.data.id, !!trail?.visible);
			if (labelThresholdShare > 0) {
				group.visible = true;
				showLabel = true;
			}
			if (trail && orbitThresholdShare > 0) trail.visible = true;
		}

		// A centre with no share draws no halo or name, also when it is the focus.
		if (!drawn || centreShare === 0) {
			group.visible = false;
			showLabel = false;
		}
		// A curve whose centre body has no place has nowhere to be drawn.
		if (trail && (!drawn || body.orbitCenter === null)) trail.visible = false;
		if (trail) {
			trail.userData.zoneShare = zoneShare;
			trail.userData.thresholdShare = orbitThresholdShare;
		}

		// A small photosphere flickers as its HDR samples cross the pixel grid.
		let starIsPoint = false;
		if (bo.starPoint && drawn) {
			const discShare = updateStarTransition(
				bo.mesh?.material as ShaderMaterial | undefined,
				bo.corona,
				bo.starPoint,
				(bo.radiusScene / dist) * projScale
			);
			starIsPoint = discShare === 0;
			(bo.starPoint.material as ShaderMaterial).uniforms.uDistancePc.value = dist / PC_SCENE;
			group.visible = true;
			showLabel = true;
		}

		// Minor-promoted halos: ring stays (label.visible left alone so the DOM
		// element keeps rendering), but the trail draws only on focus. The name
		// span and halo scale are handled in cullOverlappingLabels.
		if (bo.isMinor && !isFocused && trail && !ctx.visibility.isPinned(body.data.id)) {
			trail.visible = false;
		}

		// Tight-far regime: a Sun-centred trail would render cut off at the
		// collapsed far plane — hide it. Judged by orbit centre, not parentId:
		// Earth's trail is heliocentric though its data parent is the unrendered
		// EMB.
		if (suppressHeliocentricTrails && trail?.visible) {
			const oc = trail.userData.orbitCenter as Vector3 | undefined;
			if (oc && oc.distanceToSquared(_focusV3.set(fp[0], fp[1], fp[2])) > HELIO_CENTER_DIST_SQ) {
				trail.visible = false;
			}
		}

		// The `orbits` layer, last so nothing above can put a line back on. A
		// hidden one also stops paying for its per-frame upload, which reads
		// `visible` rather than the camera's layers. The `labels` layer is DOM
		// and hides in the renderer instead.
		if (hideOrbits && trail) trail.visible = false;

		// A hidden group has nothing to draw, so three's per-frame matrix walk
		// skips it; the flag turning back on refreshes it on the next render.
		group.matrixWorldAutoUpdate = group.visible;

		// Detach labels from hidden groups so CSS2DRenderer's recursive
		// renderObject() doesn't visit them and write display:'none' every frame.
		// Re-attach when the group becomes visible — CSS2DRenderer re-appends
		// the DOM element automatically on next render.
		// Required for good safari performance
		const { label } = bo;
		if (!group.visible && label && label.parent === group) {
			group.remove(label);
			label.element.remove();
		} else if (group.visible && label && label.parent !== group) {
			group.add(label);
		}

		// A sphere under half a pixel draws nothing, yet costs a draw call: drop
		// it from the camera's layer, as a star's disc under its point. Layer
		// bits, not `visible`, so the model swap that owns `visible` is untouched.
		if (bo.mesh && bo.radiusScene > 0) {
			const subPixel =
				starIsPoint || (!isFocused && !isSystemRoot && (bo.radiusScene / dist) * projScale < 0.5);
			if (subPixel !== bo.meshSubPixel) {
				bo.meshSubPixel = subPixel;
				if (subPixel) bo.mesh.layers.disable(0);
				else bo.mesh.layers.enable(0);
			}
		}

		const haloShare = ctx.visibility.haloThresholdShare(body.data.id, screenR < HALO_RADIUS_PX);
		if (isFocused) ctx.visibility.focusedAtFullSize = drawn && haloShare === 0;
		if (bo.artistImpression && bo.textureTier && drawn && group.visible && haloShare === 0) {
			const rank = isFocused ? -1 : dist;
			const [bx, by, bz] = body.position!;
			const c = tmpV3.set(bx - fp[0], by - fp[1], bz - fp[2]).applyMatrix4(cameraInverse);
			if (rank < impressionDist && sphereInView(c, bo.radiusScene, projScale, halfW, halfH)) {
				impressionDist = rank;
				ctx.visibility.impressionInView = body.data.id;
			}
		}
		if (trail) {
			trail.userData.haloShare = haloShare;
			if (haloShare === 0) trail.visible = false;
		}
		const left = (ladderLeft ?? 1) * (ctx.visibility.viewShares.get(body.data.id) ?? 1);
		if (left === 0) showLabel = false;
		if (applyLabelDisplay(bo, showLabel, screenR, haloShare * left)) {
			newlyShownLabel = true;
		}
		const labelShare =
			left *
			(bo.starPoint || onLadder
				? 1
				: isExtrasolar(body) && !onOrbit
					? ctx.visibility.starShareOf(body.data.id, isHeldStar) * zoneShare
					: ctx.visibility.systemShareOf(body) * zoneShare * labelThresholdShare);
		if (bo.label) fadeLabel(bo.label, labelShare);
		// The dot sits in the halo and fades with it.
		if (bo.planetDot) (bo.planetDot.material as PointsMaterial).opacity = labelShare;

		const nomScreenR = bo.radiusScene > 0 ? (bo.radiusScene / dist) * projScale : 0;
		const isNomFocused = showNomenclature && body.data.id === focusedBodyId;
		updateNomenclatureVisibility(bo, isNomFocused, nomScreenR, projScale, camera, screenW, screenH);
	}

	// Screen-space label occlusion runs every frame (cheap: typically 0-2 occluders).
	// Overlap culling is throttled to every 3rd frame.
	if (screenOccluders.length > 0) {
		// A focused barycenter is usually inside its primary, which would hide
		// the only marker of the selection.
		const focusedPrimaryId = focusedBodyId ? barycenterPrimaryId(focusedBodyId) : null;
		for (const bo of bodyObjects.values()) {
			if (!bo.label?.visible) continue;
			if (!labelScreenRect(bo, camera, fp, screenW, screenH, _occlusionRect)) continue;
			const id = bo.body.data.id;
			if (
				isScreenOccluded(
					_occlusionRect.x,
					_occlusionRect.y,
					bo.cachedDist,
					id,
					screenOccluders,
					id === focusedBodyId ? focusedPrimaryId : null
				)
			) {
				bo.label.visible = false;
			}
		}
	}

	// The ground the camera is over hides what lies past its curve. The screen
	// cones above read the body as its reference ellipsoid, which a camera near
	// the ground, or a lander kilometres under it, does not sit on.
	const groundBo = focusedBodyId ? bodyObjects.get(focusedBodyId) : undefined;
	const ground = groundBo?.body.position;
	if (groundBo && ground) {
		const relief = reliefRadiiKm(groundBo);
		const top = relief
			? kmToScene(relief.max)
			: Math.max(groundBo.radiusScene, ...(groundBo.semiAxesScene ?? []));
		const cx = camTrue[0] - ground[0];
		const cy = camTrue[1] - ground[1];
		const cz = camTrue[2] - ground[2];
		for (const bo of bodyObjects.values()) {
			const at = bo.body.position;
			const id = bo.body.data.id;
			if (!bo.label?.visible || !at || ctx.visibility.inFocus(id)) continue;
			if (behindGround(at[0] - ground[0], at[1] - ground[1], at[2] - ground[2], cx, cy, cz, top)) {
				bo.label.visible = false;
			}
		}
	}

	// While the camera moves, label screen positions change every frame; the
	// throttled (every-3rd-frame) cull then judges overlaps against 1–2-frame-stale
	// positions and lets overlapping labels both stay maximized until motion stops.
	// Caller forces every-frame culling during camera motion; throttle when idle.
	if (forceCull || newlyShownLabel || ++cullFrameCounter >= 3) {
		cullFrameCounter = 0;
		cullOverlappingLabels(
			bodyObjects,
			screenW,
			screenH,
			camera,
			ctx,
			hoveredBodyIds,
			screenOccluders,
			focusTruePos
		);
	}

	// Re-project every visible+maximized body label every frame so the
	// nomenclature cull below sees fresh body rects, not the 0–2-frame-stale
	// snapshot from the throttled body cull above. Without this, feature
	// labels flicker briefly at the transition as a body label slides over.
	refreshVisibleBodyLabelRects(
		bodyObjects,
		screenW,
		screenH,
		camera,
		focusTruePos,
		sceneSettings().showConstellations
	);

	// Feature-label collision cull runs every frame for the focused body only
	// (small N — visible labels per body, after size band, typically < 200).
	// Running every frame keeps it in sync with the per-frame size-band pass,
	// so labels that swap in/out of visibility don't flicker against a stale
	// throttled cull result.
	if (focusedBodyId) {
		const focusedBo = bodyObjects.get(focusedBodyId);
		if (focusedBo) cullOverlappingNomenclatureLabels(focusedBo);
	}

	// Update camera-relative offset uniforms for trail lines (prevents float32 precision flicker)
	// Also update alpha multiplier for hover/focus highlight
	for (const bo of bodyObjects.values()) {
		const line = bo.trail;
		if (!line?.visible) continue;
		const mat = line.material as ShaderMaterial;
		// Trail vertices are written near the camera (focus-relative, or a probe
		// trail's own origin, which `drift` places), so the offset stays small
		// and (vertex + offset) precise in float32.
		const drift = line.userData.drift as Vector3 | undefined;
		mat.uniforms.uCenterOffset.value.set(
			(drift?.x ?? 0) - camera.position.x,
			(drift?.y ?? 0) - camera.position.y,
			(drift?.z ?? 0) - camera.position.z
		);
		const isFocused = ctx.visibility.inFocus(bo.body.data.id);
		const isHovered = hoveredBodyIds.has(bo.body.data.id);
		const share =
			ctx.visibility.systemShareOf(bo.body) *
			((line.userData.zoneShare as number | undefined) ?? 1) *
			((line.userData.thresholdShare as number | undefined) ?? 1) *
			((line.userData.haloShare as number | undefined) ?? 1) *
			ctx.visibility.overlayFade;
		mat.uniforms.uAlphaMultiplier.value = (isHovered ? 2 : isFocused ? 1.75 : 1.0) * share;
		// Fade open trails (sats, probes) to 0 at the tail; the floor is
		// only for closed ellipses, whose far side would otherwise vanish.
		const isClosed = line.userData.isOpenCurve === false;
		mat.uniforms.uAlphaMin.value = isFocused && isClosed ? 0.15 * share : 0.0;
		mat.uniforms.uShowFull.value = isFocused ? 1.0 : 0.0;
	}

	return cullFrameCounter;
}
