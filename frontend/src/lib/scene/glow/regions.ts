/**
 * Gaussians of light in the glow: the far H II regions, each a ball of its
 * size, the nebulae's sprites, each an ellipsoid of their axes, and the 3D
 * shapes of the nebulae, each a set of Gaussians. Their light is intrinsic,
 * dimmed by the dust from the camera to them at each band's K. They are
 * surface brightness, so they draw through the glow's exposure, with the look's
 * gain (`look.ts`), and its curve: screen blending of `1 - exp(-x)` adds in
 * linear light before the curve, as if they were in the map. No sort is needed.
 * They read nothing that loads but the dust's column maps, so they hold still
 * while stars load, and with nothing moving no frame draws.
 *
 * A Gaussian is the projection of its 3D Gaussian, at least a pixel wide on
 * each axis, so a far one keeps its light and a resolved one keeps its surface
 * brightness. It fades out as the camera nears it: inside, there is no volume
 * to show. It also fades out off the view's axis where it is wide: there the
 * projection's derivative changes across it, and its linear projection
 * becomes a streak across the view. A sprite with a `handover` scale fades out
 * further away, where its nebula's 3D shape fades in (`handoverShare`). Its
 * quad ends where its light falls under a display step, and the Gaussian less
 * its value there reaches 0 at that edge, so a bright one shows no rim
 * (`gaussianCut`).
 *
 * The vertex shader works from the camera: a set's origin less the camera is
 * taken on the CPU in float64, so a shape's Gaussians near the camera hold
 * still in float32.
 *
 * The light of a Gaussian is up to four bands. A band has a weight per
 * Gaussian, and per set a colour (display flux at 10 pc per unit of weight)
 * and a K. A band whose light still holds the Sun's dust (`observed`) takes the
 * change of column from the Sun's to the camera's, as the stars do.
 */

import {
	BufferAttribute,
	CustomBlending,
	AddEquation,
	InstancedBufferAttribute,
	InstancedBufferGeometry,
	InstancedInterleavedBuffer,
	InterleavedBufferAttribute,
	Matrix3,
	Mesh,
	OneFactor,
	OneMinusDstColorFactor,
	ShaderMaterial,
	Vector3,
	Vector4,
	type Camera,
	type Scene,
	type Texture,
	type WebGLRenderer
} from 'three';
import { DUST_COLUMN_GLSL } from '#lib/scene/dust/lookup.ts';
import { MAG_LN } from '#lib/scene/dust/extinction.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { GLOW_ORDER, type ViewRays } from './composite';
import type { EmissionRegions, GlowEmission } from './emission';
import { glslFloat } from '#lib/scene/dust/glsl.ts';

/** Flux from flux at 10 pc: (10 pc)². */
export const AT_TEN_PC = 100;
/** A Gaussian's quad ends where its light, before the curve, falls to this:
 *  under one display step of the darkest grey. */
const EDGE = 1 / 1024;
/** The half width of the quad in sigma: at least the first, at most the second. */
const EXTENT_SIGMA: readonly [number, number] = [2, 6];

/** The cut of a Gaussian whose peak (before the curve) is `peak`, as the
 *  shaders take it: the half width of its quad in sigma, the Gaussian's value
 *  there, which the fragment takes off, and the share of its light that the
 *  cut keeps, which the peak is divided by. */
export function gaussianCut(peak: number): { extent: number; edge: number; kept: number } {
	const [least, most] = EXTENT_SIGMA;
	const r2 = Math.min(Math.max(2 * Math.log(Math.max(peak, 1e-30) / EDGE), least ** 2), most ** 2);
	const edge = Math.exp(-0.5 * r2);
	return { extent: Math.sqrt(r2), edge, kept: 1 - edge * (1 + 0.5 * r2) };
}

/** A Gaussian fades out between these values of sigma / distance times the
 *  tangent of its angle off the view's axis. */
const STRETCH: readonly [number, number] = [0.1, 0.25];
/** The most bands a set holds. */
export const BANDS = 4;
/** A sprite hands over to its shape between these distances, in its handover scale. */
export const HANDOVER_NEAR = 60;
export const HANDOVER_FAR = 120;

/** The share of a sprite's light that stays at distance `d` (pc) with handover
 *  scale `h`: 1 far, 0 near. As the vertex shader takes it. */
export function handoverShare(d: number, h: number): number {
	if (!(h > 0)) return 1;
	const t = Math.min(
		Math.max((d - HANDOVER_NEAR * h) / ((HANDOVER_FAR - HANDOVER_NEAR) * h), 0),
		1
	);
	return t * t * (3 - 2 * t);
}

