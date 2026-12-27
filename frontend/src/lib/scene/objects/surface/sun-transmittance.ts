/**
 * Per-channel light of the air that the scattering shell cannot give. The
 * shell composites with one luminance alpha, so it dims but does not colour,
 * and it does not touch the light on a surface.
 *
 * - Surface patch: the direct light times the transmittance of the air from
 *   the Sun to the fragment (sunset light), plus the diffuse light of the sky.
 *   Inside a deep column (under the deck of Venus, under the haze of Titan)
 *   the direct beam is gone, and the column's own diffuse light replaces both.
 * - {@link VIEW_TINT_GLSL}: the chroma of the air from the camera to the Sun
 *   disc, per fragment, because from orbit the disc is larger than the band.
 * - {@link sunPathTransmittance}: the same ratio on the CPU, for the corona
 *   and the star point.
 *
 * The view tints are T/lum(T), so the shell's alpha does all the dimming.
 *
 * Sky light over the sunlight, after Bird & Riordan (1986, SPCTRAL2):
 *   E = μ · Ta · [½ (1 − Tr^0.95) + Fs · Tr^1.5 · (1 − Tm)]
 * Tr, Tm and Ta are the Rayleigh, aerosol and absorber transmittances of the
 * zenith column at airmass m = 1/μ. Fs is the downward part of the aerosol
 * light, from the asymmetry of the body's phase table. For a Sun at sine s,
 * μ = √(s² + μh²) with μh = δ/√π, the inverse of the airmass at the horizon,
 * and δ = √(2H/R). Past the terminator μ = μh·exp(−s²/δ²) and m = 1/μh: the
 * air lit at a depression d is R·d²/2 high. At noon the sky light comes out of
 * the direct light, so open ground at noon keeps its tuned brightness. The
 * giants and the deep columns get none (see {@link skyLightSplit}).
 *
 * Same squashed space as the shell (the oblate ellipsoid is the unit sphere):
 * on gas giants the polar dip is hundreds of scale heights, so a spherical
 * march would put mid-latitudes deep underground. Radii passed in are those
 * of the solid body; the deck offset is added here, as in the shell.
 */

import {
	DataTexture,
	type Material,
	type MeshStandardMaterial,
	type Texture,
	Vector3
} from 'three';
import {
	type AtmosphereNode,
	type AtmosphereParams,
	deepColumnTexture,
	referenceRadiusKm,
	TERRAIN_DIP_KM
} from './atmosphere';
import { type EclipseSelfUniforms, getEclipseSceneUniforms } from './eclipse-shadow';
import { chainShaderHook } from '#lib/scene/shaders/program-cache-key.ts';

/** Kept under the shell's LIGHT_STEPS — the surface patch runs over full-screen landed terrain. */
const FRAGMENT_STEPS = 6;
const CPU_STEPS = 16;
const INV_SQRT_PI = 1 / Math.sqrt(Math.PI);

/** Whether the atmospheres show. It lights what stands on the ground on every
 *  tier, with or without the reader's option for tinted light. */
const AIR = { value: 1 };

export function setAirVisible(visible: boolean): void {
	AIR.value = visible ? 1 : 0;
}

/** Whether the air of a body tints the light on what `patch` draws. */
export function setSunTransmittance(patch: SunTransmittanceUniforms, on: boolean): void {
	patch.uAtmoTEnable.value = on ? 1 : 0;
}

const PARAM_DECLS = `
	uniform vec3 uAtmoTBetaR;        // Rayleigh β, per planet radius, (R,G,B)
	uniform vec3 uAtmoTBetaMExt;     // Mie extinction β, per planet radius
	uniform vec3 uAtmoTBetaA;        // absorber band β, per planet radius
	uniform float uAtmoTRayleighH;
	uniform float uAtmoTMieH;
	uniform float uAtmoTAbsCenter;
	uniform float uAtmoTAbsWidth;
	uniform float uAtmoTTopR;        // shell radius / planet radius
	uniform float uAtmoTBlockR;      // sun-ray block sphere, ~terrain dip below datum
	uniform float uAtmoTBakedComp;
	uniform float uAtmoTRadiusScene;
	uniform float uAtmoTEnable;
	uniform vec3 uAtmoTCenter;       // body centre, scene/world space
	uniform vec3 uAtmoTSpinAxis;     // unit, world — body pole
	uniform float uAtmoTStretch;     // equatorial radius / polar radius, >= 1
	uniform float uAtmoTMeshR;       // host mesh's nominal radius / planet radius
	// The deep-column profile (rows: downward flux over its surface value,
	// up/down ratio, extinction per km) from the solid surface at
	// uAtmoTDeepBaseR up uAtmoTDeepSpanR. uAtmoTDeepBlend: the camera's own
	// weight inside the column, 0 above its blend band.
	uniform sampler2D uAtmoTDeepTex;
	uniform float uAtmoTDeepN;
	uniform float uAtmoTDeepBaseR;
	uniform float uAtmoTDeepSpanR;   // 0 = none
	uniform float uAtmoTDeepKmPerRadius;
	uniform float uAtmoTDeepIrradiance; // render-unit irradiance luminance, sun overhead
	uniform float uAtmoTDeepBlend;

	vec3 atmoTDeepTap(float row, float u) {
		float w = clamp(u, 0.0, 1.0) * (uAtmoTDeepN - 1.0);
		float i0 = min(floor(w), uAtmoTDeepN - 2.0);
		float v = (row + 0.5) / 3.0;
		vec3 a = texture2D(uAtmoTDeepTex, vec2((i0 + 0.5) / uAtmoTDeepN, v)).rgb;
		vec3 b = texture2D(uAtmoTDeepTex, vec2((i0 + 1.5) / uAtmoTDeepN, v)).rgb;
		return mix(a, b, w - i0);
	}

	// Whether the host mesh sits inside the deep column — the solid surface
	// does, a cloud overlay at a deck does not.
	bool atmoTUnderDeck() {
		return uAtmoTDeepSpanR > 0.0 && uAtmoTMeshR < uAtmoTDeepBaseR + 0.5 * uAtmoTDeepSpanR;
	}

	// Shell parity: stretch the spin-axis component so the oblate ellipsoid
	// becomes the unit sphere. Linear, so rays stay straight; squashed path
	// lengths are converted back to world lengths by the callers.
	vec3 atmoTSquash(vec3 v) {
		return v + (uAtmoTStretch - 1.0) * dot(v, uAtmoTSpinAxis) * uAtmoTSpinAxis;
	}
`;

