/**
 * The light Galaxy: the model's face-on maps marched per pixel from the camera
 * into a target at a part of the screen's resolution, then scaled onto the
 * screen. It needs WebGL2 and 2D textures only, a few MB in all.
 *
 * The target covers only the part of the screen where the Galaxy can be (its
 * box). A box under LEAST_TEXELS texels a side still takes that many, so a
 * Galaxy of a few pixels keeps its light. There, the composite can draw the
 * light that the Milky Way's point would (`LiteOutside`): the image scaled to
 * that total and blurred by the point's dot, as a galaxy's sprite takes its
 * point's light (`galaxy-sprite.ts`). Two passes sum the target's light into
 * one texel for that total, the Clouds left out.
 *
 * The march runs only when the pose or a setting changes, so at rest it costs
 * the composite alone.
 */

import {
	BufferAttribute,
	BufferGeometry,
	CustomBlending,
	AddEquation,
	OneFactor,
	OneMinusDstColorFactor,
	HalfFloatType,
	UnsignedByteType,
	LinearFilter,
	LinearMipmapLinearFilter,
	NearestFilter,
	Matrix3,
	Mesh,
	OrthographicCamera,
	RGBAFormat,
	Scene,
	ShaderMaterial,
	Vector2,
	Vector3,
	Vector4,
	WebGLRenderTarget,
	type WebGLRenderer
} from 'three';
import type { DrawnSky } from '#lib/scene/black-hole/background.ts';
import { BLUR_SIDE, GLOW_ORDER } from '#lib/scene/glow/composite.ts';
import { glslFloat } from '#lib/scene/dust/glsl.ts';
import { lensedGlow } from '#lib/scene/glow/lensed.ts';
import { LOOK_GLSL, LOOK_SOFTEN } from '#lib/scene/glow/look.ts';
import { cloudCorners, cloudSampler } from '#lib/scene/glow/cloud-maps.ts';
import { uploadLiteMaps, type LiteMaps } from './data';
import { detailNoise } from './noise';
import {
	BYTE_FLOOR,
	BYTE_SPAN,
	LITE_VERTEX,
	SLAB_HALF_PC,
	liteFragment,
	type LiteSteps
} from './shader';

type Vec3 = [number, number, number];

export interface LitePlan extends LiteSteps {
	/** The target is the canvas over this, on each side. */
	divisor: number;
}

export interface LiteTuning {
	/** A0 (mag) per pc of the dust model's unit density. */
	dustK: number;
	dustGain: number;
	youngGain: number;
	hiiGain: number;
	centreGain: number;
	oldGain: number;
	/** Strength of the clumps and filaments past the model's own detail. */
	detail: number;
	/** Share of the model's dust over the nest's. */
	modelDust: number;
	/** Share of the local volume's dust where it holds the point. */
	volumeDust: number;
	/** Where the disc's steps stop growing in proportion to distance (pc). */
	spacing: number;
	/** Share of the curve's bend (`look.ts`): 0 is the glow's `1 - e^-x`. */
	curve: number;
	/** The look's gain. */
	lift: number;
	/** The curve's bend at a share of 1: higher holds a brighter centre. */
	soften: number;
}

export const DEFAULT_TUNING: LiteTuning = {
	dustK: 1.0e-3,
	dustGain: 1,
	youngGain: 1,
	hiiGain: 1,
	centreGain: 1,
	oldGain: 1,
	detail: 0,
	modelDust: 1,
	volumeDust: 1,
	spacing: 100,
	curve: 0,
	lift: 1,
	soften: LOOK_SOFTEN
};

/** What a place outside asks of the march and the composite. */
export interface LiteOutside {
	/** Share of the Magellanic Clouds' light. */
	clouds: number;
	/** Share (0 to 1) of the point's law: the image holds `pointLight` in all. */
	weight: number;
	/** Variance (device px²) of the point's dot, which blurs the image by `weight`. */
	blurPx2: number;
}

export const INSIDE: LiteOutside = { clouds: 1, weight: 0, blurPx2: 0 };

/** A part of the screen: centre and half size in device coordinates (−1 to 1). */
export type ScreenBox = [number, number, number, number];
export const WHOLE_SCREEN: ScreenBox = [0, 0, 1, 1];

