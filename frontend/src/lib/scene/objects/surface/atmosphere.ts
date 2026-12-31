/**
 * Per-body atmospheric-scattering shell. Sphere drawn just outside the planet;
 * the fragment shader ray-marches single-scattered sunlight (Rayleigh + Mie +
 * one absorber band) and composites premultiplied over the scene, so optically
 * thick decks (Titan, Venus) read opaque down to the ground while thin columns
 * only tint. Coordinates are planet-radius-normalised to keep float32
 * well-conditioned — Earth's 8km scale height in scene units is mush.
 *
 * Recipe follows Maxime Heckel's "On rendering realistic-looking skies,
 * sunsets, and planets" (distilling Bruneton/Hillaire); a brute-force
 * per-fragment march is fine since the shell only ever covers the planet's
 * screen footprint. Aerosol phase functions are tabulated per body from Mie
 * theory — that spectral asymmetry, not the Rayleigh column, is what makes
 * Mars butterscotch, Titan orange and Venus sulfur-pale.
 *
 * Per-body parameters arrive via `#lib/fetch/atmospheres.ts`; this module only
 * defines the parameter shape and the shader that consumes it.
 *
 * Oblate bodies: the mesh stays a sphere sized to the equatorial radius (a
 * coverage primitive only), and the shader marches in a "squashed" space
 * where the ellipsoid is a unit sphere (`uSpinAxis`/`uStretch`).
 *
 * The material flips FrontSide/BackSide as the camera crosses the shell
 * boundary ({@link applyShellViewState}) so the sky still renders from
 * inside, with terrain fragments depth-rejected.
 *
 * Deck bodies (Venus): the shell renders from the cloud top, `referenceAltitudeKm`
 * above the solid surface, and everything here is normalised to that
 * reference radius. A single-scatter march has nothing to say about a τ≈60
 * column under that deck, or about Titan's τ≈4 haze over its surface, so
 * inside the `deepColumn` span the shader swaps to its profile — the diffuse
 * flux solved offline — and paints an overcast sky that fogs the terrain with
 * the local extinction; the shell marches on above it.
 */

import {
	BackSide,
	CustomBlending,
	DataTexture,
	FloatType,
	FrontSide,
	type Material,
	Mesh,
	OneFactor,
	OneMinusSrcAlphaFactor,
	RGBAFormat,
	ShaderMaterial,
	SphereGeometry,
	type Texture,
	Vector2,
	Vector3,
	Vector4
} from 'three';
import { atmosphereConfigKey, type AtmosphereQualityConfig } from './atmosphere-quality';
import { currentAtmosphereConfig } from '#lib/scene/graphics.ts';
import { logDepthToEyeGlsl } from '#lib/scene/setup/depth-mode.ts';
import { ECLIPSE_FACTOR_GLSL, getEclipseSceneUniforms, MAX_OCCLUDERS } from './eclipse-shadow';
import { TENT_GLSL } from './cloud-tent';
import { RING_SHADOW_GLSL, type PlanetRingShadowUniforms } from './rings';

/** Rendered terrain can dip this far below the analytic ellipsoid (Gale crater
 *  sits at −4.5 km); the shell keeps marching down to it. Only applied with
 *  the camera inside the shell — from outside it would make every disc ray
 *  integrate an inflated slab of surface-density air under the ground and
 *  defeat the baked-texture compensation. */
export const TERRAIN_DIP_KM = 6;

/** Outside view: after the opaque planet/clouds (1), before rings (3) — the
 *  shell writes depth from outside, so foreground rings occlude the glow. */
export const ATMOSPHERE_RENDER_ORDER = 2;
/** Inside view: depth test is off since the sky is the backdrop, so it must
 *  draw after every scene-level transparent (≤ 3) to composite them away
 *  behind its alpha. Debug overlays (999+) stay on top. */
export const ATMOSPHERE_INSIDE_RENDER_ORDER = 10;

// Placeholder for the ring-shadow sampler while a body has no rings — the
// shader guards on uRingShadowOuterScene, but the sampler must still be bound.
let white: DataTexture | null = null;
function whiteTexture(): DataTexture {
	if (!white) {
		white = new DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1);
		white.needsUpdate = true;
	}
	return white;
}

/** Pack a layered Mie density profile into an N×1 RGBA float texture (R used). */
function mieProfileTexture(profile: readonly number[]): DataTexture {
	const data = new Float32Array(profile.length * 4);
	for (let i = 0; i < profile.length; i++) {
		data[i * 4] = profile[i];
		data[i * 4 + 3] = 1;
	}
	const tex = new DataTexture(data, profile.length, 1, RGBAFormat, FloatType);
	tex.needsUpdate = true;
	return tex;
}

/** Rebind the profile LUT when a param swap changes it (body switch in the
 *  debug tuner; seasonal derivations keep the same array ref → no-op). */
function syncProfileTexture(
	material: ShaderMaterial,
	prev: readonly number[] | undefined,
	next: readonly number[] | undefined
): void {
	if (prev === next) return;
	const u = material.uniforms;
	if (u.uMieProfileTex.value !== white) (u.uMieProfileTex.value as Texture).dispose();
	u.uMieProfileTex.value = next ? mieProfileTexture(next) : whiteTexture();
	u.uMieProfileOn.value = next ? 1 : 0;
	u.uMieProfileN.value = next?.length ?? 1;
}

/** Pack a 3×128 phase table (R,G,B blocks of 128) into a 128×1 RGBA float
 *  texture — see the uMiePhaseTex shader comment for why not a uniform array. */
function miePhaseTexture(table: readonly number[]): DataTexture {
	const data = new Float32Array(128 * 4);
	for (let i = 0; i < 128; i++) {
		data[i * 4] = table[i];
		data[i * 4 + 1] = table[i + 128];
		data[i * 4 + 2] = table[i + 256];
		data[i * 4 + 3] = 1;
	}
	const tex = new DataTexture(data, 128, 1, RGBAFormat, FloatType);
	tex.needsUpdate = true;
	return tex;
}

const deepTextures = new WeakMap<AtmosphereDeepColumn, DataTexture>();

/** Pack a deep-column profile into an n×3 RGBA float texture (rows: downward
 *  flux, up/down ratio, extinction per km). One per profile, shared by the
 *  shell and the surface light patches, so it is never disposed. */
export function deepColumnTexture(deep: AtmosphereDeepColumn): DataTexture {
	let tex = deepTextures.get(deep);
	if (tex) return tex;
	const n = deep.n;
	const data = new Float32Array(n * 3 * 4);
	const rows = [deep.fluxDown, deep.fluxUpRatio, deep.extinctionPerKm];
	for (let row = 0; row < 3; row++) {
		for (let i = 0; i < n; i++) {
			const o = (row * n + i) * 4;
			for (let c = 0; c < 3; c++) data[o + c] = rows[row][c * n + i];
			data[o + 3] = 1;
		}
	}
	tex = new DataTexture(data, n, 3, RGBAFormat, FloatType);
	tex.needsUpdate = true;
	deepTextures.set(deep, tex);
	return tex;
}

/** Rebind the deep profile when a param swap changes it. */
function syncDeepTexture(
	material: ShaderMaterial,
	prev: AtmosphereDeepColumn | undefined,
	next: AtmosphereDeepColumn | undefined
): void {
	if (prev === next) return;
	const u = material.uniforms;
	u.uDeepTex.value = next ? deepColumnTexture(next) : whiteTexture();
	u.uDeepN.value = next?.n ?? 1;
}

/** Radius the shell is normalised to, for a solid-body radius: the deck
 *  offset added on top. */
export function referenceRadiusKm(params: AtmosphereParams, surfaceKm: number): number {
	return surfaceKm + (params.referenceAltitudeKm ?? 0);
}

/** Per-channel direct transmittance of the deep column above altitude `zKm`
 *  (over the solid surface): the profile's extinction integrated up to its
 *  top. */