/** GLSL of `atmoSunTint`, `atmoSkyLight` and their uniforms: {@link sunTransmittanceUniforms}. */
export const SUN_TINT_GLSL = `
	// Eclipse's uSunDir/uEclipseSelfPos are declared after this chunk's
	// insertion point — same value refs re-bound under own names.
	uniform vec3 uAtmoTSunDir;
	${PARAM_DECLS}

	// Column (∫density above h) of the linear-tent absorber, in radii of
	// surface-density-equivalent path — mirrors tentColumnAboveKm.
	float atmoTTentColumn(float h) {
		if (uAtmoTAbsWidth <= 0.0) return 0.0;
		float lo = uAtmoTAbsCenter - uAtmoTAbsWidth;
		float hi = uAtmoTAbsCenter + uAtmoTAbsWidth;
		if (h <= lo) return uAtmoTAbsWidth;
		if (h >= hi) return 0.0;
		if (h <= uAtmoTAbsCenter)
			return uAtmoTAbsWidth - (h - lo) * (h - lo) / (2.0 * uAtmoTAbsWidth);
		return (hi - h) * (hi - h) / (2.0 * uAtmoTAbsWidth);
	}

	// Sunlight through the air to p (squashed, in radii), less the texture's
	// baked vertical column at p's height: noon stays untouched, the terminator
	// reddens.
	vec3 atmoTSunlight(vec3 p, vec3 sunDir) {
		vec3 sd = atmoTSquash(sunDir);
		float sunLen = length(sd);
		sd /= sunLen;
		float b = dot(p, sd);
		float c = dot(p, p);
		// Sun under the horizon: zero, not huge τ — only clips DEM slopes, the
		// analytic sphere's NdotL is already ≤ 0 there.
		float d = b * b - (c - uAtmoTBlockR * uAtmoTBlockR);
		if (d > 0.0 && -b - sqrt(d) > 0.0) return vec3(0.0);
		d = b * b - (c - uAtmoTTopR * uAtmoTTopR);
		if (d <= 0.0) return vec3(1.0);
		float tFar = -b + sqrt(d);
		if (tFar <= 0.0) return vec3(1.0);
		// Fragment sits inside the shell → the segment starts at the fragment.
		float dt = tFar / ${FRAGMENT_STEPS.toFixed(1)};
		vec3 od = vec3(0.0);
		for (int i = 0; i < ${FRAGMENT_STEPS}; i++) {
			float h = max(length(p + sd * (dt * (float(i) + 0.5))) - 1.0, 0.0);
			od += vec3(
				exp(-h / uAtmoTRayleighH),
				exp(-h / uAtmoTMieH),
				max(0.0, 1.0 - abs(h - uAtmoTAbsCenter) / uAtmoTAbsWidth)
			) * dt;
		}
		od /= sunLen; // squashed → world path length
		vec3 tau = uAtmoTBetaR * od.x + uAtmoTBetaMExt * od.y + uAtmoTBetaA * od.z;
		float h0 = max(length(p) - 1.0, 0.0);
		vec3 tauVert = uAtmoTBetaR * (uAtmoTRayleighH * exp(-h0 / uAtmoTRayleighH)) +
			uAtmoTBetaMExt * (uAtmoTMieH * exp(-h0 / uAtmoTMieH)) +
			uAtmoTBetaA * atmoTTentColumn(h0);
		return exp(-max(tau - uAtmoTBakedComp * tauVert, vec3(0.0)));
	}

	vec3 atmoSunTint(vec3 worldPos, vec3 sunDir) {
		if (uAtmoTEnable < 0.5) return vec3(1.0);
		vec3 p = atmoTSquash((worldPos - uAtmoTCenter) / uAtmoTRadiusScene);
		// Snap the start to the mesh's analytic sphere: interpolated positions
		// ripple below it between vertices (chords, DEM), and the exponential
		// density turns that tessellation ripple into per-quad tint blotches.
		p = normalize(p) * uAtmoTMeshR;
		// Inside the column the beam crosses what is left of it above: gone on
		// the ground, whole at its top. Gated on the host mesh, not the
		// fragment: an overlay at the top itself ripples under it between
		// vertices.
		if (atmoTUnderDeck()) {
			float zf = (length(p) - uAtmoTDeepBaseR) / uAtmoTDeepSpanR;
			if (zf < 1.0) {
				float mu = max(dot(normalize(p), sunDir), 0.05);
				float dz = (1.0 - zf) / 6.0;
				vec3 tau = vec3(0.0);
				for (int i = 0; i < 6; i++) tau += atmoTDeepTap(2.0, zf + dz * (float(i) + 0.5));
				return exp(-tau * (dz * uAtmoTDeepSpanR * uAtmoTDeepKmPerRadius / mu));
			}
		}
		return atmoTSunlight(p, sunDir);
	}

	// Diffuse sky irradiance on a surface inside the column: the profile's
	// downward flux from above and ground-bounced flux from below, weighted by
	// the normal's tilt, scaled by the sun's height over the local horizontal
	// with a floor through the column's twilight band (the top stays lit until
	// the sun is ~8° under the surface horizon). Zero elsewhere, and faded by
	// the camera's own crossing of the top so the ground light never pops.
	vec3 atmoDeepSkyLight(vec3 worldPos, vec3 worldNormal) {
		if (!atmoTUnderDeck() || uAtmoTEnable < 0.5 || uAtmoTDeepBlend <= 0.0) return vec3(0.0);
		vec3 rel = (worldPos - uAtmoTCenter) / uAtmoTRadiusScene;
		float zf = (length(rel) - uAtmoTDeepBaseR) / uAtmoTDeepSpanR;
		vec3 up = normalize(rel);
		float s = dot(up, uAtmoTSunDir);
		float sun = max(s, 0.06 * smoothstep(-0.15, -0.02, s));
		// Re-exposed at any altitude like the sky (deepDownFlux): unit
		// luminance or unit brightest channel, whichever is larger.
		vec3 down = atmoTDeepTap(0.0, zf);
		float exposure = max(dot(down, vec3(0.2126, 0.7152, 0.0722)), max(down.r, max(down.g, down.b)));
		down *= (uAtmoTDeepIrradiance * sun) / max(exposure, 1e-4);
		float w = 0.5 + 0.5 * dot(worldNormal, up);
		return mix(down * atmoTDeepTap(1.0, zf), down, w) * uAtmoTDeepBlend;
	}

	// Sky light of a thin column: see the module comment and skyLightFraction.
	uniform vec3 uAtmoTBetaMScat;    // Mie scattering β, per planet radius
	uniform vec3 uAtmoTMieG;         // aerosol asymmetry factor
	uniform vec3 uAtmoTSkyDirect;    // part of the direct light that stays (skyLightSplit)
	uniform float uAtmoTSkyEnable;
	uniform vec3 uAtmoTSkyGain;      // 0 where the body gets no sky light (skyLightSplit)

	// Sun height and airmass over a column of scale height h, in radii.
	vec2 atmoTSkySun(float s, float h) {
		float delta = sqrt(2.0 * h);
		float muH = ${INV_SQRT_PI.toFixed(7)} * delta;
		float day = sqrt(s * s + muH * muH);
		float night = muH * exp(-(s * s) / (delta * delta));
		return s > 0.0 ? vec2(day, 1.0 / day) : vec2(night, 1.0 / muH);
	}

	// h0: the height (radii) whose column above lights the point.
	vec3 atmoSkyLight(vec3 worldPos, vec3 worldNormal, vec3 sunDir, float h0) {
		if (uAtmoTSkyEnable < 0.5 || uAtmoTSkyGain.g <= 0.0) return vec3(0.0);
		vec3 rel = worldPos - uAtmoTCenter;
		float s = dot(normalize(atmoTSquash(rel)), normalize(atmoTSquash(sunDir)));
		vec2 sunR = atmoTSkySun(s, uAtmoTRayleighH);
		vec2 sunM = atmoTSkySun(s, uAtmoTMieH);
		vec3 tauR = uAtmoTBetaR * (uAtmoTRayleighH * exp(-h0 / uAtmoTRayleighH));
		float mieColumn = uAtmoTMieH * exp(-h0 / uAtmoTMieH);
		vec3 absorb = exp(-(
			(uAtmoTBetaMExt - uAtmoTBetaMScat) * (mieColumn * sunM.y) +
			uAtmoTBetaA * (atmoTTentColumn(h0) * sunR.y)
		));
		vec3 alg = log(1.0 - uAtmoTMieG);
		vec3 afs = alg * (1.459 + alg * (0.1595 + alg * 0.4129));
		vec3 bfs = alg * (0.0783 + alg * (-0.3824 - alg * 0.5874));
		vec3 down = 1.0 - 0.5 * exp((afs + bfs * sunM.x) * sunM.x);
		vec3 sky = 0.5 * sunR.x * (1.0 - exp(-0.95 * sunR.y * tauR)) +
			sunM.x * down * exp(-1.5 * sunR.y * tauR) * (1.0 - exp(-sunM.y * mieColumn * uAtmoTBetaMScat));
		float view = 0.5 + 0.5 * dot(worldNormal, normalize(rel));
		return sky * absorb * uAtmoTSkyGain * view;
	}

	vec3 atmoSkyDirect() {
		return uAtmoTSkyEnable < 0.5 ? vec3(1.0) : uAtmoTSkyDirect;
	}
`;

