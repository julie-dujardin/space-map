import { Vector3, type PerspectiveCamera } from 'three';
import { ObjectType } from '#lib/types/objects.ts';
import { isVolume } from '#lib/fetch/extrasolar/lookup.ts';
import { projectVisible } from '#lib/scene/setup/depth-mode.ts';
import { VISIBILITY } from '#lib/scene/visibility/thresholds.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { poolSlot } from '../pool';
import type { Vec3 } from '../animation/math';
import {
	HIDE_LABEL_BODY_HALO_FACTOR,
	HALO_RADIUS_PX,
	SYSTEM_CENTRE_PRIORITY,
	typePriority,
	type BodyObjects
} from '../types';

// Reusable Vector3 — safe because all usage is synchronous/non-reentrant
const _tmpProj = new Vector3();

/** Body-label vertical extent in px (text height + line-height + shadow).
 *  Used as the `h` field of every body-label accepted rect. */
const LH = 22;
/** The largest dimmed halo: a minor body's, at scale 0.5. */
const DIMMED_HALO_RADIUS_PX = HALO_RADIUS_PX * 0.5;

/**
 * A body large enough to hide labels behind it, tested via its tangent cone —
 * exact even when the limb crosses the camera plane or the body is an oblate
 * ellipsoid. Precomputed in the space where the body is a unit sphere so
 * {@link isScreenOccluded} rebuilds the label's view ray without reprojecting.
 */
export type ScreenOccluder = {
	cx0: number;
	cy0: number;
	f: number;
	gxx: number;
	gxy: number;
	gxz: number;
	gyx: number;
	gyy: number;
	gyz: number;
	gzx: number;
	gzy: number;
	gzz: number;
	cpx: number;
	cpy: number;
	cpz: number;
	K: number;
	id: string;
	dist: number;
	/** Body center in camera space — feeds the perspective-horizon depth test. */
	ccx: number;
	ccy: number;
	ccz: number;
};

/** Zeroed occluder for a pool slot. Callers overwrite every field through
 *  `setSphereOccluder` / `setEllipsoidOccluder` before use. */
export function makeScreenOccluder(): ScreenOccluder {
	return {
		cx0: 0,
		cy0: 0,
		f: 0,
		gxx: 0,
		gxy: 0,
		gxz: 0,
		gyx: 0,
		gyy: 0,
		gyz: 0,
		gzx: 0,
		gzy: 0,
		gzz: 0,
		cpx: 0,
		cpy: 0,
		cpz: 0,
		K: 0,
		id: '',
		dist: 0,
		ccx: 0,
		ccy: 0,
		ccz: 0
	};
}

/** Last dim/restore state written to each halo, so the cull skips repeat
 *  writes. Keyed on the halo: the name span and note stack follow it. */
const labelStyleState = new WeakMap<Element, string>();

/** Drop the cached state after an out-of-band style write (hover handlers). */
export function forgetLabelStyle(labelHalo: Element): void {
	labelStyleState.delete(labelHalo);
}

export function dimLabel(
	labelHalo: HTMLElement | null,
	nameSpan: HTMLElement | null,
	clickable: boolean,
	scale = 0.3,
	noteStack: HTMLElement | null = null
): void {
	if (labelHalo) {
		const key = `d${scale}${clickable ? 1 : 0}`;
		if (labelStyleState.get(labelHalo) === key) return;
		labelStyleState.set(labelHalo, key);
		labelHalo.style.transform = `scale(${scale})`;
		// Without this, hovering a dimmed halo's 32×32 root re-maximizes it and
		// adds the body to hoveredBodyIds, stealing focus from whatever's behind.
		if (labelHalo.parentElement) {
			labelHalo.parentElement.style.pointerEvents = clickable ? '' : 'none';
		}
	}
	if (nameSpan) {
		nameSpan.style.display = 'none';
		nameSpan.style.fontSize = '';
	}
	// The captions caption the name; alone next to a collapsed halo they read as
	// a body called "Carried by Cassini".
	if (noteStack) noteStack.style.display = 'none';
}

