/**
 * Halos that the view picks: the most prominent objects in sight, spaced on
 * the screen about as the halos of the solar system are. Each source offers
 * its objects ranked by how much they stand out from the camera; this keeps
 * a budget, holds a pick a while against small changes of rank, fades the
 * halos in and out, and hands the bodies to the promotion registry, which
 * builds them as any other halo. The sources today are the stars and the
 * galaxies of the render trees (`starfield/candidates.ts`).
 */

import { Frustum, Matrix4, Vector3, type PerspectiveCamera } from 'three';
import type { PositionedBody } from '#lib/types/objects.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { SYSTEM_SWITCH_FADE_MS, SwitchFade } from '#lib/scene/visibility/switch-fade.ts';
import { projectVisible } from '#lib/scene/setup/depth-mode.ts';

/** An object a source offers for a halo. */
export interface ViewCandidate {
	/** The body of its halo, named and placed. */
	body: PositionedBody;
	/** Barycentre scene position, scene units. */
	scene: Vec3;
	/** How much the object stands out: larger is more. Comparable across
	 *  sources. */
	score: number;
}

/** A kind of object that the view can pick. */
export interface ViewSource {
	/** Push the `count` objects in sight with the largest scores. */
	candidates(view: ViewCone, count: number, out: ViewCandidate[]): void;
}

/** The view a pass picks in. */
export interface ViewCone {
	/** Barycentre scene position of the camera. */
	camera: Readonly<Vec3>;
	/** The floating origin: the scene position of the focus. */
	basis: Readonly<Vec3>;
	/** Floating-origin scene to clip space: projection × view. */
	clip: Matrix4;
	/** The camera's frustum, in the floating-origin scene. */
	frustum: Frustum;
}

/** What the view promotion needs of the registry. */
export interface ViewPromotionHost {
	/** The halos built for any reason. */
	bodyObjects: ReadonlyMap<string, BodyObjects>;
	/** Whether a built body is still the view's own. */
	heldForView(id: string): boolean;
	/** Build the bodies the view wants, and take down the rest built for it. */
	syncViewBodies(bodies: readonly PositionedBody[]): void;
}

export interface ViewFrame {
	/** The floating-origin camera. */
	camera: PerspectiveCamera;
	/** The floating origin: the scene position of the focus. */
	basis: Readonly<Vec3>;
	/** The view in CSS pixels. */
	widthPx: number;
	heightPx: number;
	dtMs: number;
	nowMs: number;
	/** Whether the view picks halos now: the sky of stars shows. Off, the
	 *  picked halos fade out. */
	active: boolean;
}

/** Time between two picks while the camera moves. */
const PASS_MS = 250;
/** Time between two picks while it holds still: the nodes stream in. */
const STILL_PASS_MS = 1000;
/** Most halos at once, linear in the view's area: 12 on a phone (412 × 915
 *  CSS px), 24 on a 4K screen at 100 %. */
const PHONE = { px: 412 * 915, halos: 12 };
const DESKTOP = { px: 3840 * 2160, halos: 24 };

export function maxHalos(widthPx: number, heightPx: number): number {
	const t = (widthPx * heightPx - PHONE.px) / (DESKTOP.px - PHONE.px);
	const halos = PHONE.halos + t * (DESKTOP.halos - PHONE.halos);
	return Math.round(Math.min(Math.max(halos, PHONE.halos), DESKTOP.halos));
}
/** Least distance between two halo centres on the screen, CSS px. A halo
 *  is 32 px wide: this leaves room for a name between two. */
const SPACING_PX = 80;
/** Candidates asked of each source in a pass: more than the halos, since
 *  some take none and the spacing leaves some out. */
const CANDIDATES = 4 * DESKTOP.halos;
/** A picked object keeps its halo against one this many times more
 *  prominent, so that ranks that swap do not swap halos. */
const HOLD = 2;
/** A picked halo stays at least this long while it is on the screen. */
const DWELL_MS = 2000;

interface Picked {
	body: PositionedBody;
	fade: SwitchFade;
	sinceMs: number;
	wanted: boolean;
	/** Handed to the registry. */
	built: boolean;
}

const _v = new Vector3();

export class ViewPromotion {
	private readonly picked = new Map<string, Picked>();
	private lastPassMs = -Infinity;
	private syncedKey = '';
	private readonly candidates: ViewCandidate[] = [];
	private readonly taken: number[] = [];
	/** The camera at the last frame. */
	private readonly pose: number[] = [];
	private readonly cone: ViewCone = {
		camera: [0, 0, 0],
		basis: [0, 0, 0],
		clip: new Matrix4(),
		frustum: new Frustum()
	};
	/** The share of each picked halo: published to the visibility pass. */
	readonly shares = new Map<string, number>();

	constructor(
		private readonly sources: readonly ViewSource[],
		private readonly host: ViewPromotionHost
	) {}

	/** True while a halo fades. */
	get busy(): boolean {
		for (const p of this.picked.values()) if (p.fade.fading) return true;
		return false;
	}