export function deepColumnTransmittance(
	deep: AtmosphereDeepColumn,
	zKm: number
): [number, number, number] {
	const n = deep.n;
	const dz = deep.topKm / (n - 1);
	const start = Math.min(Math.max(zKm / dz, 0), n - 1);
	const out: [number, number, number] = [1, 1, 1];
	for (let c = 0; c < 3; c++) {
		const ext = deep.extinctionPerKm;
		let tau = 0;
		for (let i = Math.floor(start); i < n - 1; i++) {
			const lo = Math.max(start, i);
			tau += ext[c * n + i] * (i + 1 - lo) * dz;
		}
		out[c] = Math.exp(-tau);
	}
	return out;
}

/**
 * Physical parameters of a body's atmosphere, in human-readable units (per-km
 * coefficients, kilometre scale heights/altitudes). {@link buildAtmosphereNode}
 * converts them to the planet-radius-normalised form the shader works in.
 */
export interface AtmosphereParams {
	/** Top of the modelled atmosphere above the surface, km. The shell sphere
	 *  sits at the planet radius plus this. */
	topAltitudeKm: number;
	/** Rayleigh scattering coefficient at sea level, per km, for (R, G, B). */
	rayleighScatterPerKm: [number, number, number];
	/** Rayleigh density e-folding height, km. */
	rayleighScaleHeightKm: number;
	/** Mie scattering coefficient at sea level, per km, for (R, G, B) — real
	 *  aerosols (dust, tholins, H₂SO₄ droplets) are big enough to colour the
	 *  scattered light, unlike the grey-Mie textbook shortcut. */
	mieScatterPerKm: [number, number, number];
	/** Mie scattering that feeds the multiple-scatter ambient, per km, (R, G, B).
	 *  Below `mieScatterPerKm` where the aerosol absorbs: light scattered many
	 *  times picks up the single-scattering albedo once per bounce. */
	mieMultiScatterPerKm: [number, number, number];
	/** Mie *absorption* at sea level, per km, for (R, G, B). Extinction =
	 *  scattering + this. */
	mieAbsorptionPerKm: [number, number, number];
	/** Mie density e-folding height, km. */
	mieScaleHeightKm: number;
	/** Tabulated per-channel Mie phase for the body's aerosol, 3×128 floats
	 *  (R, G, B blocks sampled at θ = π·(i/127)²). */
	miePhase: readonly number[];
	/** Absorption coefficient of the body's absorber band (ozone on Earth,
	 *  tholins on Titan…), per km, for (R, G, B). Pure absorption, no
	 *  scattering — it carves colour out of the transmitted light. */
	absorptionPerKm: [number, number, number];
	/** Centre altitude of the (linear tent) absorber band, km. */
	absorptionCenterKm: number;
	/** Half-width of the absorber tent, km — density falls linearly to 0 at
	 *  `absorptionCenterKm ± absorptionWidthKm`. */
	absorptionWidthKm: number;
	/** 0..1: fraction of a vertical air column already baked into the surface
	 *  texture (satellite photos are shot through the air above them).
	 *  Surface-hitting rays render only the slant excess over that column, so
	 *  the disc keeps the texture's tint and the shell adds only limb/terminator.
	 *  0 for bodies whose texture isn't the photographed appearance (Titan's
	 *  haze-hidden surface, Venus's cloud deck) — there the shell stays opaque. */
	bakedCompensation: number;
	/** Gain on the isotropic multiple-scattering ambient term. Single scatter
	 *  alone goes black wherever the direct sun path is extinguished — for
	 *  optically thick atmospheres (Titan, Venus) that wrongly darkens the
	 *  poles and the terminator, so thick/bright atmospheres want ≥ 1. */
	multiScatterGain: number;
	/** Linear gain on the in-scattered radiance ahead of the shader's 1−exp
	 *  rolloff (and the composer's ACES). ~22 ≈ 1-AU solar irradiance in the
	 *  bench calibration this port follows; per-body deviations are taste. */
	sunIntensity: number;
	/** Sun colour the scattering integral is multiplied by. */
	sunColor: [number, number, number];
	/** Apply the inverse-square solar irradiance even with realistic lighting
	 *  off. For far-out wisps tuned at the physical `sunIntensity`, flat 1-AU
	 *  sunlight blows the faint backlit haze into an opaque glowing shell. */
	realisticSunAlways?: boolean;
	/** (n − 1) at the reference level for (R, G, B) — drives the in-atmosphere
	 *  refraction lift of the Sun's visuals near the horizon. */
	refractivity?: [number, number, number];
	/** Bond-ish albedo of what the shell sits above (surface or cloud deck) —
	 *  boosts the multiple-scatter ambient near the ground. */
	groundAlbedo?: number;
	/** Layered Mie density LUT over [0, topAltitudeKm], 0 at the top,
	 *  column-normalised to match the exponential's β·H. Sampled by the
	 *  ATMO_LAYERED shader path (high/ultra); other tiers keep the single
	 *  exponential. */
	mieProfile?: readonly number[];
	/** Mars-style seasonal cycle (interpolated per frame from L_s). Lives on
	 *  the base params; derived seasonal params drop it. */
	seasonal?: AtmosphereSeasonalTable;
	/** Height of the render level above the solid surface, km: the shell and
	 *  cloud overlay sit that far above the body radius (Venus's cloud top).
	 *  Absent or 0, the shell starts at the surface. */
	referenceAltitudeKm?: number;
	/** The optically thick column over the solid surface. With it, a camera
	 *  inside its span renders the overcast deep-column sky instead of the march. */
	deepColumn?: AtmosphereDeepColumn;
}

/** Diffuse-flux profile of the column under a deck body's render level,
 *  channel-major (`n` values for R, then G, then B) at equal altitude steps
 *  from the solid surface to `referenceAltitudeKm`. Solved by
 *  export/atmospheres/deep_column.py. */
export interface AtmosphereDeepColumn {
	n: number;
	/** Height of the column over the solid surface, km: a deck body's render
	 *  level (Venus), or the level a surface-referenced shell's march resumes
	 *  at (Titan). */
	topKm: number;
	/** Downward diffuse flux over its surface value's luminance. The sky
	 *  re-exposes it at every altitude (a camera adapts across the column's
	 *  ~20× range) so that its luminance or its brightest channel, whichever
	 *  is larger, reaches unit — only its colour and the ratio below matter
	 *  to the render. */
	fluxDown: readonly number[];
	/** Upward over downward flux — the ground albedo at the surface. */
	fluxUpRatio: readonly number[];
	/** Direct-beam extinction, per km. */
	extinctionPerKm: readonly number[];
}

/** Piecewise-linear seasonal factors on a wrap-around solar-longitude grid. */
export interface AtmosphereSeasonalTable {
	lsDeg: readonly number[];
	dustTauFactor: readonly number[];
	dustScaleHeightKm: readonly number[];
	pressureFactor: readonly number[];
}

/** Scene-side handle for a body's atmosphere shell. */
export interface AtmosphereNode {
	mesh: Mesh;
	material: ShaderMaterial;
	/** Source params, kept so {@link syncAtmosphereEllipsoid} and the debug
	 *  tuner ({@link applyAtmosphereParams}) can re-derive the radius-normalised
	 *  uniforms. The per-frame uniform update reads `sunIntensity` from here. */
	params: AtmosphereParams;
	/** Radius the shell's SphereGeometry was built with, scene units. */
	geometryRadiusScene: number;
	/** Radius the shell is normalised to: the body's equatorial radius plus
	 *  `referenceAltitudeKm`, km. */
	planetRadiusKm: number;
	/** Solid-body equatorial radius (what callers pass), km and scene units. */
	surfaceRadiusKm: number;
	surfaceRadiusScene: number;
	/** {@link atmosphereConfigKey} of the quality config the program was
	 *  compiled with — {@link applyAtmosphereQuality} rebuilds on mismatch. */
	qualityKey: string;
}