const vertex = (observed: boolean): string => /* glsl */ `
uniform highp mat3 uNestToView;
uniform highp mat3 uFrame;
uniform highp vec3 uOrigin;
uniform highp vec3 uCamera;
uniform highp vec4 uLens;
uniform highp float uPixel;
uniform highp float uExposure;
uniform highp sampler2DArray uColumns;
uniform highp vec3 uColumnOrigin;
uniform highp vec3 uColour[${BANDS}];
uniform highp vec4 uDepth;
${observed ? 'uniform highp sampler2DArray uSunColumns;\nuniform highp vec4 uObserved;' : ''}
attribute highp vec3 region;
attribute highp vec3 axisA;
attribute highp vec3 axisB;
attribute highp vec3 axisC;
attribute highp vec4 weight;
attribute highp float handover;
varying highp vec2 vAt;
varying highp vec3 vPeak;
varying highp float vEdge;
${DUST_COLUMN_GLSL}

/** An axis on the view plane: the projection's derivative at the centre. */
highp vec2 onPlane(highp vec3 axis, highp vec2 u, highp float iz) {
	return (axis.xy + u * axis.z) * iz;
}

void main() {
	// From the camera; uOrigin is the set's origin less the camera.
	highp vec3 p = uOrigin + uFrame * region;
	highp mat3 toView = uNestToView * uFrame;
	highp vec3 v = uNestToView * p;
	highp vec3 a = toView * axisA;
	highp vec3 b = toView * axisB;
	highp vec3 c = toView * axisC;
	highp float d = length(v);
	// A nebula with no size has zero axes: it draws as a point.
	highp float sigma = max(max(max(length(a), length(b)), length(c)), 1e-9);
	// The cosine off the view's axis. Past about 80 degrees a Gaussian fades:
	// no view is that wide.
	highp float slant = -v.z / d;
	float fade = smoothstep(1.0, 3.0, d / sigma) * smoothstep(0.1, 0.2, slant);
	// The change of the projection's scale across one sigma, in parts of it.
	highp float stretch = sigma / d * sqrt(max(1.0 - slant * slant, 0.0)) / max(slant, 1e-6);
	fade *= 1.0 - smoothstep(${glslFloat(STRETCH[0])}, ${glslFloat(STRETCH[1])}, stretch);
	if (handover > 0.0) {
		fade *= smoothstep(${glslFloat(HANDOVER_NEAR)} * handover, ${glslFloat(HANDOVER_FAR)} * handover, d);
	}
	if (v.z >= 0.0 || fade <= 0.0) {
		gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
		vPeak = vec3(0.0);
		vAt = vec2(0.0);
		vEdge = 1.0;
		return;
	}
	// The covariance on the view plane, and its axes.
	highp float iz = 1.0 / -v.z;
	highp vec2 u = v.xy * iz;
	highp vec2 pa = onPlane(a, u, iz);
	highp vec2 pb = onPlane(b, u, iz);
	highp vec2 pc = onPlane(c, u, iz);
	highp float sxx = pa.x * pa.x + pb.x * pb.x + pc.x * pc.x;
	highp float sxy = pa.x * pa.y + pb.x * pb.y + pc.x * pc.y;
	highp float syy = pa.y * pa.y + pb.y * pb.y + pc.y * pc.y;
	highp float mean = 0.5 * (sxx + syy);
	highp float spread = sqrt(max(0.25 * (sxx - syy) * (sxx - syy) + sxy * sxy, 0.0));
	highp vec2 e1 = abs(sxy) > 0.0
		? normalize(vec2(mean + spread - syy, sxy))
		: (sxx >= syy ? vec2(1.0, 0.0) : vec2(0.0, 1.0));
	highp vec2 e2 = vec2(-e1.y, e1.x);
	// Each axis at least a pixel.
	highp float s1 = max(sqrt(mean + spread), uPixel);
	highp float s2 = max(sqrt(max(mean - spread, 0.0)), uPixel);
	highp vec4 column = vec4(dustColumn(uColumns, uColumnOrigin, p + uCamera - uColumnOrigin));
	${observed ? 'column -= uObserved * dustColumn(uSunColumns, vec3(0.0), p + uCamera);' : ''}
	highp vec4 seen = weight * exp(-column * uDepth);
	highp vec3 flux = (uColour[0] * seen.x + uColour[1] * seen.y + uColour[2] * seen.z + uColour[3] * seen.w)
		* ${glslFloat(AT_TEN_PC)} / (d * d);
	// The plane's area over the solid angle off the view's axis: slant³.
	highp vec3 peak = flux * (uExposure * fade / (6.2831853 * s1 * s2 * slant * slant * slant));
	// The quad ends where the brightest channel falls to EDGE, as gaussianCut.
	highp float r2 = clamp(
		2.0 * log(max(max(max(peak.r, peak.g), peak.b), 1e-30) / ${glslFloat(EDGE)}),
		${glslFloat(EXTENT_SIGMA[0] ** 2)},
		${glslFloat(EXTENT_SIGMA[1] ** 2)}
	);
	vEdge = exp(-0.5 * r2);
	vPeak = peak / (1.0 - vEdge * (1.0 + 0.5 * r2));
	highp float extent = sqrt(r2);
	vAt = position.xy * extent;
	// The inverse of the lens of the view's rays.
	highp vec2 at = (v.xy / -v.z) / uLens.xy - uLens.zw;
	highp vec2 corner = (e1 * (s1 * position.x) + e2 * (s2 * position.y)) * extent;
	gl_Position = vec4(at + corner / uLens.xy, 0.0, 1.0);
}
`;

