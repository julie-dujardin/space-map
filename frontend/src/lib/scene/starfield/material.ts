/**
 * The point material of the starfield. Each star's apparent magnitude comes
 * from its absolute magnitude and its distance to the camera, so one node
 * draws right from anywhere. A star at the limit magnitude draws nothing and
 * brightens over the first magnitude above it, so a node that loads at the
 * limit does not pop in. Dust (`scene/dust`) changes the magnitude and colour
 * before the limit test, so a star that dust hides also leaves the pick pass.
 * The limit is the dots' (`dotLimit` in `band.ts`): away from the Sun it is
 * set by the glow's exposure. A galaxy's limit is the galaxy tree's
 * (`galaxyLimitMag`). In the galaxy tree the distance is comoving, so a row
 * there also takes the redshift between it and the camera (`galaxy-light.ts`):
 * the luminosity distance and K_V dim it, and a galaxy with a rest g − r
 * reddens.
 *
 * A star cluster's point fades out as its half-light radius grows on the sky
 * (`clusterPointShare`). There its members are resolved and carry its light.
 * One row, the Milky Way's point, takes a share of its light: it takes over
 * from the glow far from the Galactic centre (`milkyWayPointShare`).
 *
 * A material for galaxy rows with shapes (`galaxy-shape.ts`) hands a row's
 * light to its sprite as the galaxy grows on screen, and dims a dusty disc by
 * its tilt from the camera. The pick pass keeps the whole point, so a resolved
 * galaxy stays clickable.
 *
 * Under the physical exposure (`uPhysical`) a star's light is its true
 * illuminance times the exposure, spread over a Gaussian PSF. The limit is
 * then the magnitude whose light is `LIGHT_AT_LIMIT`, so it moves with the
 * exposure. The blend is additive, as the light can pass 1.
 */

import {
	AddEquation,
	CustomBlending,
	Matrix3,
	NoBlending,
	OneFactor,
	OneMinusDstColorFactor,
	ShaderMaterial,
	Vector2,
	Vector3,
	type IUniform,
	type Texture
} from 'three';
import { BOUND_MAX, DUST_COLOUR_GLSL, K_G } from '#lib/scene/dust/extinction.ts';
import { DUST_COLUMN_GLSL } from '#lib/scene/dust/lookup.ts';
import { EXPOSURE_UNIFORMS, LUMA_GLSL } from '#lib/scene/exposure/uniforms.ts';
import { magnitudeOfIlluminance } from '#lib/scene/exposure/units.ts';
import { LIGHT_AT_LIMIT } from '#lib/scene/glow/exposure.ts';
import {
	CLOUD_DUST_GLSL,
	cloudDustUniforms,
	type CloudDustUniforms
} from '#lib/scene/glow/cloud-maps.ts';
import { clampToFarGlsl, isReversedDepth } from '#lib/scene/setup/depth-mode.ts';
import { HDR_MOST } from '#lib/scene/setup/hdr-range.ts';
import {
	GALAXY_LIGHT_GLSL,
	NO_REST_COLOUR,
	TYPICAL_REST_GR,
	galaxyLightTexture
} from './galaxy-light';
import { GALAXY_SHAPE_GLSL, SPRITE_FULL_PX } from './galaxy-shape';
import { PC_SCENE } from './tree';