const VERTEX_SHADER = `
	#include <common>
	#include <logdepthbuf_pars_vertex>

	varying vec3 vWorldPos;
	varying vec3 vPlanetCenter;

	void main() {
		vec4 worldPos = modelMatrix * vec4(position, 1.0);
		vWorldPos = worldPos.xyz;
		// The shell mesh is positioned at the planet's centre with no rotation
		// or scale, so the model origin in world space *is* the planet centre.
		// Constant across all vertices, so it survives interpolation exactly.
		vPlanetCenter = (modelMatrix * vec4(0.0, 0.0, 0.0, 1.0)).xyz;
		gl_Position = projectionMatrix * viewMatrix * worldPos;
		#include <logdepthbuf_vertex>
	}
`;

const FRAGMENT_SHADER = `
	#include <common>
	#include <logdepthbuf_pars_fragment>

	uniform vec3 uSunDir;            // unit, planet → Sun
	uniform vec3 uSpinAxis;          // unit, world — body pole
	uniform float uStretch;          // equatorial radius / polar radius, >= 1
	uniform float uPlanetRadiusScene; // equatorial, scene units
	uniform float uAtmosphereRatio;  // (planet radius + atmosphere top) / planet radius
	uniform float uSurfaceBlockR;    // march floor, ~6 km below the datum, in planet radii
	uniform vec3 uRayleighScatter;   // β_R, per planet radius, (R,G,B)
	uniform float uRayleighScaleHeight;
	uniform vec3 uMieScatter;        // β_M scattering, per planet radius, (R,G,B)
	uniform vec3 uMieMultiScatter;   // β_M feeding the multiple-scatter ambient
	uniform vec3 uMieExtinction;     // β_M extinction, per planet radius, (R,G,B)
	uniform float uMieScaleHeight;
	// Layered Mie density LUT over [0, shell top] (Venus decks, Titan's
	// detached haze), normalised to 1 at the reference level. Only sampled on
	// ATMO_LAYERED tiers and only when uMieProfileOn is set.
	uniform sampler2D uMieProfileTex;
	uniform float uMieProfileOn;
	uniform float uMieProfileN;      // texel count of uMieProfileTex
	// Ground-bounce gain on the multiple-scatter ambient: sunlight reflected
	// by the surface/deck under the shell and rescattered by the air above it.
	uniform float uGroundAlbedo;
	// Tabulated Mie phase, 128x1 RGBA float texel row (RGB used). A texture, not
	// a uniform array: 384 floats would eat 384 uniform vectors and blow past
	// mobile GPUs' fragment-uniform limit (~224), which kills the program link.
	uniform sampler2D uMiePhaseTex;
	uniform vec3 uAbsorption;        // absorber band β, per planet radius, (R,G,B)
	uniform float uAbsorptionCenter;
	uniform float uAbsorptionWidth;
	uniform float uMultiScatter;
	uniform float uBakedComp;        // 0..1, vertical column already in the texture
	uniform float uSunIntensity;
	uniform vec3 uSunColor;
	// Opaque-scene depth, sampled only when the camera is inside the shell (the
	// far-hemisphere pass runs with depthTest off so the sky renders, which
	// would otherwise paint over foreground terrain). uUseDepth gates it; the
	// texture holds reversed-Z or logarithmic depth depending on the renderer's
	// mode (uReversedDepth), decoded to an eye-forward distance below.
	uniform sampler2D uSceneDepth;
	uniform float uUseDepth;
	uniform float uReversedDepth;
	uniform vec3 uCamForward;   // unit, world — camera view axis
	uniform float uCameraNear;
	uniform float uCameraFar;
	uniform vec2 uResolution;
	// The deep column: from the solid surface at radius uDeepBaseR up
	// uDeepSpanR — to the reference level under a deck, over the surface
	// under a surface-referenced shell. Rows of uDeepTex over that span:
	// downward diffuse flux over its surface luminance, up/down flux ratio,
	// direct-beam extinction per km. uDeepOn: camera inside the span.
	uniform sampler2D uDeepTex;
	uniform float uDeepN;
	uniform float uDeepBaseR;
	uniform float uDeepSpanR;        // 0 = no deep column
	uniform float uDeepKmPerRadius;
	uniform float uDeepOn;
	// Camera in the cloud top: 0 above, rising to 1 at the reference level
	// and under it. Fades the marched haze into the deck's own light so the
	// overlay dissolves into cloud instead of popping when it is culled.
	uniform float uDeepBlend;
	uniform float uDeepIrradiance;   // render-unit irradiance luminance, sun overhead
	#ifdef ATMO_CLOUD_DEPTH
	// The volumetric clouds' target (cloudTarget in cloud-history.ts).
	// uCloudWeight: their share of the cloud layer.
	uniform sampler2D uCloudColor;
	uniform sampler2D uCloudDepth;
	uniform vec2 uCloudResolution;
	uniform float uCloudWeight;
	uniform float uCloudKmPerRadius;
	${TENT_GLSL}
	#endif

	varying vec3 vWorldPos;
	varying vec3 vPlanetCenter;

	${ECLIPSE_FACTOR_GLSL}

	// Ring shadow on the air column: the same uniforms the planet surface
	// marches, shared by value-ref once rings load.
	${RING_SHADOW_GLSL}

	// PRIMARY_STEPS / LIGHT_STEPS and the ATMO_ECLIPSE / ATMO_RING_SHADOW /
	// ATMO_INSIDE feature flags come from material.defines — quality tiers
	// recompile the program rather than branch per fragment.
	#define ISO_PHASE 0.0795775   // 1 / 4π — isotropic phase for the ambient term
	#define MS_DIFFUSION 0.3      // slant-τ weight in the diffusive ambient falloff
	#define DEEP_STEPS 8
	// Sunlight still entering a deck after the sun sets on the surface under
	// it: the deck sits tens of km up and stays lit until the sun is ~8°
	// under the surface horizon, so the deep sky fades over that band.
	#define DEEP_TWILIGHT_FLOOR 0.06

	// Rendered terrain (DEM craters, below-datum landing sites) dips under the
	// analytic ellipsoid; the march floor sits ~6 km below the datum (set per
	// body, see setRadiusUniforms) so air keeps glowing in front of that
	// terrain instead of leaving a dark band under the horizon. Density below
	// the datum clamps to the surface value, so the overshoot on rays that hit
	// normal ground stays a bounded sliver.

	// Squashed space: stretch the spin-axis component so the oblate ellipsoid
	// becomes a sphere of equatorial radius. Linear, so rays stay straight;
	// squashed path lengths are converted back to world lengths by the caller.
	vec3 squash(vec3 v) {
		return v + (uStretch - 1.0) * dot(v, uSpinAxis) * uSpinAxis;
	}

	// Inverse of squash — squashed offsets back to world offsets.
	vec3 unsquash(vec3 v) {
		return v + (1.0 / uStretch - 1.0) * dot(v, uSpinAxis) * uSpinAxis;
	}

	// Tabulated aerosol phase function. Texels sit at theta = pi*(i/127)^2, so
	// the lookup warps back with a square root — most of the 128 samples sit on
	// the sharp forward peak. Two nearest taps + manual lerp: linear filtering
	// of float textures is an optional extension on mobile.
	vec3 miePhase(float mu) {
		float theta = acos(clamp(mu, -1.0, 1.0));
		float w = sqrt(theta / PI) * 127.0;
		float i0 = clamp(floor(w), 0.0, 126.0);
		vec3 a = texture2D(uMiePhaseTex, vec2((i0 + 0.5) / 128.0, 0.5)).rgb;
		vec3 b = texture2D(uMiePhaseTex, vec2((i0 + 1.5) / 128.0, 0.5)).rgb;
		return mix(a, b, w - i0);
	}

	#ifdef ATMO_INSIDE
	// Deep-column profile row (0 down flux, 1 up ratio, 2 extinction) at
	// altitude fraction u over [surface, reference level]; two taps + lerp
	// like the other float LUTs.
	vec3 deepTap(float row, float u) {
		float w = clamp(u, 0.0, 1.0) * (uDeepN - 1.0);
		float i0 = min(floor(w), uDeepN - 2.0);
		float v = (row + 0.5) / 3.0;
		vec3 a = texture2D(uDeepTex, vec2((i0 + 0.5) / uDeepN, v)).rgb;
		vec3 b = texture2D(uDeepTex, vec2((i0 + 1.5) / uDeepN, v)).rgb;
		return mix(a, b, w - i0);
	}

	// Altitude fraction over the deep column of a squashed-space point.
	float deepFrac(vec3 p) {
		return (length(p) - uDeepBaseR) / uDeepSpanR;
	}

	// Downward flux at altitude fraction u, re-exposed: the column spans ~20×
	// in brightness from deck to ground, which no fixed exposure can show, so
	// the sky keeps the profile's colour and lets the camera adapt like a
	// descending probe's did. Exposed for highlights — unit luminance, or
	// unit brightest channel when the light is saturated enough that the
	// two differ (Titan's is nearly pure red: at unit luminance its red sat
	// near 3× and the tonemapper flattened every texture under it).
	float deepExposure(vec3 f) {
		return max(dot(f, vec3(0.2126, 0.7152, 0.0722)), max(f.r, max(f.g, f.b)));
	}

	vec3 deepDownFlux(float u) {
		vec3 f = deepTap(0.0, u);
		return f / max(deepExposure(f), 1e-4);
	}

	// Flux entering the column: the sun's height over the local horizontal,
	// floored through the deck's twilight band.
	float deepSunFactor(vec3 up) {
		float s = dot(up, uSunDir);
		return max(s, DEEP_TWILIGHT_FLOOR * smoothstep(-0.15, -0.02, s));
	}

	// Diffuse radiance at the camera toward cosZen. Inside a diffusing column
	// the field is the Eddington one the profile was solved in, I₀ + I₁cos θ
	// with I₀ = (F↓ + F↑)/2π and I₁ = 3(F↓ − F↑)/4π: near-isotropic in the
	// bright deck, horizon at about half the zenith down by the ground, and
	// blending under the horizon into the ground-bounced flux.
	vec3 deepRadiance(vec3 eDown, vec3 upRatio, float cosZen) {
		vec3 sky = eDown * (0.5 * (1.0 + upRatio) + 0.75 * (1.0 - upRatio) * max(cosZen, 0.0));
		vec3 ground = eDown * upRatio;
		return mix(sky, ground, smoothstep(0.0, 0.3, -cosZen)) / PI;
	}
	#endif

	// Ray (origin ro, unit dir rd) vs sphere centred at the origin, radius r.
	// Returns vec2(tNear, tFar). On a miss it returns (+huge, -huge) so that
	// "is the hit ahead of us and before tEnd?" tests fail cleanly; a negative
	// component is a real intersection behind ro.
	vec2 raySphere(vec3 ro, vec3 rd, float r) {
		float b = dot(ro, rd);
		// From the ray's closest approach, not as b² − (ro² − r²): from tens of
		// radii away those two are large, and across a disc's limb their
		// difference is float32 rounding, which shows as grain under a long lens.
		vec3 q = ro - b * rd;
		float d = r * r - dot(q, q);
		if (d < 0.0) return vec2(1e9, -1e9);
		float s = sqrt(d);
		return vec2(-b - s, -b + s);
	}

	// Local (Rayleigh, Mie, absorber) densities at altitude h, in planet radii
	// above the surface. The absorber is a linear tent peaking at uAbsorptionCenter.
	// Below-datum altitudes clamp to surface density: rays grazing under the
	// datum (real below-datum terrain, sun paths past the terminator) keep
	// integrating smoothly growing optical depth — path length, not a density
	// blow-up, provides the soft horizon/twilight falloff.
	// Each exponential is shifted down by its value at the shell top so density
	// reaches exactly 0 at the boundary: the raw truncated profile leaves a
	// finite residue there (Mars dust: ~3e-4 of surface density) that the
	// forward-scatter lobe near the sun amplifies into glow with a hard edge
	// at the sphere's silhouette.
	vec3 densities(float h) {
		float hc = max(h, 0.0);
		float top = uAtmosphereRatio - 1.0;
		float mie;
		#ifdef ATMO_LAYERED
		if (uMieProfileOn > 0.5) {
			// Piecewise profile LUT; two nearest taps + manual lerp, same
			// float-filtering caveat as the phase table. Ends at exactly 0, so
			// no shell-top shift is needed on this path.
			float w = clamp(hc / top, 0.0, 1.0) * (uMieProfileN - 1.0);
			float i0 = min(floor(w), uMieProfileN - 2.0);
			float a = texture2D(uMieProfileTex, vec2((i0 + 0.5) / uMieProfileN, 0.5)).r;
			float b = texture2D(uMieProfileTex, vec2((i0 + 1.5) / uMieProfileN, 0.5)).r;
			mie = mix(a, b, w - i0);
		} else
		#endif
		{
			mie = max(exp(-hc / uMieScaleHeight) - exp(-top / uMieScaleHeight), 0.0);
		}
		return vec3(
			max(exp(-hc / uRayleighScaleHeight) - exp(-top / uRayleighScaleHeight), 0.0),
			mie,
			max(0.0, 1.0 - abs(hc - uAbsorptionCenter) / uAbsorptionWidth)
		);
	}

	// Optical depth (Rayleigh, Mie, absorber), in planet-radius units, from p
	// toward the Sun out to the top of the atmosphere; sd/sunLen are the
	// squashed sun direction and its pre-squash length. Rays dipping below the
	// density clamp band are fully blocked (no refraction modelled); grazing
	// rays get the marched, clamped optical depth, which is what softens and
	// colours the terminator.
	vec3 sunOpticalDepth(vec3 p, vec3 sd, float sunLen) {
		// Block only on a real forward hit (a miss returns +1e9/-1e9, so also
		// require .y > 0) — sun more than ~10° below the horizon ends twilight.
		vec2 block = raySphere(p, sd, uSurfaceBlockR - 0.015);
		if (block.x > 0.0 && block.y > 0.0) return vec3(1e6);
		float far = raySphere(p, sd, uAtmosphereRatio).y;
		float dt = far / float(LIGHT_STEPS);
		vec3 od = vec3(0.0);
		for (int i = 0; i < LIGHT_STEPS; i++) {
			vec3 s = p + sd * (dt * (float(i) + 0.5));
			od += densities(length(s) - 1.0) * dt;
		}
		return od / sunLen; // squashed → world path length
	}

	void main() {
		vec3 roWorld = (cameraPosition - vPlanetCenter) / uPlanetRadiusScene;
		vec3 rdWorld = normalize(vWorldPos - cameraPosition);
		// March in squashed space; rdSq is non-unit, so squashed path lengths
		// convert to world lengths via 1/dLen when accumulating optical depth.
		vec3 ro = squash(roWorld);
		vec3 rdSq = squash(rdWorld);
		float dLen = length(rdSq);
		vec3 rd = rdSq / dLen;

		vec2 atmoHit = raySphere(ro, rd, uAtmosphereRatio);
		if (atmoHit.y < 0.0) discard;             // atmosphere entirely behind us

		vec2 planetHit = raySphere(ro, rd, uSurfaceBlockR);
		float tStart = max(atmoHit.x, 0.0);       // covers the camera-inside case too
		float tEnd = atmoHit.y;
		float hitSurface = 0.0;                   // baked-texture compensation applies
		if (planetHit.x > tStart && planetHit.x < tEnd) {
			tEnd = planetHit.x;                   // march stops at the surface
			hitSurface = 1.0;
		}
		// Stop at real opaque terrain (decoded from the depth prepass), which
		// the analytic-surface march is blind to. Clamp tEnd *before* the step
		// size is set so the samples spread smoothly up to the surface — a
		// mid-march cutoff quantises the haze depth into bands down a slope. Only
		// active inside the shell, where depthTest is off (applyShellViewState);
		// forward distance decodes as t = w·dLen / (R·(rd·camFwd)).
		#ifdef ATMO_INSIDE
		if (uUseDepth > 0.5) {
			// Single-tap, so the clamp sits exactly at the opaque depth: averaging
			// neighbours pulls in the far sky value at the silhouette and bleeds
			// haze onto the ground there. The hard per-pixel edge can shimmer as
			// terrain drifts sub-pixel (single-sample depth vs the MSAA'd colour
			// edge), but that's less objectionable than glow leaking through solid
			// ground.
			float d = texture2D(uSceneDepth, gl_FragCoord.xy / uResolution).x;
			float fwd = dot(rdWorld, uCamForward);
			// "No geometry" is the cleared value: 0 under reversed-Z, 1 under log.
			bool hitGeom = uReversedDepth > 0.5 ? d > 0.0 : d < 1.0;
			if (hitGeom && fwd > 1e-4) {
				float terrainW = uReversedDepth > 0.5
					? uCameraNear * uCameraFar / (d * (uCameraFar - uCameraNear) + uCameraNear)
					: ${logDepthToEyeGlsl('d', 'uCameraFar')};
				float tTerrain = terrainW * dLen / (uPlanetRadiusScene * fwd);
				if (tTerrain < tEnd) {
					tEnd = tTerrain;
					hitSurface = 1.0;
				}
			}
		}
		#endif
		// The air past a cloud lights the pixel by the share the cloud leaves clear,
		// and only the air before the cloud hazes it.
		#ifdef ATMO_CLOUD_DEPTH
		float tCloud = tEnd;
		float cloudCover = 0.0;
		vec3 cloudColor = vec3(0.0);        // premultiplied, as the pixel holds it
		{
			vec2 cloudUv = gl_FragCoord.xy / uCloudResolution;
			// The composite's own taps, so what the air gives back is what it drew.
			vec2 texel = 1.0 / vec2(textureSize(uCloudColor, 0));
			vec4 cloudTexel = cloudTent(uCloudColor, cloudUv, texel);
			float cloudAlpha = cloudTexel.a;
			float cover = cloudAlpha * uCloudWeight;
			vec4 cloudDepth = cloudTent(uCloudDepth, cloudUv, texel);
			float t = cloudDepth.r / max(cloudDepth.b, 1e-4) * dLen / uCloudKmPerRadius;
			if (cover > 0.0 && t < tEnd) {
				tCloud = max(t, tStart);
				cloudCover = cover;
				cloudColor = cloudTexel.rgb * uCloudWeight;
				// Eased in over the gap (km) to the ground behind, or far cloud about as far
				// as the ground draws a line at the horizon.
				hitSurface *= 1.0 - cover * smoothstep(0.0, 5.0, (tEnd - t) / dLen * uCloudKmPerRadius);
			}
		}
		#endif
		if (tEnd <= tStart) discard;

		// Inside the deep column: fog the segment up to its top with the
		// profile's diffuse light, then let the march handle the shell above.
		// Terrain and horizon rays never leave the column, so they are done here.
		vec3 deepColor = vec3(0.0);
		vec3 deepT = vec3(1.0);
		#ifdef ATMO_INSIDE
		if (uDeepOn > 0.5) {
			float tDeck = raySphere(ro, rd, uDeepBaseR + uDeepSpanR).y;
			float tDeepEnd = min(tEnd, tDeck);
			float ddt = (tDeepEnd - tStart) / float(DEEP_STEPS);
			vec3 tauDeep = vec3(0.0);
			for (int i = 0; i < DEEP_STEPS; i++) {
				vec3 p = ro + rd * (tStart + ddt * (float(i) + 0.5));
				tauDeep += deepTap(2.0, deepFrac(p)) * (ddt / dLen);
			}
			deepT = exp(-tauDeep * uDeepKmPerRadius);
			vec3 up = normalize(roWorld);
			float zc = deepFrac(ro);
			vec3 eDown = deepDownFlux(zc) * (uDeepIrradiance * deepSunFactor(up));
			deepColor = deepRadiance(eDown, deepTap(1.0, zc), dot(rdWorld, up)) * (vec3(1.0) - deepT);
			if (tDeepEnd >= tEnd) {
				gl_FragColor = vec4(
					1.0 - exp(-deepColor),
					1.0 - dot(deepT, vec3(0.2126, 0.7152, 0.0722))
				);
				#include <logdepthbuf_fragment>
				return;
			}
			tStart = tDeck;
		}
		#endif

		float mu = dot(rdWorld, uSunDir);         // phase angle is physical — world space
		float phaseR = (3.0 / (16.0 * PI)) * (1.0 + mu * mu);
		vec3 phaseM = miePhase(mu);

		vec3 sunSq = squash(uSunDir);
		float sunLen = length(sunSq);
		vec3 sd = sunSq / sunLen;

		float dt = (tEnd - tStart) / float(PRIMARY_STEPS);
		float dtWorld = dt / dLen;                // squashed step → world path length
		// Midpoint sampling, except on layered profiles: their sharp features
		// (Titan's ~30 km detached layer vs ~100 km steps) alias into
		// concentric bands, so the sample point is jittered per fragment
		// (interleaved gradient noise) — trades the bands for fine grain.
		float samplePos = 0.5;
		#ifdef ATMO_LAYERED
		if (uMieProfileOn > 0.5) {
			samplePos = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
		}
		#endif
		#ifdef ATMO_CLOUD_DEPTH
		// A step ends at the cloud, so near cloud under a long ray gets its own air
		// and not a share of one coarse step's. Else the steps stay about even, so
		// thin cloud shows no edge against the clear sky.
		int cloudSteps = clamp(int(float(PRIMARY_STEPS) * (tCloud - tStart) / (tEnd - tStart) + 0.5), 1, PRIMARY_STEPS - 1);
		float dtFront = (tCloud - tStart) / float(cloudSteps);
		float dtPast = (tEnd - tCloud) / float(PRIMARY_STEPS - cloudSteps);
		vec3 cloudT = vec3(1.0);                  // transmittance, camera → cloud
		#endif
		vec3 viewT = vec3(1.0);                   // running transmittance, camera → sample
		vec3 viewOD = vec3(0.0);                  // total marched optical depth (for alpha)
		vec3 accumR = vec3(0.0);                  // Σ transmittance · ρ_R · dt, per channel
		vec3 accumM = vec3(0.0);
		vec3 accumMS = vec3(0.0);                 // isotropic multiple-scatter ambient

		for (int i = 0; i < PRIMARY_STEPS; i++) {
			float t = tStart + dt * (float(i) + samplePos);
			#ifdef ATMO_CLOUD_DEPTH
			float share = 1.0;
			if (cloudCover > 0.0) {
				bool front = i < cloudSteps;
				t = front ? tStart + dtFront * (float(i) + samplePos) : tCloud + dtPast * (float(i - cloudSteps) + samplePos);
				dtWorld = (front ? dtFront : dtPast) / dLen;
				share = front ? 1.0 : 1.0 - cloudCover;
			}
			#endif
			vec3 p = ro + rd * t;
			vec3 dens = densities(length(p) - 1.0); // (ρ_R, ρ_M, ρ_A)
			vec3 dStep = dens * dtWorld;
			viewOD += dStep;

			// Energy-conserving step: (1 − e^−τ)/τ is the step's average
			// transmittance, so one optically thick step still emits its
			// saturated share instead of self-extinguishing to black — dense
			// limbs (Venus) stay lit however coarse the sampling.
			vec3 tauStep = uRayleighScatter * dStep.x +
				uMieExtinction * dStep.y +
				uAbsorption * dStep.z;
			vec3 stepT = exp(-tauStep);
			vec3 wStep = (vec3(1.0) - stepT) / max(tauStep, vec3(1e-5));
			#ifdef ATMO_CLOUD_DEPTH
			wStep *= share;
			#endif

			vec3 sunOD = sunOpticalDepth(p, sd, sunLen);
			vec3 sunT = exp(-(
				uRayleighScatter * sunOD.x +
				uMieExtinction * sunOD.y +
				uAbsorption * sunOD.z
			));
			// Sun-disc occlusion by other bodies (a moon during a solar
			// eclipse) and by the ring system both dim the light reaching this
			// sample — the shadows sweep through the atmosphere just like
			// across the surface.
			float sunVis = 1.0;
			#if defined(ATMO_ECLIPSE) || defined(ATMO_RING_SHADOW)
			vec3 pWorld = vPlanetCenter + unsquash(p) * uPlanetRadiusScene;
			#endif
			#ifdef ATMO_ECLIPSE
			sunVis *= eclipseFactorAt(pWorld, vPlanetCenter, uSunDir);
			#endif
			#ifdef ATMO_RING_SHADOW
			sunVis *= ringShadowAt(pWorld);
			#endif

			vec3 direct = viewT * wStep * sunT * sunVis;
			accumR += direct * dStep.x;
			accumM += direct * dStep.y;

			// Ambient multiple scattering: single scatter goes black wherever
			// the direct sun path is extinguished (thick-atmosphere poles, past
			// the terminator), but multiply-scattered light survives — through a
			// conservative slab of slant depth τ it decays like 1/(1+τ) (two-
			// stream), not exponentially. Reusing the marched sun path gives a
			// twilight that fades algebraically through the terminator and dies
			// with the ~10° below-horizon block; absorbers stay exponential.
			vec3 msSunT = exp(-uAbsorption * sunOD.z) /
				(1.0 + MS_DIFFUSION * (uRayleighScatter * sunOD.x + uMieScatter * sunOD.y));
			vec3 odVert = uRayleighScatter * (uRayleighScaleHeight * dens.x) +
				uMieExtinction * (uMieScaleHeight * dens.y);
			// Ground bounce: the surface/deck reflects uGroundAlbedo of the
			// sunlight into the air above it, weighted by proximity to the
			// ground via the local (normalised) density; msSunT already carries
			// the day/night gating.
			float bounce = 1.0 + uGroundAlbedo * 0.5 * (dens.x + dens.y);
			accumMS += viewT * wStep * exp(-odVert) * msSunT *
				(uRayleighScatter * dStep.x + uMieMultiScatter * dStep.y) *
				(uMultiScatter * sunVis * bounce);

			viewT *= stepT;
			#ifdef ATMO_CLOUD_DEPTH
			if (cloudCover > 0.0 && i < cloudSteps) cloudT = viewT;
			#endif
		}

		vec3 color = uSunIntensity * uSunColor * (
			accumR * uRayleighScatter * phaseR +
			accumM * uMieScatter * phaseM +
			accumMS * ISO_PHASE
		);

		// Baked-texture compensation: a surface-hitting ray ends on a texture that
		// was itself photographed through one vertical air column, so the shell
		// may only add the slant excess over that column — thin-limit share
		// (τ_view − τ_vert)/τ_view of the in-scatter, τ_view − τ_vert of the
		// occlusion. Disc-centre rays cancel to ≈ the bare texture; at the limb
		// τ_view ≫ τ_vert and the full glow survives. τ_vert is analytic:
		// β·H per exponential species, tent area β·W for the absorber.
		vec3 tauView = uRayleighScatter * viewOD.x +
			uMieExtinction * viewOD.y +
			uAbsorption * viewOD.z;
		vec3 tauVert = uRayleighScatter * uRayleighScaleHeight +
			uMieExtinction * uMieScaleHeight +
			uAbsorption * uAbsorptionWidth;
		vec3 tauBaked = min(tauVert, tauView) * (uBakedComp * hitSurface);
		color *= 1.0 - tauBaked / max(tauView, vec3(1e-6));

		// The deep segment sits in front of the marched shell.
		color = deepColor + deepT * color;

		// Just over the column's top: fade toward its own light field, the
		// radiance the deep sky shows just under it, so the crossing is
		// continuous in both brightness and colour.
		#ifdef ATMO_INSIDE
		if (uDeepBlend > 0.0 && uDeepOn < 0.5) {
			vec3 up = normalize(roWorld);
			vec3 eDown = deepDownFlux(1.0) * (uDeepIrradiance * deepSunFactor(up));
			vec3 cloud = deepRadiance(eDown, deepTap(1.0, 1.0), dot(rdWorld, up));
			color = mix(color, cloud, uDeepBlend);
			deepT *= 1.0 - uDeepBlend;
		}
		#endif

		// Soft HDR rolloff: keeps thick-deck in-scatter below the bloom
		// threshold and inside ACES's comfortable range while staying ≈ linear
		// for faint glows.
		color = 1.0 - exp(-max(color, 0.0));

		// What the ray marched through also occludes what lies behind it —
		// surface texture for disk rays, stars/bodies past the limb — minus the
		// baked share the texture already absorbed. Scalar alpha
		// (luminance-weighted) approximates the per-channel transmittance.
		vec3 occT = exp(-(tauView - tauBaked)) * deepT;
		float alpha = 1.0 - dot(occT, vec3(0.2126, 0.7152, 0.0722));
		#ifdef ATMO_CLOUD_DEPTH
		// The alpha dims the whole pixel by the whole ray: give the cloud back what
		// the air behind it took.
		color += cloudColor * max(dot(cloudT, vec3(0.2126, 0.7152, 0.0722)) - (1.0 - alpha), 0.0);
		#endif

		// Fade out as the planet shrinks below ~half a pixel — beyond that the
		// limb-width ray-sphere math is just float32 noise, and the glow is
		// invisible anyway. length(roWorld) is the camera distance in planet radii.
		float fade = 1.0 - smoothstep(2000.0, 6000.0, length(roWorld));
		color *= fade;
		alpha *= fade;

		// Contributes nothing → keep the depth buffer untouched too (the
		// material writes depth from outside so point clouds/trails composite
		// by depth); without this, invisible outer-annulus fragments would
		// still cull dots behind them.
		if (max(alpha, max(color.r, max(color.g, color.b))) < 0.004) discard;

		gl_FragColor = vec4(color, alpha);
		#include <logdepthbuf_fragment>
	}
`;

