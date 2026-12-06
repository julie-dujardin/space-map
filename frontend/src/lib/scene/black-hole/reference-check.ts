/**
 * Checks of the lens shader against the CPU reference, for the debug page:
 * the GPU draws its answers into a float target and the CPU reads them back.
 */
import {
	FloatType,
	type PerspectiveCamera,
	RGBAFormat,
	ShaderMaterial,
	Vector3,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { FullScreenQuad } from 'three/addons/postprocessing/Pass.js';
import { MU, shadowAngle, traceRay } from './geodesic.ts';
import type { BlackHoleQuad } from './hole-quad.ts';
import { pointLens } from './point-lens.ts';

/** A ray this near to critical (in `1 − e²/MU`) is counted apart: float32
 *  does not hold its direction to the precision its bend needs. */
const RING_BAND = 1e-3;

export interface LensCheck {
	/** Pixels the quad drew, off the ring band. */
	compared: number;
	/** Share of them where shader and reference agree on captured or not. */
	fateAgreement: number;
	/** Angle (rad) between the shader's far direction and the reference's,
	 *  over the pixels that escape in both. */
	median: number;
	p99: number;
	max: number;
	/** Pixels in the ring band, and their largest error (rad). */
	ring: number;
	ringMax: number;
	/** Escaping pixels where the shader or the reference has no finite direction. */
	invalid: number;
	/** Pixels the quad left to the plain background, and the largest bend
	 *  (rad) the reference has there. */
	uncovered: number;
	uncoveredMaxBend: number;
}

/** Widest target of the check, pixels. */
const MAX_TARGET = 2048;

/**
 * Compare the quad's shader with `traceRay` on a grid of about `samples`
 * pixels across the view of `camera`. The quad is as its last `update` left it.
 */
export function checkLens(
	renderer: WebGLRenderer,
	quad: BlackHoleQuad,
	camera: PerspectiveCamera,
	samples = 128
): LensCheck {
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
	const pixels = new Float32Array(columns * rows * 4);
	try {
		for (const child of mesh.children) child.visible = false;
		mesh.material = quad.checkMaterial('direction');
		renderer.setRenderTarget(target);
		renderer.clear();
		renderer.render(mesh, camera);
		renderer.readRenderTargetPixels(target, 0, 0, columns, rows, pixels);
	} finally {
		renderer.setRenderTarget(previousTarget);
		mesh.material = shown;
		mesh.children.forEach((child, k) => (child.visible = children[k]));
		target.dispose();
	}

	const eye = camera.getWorldPosition(new Vector3());
	const hole = mesh.getWorldPosition(new Vector3()).sub(eye);
	const r = hole.length() / quad.rsScene;
	hole.normalize();
	const edge = shadowAngle(r);
	const ray = new Vector3();
	const inward = new Vector3();
	const got = new Vector3();
	const errors: number[] = [];
	const check: LensCheck = {
		compared: 0,
		fateAgreement: 0,
		median: 0,
		p99: 0,
		max: 0,
		ring: 0,
		ringMax: 0,
		invalid: 0,
		uncovered: 0,
		uncoveredMaxBend: 0
	};
	let agreed = 0;
	for (let j = step >> 1; j < rows; j += step) {
		for (let i = step >> 1; i < columns; i += step) {
			ray
				.set(((i + 0.5) / columns) * 2 - 1, ((j + 0.5) / rows) * 2 - 1, 0.5)
				.unproject(camera)
				.sub(eye)
				.normalize();
			const cos = Math.min(Math.max(ray.dot(hole), -1), 1);
			const psi = Math.atan2(inward.crossVectors(ray, hole).length(), cos);
			const reference = traceRay(r, psi);
			const at = (j * columns + i) * 4;
			got.set(pixels[at], pixels[at + 1], pixels[at + 2]);
			if (got.lengthSq() === 0) {
				check.uncovered++;
				check.uncoveredMaxBend = Math.max(check.uncoveredMaxBend, Math.abs(reference.bend));
				continue;
			}
			const e2 = (1 - 1 / r) / (r * r * Math.sin(psi) ** 2);
			const onRing = Math.abs(1 - e2 / MU) < RING_BAND && Math.abs(psi - edge) < 0.1;
			const captured = pixels[at + 3] <= 0;
			if (!onRing) {
				check.compared++;
				if (captured === reference.captured) agreed++;
			}
			if (captured || reference.captured) continue;
			// The reference's far direction: the ray, turned toward the hole.
			inward.copy(hole).addScaledVector(ray, -cos).normalize();
			ray
				.multiplyScalar(Math.cos(reference.bend))
				.addScaledVector(inward, Math.sin(reference.bend));
			const error = got.angleTo(ray);
			if (!Number.isFinite(error)) {
				check.invalid++;
			} else if (onRing) {
				check.ring++;
				check.ringMax = Math.max(check.ringMax, error);
			} else {
				errors.push(error);
			}
		}
	}
	errors.sort((a, b) => a - b);
	check.fateAgreement = check.compared ? agreed / check.compared : 1;
	if (errors.length) {
		check.median = errors[errors.length >> 1];
		check.p99 = errors[Math.floor(errors.length * 0.99)];
		check.max = errors[errors.length - 1];
	}
	return check;
}

/** `pointLens` (`point-lens.ts`) in GLSL. beta: angle of the source from the
 *  lens, over 0. thetaE: the Einstein angle. theta: the images' angles toward
 *  the source, the secondary under 0. magnification: their flux over the
 *  source's. */
const POINT_LENS_GLSL = /* glsl */ `
void bhPointLens(float beta, float thetaE, out vec2 theta, out vec2 magnification) {
	float ring = thetaE * thetaE;
	float root = sqrt(beta * beta + 4.0 * ring);
	// The secondary is (beta - root) / 2, without the cancellation at a large beta.
	theta = vec2(0.5 * (beta + root), -2.0 * ring / (beta + root));
	// |theta|³ / (beta · (theta² + ring)): the Jacobian 1 - (thetaE / theta)^4
	// with theta² - ring = beta · theta, which float32 holds at a small beta.
	vec2 q = vec2(ring / (theta.x * theta.x), theta.y * theta.y / ring);
	magnification = abs(theta) * vec2(1.0, q.y) / (beta * (1.0 + q));
}
`;

/**
 * Largest relative difference between `bhPointLens` on the GPU and
 * `pointLens`, over sources from 2⁻²³ to 2¹⁰ Einstein angles.
 */
export function checkPointLens(renderer: WebGLRenderer): number {
	const count = 64;
	const thetaE = 1e-3;
	const octaves = (i: number) => -23 + (33 * (i + 0.5)) / count;
	const target = new WebGLRenderTarget(count, 1, { type: FloatType, format: RGBAFormat });
	const pass = new FullScreenQuad(
		new ShaderMaterial({
			vertexShader: /* glsl */ `
				void main() {
					gl_Position = vec4(position.xy, 0.0, 1.0);
				}
			`,
			fragmentShader: /* glsl */ `
				${POINT_LENS_GLSL}
				void main() {
					float beta = ${thetaE} * exp2(-23.0 + 33.0 * gl_FragCoord.x / ${count}.0);
					vec2 theta;
					vec2 magnification;
					bhPointLens(beta, ${thetaE}, theta, magnification);
					gl_FragColor = vec4(theta, magnification);
				}
			`
		})
	);
	const previousTarget = renderer.getRenderTarget();
	const pixels = new Float32Array(count * 4);
	try {
		renderer.setRenderTarget(target);
		pass.render(renderer);
		renderer.readRenderTargetPixels(target, 0, 0, count, 1, pixels);
	} finally {
		renderer.setRenderTarget(previousTarget);
		pass.material.dispose();
		pass.dispose();
		target.dispose();
	}

	let worst = 0;
	for (let i = 0; i < count; i++) {
		const { theta, magnification } = pointLens(thetaE * 2 ** octaves(i), thetaE);
		[...theta, ...magnification].forEach((want, k) => {
			worst = Math.max(worst, Math.abs(pixels[i * 4 + k] / want - 1));
		});
	}
	return worst;
}