/** Least texels a side of the target of a box. */
export const LEAST_TEXELS = 64;
/** Blur (σ, target texels) up to which the composite takes the 3 × 3 kernel,
 *  and that a larger one takes in its level. */
export const SMALL_BLUR = 1.5;
/** Variance (device px²) of the composite's blur at least: half a pixel. */
const LEAST_BLUR_PX2 = 0.25;

/**
 * The box of the screen that holds `points` (nest pc), seen from `camera`
 * (nest pc) with `rayAxes` (view to nest) and `lens` (as `LITE_VERTEX`). The
 * whole screen when some points are behind the camera; null when all are, or
 * when the box is off the screen. With `clip` false the box may reach past the
 * screen's edges.
 */
export function screenBox(
	points: readonly Vec3[],
	camera: Vector3,
	rayAxes: Matrix3,
	lens: Vector4,
	clip: boolean
): ScreenBox | null {
	const e = rayAxes.elements;
	let x0 = Infinity;
	let y0 = Infinity;
	let x1 = -Infinity;
	let y1 = -Infinity;
	let behind = 0;
	for (const [px, py, pz] of points) {
		const dx = px - camera.x;
		const dy = py - camera.y;
		const dz = pz - camera.z;
		const depth = -(e[6] * dx + e[7] * dy + e[8] * dz);
		if (depth <= 1e-6 * Math.hypot(dx, dy, dz)) {
			behind++;
			continue;
		}
		const x = (e[0] * dx + e[1] * dy + e[2] * dz) / depth / lens.x - lens.z;
		const y = (e[3] * dx + e[4] * dy + e[5] * dz) / depth / lens.y - lens.w;
		x0 = Math.min(x0, x);
		x1 = Math.max(x1, x);
		y0 = Math.min(y0, y);
		y1 = Math.max(y1, y);
	}
	if (behind === points.length) return null;
	if (behind > 0) return WHOLE_SCREEN;
	if (x1 <= -1 || x0 >= 1 || y1 <= -1 || y0 >= 1) return null;
	if (clip) {
		x0 = Math.max(x0, -1);
		y0 = Math.max(y0, -1);
		x1 = Math.min(x1, 1);
		y1 = Math.min(y1, 1);
	}
	if (x1 <= x0 || y1 <= y0) return null;
	return [(x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2];
}

const isPowerOfTwo = (n: number) => (n & (n - 1)) === 0;

/** Texels of a target side for a box side of `boxPx` device px, of a screen
 *  side that takes `wholeTexels`: a power of two, at least LEAST_TEXELS, at
 *  most the whole screen's. The `current` side stays while the new one is
 *  from half of it to all of it, so a box at the edge of a size does not
 *  change its target in each frame. */
export function boxTexels(
	boxPx: number,
	divisor: number,
	wholeTexels: number,
	current = 0
): number {
	const wanted = Math.max(boxPx / divisor, LEAST_TEXELS);
	const texels = Math.min(2 ** Math.ceil(Math.log2(wanted)), wholeTexels);
	const keep = texels <= current && 2 * texels >= current && current <= wholeTexels;
	return keep ? current : texels;
}

/** Texels a side of the target that sums the march's: the march's texels
 *  are summed in blocks, then these in one. */
const SUM_TEXELS = 32;

/** Light in a byte as a shared exponent (RGBE), for the sums: a byte target
 *  holds no floats. */
const RGBE_GLSL = /* glsl */ `
vec4 toRgbe(vec3 v) {
	float m = max(max(v.r, v.g), v.b);
	if (m < 1e-30) return vec4(0.0);
	float e = ceil(log2(m));
	return vec4(v / exp2(e), (e + 128.0) / 255.0);
}
vec3 fromRgbe(vec4 c) {
	return c.rgb * exp2(floor(c.a * 255.0 + 0.5) - 128.0);
}
`;

/** Each block of `uBlock` texels of the source's level `uLevel`, by mode.
 *  0: the march's target into sums of its light less the Clouds' share (its
 *  alpha). 1: sums into their sum. 2: a byte target's level into its next,
 *  the mean of the light, not of its log. */
const SUM_FRAGMENT = /* glsl */ `
precision highp float;
uniform sampler2D uSource;
uniform float uMode;
uniform float uLevel;
uniform float uByteTarget;
uniform vec2 uBlock;
uniform vec2 uSize;
const float BYTE_FLOOR = ${BYTE_FLOOR};
const float BYTE_SPAN = ${BYTE_SPAN.toFixed(4)};
${RGBE_GLSL}

void main() {
	ivec2 start = ivec2(gl_FragCoord.xy) * ivec2(uBlock);
	ivec2 end = min(start + ivec2(uBlock), ivec2(uSize));
	int level = int(uLevel);
	vec3 sum = vec3(0.0);
	for (int y = start.y; y < end.y; y++) {
		for (int x = start.x; x < end.x; x++) {
			vec4 c = texelFetch(uSource, ivec2(x, y), level);
			if (uMode > 0.5 && uMode < 1.5) sum += fromRgbe(c);
			else {
				vec3 light = uByteTarget > 0.5 ? BYTE_FLOOR * (exp2(c.rgb * BYTE_SPAN) - 1.0) : c.rgb;
				sum += uMode > 1.5 ? light : light * (1.0 - c.a);
			}
		}
	}
	if (uMode > 1.5) {
		vec2 n = max(vec2(end - start), vec2(1.0));
		gl_FragColor = vec4(log2(1.0 + sum / (n.x * n.y) / BYTE_FLOOR) / BYTE_SPAN, 1.0);
	} else gl_FragColor = toRgbe(sum);
}
`;

/** The composite's kernel: its mip level (−1 for the 3 × 3 at the target's
 *  own; between levels, the two blend) and 1 / (2σ²) in that level's texels,
 *  for a blur of σ texels. The level holds σ at SMALL_BLUR texels: on fewer,
 *  the bilinear taps of the coarse texels draw a cross. With no mips the
 *  7 × 7 reads the target's own level. */
export function kernelFor(sigmaTexels: number, mips: boolean): [number, number] {
	if (sigmaTexels <= SMALL_BLUR) return [-1, 0.5];
	return [mips ? Math.log2(sigmaTexels / SMALL_BLUR) : 0, 0.5 / (SMALL_BLUR * SMALL_BLUR)];
}

const COMPOSITE_FRAGMENT = /* glsl */ `
precision highp float;
uniform sampler2D uMap;
uniform float uExposure;
uniform float uShare;
uniform float uByteTarget;
// Mip level and 1 / (2σ²) of the blur in that level's texels; level −1: the 3 × 3.
uniform vec2 uKernel;
// Step (uv) between the taps of the 7 × 7: the same device px on both axes,
// as a box's texels need not be square.
uniform vec2 uStep;
// Share of the point's law, and the light (device px², of 1) it gives the whole image.
uniform float uWeight;
uniform vec3 uPointLight;
// The sum of the target's light without the Clouds (RGBE), and device px² of a texel.
uniform sampler2D uTotal;
uniform float uTexelArea;
// Sides (left, bottom, right, top) where the image ends: 1, or 0 where the
// screen's edge cut the box.
uniform vec4 uEnds;
const float BYTE_FLOOR = ${BYTE_FLOOR};
const float BYTE_SPAN = ${BYTE_SPAN.toFixed(4)};
const float BLUR_SIDE = ${glslFloat(BLUR_SIDE)};
varying highp vec2 vUv;
${LOOK_GLSL}
${RGBE_GLSL}

vec3 byteLight(ivec2 i, ivec2 last, int level) {
	vec3 c = texelFetch(uMap, clamp(i, ivec2(0), last), level).rgb;
	return BYTE_FLOOR * (exp2(c * BYTE_SPAN) - 1.0);
}

// Bytes hold the light's log: decode the four texels, then blend them.
vec3 byteLevel(vec2 uv, int level) {
	ivec2 last = textureSize(uMap, level) - 1;
	vec2 p = uv * vec2(last + 1) - 0.5;
	ivec2 i = ivec2(floor(p));
	vec2 f = p - floor(p);
	vec3 a = byteLight(i, last, level);
	vec3 b = byteLight(i + ivec2(1, 0), last, level);
	vec3 c = byteLight(i + ivec2(0, 1), last, level);
	vec3 d = byteLight(i + ivec2(1, 1), last, level);
	return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

vec3 lightAt(vec2 uv, float lod) {
	// Past an end of the image, the clamped edge would smear.
	bool past = (uv.x < 0.0 && uEnds.x > 0.5) || (uv.y < 0.0 && uEnds.y > 0.5) ||
		(uv.x > 1.0 && uEnds.z > 0.5) || (uv.y > 1.0 && uEnds.w > 0.5);
	if (past) return vec3(0.0);
	if (uByteTarget < 0.5) return textureLod(uMap, uv, lod).rgb;
	int level = int(floor(lod));
	vec3 low = byteLevel(uv, level);
	return lod > float(level) ? mix(low, byteLevel(uv, level + 1), lod - float(level)) : low;
}

void main() {
	vec3 sum = vec3(0.0);
	float w = 0.0;
	if (uKernel.x < 0.0) {
		vec2 texel = 1.0 / vec2(textureSize(uMap, 0));
		for (int j = -1; j <= 1; j++) {
			for (int i = -1; i <= 1; i++) {
				float k = (i == 0 ? 1.0 : BLUR_SIDE) * (j == 0 ? 1.0 : BLUR_SIDE);
				sum += k * lightAt(vUv + vec2(i, j) * texel, 0.0);
				w += k;
			}
		}
	} else {
		for (int j = -3; j <= 3; j++) {
			for (int i = -3; i <= 3; i++) {
				float k = exp(-uKernel.y * float(i * i + j * j));
				sum += k * lightAt(vUv + vec2(i, j) * uStep, uKernel.x);
				w += k;
			}
		}
	}
	vec3 m = sum / w;
	vec3 shown = lookShown(max(m * uExposure, 0.0));
	if (uWeight > 0.0) {
		vec3 total = fromRgbe(texelFetch(uTotal, ivec2(0), 0)) * uTexelArea;
		vec3 pointed = m * uPointLight / max(total, vec3(1e-30));
		shown = mix(shown, pointed, uWeight);
	}
	gl_FragColor = vec4(shown * uShare, 1.0);
	// No-ops in the scene, which tone maps in its output pass; the debug page
	// draws to the screen and turns them on.
	#include <tonemapping_fragment>
	#include <colorspace_fragment>
}
`;

/** The composite draws `uQuad` (centre, half size); the target holds `uBox`. */
const COMPOSITE_VERTEX = /* glsl */ `
uniform highp vec4 uQuad;
uniform highp vec4 uBox;
varying highp vec2 vUv;
void main() {
	vec2 screen = uQuad.xy + position.xy * uQuad.zw;
	gl_Position = vec4(screen, 0.0, 1.0);
	vUv = (screen - uBox.xy) / uBox.zw * 0.5 + 0.5;
}
`;

function quad(): BufferGeometry {
	const g = new BufferGeometry();
	g.setAttribute(
		'position',
		new BufferAttribute(
			new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, -1, 0, 1, 1, 0, -1, 1, 0]),
			3
		)
	);
	return g;
}

