import {
	ACESFilmicToneMapping,
	AmbientLight,
	Color,
	DepthTexture,
	DirectionalLight,
	FloatType,
	HalfFloatType,
	PCFShadowMap,
	PCFSoftShadowMap,
	PerspectiveCamera,
	Scene,
	Vector2,
	WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { AU_SCALE } from '#lib/math/units.ts';
import { PC_SCENE } from '#lib/scene/starfield/tree.ts';
import { currentRenderTier, renderPixelRatio } from '#lib/scene/render-tier.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { ThrottledCSS2DRenderer } from '#lib/scene/label/throttled-renderer.ts';
import { setTrailResolution } from '#lib/scene/objects/trail/material.ts';
import {
	AMBIENT_INTENSITY,
	BLOOM_STRENGTH,
	BLOOM_THRESHOLD,
	SUN_LIGHT_COLOUR
} from '#lib/scene/lighting.ts';
import { installBloomHighPass } from './bloom-high-pass';
import { installOutputHdrRange } from './hdr-range';
import { CAMERA_NEAR } from './camera-near';
import { installLogDepthChunks, setReversedDepth } from './depth-mode';
import { installOutputDither } from './output-dither';

/** Solar-system-view far plane under the logarithmic-depth fallback (scene
 *  units, ~0.5 ly). Its precision scales as 1/log2(far), so the renderer pulls
 *  far in when zoomed into a subsystem and pushes it out with the camera when
 *  zoomed past it: see `SceneRenderer.updateDepthFar`. */
export const CAMERA_FAR_DEFAULT = 100000;

/** Farthest the camera goes from its target while the stars can draw and
 *  the export has no galaxy tree, 100 kpc. The Milky Way's disc fits in the
 *  view from there. With galaxies the starfield gives the reach. */
export const CAMERA_MAX_DISTANCE = 1e5 * PC_SCENE;

/** Farthest the camera goes from its target when no stars can draw,
 *  0.5 ly: the map stays inside the solar system. */
export const SOLAR_MAX_DISTANCE = 31_620.5 * AU_SCALE;

/** Far plane under reversed-Z, 1 Mpc. A star or a galaxy past it draws on it.
 *  Reversed-Z precision is relative to distance and does not depend on far. */
export const CAMERA_FAR_REVERSED = 1e6 * PC_SCENE;

/** Reversed-Z needs EXT_clip_control, probed before renderer creation so the
 *  fallback can enable the logarithmic depth buffer instead — the two modes
 *  write incompatible fragment depths and can't both be on. */
function probeClipControl(): boolean {
	try {
		const gl = document.createElement('canvas').getContext('webgl2');
		return Boolean(gl?.getExtension('EXT_clip_control'));
	} catch {
		return false;
	}
}

/** WebGL2 context creation failed (no-WebGL2 device, GPU blocklist, …);
 *  Scene.svelte catches it to show the fallback panel. */
export class WebGLUnavailableError extends Error {
	constructor(cause?: unknown) {
		super('WebGL is unavailable on this device.', { cause });
		this.name = 'WebGLUnavailableError';
	}
}

export interface ThreeBoot {
	renderer: WebGLRenderer;
	labelRenderer: ThrottledCSS2DRenderer;
	scene: Scene;
	camera: PerspectiveCamera;
	composer: EffectComposer;
	/** Most samples the device has for the composer's half-float target. It can
	 *  be under the limit that three checks, or none. */
	maxSceneSamples: number;
	bloomPass: UnrealBloomPass;
	/** Main-scene ambient fill; intensity is driven by the high-ambient toggle. */
	ambientLight: AmbientLight;
	/** Sub-system view's directional sun light. Solar-system view drives the
	 *  Sun's `PointLight` instead — see `shaders/sun-shadow-light.ts`. Shadow
	 *  map disabled; body-on-body shadows are computed analytically. */
	shadowLight: DirectionalLight;
}

/**
 * Build the WebGL renderer, the label renderer, the scene with its lights, the
 * camera and the composer. The composer's output pass does the tone map, the
 * sRGB encode and the dither, because the renderer's own tone map does not run
 * under the composer. Only the Sun's HDR pixels cross the bloom threshold.
 */
export function bootThree(
	canvas: HTMLCanvasElement,
	labelContainer: HTMLElement,
	ctx: ContextManager
): ThreeBoot {
	let renderer: WebGLRenderer;
	const reversedDepth = probeClipControl();
	if (!reversedDepth) installLogDepthChunks();
	try {
		// The canvas keeps its antialiasing for the model overlay, the one scene drawn straight to it.
		renderer = new WebGLRenderer(
			reversedDepth
				? { canvas, reversedDepthBuffer: true, antialias: true }
				: { canvas, logarithmicDepthBuffer: true, antialias: true }
		);
	} catch (e) {
		// Normalize three's bare Error so the caller can branch on type.
		throw new WebGLUnavailableError(e);
	}
	if (reversedDepth && !renderer.capabilities.reversedDepthBuffer) {
		// Probe context had the extension but the real one doesn't — neither
		// depth mode is active, so precision at scale will suffer.
		console.warn('EXT_clip_control probe mismatch: reversed depth unavailable on main context');
	}
	setReversedDepth(renderer.capabilities.reversedDepthBuffer);
	const tier = currentRenderTier();
	renderer.setPixelRatio(renderPixelRatio());
	renderer.setSize(canvas.clientWidth, canvas.clientHeight, false);
	// Shadow maps serve the focused 3D model only: the overlay scene's
	// directional sun for spacecraft, or the main-scene shadow light while a
	// natural-body model is mounted (toggled with a model-tight frustum in
	// `SceneRenderer.updateFocusedMountedModel`). The cost is paid only when a
	// focused body has a 3D model attached.
	renderer.shadowMap.enabled = true;
	renderer.shadowMap.type = tier.softShadows ? PCFSoftShadowMap : PCFShadowMap;
	// ACES rolls the Sun's HDR output to saturated white. LDR overlays (trails,
	// halos) are scaled in their own builders to compensate.
	renderer.toneMapping = ACESFilmicToneMapping;
	renderer.toneMappingExposure = 1.0;
	// Fat trails expand by `width / resolution` in NDC; feed the CSS-pixel
	// size so width reads as pixels regardless of devicePixelRatio.
	setTrailResolution(canvas.clientWidth, canvas.clientHeight);

	const labelRenderer = new ThrottledCSS2DRenderer({ element: labelContainer });
	labelRenderer.setSize(canvas.clientWidth, canvas.clientHeight);
	ctx.visibility.updateViewport(canvas.clientHeight);

	const scene = new Scene();
	const ambientLight = new AmbientLight(0xffffff, AMBIENT_INTENSITY);
	scene.add(ambientLight);
	const shadowLight = new DirectionalLight(new Color(...SUN_LIGHT_COLOUR), 0);
	shadowLight.castShadow = false;
	// A grazing-Sun shadow across a model-tight frustum wants 4096²; low tiers take less.
	shadowLight.shadow.mapSize.set(tier.shadowMapSize, tier.shadowMapSize);
	shadowLight.shadow.bias = -0.0001;
	scene.add(shadowLight);
	scene.add(shadowLight.target);

	const aspect = canvas.clientWidth / canvas.clientHeight;
	const far = renderer.capabilities.reversedDepthBuffer ? CAMERA_FAR_REVERSED : CAMERA_FAR_DEFAULT;
	const camera = new PerspectiveCamera(60, aspect, CAMERA_NEAR, far);

	// The canvas's own antialiasing does not reach this target. The renderer sets its sample count.
	const composerTarget = new WebGLRenderTarget(canvas.clientWidth, canvas.clientHeight, {
		type: HalfFloatType,
		// The model overlay reads the scene's depth: the renderer resolves it while one is drawn.
		resolveDepthBuffer: false,
		// Float: reversed depth needs it, and decoding a depth magnifies small differences.
		// three takes the buffer's type from this texture.
		depthTexture: new DepthTexture(canvas.clientWidth, canvas.clientHeight, FloatType)
	});
	const gl = renderer.getContext() as WebGL2RenderingContext;
	// The counts come in descending order. A device can have none for this
	// format, and one that cannot render to it at all gives null.
	const sampleCounts: Int32Array | null = gl.getInternalformatParameter(
		gl.RENDERBUFFER,
		gl.RGBA16F,
		gl.SAMPLES
	);
	const composer = new EffectComposer(renderer, composerTarget);
	composer.setPixelRatio(renderPixelRatio());
	composer.setSize(canvas.clientWidth, canvas.clientHeight);
	composer.addPass(new RenderPass(scene, camera));
	// Sized in CSS pixels times the tier's scale: the Sun's glow has no detail
	// to lose, so low tiers blur at half the canvas.
	const bloomPass = new UnrealBloomPass(
		new Vector2(canvas.clientWidth * tier.bloomScale, canvas.clientHeight * tier.bloomScale),
		BLOOM_STRENGTH,
		0.5, // radius
		BLOOM_THRESHOLD
	);
	installBloomHighPass(bloomPass);
	composer.addPass(bloomPass);
	const outputPass = new OutputPass();
	installOutputHdrRange(outputPass);
	installOutputDither(outputPass);
	// With no swap after the last pass, three never builds the composer's second target.
	outputPass.needsSwap = false;
	composer.addPass(outputPass);

	return {
		renderer,
		labelRenderer,
		scene,
		camera,
		composer,
		maxSceneSamples: sampleCounts?.[0] ?? 0,
		bloomPass,
		ambientLight,
		shadowLight
	};
}