/**
 * Set every radius-normalised uniform for an (equatorial) reference radius.
 * "Per planet radius": a per-km coefficient is multiplied by the radius in km
 * so the shader integrates optical depth over distances measured in radii.
 */
function setRadiusUniforms(
	material: ShaderMaterial,
	params: AtmosphereParams,
	planetRadiusScene: number,
	planetRadiusKm: number
): void {
	const toNorm = (perKm: number) => perKm * planetRadiusKm;
	const r = params.rayleighScatterPerKm;
	const ms = params.mieScatterPerKm;
	const ma = params.mieAbsorptionPerKm;
	const ab = params.absorptionPerKm;
	const u = material.uniforms;
	u.uPlanetRadiusScene.value = planetRadiusScene;
	u.uAtmosphereRatio.value = 1 + params.topAltitudeKm / planetRadiusKm;
	// Outside default; applyShellViewState sinks it once the camera is in.
	u.uSurfaceBlockR.value = 1;
	(u.uRayleighScatter.value as Vector3).set(toNorm(r[0]), toNorm(r[1]), toNorm(r[2]));
	u.uRayleighScaleHeight.value = params.rayleighScaleHeightKm / planetRadiusKm;
	(u.uMieScatter.value as Vector3).set(toNorm(ms[0]), toNorm(ms[1]), toNorm(ms[2]));
	const mm = params.mieMultiScatterPerKm;
	(u.uMieMultiScatter.value as Vector3).set(toNorm(mm[0]), toNorm(mm[1]), toNorm(mm[2]));
	(u.uMieExtinction.value as Vector3).set(
		toNorm(ms[0] + ma[0]),
		toNorm(ms[1] + ma[1]),
		toNorm(ms[2] + ma[2])
	);
	u.uMieScaleHeight.value = params.mieScaleHeightKm / planetRadiusKm;
	(u.uAbsorption.value as Vector3).set(toNorm(ab[0]), toNorm(ab[1]), toNorm(ab[2]));
	u.uAbsorptionCenter.value = params.absorptionCenterKm / planetRadiusKm;
	u.uAbsorptionWidth.value = params.absorptionWidthKm / planetRadiusKm;
	u.uDeepBaseR.value = 1 - (params.referenceAltitudeKm ?? 0) / planetRadiusKm;
	u.uDeepSpanR.value = params.deepColumn ? params.deepColumn.topKm / planetRadiusKm : 0;
	u.uDeepKmPerRadius.value = planetRadiusKm;
}