const SUM_VERTEX = /* glsl */ `
void main() {
	gl_Position = vec4(position.xy, 0.0, 1.0);
}
`;

function triangle(): BufferGeometry {
	const g = new BufferGeometry();
	g.setAttribute(
		'position',
		new BufferAttribute(new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0]), 3)
	);
	return g;
}

/** Reach (pc) of the SMC's debris from its centre: 4 σ of the deeper axis. */
const SMC_REACH_SIGMAS = 4;

/** The corners of a box of half size `half` about `centre`. */
function corners(centre: Vec3, half: Vec3): Vec3[] {
	const out: Vec3[] = [];
	for (let k = 0; k < 8; k++) {
		out.push([
			centre[0] + (k & 1 ? half[0] : -half[0]),
			centre[1] + (k & 2 ? half[1] : -half[1]),
			centre[2] + (k & 4 ? half[2] : -half[2])
		]);
	}
	return out;
}

export class LiteGalaxy {
	readonly rayAxes = new Matrix3();
	readonly lens = new Vector4(1, 1, 0, 0);
	readonly camera = new Vector3();
	readonly composite: Mesh<BufferGeometry, ShaderMaterial>;
	private readonly march: ShaderMaterial;
	private readonly marchScene = new Scene();
	private readonly marchCamera = new OrthographicCamera();
	private target: WebGLRenderTarget | null = null;
	private key = '';
	/** The sums of the target's light, and their sum: one texel. */
	private readonly sum: ShaderMaterial;
	private readonly sumScene = new Scene();
	private sums: WebGLRenderTarget | null = null;
	private total: WebGLRenderTarget | null = null;
	/** `total` holds the target's last march. */
	private summed = false;
	/** Mip levels of the target past its own, and for bytes the target that
	 *  makes them; `mipped` once they hold its last march. */
	private levels = 0;
	private half: WebGLRenderTarget | null = null;
	private mipped = false;
	/** The GPU cannot draw into half floats: the march writes bytes. */
	private readonly byteTarget: boolean;
	private readonly noise = detailNoise();
	/** Corners of the boxes about the disc, and about the Clouds. */
	private readonly disc: Vec3[];
	private readonly clouds: Vec3[];
	/** The part of the screen the target holds; null for none. */
	private box: ScreenBox | null = WHOLE_SCREEN;
	tuning: LiteTuning = { ...DEFAULT_TUNING };
	constructor(
		private readonly renderer: WebGLRenderer,
		private readonly maps: LiteMaps,
		private plan: LitePlan,
		forceBytes = false
	) {
		const ext = renderer.extensions;
		this.byteTarget =
			forceBytes || (!ext.has('EXT_color_buffer_half_float') && !ext.has('EXT_color_buffer_float'));
		const { meta } = maps;
		const { lmc, smc } = meta.clouds;
		this.disc = corners(
			[meta.shape.r0_pc, 0, -meta.shape.z0_pc],
			[meta.half_pc, meta.half_pc, SLAB_HALF_PC]
		);
		const smcReach = SMC_REACH_SIGMAS * Math.max(smc.sigma_pc, smc.depth_pc);
		const maps3 = maps.clouds;
		this.clouds = maps3
			? maps3.clouds.flatMap(cloudCorners)
			: [
					...corners(lmc.centre_pc, [lmc.reach_pc, lmc.reach_pc, lmc.reach_pc]),
					...corners(smc.centre_pc, [smcReach, smcReach, smcReach])
				];
		uploadLiteMaps(renderer, maps);
		const cloudMaps = maps3?.textures?.external ?? [];
		this.march = new ShaderMaterial({
			uniforms: {
				uA: { value: maps.a },
				uB: { value: maps.b },
				uC: { value: maps.c },
				uLocal: { value: maps.local },
				uVolume: { value: maps.volume.texture },
				uModelDust: { value: 1 },
				uVolumeDust: { value: 1 },
				uThinLut: { value: maps.thinLut },
				uCam: { value: this.camera },
				uRayAxes: { value: this.rayAxes },
				uLens: { value: this.lens },
				uBox: { value: new Vector4(...WHOLE_SCREEN) },
				uClouds: { value: 1 },
				uDustK: { value: 0 },
				uDustGain: { value: 1 },
				uYoungGain: { value: 1 },
				uPixelAngle: { value: 0.001 },
				uHiiGain: { value: 1 },
				uCentreGain: { value: 1 },
				uOldGain: { value: 1 },
				uDetail: { value: 0 },
				uNoise: { value: this.noise },
				uNear: { value: 0 },
				uSpacing: { value: 100 },
				...Object.fromEntries(cloudMaps.map((value, k) => [cloudSampler(k), { value }]))
			},
			vertexShader: LITE_VERTEX,
			fragmentShader: liteFragment(maps, plan, this.byteTarget),
			depthTest: false,
			depthWrite: false
		});
		const marched = new Mesh(triangle(), this.march);
		marched.frustumCulled = false;
		this.marchScene.add(marched);
		this.sum = new ShaderMaterial({
			uniforms: {
				uSource: { value: null },
				uMode: { value: 0 },
				uLevel: { value: 0 },
				uByteTarget: { value: this.byteTarget ? 1 : 0 },
				uBlock: { value: new Vector2() },
				uSize: { value: new Vector2() }
			},
			vertexShader: SUM_VERTEX,
			fragmentShader: SUM_FRAGMENT,
			depthTest: false,
			depthWrite: false
		});
		const summed = new Mesh(triangle(), this.sum);
		summed.frustumCulled = false;
		this.sumScene.add(summed);
		this.composite = new Mesh(
			quad(),
			new ShaderMaterial({
				uniforms: {
					uMap: { value: null },
					uQuad: { value: new Vector4(...WHOLE_SCREEN) },
					uBox: { value: new Vector4(...WHOLE_SCREEN) },
					uKernel: { value: new Vector2(-1, 0.5) },
					uStep: { value: new Vector2() },
					uWeight: { value: 0 },
					uPointLight: { value: new Vector3() },
					uTotal: { value: null },
					uTexelArea: { value: 1 },
					uEnds: { value: new Vector4(1, 1, 1, 1) },
					uExposure: { value: 1 },
					uShare: { value: 1 },
					uCurve: { value: 0 },
					uLift: { value: 1 },
					uSoften: { value: LOOK_SOFTEN },
					uByteTarget: { value: this.byteTarget ? 1 : 0 }
				},
				vertexShader: COMPOSITE_VERTEX,
				fragmentShader: COMPOSITE_FRAGMENT,
				depthTest: false,
				depthWrite: false,
				toneMapped: false,
				blending: CustomBlending,
				blendEquation: AddEquation,
				blendSrc: OneMinusDstColorFactor,
				blendDst: OneFactor
			})
		);
		this.composite.frustumCulled = false;
		// The material is opaque, so it sorts with the opaque objects, and the
		// bodies drawn after it hide the Galaxy.
		this.composite.renderOrder = GLOW_ORDER.lite;
	}