/**
 * Chroma (T/lum(T)) of the air on the camera→`worldPos` ray. The shell over
 * the same pixel dims by its own marched transmittance's luminance, so the
 * product is true per-channel filtering; rays missing the shell stay neutral.
 * No baked offset — sky paths carry no texture. Uniforms: {@link ViewTintUniforms}.
 */
export const VIEW_TINT_GLSL = `
	${PARAM_DECLS}

	vec3 atmoViewTint(vec3 worldPos) {
		if (uAtmoTEnable < 0.5) return vec3(1.0);
		vec3 p = atmoTSquash((cameraPosition - uAtmoTCenter) / uAtmoTRadiusScene);
		vec3 rd = atmoTSquash(normalize(worldPos - cameraPosition));
		float rdLen = length(rd);
		rd /= rdLen;
		float b = dot(p, rd);
		float c = dot(p, p);
		float d = b * b - (c - uAtmoTBlockR * uAtmoTBlockR);
		if (d > 0.0 && -b - sqrt(d) > 0.0) return vec3(1.0);
		d = b * b - (c - uAtmoTTopR * uAtmoTTopR);
		if (d <= 0.0) return vec3(1.0);
		float s = sqrt(d);
		float t1 = -b + s;
		if (t1 <= 0.0) return vec3(1.0);
		float t0 = max(-b - s, 0.0);
		float dt = (t1 - t0) / ${FRAGMENT_STEPS.toFixed(1)};
		vec3 od = vec3(0.0);
		for (int i = 0; i < ${FRAGMENT_STEPS}; i++) {
			float h = max(length(p + rd * (t0 + dt * (float(i) + 0.5))) - 1.0, 0.0);
			od += vec3(
				exp(-h / uAtmoTRayleighH),
				exp(-h / uAtmoTMieH),
				max(0.0, 1.0 - abs(h - uAtmoTAbsCenter) / uAtmoTAbsWidth)
			) * dt;
		}
		od /= rdLen; // squashed → world path length
		vec3 t = exp(-(uAtmoTBetaR * od.x + uAtmoTBetaMExt * od.y + uAtmoTBetaA * od.z));
		float lum = dot(t, vec3(0.2126, 0.7152, 0.0722));
		return t / max(lum, 1e-4);
	}
`;

