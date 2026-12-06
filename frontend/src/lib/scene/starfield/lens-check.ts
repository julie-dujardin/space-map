/**
 * A check of the lensed star shader against the CPU reference, for the debug
 * page. A probe material draws what the shader has for each star of a node
 * into a float target; the CPU reads it back and compares it with
 * `starImages` and `blueshift`.
 */
import {
	FloatType,
	Matrix4,
	NearestFilter,
	NoBlending,
	type PerspectiveCamera,
	RGBAFormat,
	ShaderMaterial,
	Vector3,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { blueshift } from '#lib/scene/black-hole/blueshift.ts';
import { starImages } from '#lib/scene/black-hole/image-table.ts';
import {
	lensStarShader,
	pixelAngle,
	PROBE_SIZE,
	SECOND_RINGS,
	type StarImage,
	type StarLens,
	StarLensing
} from './lens';
import type { StarNodeView } from './starfield';

export interface Spread {
	median: number;
	p99: number;
	max: number;
}

export interface ImageCheck {
	/** Stars compared. */
	stars: number;
	/** Stars the reference gives an image and the shader none. */
	missing: number;
	/** Angle (rad) from the shader's image to the reference's image of the
	 *  star as the shader places it. */
	direction: Spread;
	/** Relative error of the magnification. The reference is that of a source
	 *  farther from the axis by its drawn radius, as the shader takes it. */
	flux: Spread;
}

export interface StarLensCheck {
	/** The camera's distance, Schwarzschild radii. */
	r: number;
	/** Share of the image table in the lens. */
	table: number;
	primary: ImageCheck;
	/** The secondaries the starfield draws: within `SECOND_RINGS` Einstein angles. */
	secondary: ImageCheck;
	/** Angle (rad) from a star's direction in the shader to its direction in
	 *  doubles: the error of the star points with no lens. */
	source: Spread;
	/** Relative error of the blueshift's flux factor. */
	shift: Spread;
	/** Largest channel error of the colour seen. */
	colour: number;
	/** The blueshift factor g. */
	g: number;
	/** Angle of a device pixel, rad. */
	pixel: number;
	/** Largest flux factor that the shader gives a checked star: lens and blueshift. */
	brightest: number;
	/** The nodes drawn with the plain program: their stars, and what the
	 *  reference has for the star that the lens changes most. */
	unlensed: { nodes: number; stars: number; shift: number; flux: number };
	/** The stars no farther than the hole, which the lens leaves alone: the
	 *  largest angle (rad) that the shader moves one, and its largest flux change. */
	front: { stars: number; shift: number; flux: number };
	/** Checked stars of the lensed nodes with a primary image in the view, and
	 *  the pixels that those nodes light with their own programs. */
	drawn: { inView: number; pixels: number };
	/** What makes the numbers above void. Empty for a sound check. */
	failures: string[];
}

/** Behind the hole, stars nearer than this share of the far-source lens are
 *  left out: the reference has its sources at infinity. */
const FAR_REACH = 0.999;

function spread(values: number[]): Spread {
	if (!values.length) return { median: 0, p99: 0, max: 0 };
	values.sort((a, b) => a - b);
	return {
		median: values[values.length >> 1],
		p99: values[Math.floor(values.length * 0.99)],
		max: values[values.length - 1]
	};
}

/**
 * Compare the lensed shader with the reference on about `perNode` stars of
 * each of `nodes`. `heightPx`, `pixelRatio`: the view's height in CSS pixels
 * and the device pixels in one, as the starfield has them. Null where the
 * lens moves no star.
 */
export function checkStarLens(
	renderer: WebGLRenderer,
	camera: PerspectiveCamera,
	lens: StarLens,
	nodes: readonly StarNodeView[],
	heightPx: number,
	pixelRatio: number,
	perNode = 300
): StarLensCheck | null {
	camera.updateMatrixWorld();
	const lensing = new StarLensing();
	if (!lensing.frame(lens, camera, heightPx, pixelRatio)) return null;
	const u = lensing.uniforms.uLensU.value;
	const r = 1 / u;
	const g = lensing.uniforms.uLensShift.value;
	const [, soft] = lensing.uniforms.uLensSetting.value.toArray();
	const range = lensing.uniforms.uLensRange.value;
	const hole = lensing.uniforms.uLensHole.value
		.clone()
		.transformDirection(camera.matrixWorldInverse);

	const target = new WebGLRenderTarget(PROBE_SIZE, PROBE_SIZE, {
		type: FloatType,
		format: RGBAFormat,
		minFilter: NearestFilter,
		magFilter: NearestFilter,
		depthBuffer: false
	});
	const previousTarget = renderer.getRenderTarget();
	const errors = {
		primary: { direction: [] as number[], flux: [] as number[], missing: 0 },
		secondary: { direction: [] as number[], flux: [] as number[], missing: 0 }
	};
	const shifts: number[] = [];
	const sources: number[] = [];
	const unlensed = { nodes: 0, stars: 0, shift: 0, flux: 0 };
	const front = { stars: 0, shift: 0, flux: 0 };
	const drawn = { inView: 0, pixels: 0 };
	const tanY = Math.tan((camera.fov * Math.PI) / 360) / camera.zoom;
	const tanX = tanY * camera.aspect;
	const probes: Partial<Record<StarImage, ShaderMaterial>> = {};
	let sampled = 0;
	let imaged = 0;
	let colour = 0;
	let brightest = 0;
	const modelView = new Matrix4();
	const star = new Vector3();
	const side = new Vector3();
	const want = new Vector3();
	const got = new Vector3();

	try {
		// The lensed nodes as the frame draws them.
		const autoClear = renderer.autoClear;
		renderer.setRenderTarget(target);
		renderer.clear();
		renderer.autoClear = false;
		try {
			for (const { points } of nodes) {
				const lensed = 'uLensHole' in (points.material as ShaderMaterial).uniforms;
				if (points.visible && lensed) renderer.render(points, camera);
			}
		} finally {
			renderer.autoClear = autoClear;
		}
		const lit = new Float32Array(PROBE_SIZE * PROBE_SIZE * 4);
		renderer.readRenderTargetPixels(target, 0, 0, PROBE_SIZE, PROBE_SIZE, lit);
		for (let i = 0; i < lit.length; i += 4) {
			if (lit[i] + lit[i + 1] + lit[i + 2] > 0) drawn.pixels++;
		}

		for (const { points, rows } of nodes) {
			const draw = points.material as ShaderMaterial;
			const plain = !('uLensHole' in draw.uniforms);
			if (plain) unlensed.nodes++;
			const count = Math.min(rows, PROBE_SIZE * PROBE_SIZE);
			const lines = Math.ceil(count / PROBE_SIZE);
			// What the probe wrote, by image and by what `uLensProbe` asked.
			const read = (image: StarImage, what: number): Float32Array => {
				let probe = probes[image];
				if (!probe) {
					probe = probes[image] = new ShaderMaterial({
						uniforms: {},
						vertexShader: draw.vertexShader,
						fragmentShader: draw.fragmentShader,
						blending: NoBlending,
						depthTest: false,
						depthWrite: false
					});
					lensStarShader(probe, image, true);
				}
				// Every node's material has the same uniform names.
				Object.assign(probe.uniforms, draw.uniforms, lensing.uniforms);
				const pixels = new Float32Array(PROBE_SIZE * lines * 4);
				const shown = points.visible;
				lensing.uniforms.uLensProbe.value = what;
				points.material = probe;
				points.visible = true;
				try {
					renderer.setRenderTarget(target);
					renderer.clear();
					renderer.render(points, camera);
					renderer.readRenderTargetPixels(target, 0, 0, PROBE_SIZE, lines, pixels);
				} finally {
					points.material = draw;
					points.visible = shown;
				}
				return pixels;
			};
			const images = {
				primary: [read('primary', 1), read('primary', 2)],
				secondary: [read('secondary', 1), read('secondary', 2)]
			};
			const seen = read('primary', 3);
			const source = read('primary', 4);
			const placed = read('primary', 5);

			modelView.multiplyMatrices(camera.matrixWorldInverse, points.matrixWorld);
			const position = points.geometry.getAttribute('position');
			const step = Math.max(1, Math.floor(count / perNode));
			for (let i = step >> 1; i < count; i += step) {
				star.fromBufferAttribute(position, i).applyMatrix4(modelView);
				const distance = star.length();
				got.fromArray(images.primary[0], i * 4);
				sampled++;
				if (got.lengthSq() > 0) imaged++;
				const inView =
					got.z < 0 && Math.abs(got.x) < -got.z * tanX && Math.abs(got.y) < -got.z * tanY;
				if (!plain && points.visible && inView) drawn.inView++;
				if (distance <= range) {
					front.stars++;
					front.shift = Math.max(front.shift, got.angleTo(want.fromArray(placed, i * 4)));
					front.flux = Math.max(front.flux, Math.abs(images.primary[1][i * 4] - 1));
					continue;
				}
				if (1 - range / distance < FAR_REACH) continue;
				sources.push(star.divideScalar(distance).angleTo(got.fromArray(placed, i * 4)));
				star.copy(got).normalize();
				const cos = Math.min(Math.max(star.dot(hole), -1), 1);
				side.copy(star).addScaledVector(hole, -cos);
				const sin = side.length();
				const beta = Math.atan2(sin, cos);
				if (sin < 1e-9) continue;
				side.divideScalar(sin);
				const reference = starImages(r, beta);
				const wide = Math.min(Math.hypot(beta, soft), Math.PI);
				const [first, second] = starImages(r, wide).magnification;
				const bright = [first, (second * Math.sin(wide)) / Math.hypot(sin, soft)];
				(['primary', 'secondary'] as const).forEach((image, k) => {
					if (k && beta > SECOND_RINGS * Math.sqrt(2 * u)) return;
					const [direction, flux] = images[image];
					got.fromArray(direction, i * 4);
					if (got.lengthSq() === 0) {
						errors[image].missing++;
						return;
					}
					const theta = reference.theta[k] * (k ? -1 : 1);
					want.copy(hole).multiplyScalar(Math.cos(theta)).addScaledVector(side, Math.sin(theta));
					errors[image].direction.push(got.angleTo(want));
					errors[image].flux.push(Math.abs(flux[i * 4] / bright[k] - 1));
				});
				const rgb = [source[i * 4], source[i * 4 + 1], source[i * 4 + 2]];
				const shifted = blueshift(rgb, g);
				brightest = Math.max(brightest, images.primary[1][i * 4] * images.primary[1][i * 4 + 1]);
				if (plain) {
					unlensed.stars++;
					unlensed.shift = Math.max(unlensed.shift, reference.theta[0] - beta);
					unlensed.flux = Math.max(
						unlensed.flux,
						Math.abs(reference.magnification[0] * shifted.gain - 1)
					);
				}
				shifts.push(Math.abs(images.primary[1][i * 4 + 1] / shifted.gain - 1));
				for (let c = 0; c < 3; c++) {
					colour = Math.max(colour, Math.abs(seen[i * 4 + c] - shifted.rgb[c]));
				}
			}
		}
	} finally {
		lensing.uniforms.uLensProbe.value = 0;
		renderer.setRenderTarget(previousTarget);
		target.dispose();
		probes.primary?.dispose();
		probes.secondary?.dispose();
	}
	const failures: string[] = [];
	if (sampled > 0 && imaged === 0) failures.push('the probe gives no star a primary image');
	if (drawn.inView > 0 && drawn.pixels === 0) {
		failures.push('the lensed nodes light no pixel');
	}

	const image = (which: StarImage): ImageCheck => ({
		stars: errors[which].direction.length,
		missing: errors[which].missing,
		direction: spread(errors[which].direction),
		flux: spread(errors[which].flux)
	});
	return {
		r,
		table: lensing.uniforms.uLensSetting.value.x,
		primary: image('primary'),
		secondary: image('secondary'),
		source: spread(sources),
		shift: spread(shifts),
		colour,
		g,
		pixel: pixelAngle(camera, heightPx * pixelRatio),
		brightest,
		unlensed,
		front,
		drawn,
		failures
	};
}
