import { Quaternion, Vector3, type PerspectiveCamera } from 'three';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { angularDuration, UP_PACING } from '#lib/scene/animation/pacing.ts';
import { GALACTIC_REF_ID } from '#lib/state/north.ts';
import { frameNow } from '#lib/scene/animation/frame-time.ts';
import {
	SCENE_UP,
	bodyNorthVector,
	galacticNorthVector,
	PLANE_REF_PREFIX
} from './north-reference';

/**
 * Drives `camera.up` from a north reference, slerping across switches so the
 * compass and a reset to north turn smoothly.
 */
export class CameraUpController {
	private refId: string | null = null;
	private readonly startVec = new Vector3(0, 1, 0);
	private readonly targetVec = new Vector3(0, 1, 0);
	private readonly currentVec = new Vector3(0, 1, 0);
	private animStartTime = -Infinity;
	private animDurationMs = UP_PACING.refMs;
	/** True between `setNorthReference` and the next `update()` — defers the
	 *  duration calc until we have `jd` to compute the target pole. */
	private needsDurationCalc = false;
	/** A plane ref's normal once it is in: orbital elements do not move, so it
	 *  is not looked up again each frame. */
	private plane: Readonly<Vec3> | null = null;
	private readonly _quatA = new Quaternion();
	private readonly _quatB = new Quaternion();
	/** North stood at its reference on the last `update()`: no switch was under way. */
	settled = true;

	constructor(
		private readonly camera: PerspectiveCamera,
		private readonly ctx: ContextManager
	) {}

	/** `null` reverts to ecliptic Y; any other id triggers a slerp to its north:
	 *  the galactic pole, a system's plane, or a body's pole. */
	setNorthReference(id: string | null): void {
		if (id === this.refId) return;
		this.refId = id;
		this.plane = null;
		this.startVec.copy(this.currentVec);
		this.animStartTime = frameNow();
		this.needsDurationCalc = true;
	}

	/** North of the reference at `jd`, which `camera.up` stands at or turns to. */
	north(jd: number): Readonly<Vector3> {
		if (this.refId === GALACTIC_REF_ID) {
			galacticNorthVector(this.targetVec);
		} else if (this.refId?.startsWith(PLANE_REF_PREFIX)) {
			this.plane ??= this.ctx.exoplanets.planeNormal(this.refId.slice(PLANE_REF_PREFIX.length));
			const normal = this.plane;
			if (normal) this.targetVec.set(normal[0], normal[1], normal[2]);
			else this.targetVec.copy(SCENE_UP);
		} else {
			const refBody = this.refId ? this.ctx.getBody(this.refId) : undefined;
			if (refBody) {
				bodyNorthVector(refBody, jd, this.targetVec);
			} else {
				this.targetVec.copy(SCENE_UP);
			}
		}
		return this.targetVec;
	}

	update(jd: number): void {
		this.north(jd);
		if (this.needsDurationCalc) {
			this.needsDurationCalc = false;
			const angle = this.startVec.angleTo(this.targetVec);
			this.animDurationMs = angularDuration(angle, UP_PACING);
		}

		const elapsed = frameNow() - this.animStartTime;
		this.settled = elapsed >= this.animDurationMs;
		if (this.settled) {
			this.currentVec.copy(this.targetVec);
		} else {
			const t = Math.max(0, elapsed / this.animDurationMs);
			const s = t * t * (3 - 2 * t);
			// Slerp via the rotation quaternions that map ecliptic Y → start/target.
			this._quatA.setFromUnitVectors(SCENE_UP, this.startVec);
			this._quatB.setFromUnitVectors(SCENE_UP, this.targetVec);
			this._quatA.slerp(this._quatB, s);
			this.currentVec.copy(SCENE_UP).applyQuaternion(this._quatA);
		}
		this.camera.up.copy(this.currentVec);
	}
}