/**
 * Build the atmosphere shell for a body of solid radius `surfaceRadius*`; the
 * shell sphere is `reference radius · (1 + topAltitudeKm / reference km)`,
 * the reference radius being the surface plus `referenceAltitudeKm`. The mesh
 * carries no position of its own — the renderer keeps it at the planet's
 * centre via `extraObjects` and pushes body→Sun direction each frame. Bodies
 * start spherical; `syncAtmosphereEllipsoid` reshapes the shell for SPICE
 * triaxial radii.
 */
export function buildAtmosphereNode(
	params: AtmosphereParams,
	surfaceRadiusScene: number,
	surfaceRadiusKm: number
): AtmosphereNode {
	const planetRadiusKm = referenceRadiusKm(params, surfaceRadiusKm);
	const planetRadiusScene = (surfaceRadiusScene * planetRadiusKm) / surfaceRadiusKm;
	const c = params.sunColor;
	const eclipse = getEclipseSceneUniforms();
	const quality = currentAtmosphereConfig();
	const material = new ShaderMaterial({
		defines: qualityDefines(quality),
		uniforms: {
			// Shared scene ref (mutated in place by updateEclipseUniforms).
			uSunAngularRadius: eclipse.uSunAngularRadius,
			// `updateAtmosphereShaders` culls this list to the occluders that can shadow the shell.
			uOccluderCount: { value: 0 },
			uOccluders: { value: Array.from({ length: MAX_OCCLUDERS }, () => new Vector4()) },
			uSunDir: { value: new Vector3(1, 0, 0) },
			uSpinAxis: { value: new Vector3(0, 1, 0) },
			uStretch: { value: 1 },
			uPlanetRadiusScene: { value: 0 },
			uAtmosphereRatio: { value: 0 },
			uSurfaceBlockR: { value: 1 },
			// Inert until attachRingShadowToAtmosphere swaps in the live refs.
			uRingShadowTransparency: { value: whiteTexture() },
			uRingShadowInnerScene: { value: 0 },
			uRingShadowOuterScene: { value: 0 },
			uRingShadowIntensity: { value: 1 },
			uRingShadowSunAngularRadius: { value: 0 },
			uRingShadowSunDir: { value: new Vector3(1, 0, 0) },
			uRingShadowPoleDir: { value: new Vector3(0, 1, 0) },
			uRingShadowCenter: { value: new Vector3() },
			uRayleighScatter: { value: new Vector3() },
			uRayleighScaleHeight: { value: 0 },
			uMieScatter: { value: new Vector3() },
			uMieMultiScatter: { value: new Vector3() },
			uMieExtinction: { value: new Vector3() },
			uMieScaleHeight: { value: 0 },
			uMiePhaseTex: { value: miePhaseTexture(params.miePhase) },
			uMieProfileTex: {
				value: params.mieProfile ? mieProfileTexture(params.mieProfile) : whiteTexture()
			},
			uMieProfileOn: { value: params.mieProfile ? 1 : 0 },
			uMieProfileN: { value: params.mieProfile?.length ?? 1 },
			uDeepTex: {
				value: params.deepColumn ? deepColumnTexture(params.deepColumn) : whiteTexture()
			},
			uDeepN: { value: params.deepColumn?.n ?? 1 },
			uDeepBaseR: { value: 1 },
			uDeepSpanR: { value: 0 },
			uDeepKmPerRadius: { value: 1 },
			uDeepOn: { value: 0 },
			uDeepBlend: { value: 0 },
			uDeepIrradiance: { value: 0 },
			// Quality-gated per frame by updateAtmosphereShaders (0 = off).
			uGroundAlbedo: { value: params.groundAlbedo ?? 0 },
			uAbsorption: { value: new Vector3() },
			uAbsorptionCenter: { value: 0 },
			uAbsorptionWidth: { value: 0 },
			uMultiScatter: { value: params.multiScatterGain },
			uBakedComp: { value: params.bakedCompensation },
			uSunIntensity: { value: params.sunIntensity },
			uSunColor: { value: new Vector3(c[0], c[1], c[2]) },
			// Depth-clamp inputs, bound by the renderer only while inside the
			// shell (see updateAtmosphereShaders / the depth prepass).
			uSceneDepth: { value: whiteTexture() },
			uUseDepth: { value: 0 },
			uReversedDepth: { value: 0 },
			uCamForward: { value: new Vector3(0, 0, -1) },
			uCameraNear: { value: 0.001 },
			uCameraFar: { value: 1 },
			uResolution: { value: new Vector2(1, 1) }
		},
		vertexShader: VERTEX_SHADER,
		fragmentShader: FRAGMENT_SHADER,
		transparent: true,
		// From outside, the shell writes depth so later transparents (point-
		// cloud dots, trails) depth-sort against it: dots
		// behind the limb glow hide, dots in front draw over. Nothing orbits
		// inside the thin shell, so the single depth is a faithful proxy.
		// applyShellViewState clears it when the camera is inside — the
		// far hemisphere must not cull the night sky's dots.
		depthWrite: true,
		// Premultiplied compositing: src + dst·(1−α). In-scatter radiance is
		// already transmittance-weighted, so it must not be multiplied by α again.
		blending: CustomBlending,
		blendSrc: OneFactor,
		blendDst: OneMinusSrcAlphaFactor,
		side: FrontSide
	});
	setRadiusUniforms(material, params, planetRadiusScene, planetRadiusKm);

	const geometryRadiusScene = planetRadiusScene * (1 + params.topAltitudeKm / planetRadiusKm);
	const geometry = new SphereGeometry(geometryRadiusScene, 64, 64);
	const mesh = new Mesh(geometry, material);
	mesh.renderOrder = ATMOSPHERE_RENDER_ORDER;
	mesh.userData.isAtmosphereMesh = true;
	return {
		mesh,
		material,
		params,
		geometryRadiusScene,
		planetRadiusKm,
		surfaceRadiusKm,
		surfaceRadiusScene,
		qualityKey: atmosphereConfigKey(quality)
	};
}