/** Uniforms every node shares; a node adds its own fade. */
export interface StarUniforms extends CloudDustUniforms {
	/** Limit magnitude of the dots (`dotLimit`). A star this faint draws nothing. */
	uLimit: IUniform<number>;
	/** Device pixels per CSS pixel. */
	uPixelRatio: IUniform<number>;
	/** Gain on every star. It follows the sky's dimming in daylight. */
	uGain: IUniform<number>;
	/** Sky map from `uDustOrigin`, read relative to that origin. */
	uDustCam: IUniform<Texture | null>;
	/** Sky map from the Sun. */
	uDustSun: IUniform<Texture | null>;
	/** Tree axes to nest axes. */
	uDustAxes: IUniform<Matrix3>;
	/** Origin of `uDustCam`, in pc on nest axes. */
	uDustOrigin: IUniform<Vector3>;
	/** Share of the sky maps' effect. At 0 a star reads no texture. */
	uDustShare: IUniform<number>;
	/** The rows are at comoving distances and redshift (`galaxy-light.ts`). */
	uRedshift: IUniform<boolean>;
	uGalaxyLight: IUniform<Texture | null>;
	/** The galaxies' view tables (`galaxyViewTexture`), which the galaxy tree's cards set. */
	uGalaxyViews: IUniform<Texture | null>;
	/** Size of the view, device px. */
	uViewportPx: IUniform<Vector2>;
	/** The `physicalExposure` setting. The Milky Way's stars share the one of `EXPOSURE_UNIFORMS`. */
	uPhysical: IUniform<boolean>;
	/** Under the physical exposure: the magnitude whose light sums to 1 over CSS pixels. */
	uLightMag: IUniform<number>;
	/** Under the physical exposure: the PSF's sigma (CSS px). */
	uPsf: IUniform<number>;
	/** Under the physical exposure: a dot past a peak of 1 grows, up to `MAX_DOT_PX`. */
	uGrow: IUniform<boolean>;
}

/** Limit of the dots before a tree draws. */
export const NO_TREE_LIMIT = 7;

export function starUniforms(redshift = false): StarUniforms {
	return {
		uLimit: { value: NO_TREE_LIMIT },
		uPixelRatio: { value: 1 },
		uGain: { value: 1 },
		uDustCam: { value: null },
		uDustSun: { value: null },
		uDustAxes: { value: new Matrix3() },
		uDustOrigin: { value: new Vector3() },
		uDustShare: { value: 0 },
		uRedshift: { value: redshift },
		uGalaxyLight: { value: redshift ? galaxyLightTexture() : null },
		uGalaxyViews: { value: null },
		uViewportPx: { value: new Vector2(1, 1) },
		uPhysical: EXPOSURE_UNIFORMS.uPhysical,
		uLightMag: { value: 0 },
		uPsf: { value: 0.6 },
		uGrow: { value: false },
		...cloudDustUniforms()
	};
}

/** Magnitudes over which a star brightens from nothing at the limit. */
const FADE_MAG = 1;
/** A star's drawn energy goes as its flux to this power. This fits the
 *  eye's range into the range of the screen. */
export const CONTRAST = 0.75;
/** Core brightness of a star at the limit, before the fade. */
const CORE_AT_LIMIT = 0.06;
/** Dot diameter (CSS px) of every star whose core is not yet full. */
export const DOT_PX = 2.5;
export const MAX_DOT_PX = 14;
/** Angular half-light radius (radians) of a cluster under which its point
 *  draws whole, and over which it draws nothing. */
export const CLUSTER_WHOLE_RAD = (0.1 * Math.PI) / 180;
export const CLUSTER_GONE_RAD = (0.5 * Math.PI) / 180;

/** Share (0 to 1) of a cluster's light in its point, with half-light radius
 *  `sizePc` seen from `distancePc`. The vertex shader has the same function. */
export function clusterPointShare(sizePc: number, distancePc: number): number {
	const theta = sizePc / Math.max(distancePc, 1e-9);
	const t = Math.min(
		Math.max((theta - CLUSTER_WHOLE_RAD) / (CLUSTER_GONE_RAD - CLUSTER_WHOLE_RAD), 0),
		1
	);
	return 1 - t * t * (3 - 2 * t);
}

/** Light of a dot of core 1 and radius 1 px: the integral of its profile. */
export const DOT_LIGHT = (Math.PI * (1 - Math.exp(-5))) / 5;

/** The light of a star `above` magnitudes over the limit, before the fade
 *  in, in dots of DOT_PX: the core of the dot until it is full, then its
 *  area. The dot draws it up to MAX_DOT_PX. */
export function starEnergy(above: number): number {
	return CORE_AT_LIMIT * 10 ** (0.4 * CONTRAST * above);
}

/** Magnitudes over the limit past which a galaxy's light, or its surface
 *  brightness once it is resolved, grows at GALAXY_CONTRAST instead of
 *  CONTRAST: a galaxy near the camera stays in the screen's range under a
 *  limit set for the galaxies behind it. */
