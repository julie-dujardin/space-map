/**
 * Check of the disk shader against the CPU reference, for the debug page: the
 * GPU draws where each pixel's ray meets the disk's plane into a float target
 * and the CPU reads it back.
 */
import {
	FloatType,
	type PerspectiveCamera,
	RGBAFormat,
	Vector3,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import type { DiskModel } from './disk.ts';
import { diskCrossing, diskShift, rayPlane } from './disk-crossing.ts';
import { MU } from './geodesic.ts';
import type { BlackHoleQuad, DiskOrders } from './hole-quad.ts';

/** A ray this near to critical (in `1 − e²/MU`) is counted apart: float32
 *  does not hold where it goes. */
const RING_BAND = 1e-3;
/** Angle (rad) between the rays that give the reference's slope on the screen. */
const SLOPE_STEP = 1e-6;
/** Widest target of the check, pixels. */
const MAX_TARGET = 2048;

export interface Spread {
	median: number;
	p99: number;
	max: number;
}

/** One image of the disk. */
export interface DiskImageCheck {
	/** Pixels on the disk in the shader and in the reference, off the ring band. */
	compared: number;
	/** Pixels on the disk in one of the two only, and how far (rad on the
	 *  screen) the farthest is from the disk's edge in the reference. */
	edge: number;
	edgeMax: number;
	/** Error of the radius: as the angle on the screen (rad) that moves the
	 *  reference by it, and relative. */
	radius: Spread;
	radiusRelative: Spread;
	/** Error of the angle about the hole to the crossing: on the screen (rad),
	 *  and itself (rad). */
	azimuth: Spread;
	azimuthAngle: Spread;
	/** Relative error of the shift. */
	shift: Spread;
	/** Pixels in the ring band that either has on the disk. */
	ring: number;
	/** Pixels of the reference's disk that the quad does not cover. */
	uncovered: number;
}

function spread(values: number[]): Spread {
	values.sort((a, b) => a - b);
	if (!values.length) return { median: 0, p99: 0, max: 0 };
	return {
		median: values[values.length >> 1],
		p99: values[Math.floor(values.length * 0.99)],
		max: values[values.length - 1]
	};
}

/**
 * Compare the quad's disk crossings with `diskCrossing` on a grid of about
 * `samples` pixels across the view of `camera`, for each image of `orders`.
 * The quad draws `disk` and is as its last `update` left it.
 */
export function checkDisk(
	renderer: WebGLRenderer,
	quad: BlackHoleQuad,
	camera: PerspectiveCamera,
	disk: DiskModel,
	orders: DiskOrders,
	samples = 128
): DiskImageCheck[] {
	// At the canvas's size: the rasteriser snaps the quad's corners to a
	// fraction of a pixel, which a small target turns into a wrong ray.
	const columns = Math.min(renderer.domElement.width, MAX_TARGET);
	const rows = Math.max(1, Math.round(columns / camera.aspect));
	const step = Math.max(1, Math.round(columns / samples));
	const target = new WebGLRenderTarget(columns, rows, { type: FloatType, format: RGBAFormat });
	const mesh = quad.mesh;
	const shown = mesh.material;
	const children = mesh.children.map((child) => child.visible);
	const previousTarget = renderer.getRenderTarget();
	const eye = camera.getWorldPosition(new Vector3());
	const hole = mesh.getWorldPosition(new Vector3()).sub(eye).divideScalar(quad.rsScene);
	const r = hole.length();
	const [inner, outer] = [1 / disk.innerRs, 1 / disk.outerRs];
	const onDisk = (u: number | null) => u !== null && u <= inner && u >= outer;
	const ray = new Vector3();
	const moved = new Vector3();
	const tangent = new Vector3();
	/** The reference for `direction`: radius, turn, and the ray's plane. */
	const refer = (direction: Vector3, order: number) => {
		const plane = rayPlane(hole, direction, disk.axis);
		const turn = plane.turn + (order - 1) * Math.PI;
		return { plane, turn, u: diskCrossing(r, plane.psi, turn) };
	};
	const out: DiskImageCheck[] = [];
	try {
		for (const child of mesh.children) child.visible = false;
		for (let order = 1; order <= orders; order++) {
			const pixels = new Float32Array(columns * rows * 4);
			mesh.material = quad.checkMaterial({ crossing: order as DiskOrders });
			renderer.setRenderTarget(target);
			renderer.clear();
			renderer.render(mesh, camera);
			renderer.readRenderTargetPixels(target, 0, 0, columns, rows, pixels);
			const lists = {
				radius: [] as number[],
				radiusRelative: [] as number[],
				azimuth: [] as number[],
				azimuthAngle: [] as number[],
				shift: [] as number[]
			};
			const check = { compared: 0, edge: 0, edgeMax: 0, ring: 0, uncovered: 0 };
			for (let j = step >> 1; j < rows; j += step) {
				for (let i = step >> 1; i < columns; i += step) {
					ray
						.set(((i + 0.5) / columns) * 2 - 1, ((j + 0.5) / rows) * 2 - 1, 0.5)
						.unproject(camera)
						.sub(eye)
						.normalize();
					const want = refer(ray, order);
					const at = (j * columns + i) * 4;
					const covered = pixels[at + 3] === 2;
					const got = { u: pixels[at], turn: pixels[at + 1], shift: pixels[at + 2] };
					const [inWant, inGot] = [onDisk(want.u), covered && onDisk(got.u)];
					if (!inWant && !inGot) continue;
					if (!covered) {
						check.uncovered++;
						continue;
					}
					const e2 = (1 - 1 / r) / (r * r * Math.sin(want.plane.psi) ** 2);
					if (Math.abs(1 - e2 / MU) < RING_BAND) {
						check.ring++;
						continue;
					}
					// The reference's slopes on the screen, from two rays across.
					tangent.crossVectors(ray, hole).normalize();
					const slopes = [tangent.clone(), tangent.clone().cross(ray)].map((across) => {
						const there = refer(
							moved.copy(ray).addScaledVector(across, SLOPE_STEP).normalize(),
							order
						);
						return {
							u: there.u === null || want.u === null ? NaN : (there.u - want.u) / SLOPE_STEP,
							turn: (there.turn - want.turn) / SLOPE_STEP
						};
					});
					const slopeU = Math.hypot(slopes[0].u, slopes[1].u);
					if (inWant !== inGot) {
						check.edge++;
						const from =
							want.u === null ? NaN : Math.min(Math.abs(want.u - inner), Math.abs(want.u - outer));
						if (Number.isFinite(from / slopeU))
							check.edgeMax = Math.max(check.edgeMax, from / slopeU);
						continue;
					}
					check.compared++;
					lists.radius.push(Math.abs(got.u - want.u!) / slopeU);
					lists.radiusRelative.push(Math.abs(got.u / want.u! - 1));
					lists.azimuthAngle.push(Math.abs(got.turn - want.turn));
					lists.azimuth.push(
						Math.abs(got.turn - want.turn) / Math.hypot(slopes[0].turn, slopes[1].turn)
					);
					const shift = diskShift(1 / r, e2, want.u!, want.plane.spin);
					lists.shift.push(Math.abs(got.shift / shift - 1));
				}
			}
			out.push({
				...check,
				radius: spread(lists.radius.filter(Number.isFinite)),
				radiusRelative: spread(lists.radiusRelative),
				azimuth: spread(lists.azimuth.filter(Number.isFinite)),
				azimuthAngle: spread(lists.azimuthAngle),
				shift: spread(lists.shift)
			});
		}
	} finally {
		renderer.setRenderTarget(previousTarget);
		mesh.material = shown;
		mesh.children.forEach((child, k) => (child.visible = children[k]));
		target.dispose();
	}
	return out;
}