/**
 * Per-frame camera-side state. Outside: FrontSide, depth written so foreground
 * rings/dots sort against the glow. Inside: BackSide with depth off (the sky is
 * the backdrop, drawn after every scene-level transparent), the march clamped
 * to the opaque-depth prepass and sunk `TERRAIN_DIP_KM` under the datum so
 * below-datum terrain keeps its haze. Deck bodies: the opaque cloud overlay
 * sits on the reference level, so that stays the floor from above — a floor
 * under it would let rays that hit the overlay but clear the floor march on
 * through hundreds of km of haze behind it, a dark band along the deck's
 * horizon. Inside the deep column the floor is the solid surface and the
 * deep-column sky takes over; `deckBlend` (0..1) fades the shell into the
 * column's light over the band just above it, see {@link deckBlendWeight}.
 */
export function applyShellViewState(
	node: AtmosphereNode,
	inside: boolean,
	inDeepColumn: boolean,
	deckBlend = inDeepColumn ? 1 : 0
): void {
	const material = node.material;
	const u = material.uniforms;
	const depthKm = node.planetRadiusKm - node.surfaceRadiusKm;
	material.side = inside ? BackSide : FrontSide;
	node.mesh.renderOrder = inside ? ATMOSPHERE_INSIDE_RENDER_ORDER : ATMOSPHERE_RENDER_ORDER;
	material.depthWrite = !inside;
	material.depthTest = !inside;
	const clampToTerrain = inside && (inDeepColumn || depthKm === 0);
	u.uUseDepth.value = clampToTerrain ? 1 : 0;
	u.uSurfaceBlockR.value = clampToTerrain
		? 1 - (depthKm + TERRAIN_DIP_KM) / node.planetRadiusKm
		: 1;
	u.uDeepOn.value = inDeepColumn ? 1 : 0;
	u.uDeepBlend.value = deckBlend;
}