/** Param-driven uniforms shared by both GLSL patches — sync with
 *  {@link syncSunTransmittanceUniforms} (the debug tuner re-syncs live). */
export interface SunTransmittanceParamUniforms {
	uAtmoTBetaR: { value: Vector3 };
	uAtmoTBetaMExt: { value: Vector3 };
	uAtmoTBetaA: { value: Vector3 };
	uAtmoTRayleighH: { value: number };
	uAtmoTMieH: { value: number };
	uAtmoTAbsCenter: { value: number };
	uAtmoTAbsWidth: { value: number };
	uAtmoTTopR: { value: number };
	uAtmoTBlockR: { value: number };
	uAtmoTBakedComp: { value: number };
	uAtmoTRadiusScene: { value: number };
	uAtmoTEnable: { value: number };
	/** `uAtmoTEnable`, or the air's own flag for what stands on the ground. */
	uAtmoTSkyEnable: { value: number };
	uAtmoTSpinAxis: { value: Vector3 };
	uAtmoTStretch: { value: number };
	uAtmoTMeshR: { value: number };
	uAtmoTDeepTex: { value: Texture };
	uAtmoTDeepN: { value: number };
	uAtmoTDeepBaseR: { value: number };
	uAtmoTDeepSpanR: { value: number };
	uAtmoTDeepKmPerRadius: { value: number };
	/** Per frame: the deep sky's surface irradiance luminance (sun-scale included). */
	uAtmoTDeepIrradiance: { value: number };
	/** Per frame: the camera's weight inside the column ({@link deckBlendWeight}). */
	uAtmoTDeepBlend: { value: number };
	uAtmoTBetaMScat: { value: Vector3 };
	/** {@link phaseAsymmetry} of the body's aerosol. */
	uAtmoTMieG: { value: Vector3 };
	/** The two parts of {@link skyLightSplit}. */
	uAtmoTSkyDirect: { value: Vector3 };
	uAtmoTSkyGain: { value: Vector3 };
}

/** Surface-patch handle: params + the re-bound eclipse sun-dir/centre refs. */
export interface SunTransmittanceUniforms extends SunTransmittanceParamUniforms {
	uAtmoTSunDir: { value: Vector3 };
	uAtmoTCenter: { value: Vector3 };
}

/** View-tint handle: params + an owned centre, re-aimed per frame at whichever
 *  shell sits near the camera ({@link bindViewTint}). */
export interface ViewTintUniforms extends SunTransmittanceParamUniforms {
	uAtmoTCenter: { value: Vector3 };
}

function makeParamUniforms(enable: { value: number }): SunTransmittanceParamUniforms {
	return {
		uAtmoTBetaR: { value: new Vector3() },
		uAtmoTBetaMExt: { value: new Vector3() },
		uAtmoTBetaA: { value: new Vector3() },
		uAtmoTRayleighH: { value: 0 },
		uAtmoTMieH: { value: 0 },
		uAtmoTAbsCenter: { value: 0 },
		uAtmoTAbsWidth: { value: 0 },
		uAtmoTTopR: { value: 0 },
		uAtmoTBlockR: { value: 0 },
		uAtmoTBakedComp: { value: 0 },
		uAtmoTRadiusScene: { value: 0 },
		uAtmoTEnable: enable,
		uAtmoTSkyEnable: enable,
		uAtmoTSpinAxis: { value: new Vector3(0, 1, 0) },
		uAtmoTStretch: { value: 1 },
		uAtmoTMeshR: { value: 1 },
		uAtmoTDeepTex: { value: whiteTexture() },
		uAtmoTDeepN: { value: 1 },
		uAtmoTDeepBaseR: { value: 1 },
		uAtmoTDeepSpanR: { value: 0 },
		uAtmoTDeepKmPerRadius: { value: 1 },
		uAtmoTDeepIrradiance: { value: 0 },
		uAtmoTDeepBlend: { value: 0 },
		uAtmoTBetaMScat: { value: new Vector3() },
		uAtmoTMieG: { value: new Vector3() },
		uAtmoTSkyDirect: { value: new Vector3(1, 1, 1) },
		uAtmoTSkyGain: { value: new Vector3() }
	};
}

// Sampler placeholder while a body has no deep column — the uniform must
// still be bound.
let white: DataTexture | null = null;
function whiteTexture(): DataTexture {
	if (!white) {
		white = new DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1);
		white.needsUpdate = true;
	}
	return white;
}

/** (Re-)derive every param-driven uniform, radius-normalised like the shell
 *  (`planetRadius*` is the solid body's; the deck offset is added here). */
