import { MathUtils, Matrix4, type PerspectiveCamera, Quaternion, Vector3 } from 'three';
import { kmToScene } from '#lib/math/units.ts';
import { renderedSurfaceRadialKm } from '#lib/scene/position/rendered-surface.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { effectiveRadiusKm } from '#lib/types/objects.ts';

/** The ground that a body's tile windows centre on. */
export interface GroundInView {
	/** Its direction in the frame of the body's mesh. */
	over: Vector3;
	/** Its distance from the camera, in scene units. */
	range: number;
}

const inverse = new Matrix4();
const eye = new Vector3();
const down = new Vector3();
const ray = new Vector3();
const toward = new Vector3();
const turn = new Quaternion();
const ground: GroundInView = { over: new Vector3(), range: 0 };

/** Radius of the drawn ground at `over`, in the frame of the mesh. The datum
 *  serves until the camera is so near that the relief counts in its range. */
export function groundRadius(bo: BodyObjects, over: Vector3): number {
	if (!bo.mesh || !bo.terrainWindow) return bo.radiusScene;
	toward.copy(over).multiply(bo.mesh.scale);
	const stretch = toward.length();
	const { x, y, z } = toward.divideScalar(stretch);
	const { data } = bo.body;
	const km = renderedSurfaceRadialKm(bo, data.id, effectiveRadiusKm(data), [x, y, z]);
	return km === null ? bo.radiusScene : kmToScene(km) / stretch;
}

/** Sets `ray` to the ray of the frame at the least angle from `down`, both on
 *  the camera's axes: ground is further away as that angle grows. The frame
 *  goes to `tanX` and `tanY` on the image plane. */
function aimDown(tanX: number, tanY: number): void {
	const { x: dx, y: dy, z: dz } = down;
	if (dz < 0 && Math.abs(dx) <= -dz * tanX && Math.abs(dy) <= -dz * tanY) {
		ray.copy(down);
		return;
	}
	let best = -Infinity;
	const offer = (x: number, y: number): void => {
		const cos = (x * dx + y * dy - dz) / Math.hypot(x, y, 1);
		if (cos <= best) return;
		best = cos;
		ray.set(x, y, -1);
	};
	for (const side of [-1, 1]) {
		const x = side * tanX;
		const y = side * tanY;
		offer(x, y);
		offer(x, -y);
		// Where the angle is least along the edge at y, then along the one at x.
		const alongX = y * dy - dz;
		if (alongX > 0) offer(MathUtils.clamp((dx * (1 + y * y)) / alongX, -tanX, tanX), y);
		const alongY = x * dx - dz;
		if (alongY > 0) offer(x, MathUtils.clamp((dy * (1 + x * x)) / alongY, -tanY, tanY));
	}
	ray.normalize();
}

/**
 * The ground of `bo` in view that is nearest to the camera, which needs the
 * finest level: the point under the camera while it is in the frame, else a
 * point at the frame's edge, as under a narrow lens on a limb or a view along
 * the ground. The result is shared: read it before the next call.
 */
export function groundInView(bo: BodyObjects, camera: PerspectiveCamera): GroundInView | undefined {
	const mesh = bo.mesh;
	if (!mesh) return undefined;
	inverse.copy(mesh.matrixWorld).invert();
	eye.copy(camera.position).applyMatrix4(inverse);
	const dist = eye.length();
	const over = ground.over.copy(eye).divideScalar(dist);
	const radius = groundRadius(bo, over);
	ground.range = Math.max(dist - radius, 0);

	down.copy(over).negate().transformDirection(mesh.matrixWorld);
	down.applyQuaternion(turn.copy(camera.quaternion).invert());
	const tanY = Math.tan(MathUtils.degToRad(camera.fov) / 2);
	aimDown(tanY * camera.aspect, tanY);
	if (ray.equals(down)) return ground;

	ray.applyQuaternion(camera.quaternion).transformDirection(inverse);
	const along = -eye.dot(ray);
	const disc = along * along - (dist * dist - radius * radius);
	const range = along - Math.sqrt(disc);
	// No ground is in the frame: the point under the camera stands.
	if (!(range > 0)) return ground;
	over.copy(eye).addScaledVector(ray, range).normalize();
	ground.range = range;
	return ground;
}