	/** The next update marches even if nothing changed. */
	invalidate(): void {
		this.key = '';
	}

	setPlan(plan: LitePlan): void {
		if (
			plan.disc !== this.plan.disc ||
			plan.bulge !== this.plan.bulge ||
			plan.volume !== this.plan.volume
		) {
			this.march.fragmentShader = liteFragment(this.maps, plan, this.byteTarget);
			this.march.needsUpdate = true;
		}
		this.plan = plan;
		this.key = '';
	}

	/** A target of `w` × `h` texels; mipmapped where both are powers of two.
	 *  A byte target's mips are its own (`mipBytes`): the GPU's would average
	 *  the light's log. */
	private targetOf(w: number, h: number): WebGLRenderTarget {
		const mips = isPowerOfTwo(w) && isPowerOfTwo(h);
		const t = this.target;
		if (t && t.width === w && t.height === h) return t;
		t?.dispose();
		this.target = new WebGLRenderTarget(w, h, {
			type: this.byteTarget ? UnsignedByteType : HalfFloatType,
			format: RGBAFormat,
			minFilter: mips ? LinearMipmapLinearFilter : LinearFilter,
			magFilter: LinearFilter,
			generateMipmaps: mips,
			depthBuffer: false
		});
		if (this.byteTarget && mips) {
			// The storage holds the levels; three must not fill them.
			this.renderer.initRenderTarget(this.target);
			this.target.texture.generateMipmaps = false;
		}
		this.levels = mips ? Math.log2(Math.min(w, h)) : 0;
		this.composite.material.uniforms.uMap.value = this.target.texture;
		this.key = '';
		return this.target;
	}

