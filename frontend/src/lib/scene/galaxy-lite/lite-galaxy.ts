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
import type { DrawnSky } from '#lib/scene/black-hole/background.ts';
import { BLUR_SIDE, GLOW_ORDER } from '#lib/scene/glow/composite.ts';
import { glslFloat } from '#lib/scene/dust/glsl.ts';
import { lensedGlow } from '#lib/scene/glow/lensed.ts';
import { LOOK_GLSL, LOOK_SOFTEN } from '#lib/scene/glow/look.ts';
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

const COMPOSITE_FRAGMENT = /* glsl */ `
precision highp float;
uniform sampler2D uMap;
uniform float uExposure;
uniform float uShare;
uniform float uByteTarget;
const float BYTE_FLOOR = ${BYTE_FLOOR};
const float BYTE_SPAN = ${BYTE_SPAN.toFixed(4)};
const float BLUR_SIDE = ${glslFloat(BLUR_SIDE)};
varying highp vec2 vUv;
${LOOK_GLSL}

void main() {
	vec2 texel = 1.0 / vec2(textureSize(uMap, 0));
	vec3 sum = vec3(0.0);
	float w = 0.0;
	for (int j = -1; j <= 1; j++) {
		for (int i = -1; i <= 1; i++) {
			float k = (i == 0 ? 1.0 : BLUR_SIDE) * (j == 0 ? 1.0 : BLUR_SIDE);
			sum += k * texture(uMap, vUv + vec2(i, j) * texel).rgb;
			w += k;
		}
	}
	vec3 m = sum / w;
	if (uByteTarget > 0.5) m = BYTE_FLOOR * (exp2(m * BYTE_SPAN) - 1.0);
	vec3 g = max(m * uExposure, 0.0);
	gl_FragColor = vec4(lookShown(g) * uShare, 1.0);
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
		this.composite.renderOrder = GLOW_ORDER.composite;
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
		u.uLift.value = this.tuning.lift;
		u.uSoften.value = this.tuning.soften;
		this.composite.visible = share > 0;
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
		this.noise.dispose();
		this.march.dispose();
		this.composite.material.dispose();
		this.composite.geometry.dispose();
		(this.marchScene.children[0] as Mesh).geometry.dispose();
	}
}