/** Thickness of the band the shell fades into the deep column's light over,
 *  in Mie scale heights above the column's top: a cloud top is a τ≈1 level a
 *  few km deep, not a surface. */
const DECK_BLEND_SCALE_HEIGHTS = 2;

/** Height of the deep column's top over the reference level, km: 0 for a
 *  deck body, whose column ends at the deck. */
export function deepTopAboveReferenceKm(params: AtmosphereParams): number {
	return (params.deepColumn?.topKm ?? 0) - (params.referenceAltitudeKm ?? 0);
}

/** Whether a camera `altKm` above the reference level sits inside the deep
 *  column. */
export function inDeepColumn(params: AtmosphereParams, altKm: number): boolean {
	return !!params.deepColumn && altKm < deepTopAboveReferenceKm(params);
}

/** Weight of the column's light in the shell for a camera `altKm` above the
 *  reference level: 1 inside the column, fading to 0 over the band above. */
export function deckBlendWeight(params: AtmosphereParams, altKm: number): number {
	if (!params.deepColumn) return 0;
	const bandKm = DECK_BLEND_SCALE_HEIGHTS * params.mieScaleHeightKm;
	const t = Math.min(1, Math.max(0, (altKm - deepTopAboveReferenceKm(params)) / bandKm));
	return 1 - t * t * (3 - 2 * t);
}