export function restoreLabel(
	labelHalo: HTMLElement | null,
	nameSpan: HTMLElement | null,
	isHovered: boolean,
	isFocused: boolean,
	noteStack: HTMLElement | null = null
): void {
	if (labelHalo) {
		const key = `r${isHovered ? 1 : 0}${isFocused ? 1 : 0}`;
		if (labelStyleState.get(labelHalo) === key) return;
		labelStyleState.set(labelHalo, key);
		if (!isHovered) labelHalo.style.transform = '';
		labelHalo.style.border = labelHalo.dataset.origBorder ?? '';
		// A label unclickable on frame N must regain clicks when it wins frame N+1.
		if (labelHalo.parentElement) labelHalo.parentElement.style.pointerEvents = '';
	}
	if (nameSpan) {
		nameSpan.style.display = '';
		nameSpan.style.fontSize = isFocused ? '18px' : '';
	}
	if (noteStack) noteStack.style.display = '';
}

/** CLOSE can fire on distant bodies too, so only the focus or a body of 1 px or
 *  more keeps its label there, until its disc fills most of the view. */
export function keepsCloseLabel(isFocused: boolean, screenR: number): boolean {
	return (isFocused || screenR >= 1) && screenR < HALO_RADIUS_PX * HIDE_LABEL_BODY_HALO_FACTOR;
}

/**
 * Applies label visibility for a body, handling the close-in case where the
 * rendered sphere is large enough to replace the halo indicator. Returns true
 * on hidden→visible transitions so the caller can force an immediate cull
 * instead of a 1–2 frame flash of un-culled labels.
 */
export function applyLabelDisplay(
	bo: BodyObjects,
	show: boolean,
	screenR: number,
	haloShare: number
): boolean {
	const { label, labelHalo } = bo;
	if (!label) return false;
	const wasVisible = label.visible;

	// The resolved disc replaces the halo; its name stays on the limb. A volume
	// has no limb to see: its name goes across its middle.
	const hideHaloRing = screenR >= HALO_RADIUS_PX;
	const record = bo.body.extrasolar?.record;
	const centred = hideHaloRing && !!record && isVolume(record);
	if ((bo.labelCentred ?? false) !== centred) {
		bo.labelCentred = centred;
		label.element.classList.toggle('scene-label--volume', centred);
	}

	// Once the disc replaces the halo, the name is anchored on the right limb. If
	// that limb has left the viewport the name would be off screen anyway (the body
	// fills the view or sits past the right edge) — drop it.
	if (hideHaloRing && bo.labelAnchorOffscreen) show = false;

	label.visible = show;
	if (labelHalo && bo.haloShare !== haloShare) {
		labelHalo.style.opacity = haloShare < 1 ? String(haloShare) : '';
		labelHalo.style.visibility = haloShare === 0 ? 'hidden' : '';
		bo.haloShare = haloShare;
	}
	// Loader DOM node only exists while a model is loading (managed by
	// `setHaloLoading`). Show it exactly when the halo would be hidden by
	// the close-zoom rule — it sits at the viewport centre.
	if (bo.loadingEl && bo.loadingShown !== hideHaloRing) {
		bo.loadingEl.style.display = hideHaloRing ? '' : 'none';
		bo.loadingShown = hideHaloRing;
	}
	// The anchor already sits on the name's limb (see updateBodyVisibility); the
	// name only needs a small fixed gap past it, which may run off screen.
	label.center.x = hideHaloRing && !centred ? limbCentreX(bo.labelLeft ?? false) : 0.5;
	return show && !wasVisible;
}

/** True when a screen point falls inside a closer occluder's silhouette cone.
 *  `exemptId` names one more body that never hides this point. */
