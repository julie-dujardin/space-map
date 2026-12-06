/**
 * Checks of the lensed sky that the quad draws over a drawn one, for the
 * debug page. The GPU draws into float targets and the CPU reads them back.
 *
 * `checkLensedSky`: each pixel of the quad's draw against the plain sky in
 * the far direction that `traceRay` gives the pixel's ray. The plain sky is
 * the sky's own GLSL, run on directions that the CPU supplies.
 *
 * `compareSkyFrames`: a frame with the quad's draw against the same frame
 * without it, about the edge of its box, and what the shadow holds.
 */
import {
	DataTexture,
	FloatType,
	NearestFilter,
	type Object3D,
	type PerspectiveCamera,
	RGBAFormat,
	ShaderMaterial,
	Vector3,
	type Vector4,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { FullScreenQuad } from 'three/addons/postprocessing/Pass.js';
import type { DrawnSky } from './background.ts';
import { BH_SHIFT_GLSL, blueshiftFactor } from './blueshift.ts';
import { pixelAngle } from '#lib/scene/starfield/lens.ts';
import { MU, shadowAngle, traceRay } from './geodesic.ts';
import { type BlackHoleQuad, lensReach } from './hole-quad.ts';

/** As the lens check: a ray this near to critical is counted apart. */
const RING_BAND = 1e-3;
const MAX_TARGET = 2048;

/** Median, 99th centile and largest of a list, 0 for an empty one. */
export interface Spread {
	median: number;
	p99: number;
	max: number;
}

function spread(values: number[]): Spread {
	if (!values.length) return { median: 0, p99: 0, max: 0 };
	values.sort((a, b) => a - b);
	return {
		median: values[values.length >> 1],
		p99: values[Math.floor(values.length * 0.99)],
		max: values[values.length - 1]
	};
}

export interface LensedSkyCheck {
	/** Camera distance, Schwarzschild radii, and the box's half-width, pixels. */
	r: number;
	boxPx: number;
	/** Pixels of the quad's draw that escape, off the ring band. */
	compared: number;
	/** Largest channel of the plain sky at those pixels: the scale of `error`. */
	level: Spread;
	/** Largest channel difference between the quad's draw and the plain sky
	 *  in the reference's far direction. */
	error: Spread;
	/** Pixels in the ring band, and their largest difference. */
	ring: number;
	ringMax: number;
	/** Pixels of the grid that the draw left out, and the largest bend
	 *  (pixels) the reference has there. */
	uncovered: number;
	uncoveredMaxBendPx: number;
	/** Pixels with a value that is not finite. */
	invalid: number;
	/** The all-sky map against the screen target, both in each pixel's own
	 *  direction: the largest channel difference. Null for a sky with no map. */
	sources: Spread | null;
}

/** The plain sky on the directions (view axes) in `rays`, a row of
 *  `columns` texels by `rows`, with the frequencies times `shift`. */
function plainSky(
	renderer: WebGLRenderer,
	sky: DrawnSky,
	rays: Float32Array,
	columns: number,
	rows: number,
	shift: number
): Float32Array {
	const directions = new DataTexture(rays, columns, rows, RGBAFormat, FloatType);
	directions.minFilter = directions.magFilter = NearestFilter;
	directions.needsUpdate = true;
	const target = new WebGLRenderTarget(columns, rows, { type: FloatType, format: RGBAFormat });
	const pass = new FullScreenQuad(
		new ShaderMaterial({
			uniforms: { ...sky.uniforms, uRays: { value: directions }, uRayShift: { value: shift } },
			vertexShader: /* glsl */ `
				void main() {
					gl_Position = vec4(position.xy, 0.0, 1.0);
				}
			`,
			// The pass's camera has no rotation: its view axes are the world's,
			// so the sky takes the rays as the view's own.
			fragmentShader: /* glsl */ `
				uniform highp sampler2D uRays;
				uniform float uRayShift;
				${BH_SHIFT_GLSL}
				${sky.glsl}
				void main() {
					vec4 ray = texelFetch(uRays, ivec2(gl_FragCoord.xy), 0);
					gl_FragColor = vec4(bhBackground(ray.xyz, uRayShift), ray.w);
				}
			`
		})
	);
	const out = new Float32Array(columns * rows * 4);
	const previous = renderer.getRenderTarget();
	try {
		renderer.setRenderTarget(target);
		pass.render(renderer);
		renderer.readRenderTargetPixels(target, 0, 0, columns, rows, out);
	} finally {
		renderer.setRenderTarget(previous);
		pass.material.dispose();
		pass.dispose();
		target.dispose();
		directions.dispose();
	}
	return out;
}

const channelGap = (a: Float32Array, i: number, b: Float32Array, j: number): number =>
	Math.max(Math.abs(a[i] - b[j]), Math.abs(a[i + 1] - b[j + 1]), Math.abs(a[i + 2] - b[j + 2]));

/**
 * Compare the quad's draw of `sky` with the plain sky along the reference's
 * rays, on a grid of about `samples` pixels across the box of the draw. The
 * quad is as its last `update` left it, with that sky.
 */
export function checkLensedSky(
	renderer: WebGLRenderer,
	quad: BlackHoleQuad,
	camera: PerspectiveCamera,
	sky: DrawnSky,
	samples = 128
): LensedSkyCheck | null {
	const columns = Math.min(renderer.domElement.width, MAX_TARGET);
	const rows = Math.max(1, Math.round(columns / camera.aspect));
	const target = new WebGLRenderTarget(columns, rows, { type: FloatType, format: RGBAFormat });
	const drawn = new Float32Array(columns * rows * 4);
	const previous = renderer.getRenderTarget();
	const alpha = renderer.getClearAlpha();
	let covered: boolean;
	try {
		// The draw writes an alpha of 1: 0 marks the pixels it leaves out.
		renderer.setClearAlpha(0);
		renderer.setRenderTarget(target);
		renderer.clear();
		covered = quad.renderSky(renderer, camera);
		renderer.readRenderTargetPixels(target, 0, 0, columns, rows, drawn);
	} finally {
		renderer.setClearAlpha(alpha);
		renderer.setRenderTarget(previous);
		target.dispose();
	}
	if (!covered) return null;

	camera.updateMatrixWorld();
	const eye = camera.getWorldPosition(new Vector3());
	const toHole = quad.mesh.getWorldPosition(new Vector3()).sub(eye);
	const r = toHole.length() / quad.rsScene;
	const hole = toHole.clone().normalize();
	const edge = shadowAngle(r);
	const pixel = pixelAngle(camera, rows);
	// The box of the draw, as the quad fits it.
	const reach = lensReach(r, pixel);
	const centre = toHole.clone().add(eye).project(camera);
	const halfPx = reach > 1 || centre.z > 1 ? Infinity : Math.tan(reach) / Math.tan(pixel) + 2;
	const span = (at: number, size: number): [number, number] => {
		const middle = (at * 0.5 + 0.5) * size;
		return [
			Math.max(Math.floor(middle - halfPx), 0),
			Math.min(Math.ceil(middle + halfPx), size - 1)
		];
	};
	const [left, right] = halfPx === Infinity ? [0, columns - 1] : span(centre.x, columns);
	const [bottom, top] = halfPx === Infinity ? [0, rows - 1] : span(centre.y, rows);
	const step = Math.max(1, Math.round((right - left + 1) / samples));
	const xs: number[] = [];
	const ys: number[] = [];
	for (let i = left + (step >> 1); i <= right; i += step) xs.push(i);
	for (let j = bottom + (step >> 1); j <= top; j += step) ys.push(j);
	if (!xs.length || !ys.length) return null;

	const toView = camera.matrixWorldInverse;
	const ray = new Vector3();
	const inward = new Vector3();
	const far = new Float32Array(xs.length * ys.length * 4);
	const own = new Float32Array(xs.length * ys.length * 4);
	const onRing = new Uint8Array(xs.length * ys.length);
	const bends = new Float32Array(xs.length * ys.length);
	ys.forEach((j, row) => {
		xs.forEach((i, column) => {
			const k = row * xs.length + column;
			ray
				.set(((i + 0.5) / columns) * 2 - 1, ((j + 0.5) / rows) * 2 - 1, 0.5)
				.unproject(camera)
				.sub(eye)
				.normalize();
			const cos = Math.min(Math.max(ray.dot(hole), -1), 1);
			const psi = Math.atan2(inward.crossVectors(ray, hole).length(), cos);
			const reference = traceRay(r, psi);
			const e2 = (1 - 1 / r) / (r * r * Math.sin(psi) ** 2);
			onRing[k] = Math.abs(1 - e2 / MU) < RING_BAND && Math.abs(psi - edge) < 0.1 ? 1 : 0;
			bends[k] = reference.captured ? 0 : Math.abs(reference.bend);
			inward.copy(hole).addScaledVector(ray, -cos).normalize();
			own.set([...ray.clone().transformDirection(toView).toArray(), 1], k * 4);
			if (reference.captured) return;
			ray
				.multiplyScalar(Math.cos(reference.bend))
				.addScaledVector(inward, Math.sin(reference.bend))
				.transformDirection(toView);
			far.set([ray.x, ray.y, ray.z, 1], k * 4);
		});
	});
	const plain = plainSky(renderer, sky, far, xs.length, ys.length, blueshiftFactor(r));

	const check: LensedSkyCheck = {
		r,
		boxPx: halfPx === Infinity ? Infinity : halfPx - 2,
		compared: 0,
		level: { median: 0, p99: 0, max: 0 },
		error: { median: 0, p99: 0, max: 0 },
		ring: 0,
		ringMax: 0,
		uncovered: 0,
		uncoveredMaxBendPx: 0,
		invalid: 0,
		sources: null
	};
	const errors: number[] = [];
	const levels: number[] = [];
	ys.forEach((j, row) => {
		xs.forEach((i, column) => {
			const k = (row * xs.length + column) * 4;
			const at = (j * columns + i) * 4;
			// Captured in the reference: the quad's own draw puts the shadow there.
			if (plain[k + 3] === 0) return;
			if (drawn[at + 3] === 0) {
				check.uncovered++;
				check.uncoveredMaxBendPx = Math.max(check.uncoveredMaxBendPx, bends[k / 4] / pixel);
				return;
			}
			const error = channelGap(drawn, at, plain, k);
			if (!Number.isFinite(error)) check.invalid++;
			else if (onRing[k / 4]) {
				check.ring++;
				check.ringMax = Math.max(check.ringMax, error);
			} else {
				errors.push(error);
				levels.push(Math.max(plain[k], plain[k + 1], plain[k + 2]));
			}
		});
	});
	check.compared = errors.length;
	check.error = spread(errors);
	check.level = spread(levels);

	if (sky.uniforms.uGlowAround?.value) {
		const lens = sky.uniforms.uLens.value as Vector4;
		const kept = lens.clone();
		const seen = plainSky(renderer, sky, own, xs.length, ys.length, 1);
		// A view of no width: every direction is out of it, and reads the map.
		lens.set(1e-9, 1e-9, 0, 0);
		const mapped = plainSky(renderer, sky, own, xs.length, ys.length, 1);
		lens.copy(kept);
		const gaps: number[] = [];
		for (let k = 0; k < seen.length; k += 4) gaps.push(channelGap(seen, k, mapped, k));
		check.sources = spread(gaps);
	}
	return check;
}

export interface SkyFrameCheck {
	/** The box's half-width, pixels: infinite for the whole screen. */
	boxPx: number;
	/** Largest channel of the frame without the quad's draw. */
	level: number;
	/** Largest channel difference between the two frames: anywhere, within
	 *  the last 30% of the box's inscribed circle, and outside the box. */
	changed: number;
	edge: number;
	edgePixels: number;
	outside: number;
	outsidePixels: number;
	/** Largest channel of the lensed frame more than 2 px inside the shadow. */
	shadow: number;
	shadowPixels: number;
}

/**
 * Draw `scene` twice, after `fit(true)` and after `fit(false)`, which update
 * the quad with and without its draw of the sky, and compare the frames.
 */
export function compareSkyFrames(
	renderer: WebGLRenderer,
	scene: Object3D,
	camera: PerspectiveCamera,
	quad: BlackHoleQuad,
	fit: (lensed: boolean) => void
): SkyFrameCheck {
	const columns = Math.min(renderer.domElement.width, MAX_TARGET);
	const rows = Math.max(1, Math.round(columns / camera.aspect));
	const target = new WebGLRenderTarget(columns, rows, { type: FloatType, format: RGBAFormat });
	const previous = renderer.getRenderTarget();
	const [lensed, plain] = [true, false].map((on) => {
		const pixels = new Float32Array(columns * rows * 4);
		fit(on);
		renderer.setRenderTarget(target);
		renderer.render(scene, camera);
		renderer.readRenderTargetPixels(target, 0, 0, columns, rows, pixels);
		return pixels;
	});
	renderer.setRenderTarget(previous);
	target.dispose();
	camera.updateMatrixWorld();
	const eye = camera.getWorldPosition(new Vector3());
	const toHole = quad.mesh.getWorldPosition(new Vector3()).sub(eye);
	const r = toHole.length() / quad.rsScene;
	const hole = toHole.normalize();
	const pixel = pixelAngle(camera, rows);
	const reach = lensReach(r, pixel);
	const whole = reach > 1;
	const shadow = shadowAngle(r) - 2 * pixel;
	const check: SkyFrameCheck = {
		boxPx: whole ? Infinity : Math.tan(reach) / Math.tan(pixel),
		level: 0,
		changed: 0,
		edge: 0,
		edgePixels: 0,
		outside: 0,
		outsidePixels: 0,
		shadow: 0,
		shadowPixels: 0
	};
	const ray = new Vector3();
	for (let j = 0; j < rows; j++) {
		for (let i = 0; i < columns; i++) {
			const at = (j * columns + i) * 4;
			const gap = channelGap(lensed, at, plain, at);
			check.changed = Math.max(check.changed, gap);
			check.level = Math.max(check.level, plain[at], plain[at + 1], plain[at + 2]);
			ray
				.set(((i + 0.5) / columns) * 2 - 1, ((j + 0.5) / rows) * 2 - 1, 0.5)
				.unproject(camera)
				.sub(eye)
				.normalize();
			const psi = ray.angleTo(hole);
			if (psi < shadow) {
				check.shadowPixels++;
				check.shadow = Math.max(check.shadow, lensed[at], lensed[at + 1], lensed[at + 2]);
			}
			if (whole) continue;
			if (psi > 0.7 * reach && psi < reach - pixel) {
				check.edgePixels++;
				check.edge = Math.max(check.edge, gap);
			} else if (Math.tan(psi) > Math.SQRT2 * Math.tan(reach) + 2 * Math.tan(pixel)) {
				check.outsidePixels++;
				check.outside = Math.max(check.outside, gap);
			}
		}
	}
	return check;
}