export const GALAXY_KNEE_MAG = 1;
export const GALAXY_CONTRAST = 0.15;

/** The magnitudes over the limit that a galaxy `above` it draws at, its
 *  point by `starDot` and its sprite and card by `galaxyEnergy`. */
export function galaxyAbove(above: number): number {
	const past = Math.max(above - GALAXY_KNEE_MAG, 0);
	return above - past + (GALAXY_CONTRAST / CONTRAST) * past;
}

export const galaxyLightUniforms = {
	uGalaxyAnchor: { value: SPRITE_FULL_PX },
	uGalaxyGrowth: { value: 2 },
	uGalaxyGain: { value: 1 }
};

export function galaxyEnergy(above: number, px: number): number {
	const s = Math.max(px / galaxyLightUniforms.uGalaxyAnchor.value, 1);
	return (
		starEnergy(galaxyAbove(above - 5 * Math.log10(s))) *
		s ** galaxyLightUniforms.uGalaxyGrowth.value *
		galaxyLightUniforms.uGalaxyGain.value
	);
}

/** The fade in (0 to 1) of a star `above` magnitudes over the limit. */
export function starFade(above: number): number {
	const t = Math.min(Math.max(above / FADE_MAG, 0), 1);
	return t * t * (3 - 2 * t);
}

/** Core light (0 to 1, with its fade in) and dot diameter (CSS px) of a star
 *  `above` magnitudes over the limit. The shaders have the same function. */
export function starDot(above: number): { light: number; sizePx: number } {
	const energy = starEnergy(above);
	return {
		light: Math.min(energy, 1) * starFade(above),
		sizePx: Math.min(DOT_PX * Math.sqrt(Math.max(energy, 1)), MAX_DOT_PX)
	};
}

/** `starEnergy`, and `starDot` as (light without the fade in, diameter). */
export const STAR_DOT_GLSL = /* glsl */ `
float starEnergy(float above) {
	return ${CORE_AT_LIMIT.toFixed(3)} * exp2(above * ${(0.4 * CONTRAST * Math.log2(10)).toFixed(5)});
}

float galaxyAbove(float above) {
	float past = max(above - ${GALAXY_KNEE_MAG.toFixed(2)}, 0.0);
	return above - past + ${(GALAXY_CONTRAST / CONTRAST).toFixed(6)} * past;
}

uniform float uGalaxyAnchor;
uniform float uGalaxyGrowth;
uniform float uGalaxyGain;
float galaxyEnergy(float above, float px) {
	float s = max(px / uGalaxyAnchor, 1.0);
	return starEnergy(galaxyAbove(above - 5.0 * log2(s) * 0.30103)) * pow(s, uGalaxyGrowth) * uGalaxyGain;
}

vec2 starDot(float above) {
	float energy = starEnergy(above);
	return vec2(min(energy, 1.0), min(${DOT_PX.toFixed(2)} * sqrt(max(energy, 1.0)), ${MAX_DOT_PX.toFixed(1)}));
}
`;

/** Fade in over the first magnitude over the limit, as `starDot`. */
export const STAR_FADE_GLSL = `smoothstep(0.0, ${FADE_MAG.toFixed(1)}, above)`;

/** The sprite's radius over the PSF's sigma: the profile `exp(-5 r²)` is a Gaussian. */
const RADIUS_PER_SIGMA = Math.sqrt(10);

/** Magnitudes of the star whose light sums to 1 over CSS pixels of `pixelSr`
 *  sr each (`uLightMag`), and of the faintest star drawn, at `exposure` (m²/cd).
 *  The faintest star has the light of a display-level star at the limit, so
 *  the night exposure puts the limit at the skybox's. */
export function exposedMags(exposure: number, pixelSr: number): { unit: number; cut: number } {
	const unit = magnitudeOfIlluminance(pixelSr / exposure);
	return { unit, cut: unit - 2.5 * Math.log10(LIGHT_AT_LIMIT) };
}

/**
 * A dot under the physical exposure, of `light` summed over CSS pixels and a
 * PSF of `psfPx` (CSS px). The sprite's radius in CSS px, and its peak. With
 * `grow`, a peak past 1 widens the dot up to `MAX_DOT_PX`. The light stays
 * the same. The vertex shader has the same function.
 */