export function isScreenOccluded(
	sx: number,
	sy: number,
	dist: number,
	selfId: string,
	occluders: readonly ScreenOccluder[],
	exemptId: string | null = null
): boolean {
	for (const occ of occluders) {
		if (occ.id === selfId || occ.id === exemptId) continue;
		// Map the label's camera-space view ray d = (u, v, −f) into the space where
		// the body is a unit sphere (d' = (d·gx, d·gy, d·gz)), then run the cone test
		// (d'·c')² > K·|d'|² with the ray pointing toward the body (d'·c' > 0).
		const u = sx - occ.cx0;
		const v = occ.cy0 - sy;
		const w = -occ.f;
		const p = u * occ.gxx + v * occ.gxy + w * occ.gxz;
		const q = u * occ.gyx + v * occ.gyy + w * occ.gyz;
		const s = u * occ.gzx + v * occ.gzy + w * occ.gzz;
		const root = p * occ.cpx + q * occ.cpy + s * occ.cpz;
		if (root <= 0) continue; // ray points to the far side of the body
		if (root * root <= occ.K * (p * p + q * q + s * s)) continue; // outside the silhouette cone
		// Within the silhouette, hide only if the label is on the body's FAR cap.
		// Keys off the label's own distance (not the occluder's mean radius) so it
		// stays exact regardless of relief. Camera-space visible-cap test
		// C·(P−C) > 0 with P = dist·d̂ reduces to hide when C·d ≤ dist·|d|.
		const cd = u * occ.ccx + v * occ.ccy + w * occ.ccz;
		if (cd <= dist * Math.hypot(u, v, w)) return true;
	}
	return false;
}

type Candidate = {
	bodyId: string;
	bo: BodyObjects | null;
	body: BodyObjects['body'] | null;
	label: NonNullable<BodyObjects['label']> | null;
	labelHalo: HTMLElement | null;
	isCapped: boolean;
	isMinor: boolean;
	isFocused: boolean;
	isSelected: boolean;
	priority: number;
	rect: LabelScreenRect;
	dist: number;
};

/** A label whose rect has won its slot in the cull pass. `h` is the label's
 *  vertical extent in px (body labels and nomenclature labels have different
 *  text heights — the overlap check averages the two to test box overlap). */
export type AcceptedRect = { left: number; right: number; y: number; h: number };

/** An accepted rect plus the projected anchor it came from: the occlusion and
 *  minor-halo tests key off the anchor, not the rect. */
export type LabelScreenRect = AcceptedRect & { x: number };

/** Field-wise copy — rect pools are mutated in place, never replaced. */
function copyRect(dst: AcceptedRect, src: AcceptedRect): void {
	dst.left = src.left;
	dst.right = src.right;
	dst.y = src.y;
	dst.h = src.h;
}

/**
 * Projects a body's label anchor to screen pixels and derives the label's
 * overlap rect — the one place the label DOM geometry (32px halo box, 40px
 * gap before the name, measured text width) is encoded. Returns whether the
 * anchor draws (`projectVisible`); `out` is written either way, so callers
 * that draw regardless can ignore the answer.
 */
export function labelScreenRect(
	bo: BodyObjects,
	camera: PerspectiveCamera,
	focusTruePos: Vec3,
	screenW: number,
	screenH: number,
	out: LabelScreenRect
): boolean {
	const label = bo.label!;
	// label.position carries the silhouette offset (set in updateBodyVisibility),
	// and the focus-relative origin matches the camera's coordinate space.
	const pos = bo.body.position;
	if (!pos) return false;
	const [bx, by, bz] = pos;
	const lp = label.position;
	_tmpProj.set(
		bx - focusTruePos[0] + lp.x,
		by - focusTruePos[1] + lp.y,
		bz - focusTruePos[2] + lp.z
	);
	const visible = projectVisible(_tmpProj, camera);
	out.x = (_tmpProj.x * 0.5 + 0.5) * screenW;
	out.y = (-_tmpProj.y * 0.5 + 0.5) * screenH;
	if (bo.labelCentred) {
		const half = (bo.labelTextWidth || 50) / 2;
		out.left = out.x - half;
		out.right = out.x + half;
	} else {
		placeName(out, bo, bo.labelLeft ?? false);
	}
	out.h = LH;
	return visible;
}

/** The halo box, the padding before the name, and the gap between a limb and
 *  the name's box, px. */
const HALO_BOX_PX = 32;
const NAME_PADDING_PX = 8;
const LIMB_GAP_PX = 4;

/** The `center.x` of a label hung on a limb: its box 4px clear of it. */
function limbCentreX(left: boolean): number {
	return left ? LIMB_GAP_PX / HALO_BOX_PX : 1 - LIMB_GAP_PX / HALO_BOX_PX;
}

