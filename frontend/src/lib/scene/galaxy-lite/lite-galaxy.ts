/**
 * The light Galaxy: the model's face-on maps marched per pixel from the camera
 * into a target at a part of the screen's resolution, then scaled up onto the
 * screen. It needs WebGL2 and 2D textures only, a few MB in all.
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
	Matrix3,
	Mesh,
	OrthographicCamera,
	RGBAFormat,
	Scene,
	ShaderMaterial,
	Vector3,
	Vector4,
	WebGLRenderTarget,
	type WebGLRenderer
} from 'three';
import { BLOOM_THRESHOLD } from '$lib/scene/lighting';
import { uploadLiteMaps, type LiteMaps } from './data';
import { detailNoise } from './noise';
import { BYTE_FLOOR, BYTE_SPAN, LITE_VERTEX, liteFragment, type LiteSteps } from './shader';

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
	/** Share of the photo look: 0 is the volume glow's `1 - e^-x`, 1 an asinh
	 *  stretch that keeps colour, balanced on the disc at the Sun. */
	curve: number;
	/** The asinh curve's softening: higher holds a brighter core. */
	soften: number;
	saturation: number;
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
	soften: 8,
	saturation: 1
};

/** Exposure of the photo look over the plain one. It writes display values,
 *  which the scene's output turns back to linear light, so its faint end is
 *  darker; this brings the band to the plain look's. */
export const PHOTO_CALIBRATION = 10;

const COMPOSITE_FRAGMENT = /* glsl */ `
precision highp float;
uniform sampler2D uMap;
uniform float uExposure;
uniform float uShare;
uniform float uCurve;
uniform float uSoften;
uniform float uSaturation;
uniform vec3 uWhite;
// The scene's output applies ACES and then sRGB to what this writes, so a
// curve made for the display goes through both inverses first.
uniform float uInverseOutput;
uniform float uByteTarget;
const float BYTE_FLOOR = ${BYTE_FLOOR};
const float BYTE_SPAN = ${BYTE_SPAN.toFixed(4)};
const float PHOTO_CALIBRATION = ${PHOTO_CALIBRATION.toFixed(1)};
// The glow stays under the bloom's threshold: only the Sun blooms. A white
// reaches it at this display value; capping there, before the inverse, keeps
// the hue, and the luma cap after it catches saturated colours.
const float DISPLAY_CAP = 0.88;
const float LUMA_CAP = ${BLOOM_THRESHOLD.toFixed(3)};
const vec3 LUMA = vec3(0.2126, 0.7152, 0.0722);
varying highp vec2 vUv;

vec3 srgbToLinear(vec3 c) {
	return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
}

// The inverse of three's ACESFilmicToneMapping, so display values come out
// of the scene's output as they are.
vec3 inverseAces(vec3 d) {
	const mat3 OUT_INV = mat3(
		vec3(0.643038, 0.059269, 0.005962),
		vec3(0.311187, 0.931436, 0.063929),
		vec3(0.045775, 0.009295, 0.930118)
	);
	const mat3 IN_INV = mat3(
		vec3(1.764741, -0.147028, -0.036337),
		vec3(-0.675778, 1.160252, -0.162436),
		vec3(-0.088963, -0.013224, 1.198773)
	);
	vec3 y = clamp(OUT_INV * d, 0.0, 0.8);
	vec3 a = 1.0 - 0.983729 * y;
	vec3 b = 0.0245786 - 0.4329510 * y;
	vec3 c = -(0.000090537 + 0.238081 * y);
	vec3 v = (-b + sqrt(max(b * b - 4.0 * a * c, 0.0))) / (2.0 * a);
	return max(IN_INV * v, 0.0) * 0.6;
}

vec3 saturated(vec3 c) {
	c = max(mix(vec3(dot(c, LUMA)), c, uSaturation), 0.0);
	return c / max(1.0, max(c.r, max(c.g, c.b)));
}

// Lupton et al. 2004: one stretch for all channels, by their mean.
vec3 photo(vec3 g) {
	g *= PHOTO_CALIBRATION / uWhite;
	float i = (g.r + g.g + g.b) / 3.0 + 1e-9;
	vec3 c = g * asinh(uSoften * i) / (uSoften * i);
	c = saturated(c / max(1.0, max(c.r, max(c.g, c.b))));
	if (uInverseOutput < 0.5) return c;
	c = inverseAces(srgbToLinear(c * min(1.0, DISPLAY_CAP / max(c.r, max(c.g, c.b)))));
	return c * min(1.0, LUMA_CAP / max(dot(c, LUMA), 1e-9));
}

void main() {
	vec2 texel = 1.0 / vec2(textureSize(uMap, 0));
	vec3 sum = vec3(0.0);
	float w = 0.0;
	for (int j = -1; j <= 1; j++) {
		for (int i = -1; i <= 1; i++) {
			float k = exp(-0.5 * float(i * i + j * j));
			sum += k * texture(uMap, vUv + vec2(i, j) * texel).rgb;
			w += k;
		}
	}
	vec3 m = sum / w;
	if (uByteTarget > 0.5) m = BYTE_FLOOR * (exp2(m * BYTE_SPAN) - 1.0);
	vec3 g = max(m * uExposure, 0.0);
	vec3 plain = uCurve < 1.0 ? saturated(1.0 - exp(-g)) : vec3(0.0);
	vec3 c = uCurve > 0.0 ? mix(plain, photo(g), uCurve) : plain;
	gl_FragColor = vec4(c * uShare, 1.0);
	// No-ops in the scene, which tone maps in its output pass; the debug page
	// draws to the screen and turns them on.
	#include <tonemapping_fragment>
	#include <colorspace_fragment>
}
`;