export function exposedDot(
	light: number,
	psfPx: number,
	grow: boolean
): { radiusPx: number; peak: number } {
	let radiusPx = psfPx * RADIUS_PER_SIGMA;
	let peak = light / (radiusPx * radiusPx * DOT_LIGHT);
	if (grow && peak > 1) {
		radiusPx = Math.min(radiusPx * Math.sqrt(peak), MAX_DOT_PX / 2);
		peak = light / (radiusPx * radiusPx * DOT_LIGHT);
	}
	return { radiusPx, peak };
}

/** Rows a node hides at once (`uHidden`): exact stars past this draw twice. */
export const HIDDEN_ROWS = 8;
const HIDDEN_VECTORS = HIDDEN_ROWS / 4;
/** The declaration of `uHidden`. */
export const HIDDEN_UNIFORM_GLSL = `uniform ivec4 uHidden[${HIDDEN_VECTORS}];`;

/** GLSL: whether the row `row` (int) is in `uHidden`. */
export function hiddenGlsl(row: string): string {
	return Array.from(
		{ length: HIDDEN_VECTORS },
		(_, k) => `any(equal(ivec4(${row}), uHidden[${k}]))`
	).join(' || ');
}

/** The vertex shader's `exposedDot`. The pick pass keeps the dot of the
 *  display level, which needs no exposure. */
const PHYSICAL_DOT = /* glsl */ `
	if (uPhysical) {
		// Light summed over CSS pixels, from the magnitude that the floor keeps.
		float light = exp2((uLightMag - uLimit + above) * ${(0.4 * Math.log2(10)).toFixed(5)});
		// A colour of unit luminance, so the light is the illuminance.
		light /= max(dot(dustColour(colour, dust), ${LUMA_GLSL}), 1e-3);
		float radius = uPsf * ${RADIUS_PER_SIGMA.toFixed(5)};
		float peak = light / (radius * radius * ${DOT_LIGHT.toFixed(5)});
		if (uGrow && peak > 1.0) {
			radius = min(radius * sqrt(peak), ${(MAX_DOT_PX / 2).toFixed(1)});
			peak = light / (radius * radius * ${DOT_LIGHT.toFixed(5)});
		}
		core = peak;
		pointSize = 2.0 * radius * uPixelRatio;
	}
`;

/**
 * Built for each material, because the depth mode is set when three boots.
 * The pick pass draws with this same shader, so it tests and sizes a star as
 * the draw does; `pick` only adds the star's pick-id.
 */