export function syncSunTransmittanceUniforms(
	u: SunTransmittanceParamUniforms,
	params: AtmosphereParams,
	planetRadiusScene: number,
	planetRadiusKm: number
): void {
	const surfaceKm = planetRadiusKm;
	planetRadiusKm = referenceRadiusKm(params, surfaceKm);
	planetRadiusScene = (planetRadiusScene * planetRadiusKm) / surfaceKm;
	const toNorm = (perKm: number) => perKm * planetRadiusKm;
	const r = params.rayleighScatterPerKm;
	const ms = params.mieScatterPerKm;
	const ma = params.mieAbsorptionPerKm;
	const ab = params.absorptionPerKm;
	u.uAtmoTBetaR.value.set(toNorm(r[0]), toNorm(r[1]), toNorm(r[2]));
	u.uAtmoTBetaMExt.value.set(toNorm(ms[0] + ma[0]), toNorm(ms[1] + ma[1]), toNorm(ms[2] + ma[2]));
	u.uAtmoTBetaA.value.set(toNorm(ab[0]), toNorm(ab[1]), toNorm(ab[2]));
	u.uAtmoTRayleighH.value = params.rayleighScaleHeightKm / planetRadiusKm;
	u.uAtmoTMieH.value = params.mieScaleHeightKm / planetRadiusKm;
	u.uAtmoTAbsCenter.value = params.absorptionCenterKm / planetRadiusKm;
	u.uAtmoTAbsWidth.value = params.absorptionWidthKm / planetRadiusKm;
	u.uAtmoTTopR.value = 1 + params.topAltitudeKm / planetRadiusKm;
	u.uAtmoTBlockR.value = 1 - TERRAIN_DIP_KM / planetRadiusKm - 0.015;
	u.uAtmoTBakedComp.value = params.bakedCompensation;
	u.uAtmoTRadiusScene.value = planetRadiusScene;
	const deep = params.deepColumn;
	u.uAtmoTDeepTex.value = deep ? deepColumnTexture(deep) : whiteTexture();
	u.uAtmoTDeepN.value = deep?.n ?? 1;
	u.uAtmoTDeepBaseR.value = surfaceKm / planetRadiusKm;
	u.uAtmoTDeepSpanR.value = deep ? deep.topKm / planetRadiusKm : 0;
	u.uAtmoTDeepKmPerRadius.value = planetRadiusKm;
	u.uAtmoTBetaMScat.value.set(toNorm(ms[0]), toNorm(ms[1]), toNorm(ms[2]));
	u.uAtmoTMieG.value.fromArray(phaseAsymmetry(params.miePhase));
	skyLightSplit(
		params,
		Math.max(u.uAtmoTMeshR.value - 1, 0) * planetRadiusKm,
		planetRadiusKm,
		u.uAtmoTSkyDirect.value,
		u.uAtmoTSkyGain.value
	);
}

/** Column (∫density above `hKm`) of a linear-tent absorber band, in km of
 *  surface-density-equivalent path. The area of the tent is `widthKm`.
 *  Mirrored by `atmoTTentColumn`. */
export function tentColumnAboveKm(hKm: number, centerKm: number, widthKm: number): number {
	if (widthKm <= 0) return 0;
	if (hKm <= centerKm - widthKm) return widthKm;
	if (hKm >= centerKm + widthKm) return 0;
	if (hKm <= centerKm) return widthKm - (hKm - (centerKm - widthKm)) ** 2 / (2 * widthKm);
	return (centerKm + widthKm - hKm) ** 2 / (2 * widthKm);
}

const asymmetries = new WeakMap<readonly number[], [number, number, number]>();

/** Asymmetry factor ⟨cos θ⟩ per channel of a 3×128 phase table, sampled at
 *  θ = π·(i/127)². Trapezoids over θ, weighted by sin θ. */
export function phaseAsymmetry(table: readonly number[]): [number, number, number] {
	const hit = asymmetries.get(table);
	if (hit) return hit;
	const n = table.length / 3;
	const g: [number, number, number] = [0, 0, 0];
	for (let c = 0; c < 3; c++) {
		let weight = 0;
		let moment = 0;
		for (let i = 0; i < n - 1; i++) {
			const t0 = Math.PI * (i / (n - 1)) ** 2;
			const t1 = Math.PI * ((i + 1) / (n - 1)) ** 2;
			const f0 = table[c * n + i] * Math.sin(t0);
			const f1 = table[c * n + i + 1] * Math.sin(t1);
			weight += 0.5 * (f0 + f1) * (t1 - t0);
			moment += 0.5 * (f0 * Math.cos(t0) + f1 * Math.cos(t1)) * (t1 - t0);
		}
		g[c] = moment / weight;
	}
	asymmetries.set(table, g);
	return g;
}

/** Sun height and airmass over a column of scale height `h`, in radii, for a
 *  Sun at sine `s` over the horizon. CPU port of `atmoTSkySun`. */
export function skySun(s: number, h: number): [number, number] {
	const delta = Math.sqrt(2 * h);
	const muH = INV_SQRT_PI * delta;
	if (s > 0) {
		const day = Math.hypot(s, muH);
		return [day, 1 / day];
	}
	return [muH * Math.exp(-(s * s) / (delta * delta)), 1 / muH];
}

/**
 * Sky irradiance on level ground `hKm` over the reference level, over the
 * irradiance of the sunlight on a surface that faces the Sun, for a Sun at
 * sine `s`. `radiusKm` is the radius of the reference level.
 *
 * CPU port of `atmoSkyLight` with no gain, eclipse or tilt. A change to one
 * must be made in the other. `sun-transmittance.test.ts` is the contract.
 */
