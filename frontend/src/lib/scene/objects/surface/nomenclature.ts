/**
 * Names on the ground: craters, mountains and other surface features, and
 * Earth's launch sites.
 *
 * Labels are CSS2DObjects on the body's mesh, or on `bo.nomenclatureAnchor`
 * for a shape model, so they follow the body's spin and shape.
 *
 * A label shows once its on-screen diameter, seen from the camera, reaches
 * {@link MIN_FEATURE_PX}, however close the camera gets. Survivors go through
 * a collision cull, smallest feature first, so a feature coming into view
 * takes the place of the larger one around it. Two kinds of feature label
 * only when selected: those the data flags, and the non-circular ones, whose
 * centre and diameter put a name in the wrong place along a valley or a ridge.
 * Records with no diameter use {@link DEFAULT_FEATURE_DIAMETER_RADII}.
 */

import { behindGround } from '#lib/scene/visibility/horizon.ts';
import { Group, Quaternion, Vector3, type Camera, type Object3D } from 'three';
import { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { fetchBodyNomenclature } from '#lib/fetch/nomenclature/fetch.ts';
import { FLAG_NO_LABEL } from '#lib/fetch/nomenclature/parse.ts';
import { EARTH_ID } from '#lib/constants.ts';
import { effectiveRadiusKm } from '#lib/types/objects.ts';
import { attachCanvasForwarders } from '#lib/scene/label/forward.ts';
import {
	bodyFixedUnit,
	groundPointKm,
	surfaceDataEpoch
} from '#lib/scene/position/rendered-surface.ts';
import { kmToScene } from '#lib/math/units.ts';
import { acceptedBodyLabelRects } from '#lib/scene/label/culling.ts';
import { castModelRadius, modelUnitScene } from '../body/model';
import { hasOwnNames } from '../body/surface-choice';
import { onTapNotDrag } from '../tap-not-drag';
import type { BodyObjects } from '#lib/scene/types.ts';

const DEG2RAD = Math.PI / 180;

/** Body screen radius (px) below which we skip feature labels entirely. Cheap
 *  early-out before the per-feature projection loop. Shared with the other
 *  ground drawings, so the surface comes into its own all at once. */
export const MIN_BODY_SCREEN_RADIUS_PX = 128;

/** Fraction of the focused body's disc radius within which labels render. The
 *  outer ring is dropped because occlusion at grazing angles is noisy. */
const LABEL_DISC_FRACTION = 0.9;

/** Minimum on-screen feature diameter (px) for the label to draw. Below this
 *  the label text would be wider than the feature it names. */
const MIN_FEATURE_PX = 24;

/** Most feature labels that go on to the collision cull, the active one aside. */
const MAX_FEATURE_LABELS = 40;

/** On-screen feature diameter (px) a label fits best; past
 *  {@link MAX_FEATURE_LABELS}, the labels whose features are furthest from it,
 *  by ratio, drop first. */
const WANTED_FEATURE_PX = 130;

/** Fallback diameter, in body radii, for IAU records with no recorded extent.
 *  Most are albedo regions (Mercury, Mars, Titan) far wider than this, but a
 *  body-sized share keeps the guess within reach of the camera on any body. */
const DEFAULT_FEATURE_DIAMETER_RADII = 0.1;

/** A feature's diameter in metres, with the fallback for one the IAU leaves
 *  at 0, so labels and every path that frames a feature agree. */
export function featureDiameterM(diameterM: number, hostRadiusKm: number): number {
	return diameterM > 0 ? diameterM : hostRadiusKm * 1000 * DEFAULT_FEATURE_DIAMETER_RADII;
}

/** Scene units over a feature that frame it: four of its diameters, floored
 *  at 20 m and capped at five radii of its host, so it never collapses or
 *  overshoots. */
export function featureStandoff(diameterM: number, hostRadiusKm: number): number {
	const ideal = kmToScene((featureDiameterM(diameterM, hostRadiusKm) * 4) / 1000);
	return Math.min(Math.max(ideal, kmToScene(0.02)), kmToScene(hostRadiusKm * 5));
}

/** Approximate text-box height (px) of `.scene-feature-label` (12px font +
 *  line-height + shadow). Used as the y-overlap threshold in the collision cull. */
const FEATURE_LINE_H = 16;

/** Feature types whose geometry isn't usefully approximated by a center+radius
 *  circle, so their label shows only when the feature is selected. Codes are
 *  IAU descriptor codes — see `FEATURE_TYPES` in the data package. */
const NON_CIRCULAR_TYPE_CODES = new Set([
	'CA', // catena — crater chains
	'CM', // chasma — deep elongated depressions
	'DO', // dorsum — ridges
	'FL', // fluctus — flow terrain
	'FO', // fossa — long narrow depressions
	'LI', // linea — elongate markings (Europa)
	'RI', // rima — fissures
	'RU', // rupes — scarps
	'VA' // vallis — valleys
]);

/** The diameter a feature's label is sized and ranked by. 0 for one that is
 *  labelled only while selected: it fails every size check, which leaves the
 *  exemption of the selected feature. */
export function labelDiameterM(
	feature: { typeCode: string; diameterM: number; flags: number },
	hostRadiusKm: number
): number {
	return feature.flags & FLAG_NO_LABEL || NON_CIRCULAR_TYPE_CODES.has(feature.typeCode)
		? 0
		: featureDiameterM(feature.diameterM, hostRadiusKm);
}

/** Click on a feature label: the feature's id, the lat/lon to fly to, and its
 *  diameter (0 when unknown) for the zoom. */
export type OnFeatureSelect = (
	featureId: FeatureId,
	lat: number,
	lon: number,
	diameterM: number
) => void;

export async function attachNomenclatureLabels(
	bo: BodyObjects,
	canvas: HTMLCanvasElement,
	onFeatureSelect?: OnFeatureSelect
): Promise<void> {
	if (bo.nomenclatureLabels || (!bo.mesh && !bo.model)) return;

	const bodyId = bo.body.data.id;
	const detail = await fetchObjectDetail(bodyId, false);
	if (!detail.global?.has_nomenclature) return;
	const features = await fetchBodyNomenclature(bodyId);
	if (bo.nomenclatureLabels) return;

	const radiusKm = effectiveRadiusKm(bo.body.data);
	const renderable = features
		.map((f) => ({ ...f, drawnM: labelDiameterM(f, radiusKm) }))
		.sort((a, b) => b.drawnM - a.drawnM);
	const n = renderable.length;
	if (n === 0) return;

	// Per-feature radial label distance in parent-local units, and the parent
	// the CSS2DObjects attach to (sphere mesh or shape-model anchor group).
	const model = bo.model;
	const radial = new Float32Array(n);
	let maxRadial: number;
	let seats: LabelSeats | undefined;
	let parent: Object3D;
	if (model) {
		// Shape-model body: the sphere is hidden, so sample the model mesh.
		const surface = await sampleModelSurface(model, renderable);
		if (bo.nomenclatureLabels || bo.model !== model) return; // unloaded mid-sample
		const s = modelUnitScene(bo);
		for (let i = 0; i < n; i++) radial[i] = surface.radii[i] * s;
		maxRadial = radial.reduce((a, b) => Math.max(a, b), 0);
		bo.nomenclatureNormals = surface.normals;
		const anchor = new Group();
		// The model is recentred by a constant -centerOffset; mirror it (scaled)
		// so labels track the rendered surface, not the raw COM frame.
		const centerOffset = model.userData.centerOffset as Vector3 | undefined;
		if (centerOffset) anchor.position.copy(centerOffset).multiplyScalar(-s);
		anchor.quaternion.copy(model.quaternion); // hold attitude until the next frame's pass
		bo.group.add(anchor);
		bo.nomenclatureAnchor = anchor;
		parent = anchor;
	} else {
		// On the mean sphere, until `seatLabel` puts each on the ground.
		const meta = detail.global.displacement;
		const datumKm = meta?.absolute_radius ? 0 : radiusKm;
		const topKm = meta ? datumKm + meta.bias_km + meta.scale_km : radiusKm;
		radial.fill(kmToScene(radiusKm));
		maxRadial = kmToScene(Math.max(radiusKm, topKm));
		seats = {
			latRad: Float64Array.from(renderable, (f) => f.lat * DEG2RAD),
			lonRad: Float64Array.from(renderable, (f) => f.lon * DEG2RAD),
			round: 1,
			seatedIn: new Uint32Array(n)
		};
		parent = bo.mesh!;
	}
	const labels: CSS2DObject[] = new Array(n);
	const diamsM = new Float32Array(n);
	const widths = new Float32Array(n).fill(-1);
	const sx = new Float32Array(n).fill(NaN);
	const sy = new Float32Array(n).fill(NaN);

	for (let i = 0; i < n; i++) {
		const feature = renderable[i];
		const el = document.createElement('div');
		el.className = 'scene-feature-label';
		el.dir = 'auto'; // Latin feature names must not bidi-reorder in an RTL page
		el.textContent = feature.name;
		el.dataset.featureId = String(feature.featureId);

		// Re-dispatch wheel / drag gestures to the canvas — matches body labels
		// so scroll-zoom and orbit-drag keep working when the pointer is over a
		// feature label.
		attachCanvasForwarders(el, canvas);

		onTapNotDrag(el, () =>
			onFeatureSelect?.(feature.featureId, feature.lat, feature.lon, feature.diameterM)
		);

		const [ux, uy, uz] = bodyFixedUnit(feature.lat * DEG2RAD, feature.lon * DEG2RAD);
		const rf = radial[i];
		const obj = new CSS2DObject(el);
		obj.position.set(rf * ux, rf * uy, rf * uz);
		parent.add(obj);
		labels[i] = obj;
		diamsM[i] = feature.drawnM;
	}

	const fallbackCount = features.filter(
		(f) => f.diameterM <= 0 && !NON_CIRCULAR_TYPE_CODES.has(f.typeCode)
	).length;
	if (fallbackCount > 0) {
		console.log(
			`[nomenclature] ${bodyId}: ${fallbackCount}/${features.length} features have no diameter — using ${Math.round(featureDiameterM(0, radiusKm))} m`
		);
	}

	bo.nomenclatureLabels = labels;
	bo.nomenclatureDiamsM = diamsM;
	bo.nomenclatureMaxRadial = maxRadial;
	bo.nomenclatureSeats = seats;
	bo.nomenclatureWidths = widths;
	bo.nomenclatureSX = sx;
	bo.nomenclatureSY = sy;
	bo.nomenclatureActiveIndex = -1;
}

/** Where the labels of a sphere body stand, and which of them are on the ground
 *  as it is drawn now: a finer grid or another map moves it by up to kilometres. */
export interface LabelSeats {
	latRad: Float64Array;
	lonRad: Float64Array;
	/** Goes up when the drawn ground changes. */
	round: number;
	/** The round in which each label was last seated. */
	seatedIn: Uint32Array;
	/** The ground of this round. */
	grid?: BodyObjects['terrainWindow'];
	heights?: BodyObjects['displacementMap'];
	epoch?: number;
}

function watchGround(bo: BodyObjects, seats: LabelSeats): void {
	const epoch = surfaceDataEpoch();
	if (
		seats.grid === bo.terrainWindow &&
		seats.heights === bo.displacementMap &&
		seats.epoch === epoch
	)
		return;
	seats.grid = bo.terrainWindow;
	seats.heights = bo.displacementMap;
	seats.epoch = epoch;
	seats.round++;
}

/** Put label `i` on the drawn ground, if it is not there yet. */
function seatLabel(bo: BodyObjects, seats: LabelSeats, i: number): void {
	if (seats.seatedIn[i] === seats.round) return;
	const { data } = bo.body;
	const ground = groundPointKm(
		bo,
		data.id,
		effectiveRadiusKm(data),
		seats.latRad[i],
		seats.lonRad[i]
	);
	// The radii are on their way, and start another round.
	if (!ground) return;
	seats.seatedIn[i] = seats.round;
	// The scale of the mesh makes the ellipsoid, which the ground already has.
	bo.nomenclatureLabels![i].position.fromArray(ground)
		.multiplyScalar(kmToScene(1))
		.divide(bo.mesh!.scale);
}

/** Features ray-cast per macrotask, so a many-feature attach can't block a frame. */
const MODEL_CAST_CHUNK = 8;

const _castNormal = new Vector3();

/**
 * Per-feature surface radius (model units) and body-fixed normal from
 * ray-casting the overlay mesh. Misses (scan holes) fall back to the
 * bbox-ellipsoid radius/normal. Normals feed the per-frame local-horizon
 * test, since the sphere-cap check alone lets near-limb labels leak through.
 */
async function sampleModelSurface(
	model: Object3D,
	features: readonly { lat: number; lon: number }[]
): Promise<{ radii: Float32Array; normals: Float32Array }> {
	const n = features.length;
	const radii = new Float32Array(n);
	const normals = new Float32Array(n * 3);
	const he = model.userData.halfExtents as Vector3 | undefined;
	for (let i = 0; i < n; i++) {
		if (i > 0 && i % MODEL_CAST_CHUNK === 0) await new Promise((r) => setTimeout(r));
		const latRad = features[i].lat * DEG2RAD;
		const lonRad = features[i].lon * DEG2RAD;
		const r = castModelRadius(model, latRad, lonRad, _castNormal);
		if (r !== null) {
			radii[i] = r;
		} else {
			const [dx, dy, dz] = bodyFixedUnit(latRad, lonRad);
			const hx = Math.max(he?.x ?? 1, 1e-3);
			const hy = Math.max(he?.y ?? 1, 1e-3);
			const hz = Math.max(he?.z ?? 1, 1e-3);
			radii[i] = 1 / Math.sqrt((dx / hx) ** 2 + (dy / hy) ** 2 + (dz / hz) ** 2);
			_castNormal.set(dx / (hx * hx), dy / (hy * hy), dz / (hz * hz)).normalize();
		}
		normals[i * 3] = _castNormal.x;
		normals[i * 3 + 1] = _castNormal.y;
		normals[i * 3 + 2] = _castNormal.z;
	}
	return { radii, normals };
}

/** Flip the `--active` class on the focused body's feature labels so the
 *  currently-selected feature renders larger/bolder. No-op when labels haven't
 *  attached yet — the renderer calls this again after attach via the
 *  `selectedFeatureId` arg of {@link attachNomenclatureLabels}. */
export function setActiveFeatureLabel(bo: BodyObjects, featureId: FeatureId | null): void {
	const labels = bo.nomenclatureLabels;
	if (!labels) return;
	const target = featureId === null ? null : String(featureId);
	let activeIdx = -1;
	for (let i = 0; i < labels.length; i++) {
		const el = labels[i].element as HTMLElement;
		const isActive = el.dataset.featureId === target;
		el.classList.toggle('scene-feature-label--active', isActive);
		if (isActive) activeIdx = i;
	}
	bo.nomenclatureActiveIndex = activeIdx;
}

export function disposeNomenclatureLabels(bo: BodyObjects): void {
	if (!bo.nomenclatureLabels) return;
	for (const label of bo.nomenclatureLabels) {
		label.element.remove();
		label.parent?.remove(label);
	}
	if (bo.nomenclatureAnchor) {
		bo.nomenclatureAnchor.parent?.remove(bo.nomenclatureAnchor);
		bo.nomenclatureAnchor = null;
	}
	bo.nomenclatureNormals = undefined;
	bo.nomenclatureLabels = null;
	bo.nomenclatureDiamsM = undefined;
	bo.nomenclatureMaxRadial = undefined;
	bo.nomenclatureSeats = undefined;
	bo.nomenclatureWidths = undefined;
	bo.nomenclatureSX = undefined;
	bo.nomenclatureSY = undefined;
	bo.nomenclatureActiveIndex = undefined;
}

const _bodyWorld = new Vector3();
const _camWorld = new Vector3();
const _labelWorld = new Vector3();
const _bodyNdc = new Vector3();
const _labelNdc = new Vector3();
const _anchorQuat = new Quaternion();
const _normalWorld = new Vector3();

/** Grazing margin (sin of elevation) for the surface-normal horizon test.
 *  Labels whose terrain faces the camera shallower than this are hidden —
 *  the sphere-cap check alone lets labels just past the local limb of an
 *  irregular body leak through. */
const MODEL_HORIZON_MARGIN = 0.12;

/**
 * Per-frame visibility for feature labels. A label survives when its body is
 * focused and projects to at least {@link MIN_BODY_SCREEN_RADIUS_PX}, sits on
 * the front hemisphere within {@link LABEL_DISC_FRACTION} of the disc, and
 * its on-screen diameter reaches {@link MIN_FEATURE_PX}. That diameter is
 * taken at the camera's distance to the label, not to the body centre: near
 * the ground the centre stays a radius away, which would shrink every feature.
 *
 * Past {@link MAX_FEATURE_LABELS} survivors, those furthest from
 * {@link WANTED_FEATURE_PX} hide.
 *
 * The URL-selected feature is exempted from the size/disc-fraction checks and
 * the count (but not the hemisphere check, so it can't bleed through the far
 * side). A map with names of its own hides the non-active labels. So do clouds,
 * except on Earth: its clouds are on by default and would leave its launch
 * sites unseen.
 *
 * Survivors write their screen-space center to `bo.nomenclatureSX/SY` for the
 * collision pass; hidden labels get `NaN`.
 */
export function updateNomenclatureVisibility(
	bo: BodyObjects,
	isFocused: boolean,
	screenR: number,
	projScale: number,
	camera: Camera,
	screenW: number,
	screenH: number
): void {
	const labels = bo.nomenclatureLabels;
	if (!labels) return;

	if (!isFocused || screenR < MIN_BODY_SCREEN_RADIUS_PX) {
		for (const lbl of labels) lbl.visible = false;
		return;
	}

	const diamsM = bo.nomenclatureDiamsM!;
	const sxA = bo.nomenclatureSX!;
	const syA = bo.nomenclatureSY!;
	const activeIdx = bo.nomenclatureActiveIndex ?? -1;
	const n = labels.length;
	const cloudsHide = !!bo.clouds?.mesh.visible && bo.body.data.id !== EARTH_ID;
	const ownNames = hasOwnNames(bo);
	const activeOnly = cloudsHide || ownNames;
	labels[activeIdx]?.element.classList.toggle('scene-feature-label--on-chart', ownNames);

	if (activeIdx < 0 && (n === 0 || activeOnly)) {
		for (const lbl of labels) lbl.visible = false;
		return;
	}

	const pxPerMeterAtUnit = projScale * kmToScene(0.001);

	bo.group.getWorldPosition(_bodyWorld);
	camera.getWorldPosition(_camWorld);
	const cdx = _camWorld.x - _bodyWorld.x;
	const cdy = _camWorld.y - _bodyWorld.y;
	const cdz = _camWorld.z - _bodyWorld.z;

	_bodyNdc.copy(_bodyWorld).project(camera);
	// screenR from the caller is small-angle; the true disc radius is
	// screenR / √(1 − (R/D)²), noticeably larger as the camera closes in —
	// without this, limb labels get clipped on zoom-in.
	const distSq = cdx * cdx + cdy * cdy + cdz * cdz;
	const rSq = bo.radiusScene * bo.radiusScene;
	const trueDiscR = screenR / Math.sqrt(Math.max(1 - rSq / distSq, 1e-6));
	const maxPxSq = (LABEL_DISC_FRACTION * trueDiscR) ** 2;
	const halfW = 0.5 * screenW;
	const halfH = 0.5 * screenH;

	// Labels carry no rotation or scale of their own, so one parent matrix
	// places them all.
	const parent = labels[0].parent!;
	parent.updateWorldMatrix(true, false);
	const parentWorld = parent.matrixWorld;

	// No label is nearer than the camera's distance to the parent minus the
	// outermost label, so past the first label too small from there (largest
	// first) every one is.
	const pe = parentWorld.elements;
	const nearest =
		Math.hypot(_camWorld.x - pe[12], _camWorld.y - pe[13], _camWorld.z - pe[14]) -
		bo.nomenclatureMaxRadial! * parentWorld.getMaxScaleOnAxis();
	let end = n;
	if (nearest > 0) {
		const smallestM = (MIN_FEATURE_PX * nearest) / pxPerMeterAtUnit;
		let lo = 0;
		while (lo < end) {
			const mid = (lo + end) >> 1;
			if (diamsM[mid] < smallestM) end = mid;
			else lo = mid + 1;
		}
	}

	// Shape-model bodies carry per-label body-fixed surface normals; rotate
	// them by the anchor's attitude for the per-label local-horizon test.
	const normals = bo.nomenclatureNormals;
	if (normals && bo.nomenclatureAnchor) bo.nomenclatureAnchor.getWorldQuaternion(_anchorQuat);

	const seats = bo.nomenclatureSeats;
	if (seats) watchGround(bo, seats);

	if (_misfit.length < n) _misfit = new Float32Array(n);
	_shown.length = 0;
	for (let i = 0; i < n; i++) {
		const lbl = labels[i];
		const isActive = i === activeIdx;
		if (!isActive && (i >= end || activeOnly || diamsM[i] === 0)) {
			hideLabel(bo, i);
			continue;
		}
		if (seats) seatLabel(bo, seats, i);
		_labelWorld.copy(lbl.position).applyMatrix4(parentWorld);
		const lx = _labelWorld.x - _bodyWorld.x;
		const ly = _labelWorld.y - _bodyWorld.y;
		const lz = _labelWorld.z - _bodyWorld.z;
		const vx = cdx - lx;
		const vy = cdy - ly;
		const vz = cdz - lz;
		const vLen = Math.sqrt(vx * vx + vy * vy + vz * vz);
		const featurePx = (diamsM[i] * pxPerMeterAtUnit) / vLen;
		if (!isActive && featurePx < MIN_FEATURE_PX) {
			hideLabel(bo, i);
			continue;
		}
		// Past the curve, the active feature too: CSS2D doesn't depth-test, so
		// its label would otherwise bleed through the planet from the far side.
		if (behindGround(lx, ly, lz, cdx, cdy, cdz)) {
			hideLabel(bo, i);
			continue;
		}
		// Local-horizon reject (shape models): the cap test treats each label
		// as sitting on its own sphere, letting labels near an irregular body's
		// limb leak through. Require the actual terrain normal to face the
		// camera above a grazing margin.
		if (normals) {
			_normalWorld
				.set(normals[i * 3], normals[i * 3 + 1], normals[i * 3 + 2])
				.applyQuaternion(_anchorQuat);
			const facing = _normalWorld.x * vx + _normalWorld.y * vy + _normalWorld.z * vz;
			if (facing < MODEL_HORIZON_MARGIN * vLen) {
				hideLabel(bo, i);
				continue;
			}
		}
		_labelNdc.copy(_labelWorld).project(camera);
		const dxPx = (_labelNdc.x - _bodyNdc.x) * halfW;
		const dyPx = (_labelNdc.y - _bodyNdc.y) * halfH;
		if (!isActive && dxPx * dxPx + dyPx * dyPx >= maxPxSq) {
			hideLabel(bo, i);
			continue;
		}
		lbl.visible = true;
		sxA[i] = (_labelNdc.x * 0.5 + 0.5) * screenW;
		syA[i] = (-_labelNdc.y * 0.5 + 0.5) * screenH;
		// Off-screen labels, common once the body outgrows the view, cost nothing
		// to keep and must not spend the count.
		if (!isActive && Math.abs(_labelNdc.x) <= 1 && Math.abs(_labelNdc.y) <= 1) {
			_misfit[i] = Math.abs(Math.log(featurePx / WANTED_FEATURE_PX));
			_shown.push(i);
		}
	}
	if (_shown.length > MAX_FEATURE_LABELS) {
		_shown.sort(byMisfit);
		for (let k = MAX_FEATURE_LABELS; k < _shown.length; k++) hideLabel(bo, _shown[k]);
	}
}

// Scratch for the count cap, by label index. Module-level: only the focused
// body's labels go through here per frame.
let _misfit = new Float32Array(0);
const _shown: number[] = [];
const byMisfit = (a: number, b: number) => _misfit[a] - _misfit[b];

function hideLabel(bo: BodyObjects, i: number): void {
	bo.nomenclatureLabels![i].visible = false;
	bo.nomenclatureSX![i] = NaN;
	bo.nomenclatureSY![i] = NaN;
}

// AABB pool for the collision cull. Module-level: only one focused body's
// labels go through here per frame. `h` carries vertical extent so mixed
// body-label (22px) and feature-label (16px) rects overlap-check correctly.
type Rect = { left: number; right: number; y: number; h: number };
const _acceptedNom: Rect[] = [];

function ensureRect(idx: number): Rect {
	let r = _acceptedNom[idx];
	if (!r) {
		r = { left: 0, right: 0, y: 0, h: 0 };
		_acceptedNom[idx] = r;
	}
	return r;
}

/** Try to accept label `i` into the running accepted set. With `forceAccept`,
 *  overlap is ignored and the label is added regardless — used so the focused
 *  feature claims its rect first, and every other label has to defer to it. */
function tryAcceptNomenclature(
	bo: BodyObjects,
	i: number,
	forceAccept: boolean,
	acceptedCount: number
): number {
	const labels = bo.nomenclatureLabels!;
	const lbl = labels[i];
	if (!lbl.visible) return acceptedCount;
	const cx = bo.nomenclatureSX![i];
	const cy = bo.nomenclatureSY![i];
	if (Number.isNaN(cx) || Number.isNaN(cy)) return acceptedCount;
	const widths = bo.nomenclatureWidths!;
	let w = widths[i];
	if (w < 0) {
		const measured = lbl.element.offsetWidth;
		if (measured > 0) {
			widths[i] = measured;
			w = measured;
		} else {
			// CSS2DRenderer hasn't appended the element yet — fall back this
			// frame; the cache stays at -1 so we re-measure next frame.
			w = 60;
		}
	}
	const halfW = w * 0.5;
	const left = cx - halfW;
	const right = cx + halfW;
	if (!forceAccept) {
		for (let j = 0; j < acceptedCount; j++) {
			const a = _acceptedNom[j];
			const yThreshold = (a.h + FEATURE_LINE_H) * 0.5;
			if (left < a.right && right > a.left && Math.abs(cy - a.y) < yThreshold) {
				lbl.visible = false;
				return acceptedCount;
			}
		}
	}
	const a = ensureRect(acceptedCount);
	a.left = left;
	a.right = right;
	a.y = cy;
	a.h = FEATURE_LINE_H;
	return acceptedCount + 1;
}

/**
 * Greedy AABB collision cull for the focused body's feature labels, smallest
 * diameter first (labels are sorted largest first); each accepts unless it
 * overlaps an already-accepted box. The active feature is force-accepted
 * first so others defer to it. Pre-seeded with the body-label cull's rects
 * so feature labels lose to any body label. Text widths are measured lazily
 * once the label is in DOM, with a 60px fallback until then.
 */
export function cullOverlappingNomenclatureLabels(bo: BodyObjects): void {
	const labels = bo.nomenclatureLabels;
	if (!labels) return;
	const activeIdx = bo.nomenclatureActiveIndex ?? -1;

	let acceptedCount = 0;
	// Seed with body-label rects from the last body cull (every-3rd-frame; the
	// rects drift slightly between culls, accepted) so features get hidden
	// whenever their box would overlap any body label.
	const bodyRects = acceptedBodyLabelRects;
	const bodyCount = bodyRects.count;
	for (let i = 0; i < bodyCount; i++) {
		const b = bodyRects.rects[i];
		const a = ensureRect(acceptedCount++);
		a.left = b.left;
		a.right = b.right;
		a.y = b.y;
		a.h = b.h;
	}
	if (activeIdx >= 0) {
		acceptedCount = tryAcceptNomenclature(bo, activeIdx, true, acceptedCount);
	}
	for (let i = labels.length - 1; i >= 0; i--) {
		if (i === activeIdx) continue;
		acceptedCount = tryAcceptNomenclature(bo, i, false, acceptedCount);
	}
}