	/** March into the target if the pose, the size, the box or a setting
	 *  changed, and place the composite. `near` (pc) is where the rays start. */
	update(widthPx: number, heightPx: number, near: number, outside: LiteOutside = INSIDE): void {
		const points = outside.clouds > 0 ? [...this.disc, ...this.clouds] : this.disc;
		// Under the point's law the whole Galaxy is in the target, so its sum is the total.
		const clip = outside.weight <= 0;
		const box = screenBox(points, this.camera, this.rayAxes, this.lens, clip);
		this.box = box;
		if (!box) return;
		const { divisor } = this.plan;
		const boxW = box[2] * widthPx;
		const boxH = box[3] * heightPx;
		const wholeW = Math.max(1, Math.round(widthPx / divisor));
		const wholeH = Math.max(1, Math.round(heightPx / divisor));
		const w = boxTexels(boxW, divisor, wholeW, this.target?.width);
		const h = boxTexels(boxH, divisor, wholeH, this.target?.height);
		const target = this.targetOf(w, h);
		const c = this.composite.material.uniforms;
		const sigmaPx = Math.sqrt(LEAST_BLUR_PX2 + outside.weight * outside.blurPx2);
		const kernel = kernelFor(sigmaPx * Math.max(w / boxW, h / boxH), this.levels > 0);
		kernel[0] = Math.min(kernel[0], this.levels);
		(c.uKernel.value as Vector2).set(...kernel);
		const stepPx = sigmaPx / SMALL_BLUR;
		(c.uStep.value as Vector2).set(stepPx / boxW, stepPx / boxH);
		const margin = 3 * sigmaPx + 1;
		(c.uBox.value as Vector4).set(...box);
		// A side at the screen's edge was cut there: the image goes on past it.
		const cut = clip || box === WHOLE_SCREEN;
		const end = (edge: number) => (cut && Math.abs(edge) >= 1 - 1e-6 ? 0 : 1);
		(c.uEnds.value as Vector4).set(
			end(box[0] - box[2]),
			end(box[1] - box[3]),
			end(box[0] + box[2]),
			end(box[1] + box[3])
		);
		(c.uQuad.value as Vector4).set(
			box[0],
			box[1],
			box[2] + (2 * margin) / widthPx,
			box[3] + (2 * margin) / heightPx
		);
		c.uTexelArea.value = (boxW * boxH) / (w * h);
		const t = this.tuning;
		const key = [
			...this.camera.toArray(),
			...this.rayAxes.elements,
			...this.lens.toArray(),
			...box,
			near,
			outside.clouds,
			t.dustK,
			t.dustGain,
			t.youngGain,
			t.hiiGain,
			t.centreGain,
			t.oldGain,
			t.detail,
			t.modelDust,
			t.volumeDust,
			t.spacing,
			w,
			h
		].join();
		if (key !== this.key) {
			this.key = key;
			this.marchInto(target, box, near, outside.clouds);
		}
		if (!clip && !this.summed) this.sumInto(target);
		if (this.byteTarget && kernel[0] > 0 && !this.mipped) this.mipBytes(target);
	}