export function skyLightFraction(
	params: AtmosphereParams,
	hKm: number,
	radiusKm: number,
	s: number
): [number, number, number] {
	const hR = params.rayleighScaleHeightKm;
	const hM = params.mieScaleHeightKm;
	const [muR, mR] = skySun(s, hR / radiusKm);
	const [muM, mM] = skySun(s, hM / radiusKm);
	const rayleighColumn = hR * Math.exp(-hKm / hR);
	const mieColumn = hM * Math.exp(-hKm / hM);
	const band = tentColumnAboveKm(hKm, params.absorptionCenterKm, params.absorptionWidthKm);
	const g = phaseAsymmetry(params.miePhase);
	const out: [number, number, number] = [0, 0, 0];
	for (let c = 0; c < 3; c++) {
		const tauR = params.rayleighScatterPerKm[c] * rayleighColumn;
		const absorb = Math.exp(
			-(params.mieAbsorptionPerKm[c] * mieColumn * mM + params.absorptionPerKm[c] * band * mR)
		);
		const alg = Math.log(1 - g[c]);
		const afs = alg * (1.459 + alg * (0.1595 + alg * 0.4129));
		const bfs = alg * (0.0783 + alg * (-0.3824 - alg * 0.5874));
		const down = 1 - 0.5 * Math.exp((afs + bfs * muM) * muM);
		const sky =
			0.5 * muR * (1 - Math.exp(-0.95 * mR * tauR)) +
			muM *
				down *
				Math.exp(-1.5 * mR * tauR) *
				(1 - Math.exp(-mM * mieColumn * params.mieScatterPerKm[c]));
		out[c] = sky * absorb;
	}
	return out;
}

/**
 * Split the light on open ground at noon between the direct beam and the sky,
 * as the zenith column at `hKm` does, and write the gain of each part. The
 * texture shows the ground under that light, so the two gains keep the total
 * as it is now. `direct` scales the direct diffuse light; `sky` scales
 * {@link skyLightFraction}.
 *
 * No sky light where a deep column lights the ground itself, nor where the
 * shell has no ground under it to couple to (no `groundAlbedo`: the giants,
 * whose cloud-top map already holds the light of the gas above it).
 */
export function skyLightSplit(
	params: AtmosphereParams,
	hKm: number,
	radiusKm: number,
	direct: Vector3,
	sky: Vector3
): void {
	if (params.deepColumn || !params.groundAlbedo) {
		direct.set(1, 1, 1);
		sky.set(0, 0, 0);
		return;
	}
	const noon = skyLightFraction(params, hKm, radiusKm, 1);
	const rayleighColumn =
		params.rayleighScaleHeightKm * Math.exp(-hKm / params.rayleighScaleHeightKm);
	const mieColumn = params.mieScaleHeightKm * Math.exp(-hKm / params.mieScaleHeightKm);
	const band = tentColumnAboveKm(hKm, params.absorptionCenterKm, params.absorptionWidthKm);
	for (let c = 0; c < 3; c++) {
		const tau =
			params.rayleighScatterPerKm[c] * rayleighColumn +
			(params.mieScatterPerKm[c] + params.mieAbsorptionPerKm[c]) * mieColumn +
			params.absorptionPerKm[c] * band;
		const beam = Math.exp(-tau);
		// The scene's noon direct light: the column minus its baked part.
		const now = Math.exp(-(1 - params.bakedCompensation) * tau);
		direct.setComponent(c, beam / (beam + noon[c]));
		sky.setComponent(c, now / (beam + noon[c]));
	}
}

const _direct = new Vector3();

/**
 * Write the part of the direct light on level ground that is the sky's by
 * right, for a Sun at sine `s`: ground that is not `tinted` has all its light
 * from the Sun. None on tinted ground, or with the air hidden.
 */
export function skyInDirect(
	params: AtmosphereParams,
	surfaceKm: number,
	s: number,
	tinted: boolean,
	out: Vector3
): Vector3 {
	if (tinted || !AIR.value) return out.set(0, 0, 0);
	const radiusKm = referenceRadiusKm(params, surfaceKm);
	const hKm = Math.max(surfaceKm - radiusKm, 0);
	skyLightSplit(params, hKm, radiusKm, _direct, out);
	const sky = skyLightFraction(params, hKm, radiusKm, s);
	for (let c = 0; c < 3; c++) {
		const part = out.getComponent(c) * sky[c];
		const all = part + _direct.getComponent(c) * Math.max(s, 0);
		out.setComponent(c, all > 0 ? part / all : 0);
	}
	return out;
}

/** Make a view-tint uniform set: disabled until {@link bindViewTint} aims it
 *  at a shell (own enable — proximity-driven, not the scene toggle). */
export function makeViewTintUniforms(): ViewTintUniforms {
	return { ...makeParamUniforms({ value: 0 }), uAtmoTCenter: { value: new Vector3() } };
}

/** Aim a view-tint uniform set at one body's shell for this frame. Omitted
 *  `spinAxis`/`stretch` mean a spherical body. */
export function bindViewTint(
	u: ViewTintUniforms,
	params: AtmosphereParams,
	center: Vector3,
	planetRadiusScene: number,
	planetRadiusKm: number,
	spinAxis?: Vector3,
	stretch = 1
): void {
	syncSunTransmittanceUniforms(u, params, planetRadiusScene, planetRadiusKm);
	u.uAtmoTCenter.value.copy(center);
	if (spinAxis) u.uAtmoTSpinAxis.value.copy(spinAxis);
	else u.uAtmoTSpinAxis.value.set(0, 1, 0);
	u.uAtmoTStretch.value = stretch;
	u.uAtmoTEnable.value = 1;
}

/**
 * The uniforms of {@link SUN_TINT_GLSL} for a body, as
 * {@link attachSunTransmittanceToBody} takes them, for a shader of its own.
 */