/**
 * The rect of a name on the right or on the left, beside its halo or past the
 * limb of its disc. `out.x` is the anchor the label has now. On the left it is
 * the text alone: a name only goes there to clear a trip label on about the
 * same point, whose box takes the halo in.
 */
function placeName(out: LabelScreenRect, bo: BodyObjects, left: boolean): void {
	const limb = bo.labelLimbPx ?? 0;
	const centre = out.x + (bo.labelLeft ? limb : -limb);
	const anchor = centre + (left ? -limb : limb);
	const rootLeft = anchor - (limb > 0 ? limbCentreX(left) : 0.5) * HALO_BOX_PX;
	const text = bo.labelTextWidth || 50;
	out.left = left ? rootLeft - NAME_PADDING_PX - text : rootLeft;
	out.right = left ? rootLeft - NAME_PADDING_PX : rootLeft + HALO_BOX_PX + NAME_PADDING_PX + text;
}

/** The index of the first of the accepted rects that `rect` overlaps, or -1.
 *  A trip label runs to two lines, so the heights are the rects' own. */
function firstOverlap(rect: AcceptedRect): number {
	for (let j = 0; j < _acceptedActive; j++) {
		const a = _accepted[j];
		if (rect.left < a.right && rect.right > a.left && Math.abs(rect.y - a.y) < (rect.h + a.h) / 2) {
			return j;
		}
	}
	return -1;
}

// Pool of Candidate / Accepted slots that grows on demand and never shrinks.
// Per-frame work mutates slots in place rather than allocating fresh objects —
// at ~150 candidates per cull (every 3rd frame) the alloc churn is the largest
// per-frame GC source in this hot path (≈4× faster than push-fresh in
// microbenchmarks). `_candidatesActive` tracks how many slots are populated.
const _candidates: Candidate[] = [];
let _candidatesActive = 0;
const _accepted: AcceptedRect[] = [];
let _acceptedActive = 0;

/** Screen space spoken for before any cull runs — the trip planner's
 *  trajectory labels are the map's content while a trip is being chosen, so
 *  they're seeded into the accepted set ahead of everything and never culled. */
const _reserved: AcceptedRect[] = [];
let _reservedActive = 0;

/** Read-only view of the body-label accepted rects from the latest cull. The
 *  nomenclature cull seeds itself with these so feature labels lose to any
 *  body label. `count` is a getter — the underlying pool is mutated in place. */
export const acceptedBodyLabelRects = {
	rects: _accepted as readonly AcceptedRect[],
	get count(): number {
		return _acceptedActive;
	}
};

const _dimmedHalos: AcceptedRect[] = [];
let _dimmedHalosActive = 0;

/** The visible halos left out of {@link acceptedBodyLabelRects}, at their
 *  dimmed size. Filled only for a caller that asks for them. */
export const dimmedHaloRects = {
	rects: _dimmedHalos as readonly AcceptedRect[],
	get count(): number {
		return _dimmedHalosActive;
	}
};

function makeCandidate(): Candidate {
	return {
		bodyId: '',
		bo: null,
		body: null,
		label: null,
		labelHalo: null,
		isCapped: false,
		isMinor: false,
		isFocused: false,
		isSelected: false,
		priority: 0,
		rect: { x: 0, left: 0, right: 0, y: 0, h: 0 },
		dist: 0
	};
}

function makeRect(): AcceptedRect {
	return { left: 0, right: 0, y: 0, h: 0 };
}

/** Scratch rect for a projection whose slot is only claimed once it passes. */
const _projRect: LabelScreenRect = { x: 0, left: 0, right: 0, y: 0, h: 0 };

/** Hold `count` rects out of every cull this frame; 0 releases them. Called
 *  before the culls run, by whatever owns labels that outrank the scene's own. */
export function reserveLabelRects(rects: readonly AcceptedRect[], count: number): void {
	for (let i = 0; i < count; i++) {
		copyRect(poolSlot(_reserved, i, makeRect), rects[i]);
	}
	_reservedActive = count;
}

/** Open an accepted set with the reserved rects already in it, and answer how
 *  many slots that used. */