	private marchInto(target: WebGLRenderTarget, box: ScreenBox, near: number, clouds: number): void {
		const t = this.tuning;
		const u = this.march.uniforms;
		u.uDustK.value = t.dustK;
		u.uDustGain.value = t.dustGain;
		u.uYoungGain.value = t.youngGain;
		u.uHiiGain.value = t.hiiGain;
		u.uCentreGain.value = t.centreGain;
		u.uOldGain.value = t.oldGain;
		u.uDetail.value = t.detail;
		u.uModelDust.value = t.modelDust;
		u.uVolumeDust.value = t.volumeDust;
		u.uSpacing.value = t.spacing;
		u.uNear.value = near;
		u.uClouds.value = clouds;
		(u.uBox.value as Vector4).set(...box);
		u.uPixelAngle.value = (2 * this.lens.y * box[3]) / target.height;
		const before = this.renderer.getRenderTarget();
		this.renderer.setRenderTarget(target);
		this.renderer.render(this.marchScene, this.marchCamera);
		this.renderer.setRenderTarget(before);
		this.summed = false;
		this.mipped = false;
	}

	/** Sum the target's light without the Clouds into `total`: blocks into
	 *  `sums`, then those. Each sum decodes its texels before it adds them. */
	private sumInto(source: WebGLRenderTarget): void {
		const texels = (w: number, h: number) =>
			new WebGLRenderTarget(w, h, {
				type: UnsignedByteType,
				format: RGBAFormat,
				minFilter: NearestFilter,
				magFilter: NearestFilter,
				generateMipmaps: false,
				depthBuffer: false
			});
		const sums = (this.sums ??= texels(SUM_TEXELS, SUM_TEXELS));
		const total = (this.total ??= texels(1, 1));
		this.composite.material.uniforms.uTotal.value = total.texture;
		const u = this.sum.uniforms;
		const before = this.renderer.getRenderTarget();
		for (const [from, into, block] of [
			[source, sums, SUM_TEXELS],
			[sums, total, 1]
		] as const) {
			u.uSource.value = from.texture;
			u.uMode.value = from === source ? 0 : 1;
			u.uLevel.value = 0;
			(u.uSize.value as Vector2).set(from.width, from.height);
			(u.uBlock.value as Vector2).set(
				Math.ceil(from.width / block),
				Math.ceil(from.height / block)
			);
			this.renderer.setRenderTarget(into);
			this.renderer.render(this.sumScene, this.marchCamera);
		}
		this.renderer.setRenderTarget(before);
		this.summed = true;
	}