const COMPOSITE_VERTEX = /* glsl */ `
varying highp vec2 vUv;
void main() {
	gl_Position = vec4(position.xy, 0.0, 1.0);
	vUv = position.xy * 0.5 + 0.5;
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

/** The thin disc's colour at the Sun's radius, as the white of the photo
 *  look's balance, with its mean 1 so the balance keeps brightness. */
function whiteOf(maps: LiteMaps): Vector3 {
	const lut = maps.meta.thin_colour_lut;
	const at = (maps.meta.shape.r0_pc / maps.meta.half_pc) * (lut.length - 1);
	const c = lut[Math.round(at)];
	const mean = (c[0] + c[1] + c[2]) / 3;
	return new Vector3(c[0] / mean, c[1] / mean, c[2] / mean);
}

/** Before every opaque object, as the skybox: the material is opaque, so it
 *  sorts with them, and the bodies drawn after it hide the Galaxy. */
const RENDER_ORDER = -1e6;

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
	/** The GPU cannot draw into half floats: the march writes bytes. */
	private readonly byteTarget: boolean;
	private readonly noise = detailNoise();
	tuning: LiteTuning = { ...DEFAULT_TUNING };
	/** The scene's output tone maps and encodes what the composite writes. */
	set inverseOutput(on: boolean) {
		this.composite.material.uniforms.uInverseOutput.value = on ? 1 : 0;
	}

	constructor(
		private readonly renderer: WebGLRenderer,
		private readonly maps: LiteMaps,
		private plan: LitePlan,
		forceBytes = false
	) {
		const ext = renderer.extensions;
		this.byteTarget =
			forceBytes || (!ext.has('EXT_color_buffer_half_float') && !ext.has('EXT_color_buffer_float'));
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
				uSpacing: { value: 100 }
			},
			vertexShader: LITE_VERTEX,
			fragmentShader: liteFragment(maps, plan, this.byteTarget),
			depthTest: false,
			depthWrite: false
		});
		uploadLiteMaps(renderer, maps);
		const quad = new Mesh(triangle(), this.march);
		quad.frustumCulled = false;
		this.marchScene.add(quad);
		this.composite = new Mesh(
			triangle(),
			new ShaderMaterial({
				uniforms: {
					uMap: { value: null },
					uExposure: { value: 1 },
					uShare: { value: 1 },
					uCurve: { value: 0 },
					uSoften: { value: 8 },
					uSaturation: { value: 1 },
					uWhite: { value: whiteOf(maps) },
					uInverseOutput: { value: 0 },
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
		this.composite.renderOrder = RENDER_ORDER;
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

	/** March into the target if the pose, the size or a setting changed.
	 *  `near` (pc) is where the rays start. */
	update(widthPx: number, heightPx: number, near: number): void {
		const w = Math.max(1, Math.round(widthPx / this.plan.divisor));
		const h = Math.max(1, Math.round(heightPx / this.plan.divisor));
		if (!this.target || this.target.width !== w || this.target.height !== h) {
			this.target?.dispose();
			this.target = new WebGLRenderTarget(w, h, {
				type: this.byteTarget ? UnsignedByteType : HalfFloatType,
				format: RGBAFormat,
				minFilter: LinearFilter,
				magFilter: LinearFilter,
				depthBuffer: false
			});
			this.composite.material.uniforms.uMap.value = this.target.texture;
			this.key = '';
		}
		const t = this.tuning;
		const key = [
			...this.camera.toArray(),
			...this.rayAxes.elements,
			...this.lens.toArray(),
			near,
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
		if (key === this.key) return;
		this.key = key;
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
		u.uPixelAngle.value = (2 * this.lens.y) / h;
		const before = this.renderer.getRenderTarget();
		this.renderer.setRenderTarget(this.target);
		this.renderer.render(this.marchScene, this.marchCamera);
		this.renderer.setRenderTarget(before);
	}

	/** The march's surface brightness at the target's centre (flux of M = 0
	 *  at 10 pc per sr), for the debug page. */
	centre(): [number, number, number] | null {
		const t = this.target;
		if (!t) return null;
		const x = t.width >> 1;
		const y = t.height >> 1;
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

	show(exposure: number, share: number): void {
		const u = this.composite.material.uniforms;
		u.uExposure.value = exposure;
		u.uShare.value = share;
		u.uCurve.value = this.tuning.curve;
		u.uSoften.value = this.tuning.soften;
		u.uSaturation.value = this.tuning.saturation;
		this.composite.visible = share > 0;
	}

	dispose(): void {
		this.target?.dispose();
		this.noise.dispose();
		this.march.dispose();
		this.composite.material.dispose();
		this.composite.geometry.dispose();
		(this.marchScene.children[0] as Mesh).geometry.dispose();
	}
}