function seedAccepted(): number {
	for (let i = 0; i < _reservedActive; i++) {
		copyRect(poolSlot(_accepted, i, makeRect), _reserved[i]);
	}
	return _reservedActive;
}

export function cullOverlappingLabels(
	bodyObjects: Map<string, BodyObjects>,
	screenWidth: number,
	screenHeight: number,
	camera: PerspectiveCamera,
	ctx: ContextManager,
	hoveredBodyIds: Set<string>,
	screenOccluders: ScreenOccluder[],
	focusTruePos: [number, number, number] = [0, 0, 0]
): void {
	_candidatesActive = 0;
	_acceptedActive = seedAccepted();

	for (const bo of bodyObjects.values()) {
		const { body, label, labelHalo } = bo;
		if (!label?.visible) continue;
		// Lazy-measure label text width, caching the first positive measurement.
		// A hidden name span (display:none from a prior dim) reports offsetWidth 0;
		// caching that would peg the label's overlap rect to halo-width forever, so
		// it would never cull against (or be culled by) its neighbours. Keep
		// re-measuring until the span is laid out, falling back to 50 meanwhile.
		if (!bo.labelTextWidth && labelHalo) {
			const span = labelHalo.nextElementSibling as HTMLElement | null;
			if (span && span.offsetWidth > 0) bo.labelTextWidth = span.offsetWidth;
		}
		if (!labelScreenRect(bo, camera, focusTruePos, screenWidth, screenHeight, _projRect)) continue;
		const isFocused = ctx.visibility.inFocus(body.data.id);
		const isHovered = hoveredBodyIds.has(body.data.id);
		const c = poolSlot(_candidates, _candidatesActive++, makeCandidate);
		copyRect(c.rect, _projRect);
		c.rect.x = _projRect.x;
		c.bodyId = body.data.id;
		c.bo = bo;
		c.body = body;
		c.label = label;
		c.labelHalo = labelHalo;
		c.isCapped =
			body.data.objectType === ObjectType.MOON
				? ctx.visibility.getMoonVisibility(body) === VISIBILITY.CAPPED
				: false;
		c.isMinor = bo.isMinor;
		c.isFocused = isFocused;
		// A pinned body is named whatever it overlaps.
		c.isSelected = isFocused || isHovered || ctx.visibility.isPinned(body.data.id);
		c.priority = ctx.visibility.systemCentres.has(body.data.id)
			? SYSTEM_CENTRE_PRIORITY
			: typePriority(body.data.objectType);
		c.dist = bo.cachedDist;
	}

	// Sort the active prefix only — pooled slots past _candidatesActive must
	// stay quiescent, so we trim the array view and restore it after sort.
	_candidates.length = _candidatesActive;
	_candidates.sort((a, b) => {
		if (a.isSelected !== b.isSelected) return a.isSelected ? -1 : 1;
		const aMinor = a.isMinor && !a.isSelected;
		const bMinor = b.isMinor && !b.isSelected;
		if (aMinor !== bMinor) return aMinor ? 1 : -1;
		if (a.priority !== b.priority) return a.priority - b.priority;
		return a.dist - b.dist;
	});

	for (let i = 0; i < _candidatesActive; i++) {
		const c = _candidates[i];
		const labelHalo = c.labelHalo;
		const nameSpan = labelHalo?.nextElementSibling as HTMLElement | null;
		if (c.isCapped && !c.isSelected) {
			dimLabel(labelHalo, nameSpan, true, 0.3, c.bo!.labelStack);
			c.bo!.labelMaximized = false;
			continue;
		}
		// Check if behind a screen occluder (body large enough to hide labels behind it)
		if (!c.isSelected && isScreenOccluded(c.rect.x, c.rect.y, c.dist, c.bodyId, screenOccluders)) {
			c.label!.visible = false;
			c.bo!.labelMaximized = false;
			continue;
		}
		// Minor-promoted, unselected: stays minimized at scale 0.5, but if a real
		// maximized halo (already in _accepted thanks to the sort) is sitting on
		// top of it, shrink further to 0.3 — the same "lost a conflict" visual a
		// maximized label gets. Tested against _accepted using the minor halo's
		// actual footprint (HALO_RADIUS_PX * 0.5), and never pushed into
		// _accepted so a minor halo can't block a real label.
		if (c.isMinor && !c.isSelected) {
			const minorRadius = HALO_RADIUS_PX * 0.5;
			let minorOverlaps = false;
			for (let j = 0; j < _acceptedActive; j++) {
				const a = _accepted[j];
				if (
					c.rect.x - minorRadius < a.right &&
					c.rect.x + minorRadius > a.left &&
					Math.abs(c.rect.y - a.y) < LH
				) {
					minorOverlaps = true;
					break;
				}
			}
			dimLabel(labelHalo, nameSpan, !minorOverlaps, minorOverlaps ? 0.3 : 0.5, c.bo!.labelStack);
			c.bo!.labelMaximized = false;
			continue;
		}
		// A name on the right that a trip label holds moves left of its halo or
		// disc where that is free, so both are named. A volume's name is across
		// its middle.
		const bo = c.bo!;
		const sided = !bo.labelCentred;
		if (sided) placeName(c.rect, bo, false);
		let blocker = firstOverlap(c.rect);
		let left = false;
		if (blocker !== -1 && blocker < _reservedActive && sided) {
			placeName(c.rect, bo, true);
			blocker = firstOverlap(c.rect);
			left = blocker === -1;
			if (!left) placeName(c.rect, bo, false);
		}
		if ((bo.labelLeft ?? false) !== left) {
			bo.labelLeft = left;
			bo.label!.element.classList.toggle('scene-label--name-left', left);
		}
		const overlaps = blocker !== -1;
		if (!overlaps) {
			copyRect(poolSlot(_accepted, _acceptedActive++, makeRect), c.rect);
			restoreLabel(
				labelHalo,
				nameSpan,
				hoveredBodyIds.has(c.bodyId),
				c.isFocused,
				c.bo!.labelStack
			);
			c.bo!.labelMaximized = true;
		} else {
			dimLabel(labelHalo, nameSpan, false, 0.3, c.bo!.labelStack);
			c.bo!.labelMaximized = false;
		}
	}

	// Release reference fields so the pool doesn't pin bodies/labels across
	// frames (e.g., when a promoted minor body is later unpromoted).
	for (let i = 0; i < _candidatesActive; i++) {
		const c = _candidates[i];
		c.bo = null;
		c.body = null;
		c.label = null;
		c.labelHalo = null;
	}
}