	/** Fill the byte target's mips: each level in `half`, then copied in. */
	private mipBytes(target: WebGLRenderTarget): void {
		const w = target.width >> 1;
		const h = target.height >> 1;
		if (this.half?.width !== w || this.half.height !== h) {
			this.half?.dispose();
			this.half = new WebGLRenderTarget(w, h, {
				type: UnsignedByteType,
				format: RGBAFormat,
				minFilter: NearestFilter,
				magFilter: NearestFilter,
				generateMipmaps: false,
				depthBuffer: false
			});
		}
		const half = this.half;
		const u = this.sum.uniforms;
		u.uSource.value = target.texture;
		u.uMode.value = 2;
		(u.uBlock.value as Vector2).set(2, 2);
		const before = this.renderer.getRenderTarget();
		for (let level = 1; level <= this.levels; level++) {
			u.uLevel.value = level - 1;
			(u.uSize.value as Vector2).set(target.width >> (level - 1), target.height >> (level - 1));
			half.viewport.set(0, 0, target.width >> level, target.height >> level);
			this.renderer.setRenderTarget(half);
			this.renderer.render(this.sumScene, this.marchCamera);
			this.renderer.copyFramebufferToTexture(target.texture, null, level);
		}
		half.viewport.set(0, 0, w, h);
		this.renderer.setRenderTarget(before);
		this.mipped = true;
	}