export const starVertexShader = (pick = false): string => /* glsl */ `
uniform float uLimit;
uniform float uPixelRatio;
uniform float uGain;
uniform bool uPhysical;
uniform float uLightMag;
uniform float uPsf;
uniform bool uGrow;
uniform float uFade;
uniform float uFloor;
uniform float uDistancePc;
uniform vec3 uTint;
${HIDDEN_UNIFORM_GLSL}
uniform highp sampler2DArray uDustCam;
uniform highp sampler2DArray uDustSun;
uniform highp mat3 uDustAxes;
uniform highp vec3 uDustOrigin;
uniform highp float uDustShare;
uniform highp float uDustNode;
uniform highp vec3 uStarBase;
uniform int uShareRow;
uniform float uRowShare;
uniform bool uRedshift;
uniform highp sampler2D uGalaxyLight;
attribute float mag;
attribute float fadeSize;
attribute vec3 starColour;
attribute float dustBound;
attribute float restColour;
#ifdef GALAXY_SHAPES
uniform float uShapeShare;
uniform vec2 uViewportPx;
uniform highp sampler2D uGalaxyViews;
attribute float shapeRadius;
attribute vec4 shapeTilt;
#endif
varying vec3 vColour;
${pick ? 'uniform highp uint uPickBase;\nflat varying highp uint vPick;' : ''}
${DUST_COLUMN_GLSL}
${CLOUD_DUST_GLSL}
${DUST_COLOUR_GLSL}
${GALAXY_LIGHT_GLSL}
${GALAXY_SHAPE_GLSL}
${STAR_DOT_GLSL}

void main() {
	${pick ? 'vPick = uPickBase + uint(gl_VertexID);' : ''}
	vec4 mv = modelViewMatrix * vec4(position, 1.0);
	float pc = uDistancePc > 0.0 ? uDistancePc : length(mv.xyz) / ${PC_SCENE.toFixed(4)};
	// The catalogue magnitude holds the Sun's dust. A star takes the change.
	highp float dust = uDustNode;
	if (uDustShare > 0.0 && mv.z < 0.0) {
		highp vec3 star = uDustAxes * (uStarBase + position);
		dust += uDustShare * (dustColumn(uDustCam, uDustOrigin, star - uDustOrigin) - dustColumn(uDustSun, vec3(0.0), star));
	}
	if (uCloudCount > 0 && mv.z < 0.0) dust += cloudDust(uCloudAxes * (uStarBase + position));
	// A gain past what the star's colour and brightness allow is an error of the nest.
	dust = max(dust, -dustBound * ${BOUND_MAX.toFixed(1)});
	float m = mag + 5.0 * log2(max(pc, 1e-9)) * 0.30103 - 5.0 + ${K_G.toFixed(3)} * dust;
	vec3 colour = starColour;
	if (uRedshift) {
		bool own = restColour > ${(NO_REST_COLOUR + 1).toFixed(1)};
		vec4 light = galaxyLight(uGalaxyLight, own ? restColour : ${TYPICAL_REST_GR.toFixed(3)}, pc * 1e-6);
		m += light.a;
		if (own) colour = light.rgb;
	}
	// The mag of a galaxy's dust view table (galaxyViewDust).
	float viewDust = 0.0;
#ifdef GALAXY_SHAPES
	// The share of the light that the sprite draws.
	float sprite = 0.0;
	// The Milky Way's row draws its point alone.
	if (shapeRadius > 0.0 && gl_VertexID != uShareRow) {
		vec3 axis = normalize(mat3(modelViewMatrix) * shapeTilt.xyz);
		vec3 earth = normalize(mat3(modelViewMatrix) * (uStarBase + position));
		m += uShapeShare * galaxyTilt(shapeTilt, axis, normalize(mv.xyz), earth);
		viewDust = uShapeShare * galaxyViewDust(uGalaxyViews, shapeTilt, axis, normalize(mv.xyz), earth);
		float px = 2.0 * shapeRadius / pc * projectionMatrix[1][1] * 0.5 * uViewportPx.y / uPixelRatio;
		sprite = uShapeShare * galaxySpriteShare(px);
	}
#endif
	float above = max(uLimit - m, uFloor);
	bool hidden = ${hiddenGlsl('gl_VertexID')};
	if (above <= 0.0 || mv.z >= 0.0 || hidden) {
		// Too faint, behind the camera, or drawn on its own: put it off screen.
		gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
		gl_PointSize = 0.0;
		vColour = vec3(0.0);
		return;
	}
	float fade = ${STAR_FADE_GLSL} * uFade;
	// A cluster's half-light radius in pc; 0 for a row that never fades (clusterPointShare).
	if (fadeSize > 0.0) {
		fade *= 1.0 - smoothstep(${CLUSTER_WHOLE_RAD.toExponential(6)}, ${CLUSTER_GONE_RAD.toExponential(6)}, fadeSize / max(pc, 1e-9));
	}
	if (gl_VertexID == uShareRow) fade *= uRowShare;
	${pick ? '' : '#ifdef GALAXY_SHAPES\n\tfade *= 1.0 - sprite;\n#endif'}
	// Past a full core, the dot grows.
	vec2 spot = starDot(uRedshift ? galaxyAbove(above) - viewDust / ${CONTRAST.toFixed(2)} : above);
	float core = spot.x;
	float pointSize = spot.y * uPixelRatio;
	${pick ? '' : PHYSICAL_DOT}
	vColour = dustColour(colour, dust) * uTint * core * fade * uGain;
	vColour = min(vColour, ${HDR_MOST.toFixed(1)});
	gl_Position = projectionMatrix * mv;
	// Past the far plane a star stays on it, behind everything else.
	${clampToFarGlsl()}
	gl_PointSize = pointSize;
}
`;

