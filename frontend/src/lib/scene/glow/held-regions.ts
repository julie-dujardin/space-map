/**
 * The glow's Gaussians (`regions.ts`) under a black hole's lens. In a frame
 * where the lens draws the glow (`lensed.ts`), they draw into a target of the
 * screen's size instead of the screen. The target then draws as they would
 * have, before the lensed glow, which covers its box with its own image of
 * them, read from the target along each bent ray (`HELD_REGIONS_GLSL`).
 *
 * The target holds what they would have put on the screen: `1 − exp(−x)`
 * screen-blended, so blending it over the screen in one draw gives the same.
 */
import {
	AddEquation,
	BufferAttribute,
	BufferGeometry,
	type Camera,
	Color,
	CustomBlending,
	HalfFloatType,
	type IUniform,
	LinearFilter,
	Mesh,
	OneFactor,
	OneMinusDstColorFactor,
	RGBAFormat,
	type Scene,
	ShaderMaterial,
	type Texture,
	Vector2,
	WebGLRenderTarget,
	type WebGLRenderer
} from 'three';
import { SHIFT_FLOOR } from '#lib/scene/black-hole/blueshift.ts';
import { glslFloat as f } from '#lib/scene/dust/glsl.ts';
import { GLOW_ORDER } from './composite';
import type { GlowRegions } from './regions';

/**
 * GLSL in the lensed glow's scope: `vec3 bhRegionsOver(vec3 shown, vec2 q,
 * float seen, float shift)`, `shown` with the held regions at the place `q`
 * on the view (−1 to 1 across it) screen-blended over it. `seen`: the share
 * of the direction that the view holds. Under the blueshift their light is
 * `x` of `1 − exp(−x)`, as a star's. Reads `uHeldRegions`, black while none
 * are held.
 */
export const HELD_REGIONS_GLSL = /* glsl */ `
	uniform highp sampler2D uHeldRegions;
	vec3 bhRegionsOver(vec3 shown, highp vec2 q, float seen, float shift) {
		if (seen <= 0.0) return shown;
		vec3 held = seen * textureLod(uHeldRegions, q * 0.5 + 0.5, 0.0).rgb;
		if (shift > ${f(SHIFT_FLOOR)}) {
			highp vec3 x = -log(max(1.0 - held, 1e-4));
			highp float peak = max(x.r, max(x.g, x.b));
			// A held light under float32's step below 1 gives no x: it stays as it
			// is, and x / peak would be NaN, which the bloom spreads into a disc.
			if (peak > 0.0) {
				vec4 shifted = bhBlueshift(x / peak, shift);
				held = 1.0 - exp(-shifted.rgb * (peak * shifted.a));
			}
		}
		return shown + held * (1.0 - shown);
	}
`;

const VERTEX = /* glsl */ `
varying highp vec2 vUv;
void main() {
	gl_Position = vec4(position.xy, 0.0, 1.0);
	vUv = position.xy * 0.5 + 0.5;
}
`;

const FRAGMENT = /* glsl */ `
uniform highp sampler2D uHeldRegions;
varying highp vec2 vUv;
void main() {
	gl_FragColor = vec4(texture2D(uHeldRegions, vUv).rgb, 1.0);
}
`;

const clearColour = new Color();
const size = new Vector2();

export class HeldRegions {
	/** The target as the lensed glow reads it: null while nothing is held. */
	readonly map: IUniform<Texture | null> = { value: null };
	private target: WebGLRenderTarget | null = null;
	/** The target drawn over the screen, unlensed. */
	private readonly plain: Mesh<BufferGeometry, ShaderMaterial>;
	/** Held in this frame. */
	private held = false;

	constructor(
		private readonly renderer: WebGLRenderer,
		scene: Scene
	) {
		const geometry = new BufferGeometry();
		geometry.setAttribute(
			'position',
			new BufferAttribute(new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0]), 3)
		);
		this.plain = new Mesh(
			geometry,
			new ShaderMaterial({
				uniforms: { uHeldRegions: this.map },
				vertexShader: VERTEX,
				fragmentShader: FRAGMENT,
				blending: CustomBlending,
				blendEquation: AddEquation,
				blendSrc: OneMinusDstColorFactor,
				blendDst: OneFactor,
				depthTest: false,
				depthWrite: false,
				toneMapped: false
			})
		);
		this.plain.name = 'glow-held-regions';
		this.plain.frustumCulled = false;
		this.plain.matrixAutoUpdate = false;
		this.plain.renderOrder = GLOW_ORDER.held;
		this.plain.visible = false;
		scene.add(this.plain);
	}

	/** Per frame, before `hold`: nothing is held until it is. A frame that
	 *  held nothing frees the target in the next. */
	begin(): void {
		if (!this.held) this.free();
		this.held = false;
		this.plain.visible = false;
	}

	/** Draw `sets` into the target in place of the screen, for this frame.
	 *  Their uniforms are this frame's. */
	hold(sets: Iterable<GlowRegions>, camera: Camera): void {
		const { renderer } = this;
		renderer.getDrawingBufferSize(size);
		let target = this.target;
		if (!target || target.width !== size.x || target.height !== size.y) {
			target?.dispose();
			target = this.target = new WebGLRenderTarget(size.x, size.y, {
				type: HalfFloatType,
				format: RGBAFormat,
				minFilter: LinearFilter,
				magFilter: LinearFilter,
				generateMipmaps: false,
				depthBuffer: false
			});
		}
		const before = renderer.getRenderTarget();
		const autoClear = renderer.autoClear;
		const alpha = renderer.getClearAlpha();
		renderer.getClearColor(clearColour);
		renderer.setRenderTarget(target);
		renderer.setClearColor(0x000000, 0);
		renderer.clear(true, false, false);
		renderer.autoClear = false;
		for (const set of sets) set.drawInto(renderer, camera);
		renderer.autoClear = autoClear;
		renderer.setClearColor(clearColour, alpha);
		renderer.setRenderTarget(before);
		this.map.value = target.texture;
		this.plain.visible = this.held = true;
	}

	private free(): void {
		this.target?.dispose();
		this.target = this.map.value = null;
	}

	dispose(): void {
		this.free();
		this.plain.removeFromParent();
		this.plain.geometry.dispose();
		this.plain.material.dispose();
	}
}