export function sunTransmittanceUniforms(
	params: AtmosphereParams,
	planetRadiusScene: number,
	planetRadiusKm: number,
	self: EclipseSelfUniforms,
	shell?: AtmosphereNode,
	meshRadiusRatio = 1
): SunTransmittanceUniforms {
	const uniforms: SunTransmittanceUniforms = {
		...makeParamUniforms({ value: 1 }),
		uAtmoTSunDir: getEclipseSceneUniforms().uSunDir,
		uAtmoTCenter: self.uEclipseSelfPos
	};
	uniforms.uAtmoTMeshR.value =
		(meshRadiusRatio * planetRadiusKm) / referenceRadiusKm(params, planetRadiusKm);
	if (shell) {
		uniforms.uAtmoTSpinAxis = shell.material.uniforms.uSpinAxis as { value: Vector3 };
		uniforms.uAtmoTStretch = shell.material.uniforms.uStretch as { value: number };
	}
	syncSunTransmittanceUniforms(uniforms, params, planetRadiusScene, planetRadiusKm);
	return uniforms;
}

/** A wall can face a Sun that is under the horizon. Without the reader's option
 *  the ground has all its light from the Sun, and so has a roof, to match it. */
const STANDING_SUN = /* glsl */ `
				vec3 atmoUp = normalize(vEclipseWorldPos - uAtmoTCenter);
				float atmoRisen = smoothstep(-0.01, 0.01, dot(atmoUp, atmoSunDir));
				atmoTint *= atmoRisen;
				float atmoTilt = uAtmoTEnable < 0.5 ? 1.0 - max(dot(atmoNormal, atmoUp), 0.0) : 1.0;
				vec3 atmoDirect = mix(vec3(1.0), atmoSkyDirect(), atmoTilt);
`;

/** The light of the sky, and that which open ground around sends back up: the
 *  parts of the two that a tilted surface sees. */
const STANDING_SKY = /* glsl */ `
				float atmoGround = 0.5 - 0.5 * dot(atmoNormal, atmoUp);
				vec3 atmoLevel = atmoSkyLight(vEclipseWorldPos, atmoUp, atmoSunDir, max(uAtmoTMeshR - 1.0, 0.0));
				vec3 atmoBeam = atmoTint * atmoSkyDirect() * max(dot(atmoUp, atmoSunDir), 0.0);
				#ifdef CLOUD_SHADOW_LIGHT
					atmoBeam *= cloudLight;
				#endif
				vec3 atmoSky = atmoSunLight * mix(atmoLevel * atmoTilt, (atmoLevel + atmoBeam) * uAtmoTGroundAlbedo, atmoGround);
`;

/**
 * Light the surface of a body with air: filter the direct light by the air
 * from the Sun to the fragment, and add the light of the sky. Requires
 * `attachEclipseShadowToBody` first, for its `vEclipseWorldPos` varying and
 * eclipse factor.
 *
 * `shell`, when given, shares the body's shell uniforms so per-frame
 * spin-axis/stretch updates propagate to the squash; omitted means identity
 * squash. `meshRadiusRatio` (host mesh radius / planet radius) snaps the
 * march start to the analytic sphere so tessellation never shows in the tint.
 *
 * `stands`: the material is of buildings and trees on the ground. A wall in
 * shade has the light of the sky and of the ground beside it alone, so it
 * takes both whatever the reader's option.
 */
export function attachSunTransmittanceToBody(
	material: MeshStandardMaterial,
	params: AtmosphereParams,
	planetRadiusScene: number,
	planetRadiusKm: number,
	self: EclipseSelfUniforms,
	shell?: AtmosphereNode,
	meshRadiusRatio = 1,
	stands = false
): SunTransmittanceUniforms {
	const uniforms = sunTransmittanceUniforms(
		params,
		planetRadiusScene,
		planetRadiusKm,
		self,
		shell,
		meshRadiusRatio
	);
	if (stands) uniforms.uAtmoTSkyEnable = AIR;
	const albedo = { value: params.groundAlbedo ?? 0 };
	chainShaderHook(material, stands ? 'sunTintStands' : 'sunTint', (shader) => {
		Object.assign(shader.uniforms, uniforms, stands && { uAtmoTGroundAlbedo: albedo });
		shader.fragmentShader = shader.fragmentShader
			.replace(
				'#include <common>',
				`#include <common>\n${SUN_TINT_GLSL}${stands ? 'uniform float uAtmoTGroundAlbedo;' : ''}`
			)
			.replace(
				'#include <lights_fragment_end>',
				`#include <lights_fragment_end>
				vec3 atmoSunDir = uAtmoTSunDir;
				vec3 atmoSunLight = vec3(0.0);
				#if NUM_DIR_LIGHTS > 0
					atmoSunLight += directionalLights[0].color;
				#endif
				#if NUM_POINT_LIGHTS > 0
					// At the scale of the solar system the Sun is a point light, and the shared direction is that of the focus.
					if (pointLights[0].color.g > 0.0) {
						IncidentLight atmoSun;
						getPointLightInfo(pointLights[0], geometryPosition, atmoSun);
						atmoSunLight += atmoSun.color;
						atmoSunDir = inverseTransformDirection(atmoSun.direction, viewMatrix);
					}
				#endif
				vec3 atmoTint = atmoSunTint(vEclipseWorldPos, atmoSunDir);
				vec3 atmoNormal = inverseTransformDirection(normal, viewMatrix);
				${stands ? STANDING_SUN : 'vec3 atmoDirect = atmoSkyDirect();'}
				reflectedLight.directDiffuse *= atmoTint * atmoDirect;
				reflectedLight.directSpecular *= atmoTint;
				reflectedLight.indirectDiffuse +=
					atmoDeepSkyLight(vEclipseWorldPos, atmoNormal) * BRDF_Lambert(diffuseColor.rgb);`
			)
			// After every hook on the lights, so the ring shadow of the planet is known here.
			.replace(
				'#include <aomap_fragment>',
				`// From the mesh's sphere, as atmoSunTint snaps to it.
				${stands ? STANDING_SKY : 'vec3 atmoSky = atmoSunLight * atmoSkyLight(vEclipseWorldPos, atmoNormal, atmoSunDir, max(uAtmoTMeshR - 1.0, 0.0));'}
				// Eclipses and ring shadows darken the sky; relief shadows do not.
				#ifdef PLANET_RING_SHADOW
					atmoSky *= ringShadow;
				#endif
				if (atmoSky.g > 0.0) atmoSky *= eclipseFactorAt(vEclipseWorldPos, uEclipseSelfPos, uSunDir);
				reflectedLight.indirectDiffuse += atmoSky * BRDF_Lambert(diffuseColor.rgb);
				#include <aomap_fragment>`
			);
	});
	return uniforms;
}