function qualityDefines(config: AtmosphereQualityConfig): Record<string, string | number> {
	const defines: Record<string, string | number> = {
		PRIMARY_STEPS: config.primarySteps,
		LIGHT_STEPS: config.lightSteps
	};
	if (config.eclipseShadows) defines.ATMO_ECLIPSE = '';
	if (config.ringShadows) defines.ATMO_RING_SHADOW = '';
	if (config.insideView) defines.ATMO_INSIDE = '';
	if (config.layeredDensity) defines.ATMO_LAYERED = '';
	return defines;
}

/** Recompile the shell for a new quality config; no-op when it already
 *  matches. Rare and ≤10 programs, so the compile hitch is acceptable. */
export function applyAtmosphereQuality(
	node: AtmosphereNode,
	config: AtmosphereQualityConfig
): void {
	const key = atmosphereConfigKey(config);
	if (key === node.qualityKey) return;
	node.qualityKey = key;
	node.material.defines = qualityDefines(config);
	node.material.needsUpdate = true;
}

/**
 * Debug tuner entry point: swap in a full replacement param set and re-derive
 * every uniform (plus the shell scale, for `topAltitudeKm` changes) against the
 * node's current reference radius. The phase table is per-aerosol offline data,
 * not a tunable — it stays whatever the body was built with.
 */
export function applyAtmosphereParams(node: AtmosphereNode, params: AtmosphereParams): void {
	syncProfileTexture(node.material, node.params.mieProfile, params.mieProfile);
	syncDeepTexture(node.material, node.params.deepColumn, params.deepColumn);
	node.params = params;
	const u = node.material.uniforms;
	u.uGroundAlbedo.value = params.groundAlbedo ?? 0;
	node.planetRadiusKm = referenceRadiusKm(params, node.surfaceRadiusKm);
	const planetRadiusScene = (node.surfaceRadiusScene * node.planetRadiusKm) / node.surfaceRadiusKm;
	setRadiusUniforms(node.material, params, planetRadiusScene, node.planetRadiusKm);
	u.uMultiScatter.value = params.multiScatterGain;
	u.uBakedComp.value = params.bakedCompensation;
	const c = params.sunColor;
	(u.uSunColor.value as Vector3).set(c[0], c[1], c[2]);
	const shellScene = planetRadiusScene * (1 + params.topAltitudeKm / node.planetRadiusKm);
	node.mesh.scale.setScalar(shellScene / node.geometryRadiusScene);
}

/**
 * Reshape the shell for a body whose mesh just received SPICE triaxial radii.
 * The mesh stays a sphere sized to contain the atmosphere ellipsoid (equatorial
 * radius); the shader's squashed-space march (`uStretch` along `uSpinAxis`)
 * models the flattening. a/b asymmetry is below visual relevance, so the
 * larger equatorial axis is used.
 */
export function syncAtmosphereEllipsoid(
	node: AtmosphereNode,
	equatorialKm: number,
	polarKm: number,
	equatorialScene: number
): void {
	node.surfaceRadiusKm = equatorialKm;
	node.surfaceRadiusScene = equatorialScene;
	node.planetRadiusKm = referenceRadiusKm(node.params, equatorialKm);
	const referenceScene = (equatorialScene * node.planetRadiusKm) / equatorialKm;
	setRadiusUniforms(node.material, node.params, referenceScene, node.planetRadiusKm);
	node.material.uniforms.uStretch.value =
		node.planetRadiusKm / referenceRadiusKm(node.params, polarKm);
	const shellScene = referenceScene * (1 + node.params.topAltitudeKm / node.planetRadiusKm);
	node.mesh.scale.setScalar(shellScene / node.geometryRadiusScene);
}

/**
 * Point the shell's ring-shadow uniforms at the ring system once it loads.
 * The Vector3 slots are the *same objects* `updateRingShaders` mutates for the
 * planet-surface shadow each frame, so the air column and the ground stay in
 * lockstep for free.
 */
export function attachRingShadowToAtmosphere(
	node: AtmosphereNode,
	ringShadow: PlanetRingShadowUniforms,
	transparency: Texture,
	innerScene: number,
	outerScene: number
): void {
	const u = node.material.uniforms;
	u.uRingShadowTransparency.value = transparency;
	u.uRingShadowInnerScene.value = innerScene;
	u.uRingShadowOuterScene.value = outerScene;
	u.uRingShadowSunDir = ringShadow.uRingShadowSunDir;
	u.uRingShadowPoleDir = ringShadow.uRingShadowPoleDir;
	u.uRingShadowCenter = ringShadow.uRingShadowCenter;
	// Shared refs: the renderer's per-frame writes reach both materials.
	u.uRingShadowIntensity = ringShadow.uRingShadowIntensity;
	u.uRingShadowSunAngularRadius = ringShadow.uRingShadowSunAngularRadius;
}

/** Dispose the GPU resources owned by an atmosphere node. */
export function disposeAtmosphereNode(node: AtmosphereNode): void {
	node.mesh.geometry.dispose();
	(node.material.uniforms.uMiePhaseTex.value as Texture).dispose();
	const profileTex = node.material.uniforms.uMieProfileTex.value as Texture;
	if (profileTex !== white) profileTex.dispose();
	(node.mesh.material as Material).dispose();
}