/**
 * Refresh `_accepted` with fresh-projected rects of every visible, maximized
 * body label, every frame — the body cull above is throttled to every 3rd, so
 * without this the nomenclature cull sees stale rects and feature labels
 * flicker as a body label slides over them. Dimmed/minor labels are excluded:
 * their footprint is the small halo, not the full text rect.
 */
export function refreshVisibleBodyLabelRects(
	bodyObjects: Map<string, BodyObjects>,
	screenWidth: number,
	screenHeight: number,
	camera: PerspectiveCamera,
	focusTruePos: [number, number, number],
	withDimmedHalos = false
): void {
	_acceptedActive = seedAccepted();
	_dimmedHalosActive = 0;
	for (const bo of bodyObjects.values()) {
		if (!bo.label?.visible) continue;
		// `labelMaximized === false` only after the body cull explicitly dimmed
		// the label; undefined (never culled) is treated as maximized so freshly
		// appeared labels still cull features behind them.
		if (bo.labelMaximized === false) {
			if (!withDimmedHalos || bo.haloShare === 0) continue;
			if (!labelScreenRect(bo, camera, focusTruePos, screenWidth, screenHeight, _projRect))
				continue;
			const halo = poolSlot(_dimmedHalos, _dimmedHalosActive++, makeRect);
			halo.left = _projRect.x - DIMMED_HALO_RADIUS_PX;
			halo.right = _projRect.x + DIMMED_HALO_RADIUS_PX;
			halo.y = _projRect.y;
			halo.h = 2 * DIMMED_HALO_RADIUS_PX;
			continue;
		}
		if (!labelScreenRect(bo, camera, focusTruePos, screenWidth, screenHeight, _projRect)) continue;
		copyRect(poolSlot(_accepted, _acceptedActive++, makeRect), _projRect);
	}
}