const FRAGMENT = /* glsl */ `
varying vec3 vColour;

void main() {
	vec2 c = gl_PointCoord * 2.0 - 1.0;
	float r2 = dot(c, c);
	if (r2 > 1.0) discard;
	gl_FragColor = vec4(vColour * exp(-5.0 * r2), 1.0);
}
`;

/** Least light (linear, of 1) that a pick takes as a drawn star. A fainter
 *  fragment is under one step of an 8-bit screen. */
const PICK_MIN_LIGHT = 1 / 255;

/** Writes the pick-id where the star puts light. Where dots overlap, the
 *  depth test keeps the brighter light, as the screen shows it. */
const pickFragment = (): string => /* glsl */ `
varying vec3 vColour;
flat varying highp uint vPick;

void main() {
	vec2 c = gl_PointCoord * 2.0 - 1.0;
	float r2 = dot(c, c);
	if (r2 > 1.0) discard;
	float light = max(vColour.r, max(vColour.g, vColour.b)) * exp(-5.0 * r2);
	if (light < ${PICK_MIN_LIGHT.toFixed(6)}) discard;
	gl_FragDepth = ${isReversedDepth() ? 'light / (1.0 + light)' : '1.0 / (1.0 + light)'};
	gl_FragColor = vec4(
		float(vPick & 255u),
		float((vPick >> 8) & 255u),
		float((vPick >> 16) & 255u),
		float(vPick >> 24)
	) / 255.0;
}
`;

/** No floor: a star under the limit draws nothing. */
export const NO_FLOOR = -1e9;

/** Keeps the selected star visible even below the magnitude limit. */
export const FOCUS_FLOOR_MAG = 3;

/** Shared exposure keeps local stars and catalogue nodes on the same brightness scale.
 *  `shapes` draws galaxy rows that have shape attributes (`shapeRadius`,
 *  `shapeTilt`), with the share `uShapeShare` of the node's shapes. */
export function makeStarMaterial(
	shared: StarUniforms,
	floor = NO_FLOOR,
	shapes = false
): ShaderMaterial {
	const material = new ShaderMaterial({
		defines: shapes ? { GALAXY_SHAPES: '' } : {},
		uniforms: {
			...shared,
			uFade: { value: 0 },
			uFloor: { value: floor },
			// A local star's proxy must retain its true photometric distance.
			uDistancePc: { value: 0 },
			uTint: { value: new Vector3(1, 1, 1) },
			// The change of dust column of a node with no sky map.
			uDustNode: { value: 0 },
			// Tree position that `position` starts from.
			uStarBase: { value: new Vector3() },
			// Rows drawn on their own, -1 for none.
			uHidden: { value: new Int32Array(HIDDEN_ROWS).fill(-1) },
			// The row that draws `uRowShare` of its light, -1 for none.
			uShareRow: { value: -1 },
			uRowShare: { value: 1 },
			uShapeShare: { value: 0 }
		},
		vertexShader: starVertexShader(),
		fragmentShader: FRAGMENT,
		blending: CustomBlending,
		blendEquation: AddEquation,
		blendSrc: OneMinusDstColorFactor,
		blendDst: OneFactor,
		transparent: true,
		depthTest: true,
		depthWrite: false
	});
	// Screen blending holds a dense field under 1. Exposed light over 1 adds, as its screen blend is negative.
	material.onBeforeRender = () => {
		material.blendSrc = material.uniforms.uPhysical.value ? OneFactor : OneMinusDstColorFactor;
	};
	return material;
}

/**
 * The pick material of a drawn star material: its own uniform objects, so the
 * limit, fade, floor and hidden row are the ones the stars last drew with.
 * Rows take pick-ids from `base`. The pick target has one pixel per CSS pixel.
 */
export function makeStarPickMaterial(draw: ShaderMaterial, base: number): ShaderMaterial {
	return new ShaderMaterial({
		defines: { ...draw.defines },
		uniforms: {
			...draw.uniforms,
			uPixelRatio: { value: 1 },
			uPickBase: { value: base }
		},
		vertexShader: starVertexShader(true),
		fragmentShader: pickFragment(),
		blending: NoBlending,
		depthTest: true,
		depthWrite: true
	});
}