const FRAGMENT = /* glsl */ `
uniform highp float uShare;
varying highp vec2 vAt;
varying highp vec3 vPeak;
varying highp float vEdge;

void main() {
	// The Gaussian less its value at the quad's edge: 0 there, so no step shows.
	highp float g = exp(-0.5 * dot(vAt, vAt)) - vEdge;
	if (g <= 0.0) discard;
	gl_FragColor = vec4((1.0 - exp(-vPeak * g)) * uShare, 1.0);
}
`;

/** Gaussians, pc, on the axes of their set: each a centre, three axes (each
 *  the unit axis times its sigma), a weight per band, and the handover scale
 *  of a sprite (pc, 0 for none). */
export interface GaussianSet {
	at: Float32Array;
	axes: Float32Array;
	/** `BANDS` per Gaussian. */
	weights: Float32Array;
	/** One per Gaussian; absent for none. */
	handover?: Float32Array;
}

/** The light of a set's bands: per band a colour (R, G, B display flux at
 *  10 pc per unit of weight), its K, and whether it holds the Sun's dust. */
export interface Bands {
	colour: readonly Vec3[];
	k: readonly number[];
	observed: readonly boolean[];
}

/** The glow's lines, one band a channel, each dimmed at its channel's K. */
export function glowBands(emission: GlowEmission): Bands {
	const [r, g, b] = emission.lines.colour;
	return {
		colour: [
			[r, 0, 0],
			[0, g, 0],
			[0, 0, b]
		],
		k: emission.lines.k_rgb,
		observed: [false, false, false]
	};
}

/** The far H II regions as balls of their sigma, their light in each band. */
export function ballSprites(rows: EmissionRegions): GaussianSet {
	const n = rows.light.length;
	const at = new Float32Array(3 * n);
	const axes = new Float32Array(9 * n);
	const weights = new Float32Array(BANDS * n);
	for (let i = 0; i < n; i++) {
		at.set([rows.x[i], rows.y[i], rows.z[i]], 3 * i);
		for (let k = 0; k < 3; k++) axes[9 * i + 4 * k] = rows.sigma[i];
		weights.fill(rows.light[i], BANDS * i, BANDS * i + BANDS);
	}
	return { at, axes, weights };
}

/** Where the columns from the camera's side are read: a map and its origin,
 *  and the map of the columns from the Sun. */
export interface ColumnMap {
	map: Texture;
	origin: Vec3;
	sun: Texture;
}

export class GlowRegions {
	private readonly mesh: Mesh<InstancedBufferGeometry, ShaderMaterial>;
	private observed: boolean;
	/** The set's origin on nest axes, pc. */
	private readonly origin = new Float64Array(3);