	/** The march's surface brightness at the screen's centre (flux of M = 0
	 *  at 10 pc per sr), for the debug page; null where the box leaves it out. */
	centre(): [number, number, number] | null {
		const { target: t, box } = this;
		if (!t || !box) return null;
		const u = (-box[0] / box[2]) * 0.5 + 0.5;
		const v = (-box[1] / box[3]) * 0.5 + 0.5;
		if (u < 0 || u >= 1 || v < 0 || v >= 1) return null;
		const x = Math.floor(u * t.width);
		const y = Math.floor(v * t.height);
		if (this.byteTarget) {
			const px = new Uint8Array(4);
			this.renderer.readRenderTargetPixels(t, x, y, 1, 1, px);
			const light = (v: number) => BYTE_FLOOR * (2 ** ((v / 255) * BYTE_SPAN) - 1);
			return [light(px[0]), light(px[1]), light(px[2])];
		}
		const px = new Uint16Array(4);
		this.renderer.readRenderTargetPixels(t, x, y, 1, 1, px);
		const half = (h: number) => {
			const e = (h >> 10) & 31;
			const m = h & 1023;
			return (
				(e === 0 ? (m / 1024) * 2 ** -14 : (1 + m / 1024) * 2 ** (e - 15)) * (h >> 15 ? -1 : 1)
			);
		};
		return [half(px[0]), half(px[1]), half(px[2])];
	}

	/** Draw `share` of the image at `exposure`, and under the point's law
	 *  (`LiteOutside.weight`) the light `pointLight` (device px², of 1). With
	 *  `adds`, its light adds to what is drawn under it; else it screens. */
	show(
		exposure: number,
		share: number,
		adds = false,
		weight = 0,
		pointLight: Vec3 = [0, 0, 0]
	): void {
		const material = this.composite.material;
		material.blendSrc = adds ? OneFactor : OneMinusDstColorFactor;
		const u = material.uniforms;
		u.uExposure.value = exposure;
		u.uShare.value = share;
		u.uWeight.value = weight;
		(u.uPointLight.value as Vector3).set(...pointLight);
		u.uCurve.value = this.tuning.curve;
		u.uLift.value = this.tuning.lift;
		u.uSoften.value = this.tuning.soften;
		this.composite.visible = share > 0 && this.box !== null;
	}

	/** What the composite shows, behind a black hole (`glow/lensed.ts`). It
	 *  has no light from the directions out of view. */
	lensed(): DrawnSky {
		return lensedGlow(
			{ ...this.composite.material.uniforms, uLens: { value: this.lens } },
			null,
			this.byteTarget ? { floor: BYTE_FLOOR, span: BYTE_SPAN } : null
		);
	}

	dispose(): void {
		this.target?.dispose();
		this.sums?.dispose();
		this.total?.dispose();
		this.half?.dispose();
		this.sum.dispose();
		(this.sumScene.children[0] as Mesh).geometry.dispose();
		this.noise.dispose();
		this.march.dispose();
		this.composite.material.dispose();
		this.composite.geometry.dispose();
		(this.marchScene.children[0] as Mesh).geometry.dispose();
	}
}