	update(frame: ViewFrame): void {
		// A halo whose object another holder built, the focus too, is no longer
		// the view's to fade.
		for (const [id, p] of this.picked) {
			if (p.built && !this.host.heldForView(id)) this.picked.delete(id);
		}
		if (!frame.active) {
			for (const p of this.picked.values()) p.wanted = false;
		} else {
			const moved = this.moved(frame);
			const wait = moved ? PASS_MS : STILL_PASS_MS;
			if (frame.nowMs - this.lastPassMs >= wait) {
				this.lastPassMs = frame.nowMs;
				this.pass(frame);
			}
		}
		this.shares.clear();
		for (const [id, p] of this.picked) {
			p.fade.step(p.wanted, frame.dtMs);
			if (!p.wanted && p.fade.share === 0) {
				this.picked.delete(id);
				continue;
			}
			this.shares.set(id, p.fade.share);
		}
		this.sync();
	}

	/** Whether the camera moved since the last pass. */
	private moved(frame: ViewFrame): boolean {
		const { camera, basis } = frame;
		const pose = this.pose;
		const now = [
			...camera.matrixWorld.elements,
			...camera.projectionMatrix.elements,
			basis[0],
			basis[1],
			basis[2]
		];
		let moved = false;
		for (let i = 0; i < now.length; i++) {
			if (pose[i] !== now[i]) moved = true;
			pose[i] = now[i];
		}
		return moved;
	}

	/** Hand the picked bodies to the registry when the set changes. */
	private sync(): void {
		const key = [...this.picked.keys()].join(',');
		if (key === this.syncedKey) return;
		this.syncedKey = key;
		this.host.syncViewBodies([...this.picked.values()].map((p) => p.body));
		for (const p of this.picked.values()) p.built = true;
	}

	private pass(frame: ViewFrame): void {
		const { camera, basis } = frame;
		const cam: Vec3 = [
			basis[0] + camera.position.x,
			basis[1] + camera.position.y,
			basis[2] + camera.position.z
		];
		const candidates = this.candidates;
		candidates.length = 0;
		camera.updateMatrixWorld();
		const cone = this.cone;
		cone.camera = cam;
		cone.basis = basis;
		cone.clip.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
		cone.frustum.setFromProjectionMatrix(cone.clip);
		for (const source of this.sources) source.candidates(cone, CANDIDATES, candidates);
		for (const c of candidates) {
			if (this.picked.get(c.body.data.id)?.wanted) c.score *= HOLD;
		}
		candidates.sort((a, b) => b.score - a.score);

		// The halos of the focus, the ladder and the drawn systems hold their
		// room on the screen.
		const taken = this.taken;
		taken.length = 0;
		const names = new Set<string>();
		for (const [id, bo] of this.host.bodyObjects) {
			if (this.picked.has(id) || !bo.label?.visible || !bo.body.position) continue;
			const at = this.screen(bo.body.position, frame);
			if (at) taken.push(at[0], at[1]);
			if (bo.body.data.name) names.add(bo.body.data.name);
		}

		const wanted = new Set<string>();
		const bodies: PositionedBody[] = [];
		const most = maxHalos(frame.widthPx, frame.heightPx);
		for (const c of candidates) {
			if (bodies.length >= most) break;
			const at = this.screen(c.scene, frame);
			if (!at || this.crowded(at)) continue;
			const { body } = c;
			const id = body.data.id;
			if (wanted.has(id)) continue;
			// Another holder's halo: its room is already taken.
			if (this.host.bodyObjects.has(id) && !this.host.heldForView(id)) continue;
			// Two objects of one name, such as a point and the star it stands for.
			const name = body.data.name;
			if (name && names.has(name)) continue;
			if (name) names.add(name);
			wanted.add(id);
			bodies.push(body);
			taken.push(at[0], at[1]);
		}

		for (const [id, p] of this.picked) {
			const dwells =
				p.wanted &&
				frame.nowMs - p.sinceMs < DWELL_MS &&
				p.body.position !== null &&
				this.screen(p.body.position, frame) !== null;
			p.wanted = wanted.has(id) || dwells;
		}
		for (const body of bodies) {
			const id = body.data.id;
			const p = this.picked.get(id);
			if (p) {
				if (!p.fade.fading && p.fade.share === 0) p.sinceMs = frame.nowMs;
				continue;
			}
			this.picked.set(id, {
				body,
				fade: new SwitchFade(false, SYSTEM_SWITCH_FADE_MS),
				sinceMs: frame.nowMs,
				wanted: true,
				built: false
			});
		}
	}

	/** Whether a halo at `at` would sit too near one already placed. */
	private crowded(at: readonly [number, number]): boolean {
		const taken = this.taken;
		const min2 = SPACING_PX * SPACING_PX;
		for (let i = 0; i < taken.length; i += 2) {
			const dx = taken[i] - at[0];
			const dy = taken[i + 1] - at[1];
			if (dx * dx + dy * dy < min2) return true;
		}
		return false;
	}

	/** CSS-pixel place of a scene position, or null off the screen. */
	private screen(scene: Readonly<Vec3>, frame: ViewFrame): [number, number] | null {
		const { basis, camera, widthPx, heightPx } = frame;
		_v.set(scene[0] - basis[0], scene[1] - basis[1], scene[2] - basis[2]);
		if (!projectVisible(_v, camera) || _v.x < -1 || _v.x > 1 || _v.y < -1 || _v.y > 1) {
			return null;
		}
		return [((_v.x + 1) / 2) * widthPx, ((1 - _v.y) / 2) * heightPx];
	}
}