	/** `rays` are the frame's, as the composite reads them. */
	constructor(
		scene: Scene,
		gaussians: GaussianSet,
		bands: Bands,
		private readonly rays: ViewRays,
		name = 'glow-regions'
	) {
		const geometry = new InstancedBufferGeometry();
		geometry.setAttribute(
			'position',
			new BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]), 3)
		);
		geometry.setIndex([0, 1, 2, 0, 2, 3]);
		this.observed = bands.observed.some(Boolean);
		const material = new ShaderMaterial({
			uniforms: {
				uNestToView: { value: new Matrix3() },
				uFrame: { value: new Matrix3() },
				uOrigin: { value: new Vector3() },
				uCamera: { value: new Vector3() },
				uLens: { value: rays.lens },
				uPixel: { value: 0 },
				uExposure: { value: 0 },
				uColumns: { value: null as Texture | null },
				uSunColumns: { value: null as Texture | null },
				uColumnOrigin: { value: new Vector3() },
				uColour: { value: Array.from({ length: BANDS }, () => new Vector3()) },
				uDepth: { value: new Vector4() },
				uObserved: { value: new Vector4() },
				uShare: { value: 0 }
			},
			vertexShader: vertex(this.observed),
			fragmentShader: FRAGMENT,
			blending: CustomBlending,
			blendEquation: AddEquation,
			blendSrc: OneMinusDstColorFactor,
			blendDst: OneFactor,
			depthTest: false,
			depthWrite: false,
			toneMapped: false
		});
		this.mesh = new Mesh(geometry, material);
		this.set(gaussians);
		this.setBands(bands);
		this.mesh.name = name;
		this.mesh.frustumCulled = false;
		this.mesh.matrixAutoUpdate = false;
		this.mesh.renderOrder = GLOW_ORDER.regions;
		this.mesh.visible = false;
		scene.add(this.mesh);
	}

	/** Draw these Gaussians from now on. */
	set({ at, axes, weights, handover }: GaussianSet): void {
		const geometry = this.mesh.geometry;
		const n = at.length / 3;
		// A new count needs new buffers.
		geometry.dispose();
		geometry.setAttribute('region', new InstancedBufferAttribute(at, 3));
		const interleaved = new InstancedInterleavedBuffer(axes, 9);
		for (const [k, name] of ['axisA', 'axisB', 'axisC'].entries()) {
			geometry.setAttribute(name, new InterleavedBufferAttribute(interleaved, 3, 3 * k));
		}
		geometry.setAttribute('weight', new InstancedBufferAttribute(weights, BANDS));
		geometry.setAttribute(
			'handover',
			new InstancedBufferAttribute(handover ?? new Float32Array(n), 1)
		);
		geometry.instanceCount = n;
	}

	/** Light the bands from now on. */
	setBands({ colour, k, observed }: Bands): void {
		const { uniforms } = this.mesh.material;
		const out = uniforms.uColour.value as Vector3[];
		// A band the set lacks is dark.
		for (let b = 0; b < BANDS; b++) {
			if (colour[b]) out[b].fromArray(colour[b]);
			else out[b].setScalar(0);
		}
		(uniforms.uDepth.value as Vector4).fromArray([0, 1, 2, 3].map((b) => MAG_LN * (k[b] ?? 0)));
		(uniforms.uObserved.value as Vector4).fromArray([0, 1, 2, 3].map((b) => (observed[b] ? 1 : 0)));
		const any = observed.some(Boolean);
		if (any !== this.observed) {
			this.observed = any;
			this.mesh.material.vertexShader = vertex(any);
			this.mesh.material.needsUpdate = true;
		}
	}

	/** The set's axes to nest axes (with any scale), and its origin on nest
	 *  axes. Nest axes from the origin until set. */
	place(frame: Matrix3, origin: Vec3): void {
		(this.mesh.material.uniforms.uFrame.value as Matrix3).copy(frame);
		this.origin.set(origin);
	}

	hide(): void {
		this.mesh.visible = false;
	}

	/** Draw into the renderer's target, as `show` left the set, and not on
	 *  the screen in this frame. */
	drawInto(renderer: WebGLRenderer, camera: Camera): void {
		if (!this.mesh.visible) return;
		renderer.render(this.mesh, camera);
		this.mesh.visible = false;
	}

	/**
	 * `at` is the camera on nest axes, `exposure` the glow's, `pixel` the angle
	 * of a CSS pixel at the view's centre. The rays are this frame's.
	 */
	show(at: Vec3, columns: ColumnMap, exposure: number, share: number, pixel: number): void {
		const { uniforms } = this.mesh.material;
		(uniforms.uCamera.value as Vector3).set(...at);
		const o = this.origin;
		(uniforms.uOrigin.value as Vector3).set(o[0] - at[0], o[1] - at[1], o[2] - at[2]);
		(uniforms.uColumnOrigin.value as Vector3).set(...columns.origin);
		uniforms.uColumns.value = columns.map;
		uniforms.uSunColumns.value = columns.sun;
		uniforms.uExposure.value = exposure;
		uniforms.uShare.value = share;
		uniforms.uPixel.value = pixel;
		// Nest to view: the transpose of view to nest, a rotation.
		(uniforms.uNestToView.value as Matrix3).copy(this.rays.axes).transpose();
		this.mesh.visible = share > 0 && this.mesh.geometry.instanceCount > 0;
	}

	dispose(): void {
		this.mesh.removeFromParent();
		this.mesh.geometry.dispose();
		this.mesh.material.dispose();
	}
}