/**
 * View-ray chroma for a chunk-based material (the tuner's sun disc). Custom
 * ShaderMaterials (the production photosphere) embed {@link VIEW_TINT_GLSL}
 * directly instead.
 */
export function attachViewTintToMaterial(material: Material): ViewTintUniforms {
	const uniforms = makeViewTintUniforms();
	chainShaderHook(material, 'viewTint', (shader) => {
		Object.assign(shader.uniforms, uniforms);
		shader.vertexShader = shader.vertexShader
			.replace('#include <common>', '#include <common>\nvarying vec3 vAtmoTWorldPos;')
			.replace(
				'#include <begin_vertex>',
				'#include <begin_vertex>\nvAtmoTWorldPos = (modelMatrix * vec4(position, 1.0)).xyz;'
			);
		shader.fragmentShader = shader.fragmentShader
			.replace(
				'#include <common>',
				`#include <common>\nvarying vec3 vAtmoTWorldPos;\n${VIEW_TINT_GLSL}`
			)
			.replace(
				'#include <color_fragment>',
				'#include <color_fragment>\ndiffuseColor.rgb *= atmoViewTint(vAtmoTWorldPos);'
			);
	});
	return uniforms;
}

const _p = new Vector3();
const _sd = new Vector3();

/** In-place squashed-space transform, mirroring the GLSL `atmoTSquash`. */
function squash(v: Vector3, spinAxis: Vector3 | undefined, stretch: number): Vector3 {
	if (!spinAxis || stretch === 1) return v;
	return v.addScaledVector(spinAxis, (stretch - 1) * v.dot(spinAxis));
}

/**
 * CPU twin of the fragment march, along the camera→Sun ray. `camRelPos` is
 * camera − body centre in scene units. Writes `out`; false when the ray
 * misses the shell or the body blocks the sun (disc occluded — no tint).
 * Omitted `spinAxis`/`stretch` mean a spherical body.
 */
export function sunPathTransmittance(
	params: AtmosphereParams,
	camRelPos: Vector3,
	sunDir: Vector3,
	planetRadiusScene: number,
	planetRadiusKm: number,
	out: Vector3,
	spinAxis?: Vector3,
	stretch = 1
): boolean {
	const surfaceKm = planetRadiusKm;
	planetRadiusKm = referenceRadiusKm(params, surfaceKm);
	planetRadiusScene = (planetRadiusScene * planetRadiusKm) / surfaceKm;
	const p = squash(_p.copy(camRelPos).divideScalar(planetRadiusScene), spinAxis, stretch);
	const sd = squash(_sd.copy(sunDir), spinAxis, stretch);
	const sunLen = sd.length();
	sd.divideScalar(sunLen);
	const topR = 1 + params.topAltitudeKm / planetRadiusKm;
	const blockR = 1 - TERRAIN_DIP_KM / planetRadiusKm - 0.015;
	const b = p.dot(sd);
	const c = p.lengthSq();
	let d = b * b - (c - blockR * blockR);
	if (d > 0 && -b - Math.sqrt(d) > 0) return false;
	d = b * b - (c - topR * topR);
	if (d <= 0) return false;
	const s = Math.sqrt(d);
	const tFar = -b + s;
	if (tFar <= 0) return false;
	const tNear = Math.max(-b - s, 0);
	const dt = (tFar - tNear) / CPU_STEPS;
	// Squashed step → world path length.
	const dtKm = (dt * planetRadiusKm) / sunLen;
	let odR = 0;
	let odM = 0;
	let odA = 0;
	for (let i = 0; i < CPU_STEPS; i++) {
		const t = tNear + dt * (i + 0.5);
		const hKm = Math.max(
			(Math.hypot(p.x + sd.x * t, p.y + sd.y * t, p.z + sd.z * t) - 1) * planetRadiusKm,
			0
		);
		odR += Math.exp(-hKm / params.rayleighScaleHeightKm) * dtKm;
		odM += Math.exp(-hKm / params.mieScaleHeightKm) * dtKm;
		odA +=
			Math.max(0, 1 - Math.abs(hKm - params.absorptionCenterKm) / params.absorptionWidthKm) * dtKm;
	}
	const r = params.rayleighScatterPerKm;
	const ms = params.mieScatterPerKm;
	const ma = params.mieAbsorptionPerKm;
	const ab = params.absorptionPerKm;
	out.set(
		Math.exp(-(r[0] * odR + (ms[0] + ma[0]) * odM + ab[0] * odA)),
		Math.exp(-(r[1] * odR + (ms[1] + ma[1]) * odM + ab[1] * odA)),
		Math.exp(-(r[2] * odR + (ms[2] + ma[2]) * odM + ab[2] * odA))
	);
	return true;
}
