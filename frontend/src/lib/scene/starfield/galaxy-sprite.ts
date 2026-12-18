/**
 * The level-1 sprite of a galaxy: one instanced quad per galaxy of a `gx`
 * node with a shape, drawn from a half-light diameter of SPRITE_FROM_PX on.
 * It takes the light its point hands over (`galaxy-shape.ts`), so its colour,
 * redshift and dimming are the point's (`galaxyLight`).
 *
 * A disc is a thick exponential disc and a Sérsic bulge, an elliptical a
 * Sérsic spheroid facing the camera, each of the n and size of its row
 * (`galaxy-shape.ts`). Each profile is a mixture of Gaussians, and the
 * bulges of all n share one set of variances, with the weights interpolated
 * in log n (`data/scripts/fit_galaxy_profile_mixtures.py`; enclosed light
 * within 0.2% for the disc; for a bulge within 2% to n = 4, 9% at n = 8). Each 3D Gaussian is
 * homoeoidal, so its projection is exact: the covariance J Σ Jᵀ with J the
 * Jacobian of the projection at the centre. The disc's is
 * r_e² [(I − n nᵀ) + q² n nᵀ], with n its normal and q its thickness; the
 * bulge's the same with BULGE_FLATTENING and the bulge's own radius.
 * Each Gaussian is blurred by the point's own dot, so a small sprite has the
 * point's look. The size and tilt are true from the camera; the projection is
 * linear at the centre, so a galaxy near the camera is drawn flat.
 *
 * The sprite's light is the point's before the dot's caps, and past
 * SPRITE_FULL_PX its surface brightness over its area (`galaxyEnergy`). The rows that `uHidden` names draw no
 * sprite here: an exact object draws its own. Nor does the Milky Way's row
 * (`uShareRow`). A row in `uCardRows` leaves its share in `uCardShares` to
 * its card (`galaxy-card.ts`).
 *
 * The disc radius is the galaxy's half-light radius: a disc with a big bulge
 * draws a little too wide.
 */

import {
	AddEquation,
	BufferAttribute,
	BufferGeometry,
	CustomBlending,
	InstancedBufferAttribute,
	InstancedBufferGeometry,
	Mesh,
	OneFactor,
	OneMinusDstColorFactor,
	ShaderMaterial,
	Vector3,
	type IUniform
} from 'three';
import { clampToFarGlsl } from '#lib/scene/setup/depth-mode.ts';
import { GALAXY_LIGHT_GLSL, NO_REST_COLOUR, TYPICAL_REST_GR } from './galaxy-light';
import {
	GALAXY_SHAPE_GLSL,
	SPRITE_FROM_PX,
	TYPE_ELLIPTICAL,
	spriteShare,
	type ShapeRows
} from './galaxy-shape';
import {
	CONTRAST,
	DOT_LIGHT,
	DOT_PX,
	HIDDEN_ROWS,
	HIDDEN_UNIFORM_GLSL,
	galaxyLightUniforms,
	STAR_DOT_GLSL,
	STAR_FADE_GLSL,
	hiddenGlsl,
	galaxyAbove,
	galaxyEnergy,
	starDot,
	starFade,
	type StarUniforms
} from './material';
import { PC_SCENE } from './tree';

/** Exponential disc, unit half-light radius: weights and variances. */
export const DISC_WEIGHTS = [0.048518, 0.237914, 0.476127, 0.237441];
export const DISC_VARIANCES = [0.059632, 0.275022, 0.874339, 2.395299];
/** The bulges' Gaussians, unit half-light radius: the variances that every
 *  n shares, and the weights at each n of BULGE_N, BULGE_N_STEPS per factor
 *  of 2 from BULGE_N_FROM. A bulge takes the weights interpolated linearly
 *  in log n between its two, held at the ends. */
export const BULGE_N_FROM = 0.5;
export const BULGE_N_STEPS = 2;
export const BULGE_VARIANCES = [
	1.3892314e-3, 1.9703973e-2, 1.4812268e-1, 7.4090185e-1, 3.2004044, 2.3833448e1
];
export const BULGE_WEIGHTS = [
	[0, 0, 0.011377, 0.988623, 0, 0],
	[0, 0, 0.083381, 0.813086, 0.103533, 0],
	[0, 0.009141, 0.152741, 0.623769, 0.214349, 0],
	[0.001302, 0.033346, 0.202162, 0.462043, 0.291309, 0.009838],
	[0.005551, 0.061992, 0.222707, 0.346383, 0.304866, 0.058501],
	[0.017564, 0.092945, 0.222628, 0.26886, 0.28258, 0.115423],
	[0.039903, 0.121068, 0.21065, 0.218336, 0.245691, 0.164351],
	[0.071232, 0.142756, 0.194241, 0.184958, 0.208511, 0.198302],
	[0.107097, 0.156938, 0.178079, 0.162316, 0.177278, 0.218292]
];
export const BULGE_N = BULGE_WEIGHTS.map((_, k) => BULGE_N_FROM * 2 ** (k / BULGE_N_STEPS));
/** Intrinsic axis ratio of a bulge: the median of edge-on bulges in J
 *  (Mosenkov, Sotnikova & Reshetnikov 2010). */
export const BULGE_FLATTENING = 0.63;
/** Half-light radius over scale length of an exponential disc. */
const DISC_HALF_LIGHT = 1.6783;
/** Light (per device px², of 1) under which the quad ends: a quarter of an
 *  8-bit step. */
const EDGE_LIGHT = 0.25 / 255;
/** Rows of a node whose cards take light at once. */
export const CARD_ROWS = 4;
/** Largest half side of a quad, in view heights. */
const MAX_QUAD = 2;
/** How far a sprite's light reaches from its centre, in half-light radii:
 *  6 σ of its widest Gaussian, with a bulge no wider than the galaxy. */
export const SPRITE_REACH = 6 * Math.sqrt(Math.max(...DISC_VARIANCES, ...BULGE_VARIANCES));

/** The bulge weights of Sérsic index `n`, as the shader takes them. */
export function bulgeWeights(n: number): number[] {
	const last = BULGE_N.length - 1;
	const at = Math.min(Math.max(Math.log2(n / BULGE_N_FROM) * BULGE_N_STEPS, 0), last);
	const k = Math.min(Math.floor(at), last - 1);
	const t = at - k;
	return BULGE_WEIGHTS[k].map((w, j) => w + t * (BULGE_WEIGHTS[k + 1][j] - w));
}

/** Gaussians a, the weight over 2π √det, and 1 / det of each, for a
 *  covariance `m` (m11, m12, m22, device px²) blurred by `blur` (px²). The
 *  shader has the same sums. */
export function spriteComponents(
	m: [number, number, number],
	blur: number,
	weights: readonly number[],
	variances: readonly number[]
): { amplitude: number[]; inverse: number[] } {
	const trace = m[0] + m[2];
	const det = m[0] * m[2] - m[1] * m[1];
	const amplitude: number[] = [];
	const inverse: number[] = [];
	weights.forEach((w, k) => {
		const v = variances[k];
		const d = v * v * det + v * blur * trace + blur * blur;
		amplitude.push(w / (2 * Math.PI * Math.sqrt(d)));
		inverse.push(1 / d);
	});
	return { amplitude, inverse };
}

/** Light per device px² at offset (x, y) of `spriteComponents`. */
export function spriteLight(
	m: [number, number, number],
	blur: number,
	variances: readonly number[],
	components: { amplitude: number[]; inverse: number[] },
	x: number,
	y: number
): number {
	const q = m[2] * x * x - 2 * m[1] * x * y + m[0] * y * y;
	const r = x * x + y * y;
	let light = 0;
	components.amplitude.forEach((a, k) => {
		light += a * Math.exp(-0.5 * components.inverse[k] * (variances[k] * q + blur * r));
	});
	return light;
}

/** The total light (device px², of 1) that an extended image of a galaxy
 *  draws in place of its point, `above` magnitudes over the limit with a
 *  half-light diameter of `px` CSS px: the point's before the caps of its
 *  dot, grown past the full handover. */
export function extendedLight(above: number, px: number, pixelRatio = 1): number {
	const full = ((DOT_PX * pixelRatio) / 2) ** 2 * DOT_LIGHT * starFade(above);
	return galaxyEnergy(above, px) * full;
}

/** The total light (device px², of 1) that a galaxy's point and sprite
 *  draw, `above` magnitudes over the limit with a half-light diameter of `px`
 *  CSS px. The point and sprite shaders draw the same. */
export function handoverLight(
	above: number,
	px: number,
	pixelRatio = 1
): { point: number; sprite: number } {
	const spot = starDot(galaxyAbove(above));
	const radius = (spot.sizePx * pixelRatio) / 2;
	const share = spriteShare(px);
	const point = (1 - share) * spot.light * radius * radius * DOT_LIGHT;
	return { point, sprite: share * extendedLight(above, px, pixelRatio) };
}

const glslList = (values: readonly number[]) => values.map((v) => v.toExponential(6)).join(', ');

/** The fragment's sum over the components `{prefix}{k}` (amplitude, 1 / det)
 *  with the quadratic form `q`. */
function sums(prefix: string, variances: readonly number[], q: string): string {
	return variances
		.map((v, k) => {
			const at = `${prefix}${k}`;
			return `light += ${at}.x * exp(-0.5 * ${at}.y * (${v.toExponential(6)} * ${q} + blur * r2));`;
		})
		.join('\n\t\t');
}

/** Vertex code that sets `out` to the half width along unit `e`. */
function reachCode(e: string, out: string): string {
	const edge = EDGE_LIGHT.toExponential(6);
	const lines = [
		`{ float alongD = dot(${e} * ${e}, md.xz) + 2.0 * ${e}.x * ${e}.y * md.y;`,
		`float alongB = dot(${e} * ${e}, mb.xz) + 2.0 * ${e}.x * ${e}.y * mb.y;`
	];
	for (const [name, variances, along] of [
		['disc', DISC_VARIANCES, 'alongD'],
		['bulge', BULGE_VARIANCES, 'alongB']
	] as const) {
		variances.forEach((v, k) => {
			const peak = `${name}${k}.x * brightest`;
			lines.push(
				`if (${peak} > ${edge}) ${out} = max(${out}, sqrt(2.0 * log(${peak} / ${edge}) * (${v.toExponential(6)} * ${along} + blur)));`
			);
		});
	}
	return lines.join('\n\t') + ' }';
}

// Built per material: the far clamp follows the depth mode, set after this module loads.
const vertexShader = (): string => /* glsl */ `
uniform float uLimit;
uniform float uPixelRatio;
uniform float uGain;
uniform float uFade;
uniform float uShapeShare;
uniform float uFloor;
${HIDDEN_UNIFORM_GLSL}
uniform int uShareRow;
uniform int uCardRows[${CARD_ROWS}];
uniform float uCardShares[${CARD_ROWS}];
uniform bool uRedshift;
uniform highp sampler2D uGalaxyLight;
uniform highp sampler2D uGalaxyViews;
uniform highp vec3 uStarBase;
uniform vec2 uViewportPx;
attribute vec3 centre;
attribute float mag;
attribute float restColour;
attribute vec3 starColour;
attribute vec4 shape;
attribute vec2 bulgeShape;
attribute vec4 tilt;
attribute float row;
varying vec2 vPix;
${DISC_VARIANCES.map((_, k) => `flat varying vec2 vDisc${k};`).join('\n')}
${BULGE_VARIANCES.map((_, k) => `flat varying vec2 vBulge${k};`).join('\n')}
flat varying vec3 vDiscAdj;
flat varying vec3 vBulgeAdj;
flat varying vec4 vColour;
${GALAXY_LIGHT_GLSL}
${GALAXY_SHAPE_GLSL}
${STAR_DOT_GLSL}

const float DISC_W[${DISC_WEIGHTS.length}] = float[](${glslList(DISC_WEIGHTS)});
const float DISC_V[${DISC_VARIANCES.length}] = float[](${glslList(DISC_VARIANCES)});
const float BULGE_W[${BULGE_WEIGHTS.length * BULGE_VARIANCES.length}] = float[](${glslList(BULGE_WEIGHTS.flat())});
const float BULGE_V[${BULGE_VARIANCES.length}] = float[](${glslList(BULGE_VARIANCES)});

// The covariance (m11, m12, m22) of r² [(I − n nᵀ) + q² n nᵀ] seen through the Jacobian rows a and b.
vec3 projected(vec3 a, vec3 b, vec3 n, float q) {
	float k = 1.0 - q * q;
	float an = dot(a, n);
	float bn = dot(b, n);
	return vec3(dot(a, a) - k * an * an, dot(a, b) - k * an * bn, dot(b, b) - k * bn * bn);
}

// (amplitude, 1 / det) of a component of weight w and variance v.
vec2 component(float w, float v, vec3 m, float blur) {
	float det = v * v * (m.x * m.z - m.y * m.y) + v * blur * (m.x + m.z) + blur * blur;
	return vec2(w * 0.1591549 * inversesqrt(det), 1.0 / det);
}

void main() {
	gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
	int at = int(row + 0.5);
	if (at == uShareRow || ${hiddenGlsl('at')}) return;
	vec4 mv = modelViewMatrix * vec4(centre, 1.0);
	float depth = -mv.z;
	if (depth <= 0.0) return;
	float d = length(mv.xyz);
	float pc = d / ${PC_SCENE.toFixed(4)};
	float m = mag + 5.0 * log2(max(pc, 1e-9)) * 0.30103 - 5.0;
	vec3 colour = starColour;
	if (uRedshift) {
		bool own = restColour > ${(NO_REST_COLOUR + 1).toFixed(1)};
		vec4 light = galaxyLight(uGalaxyLight, own ? restColour : ${TYPICAL_REST_GR.toFixed(3)}, pc * 1e-6);
		m += light.a;
		if (own) colour = light.rgb;
	}
	float pxPerRad = projectionMatrix[1][1] * 0.5 * uViewportPx.y;
	float px = 2.0 * shape.x / pc * pxPerRad / uPixelRatio;
	vec3 axis = normalize(mat3(modelViewMatrix) * tilt.xyz);
	vec3 sight = mv.xyz / d;
	vec3 earth = normalize(mat3(modelViewMatrix) * (uStarBase + centre));
	m += uShapeShare * galaxyTilt(tilt, axis, sight, earth);
	float viewDust = uShapeShare * galaxyViewDust(uGalaxyViews, tilt, axis, sight, earth);
	float above = max(uLimit - m, uFloor);
	float share = uShapeShare * galaxySpriteShare(px);
	for (int k = 0; k < ${CARD_ROWS}; k++) {
		if (uCardRows[k] == at) share *= 1.0 - uCardShares[k];
	}
	if (above <= 0.0 || share <= 0.0) return;
	float dotPx = starDot(galaxyAbove(above) - viewDust / ${CONTRAST.toFixed(2)}).y * uPixelRatio;
	// The point's light (device px², of 1) before the caps of its dot, grown past the full handover.
	float fullPx = ${DOT_PX.toFixed(2)} * uPixelRatio;
	float light = share * galaxyEnergy(above, px) * exp2(-1.32877 * viewDust) * ${STAR_FADE_GLSL} * uFade * uGain
		* 0.25 * fullPx * fullPx * ${DOT_LIGHT.toFixed(6)};
	// The dot's profile exp(−5 r² / R²) is a Gaussian of variance R² / 10.
	float blur = 0.025 * dotPx * dotPx;

	// Jacobian rows of the projection at the centre, device px per half-light radius.
	float k = pxPerRad * shape.x * ${PC_SCENE.toFixed(4)} / depth;
	vec3 ja = k * vec3(1.0, 0.0, mv.x / depth);
	vec3 jb = k * vec3(0.0, 1.0, mv.y / depth);
	float q = shape.y;
	float bulge = shape.z;
	int kind = int(shape.w + 0.5);
	// The bulge weights at n, linear in log n between two of BULGE_N.
	float nAt = clamp(log2(bulgeShape.x / ${BULGE_N_FROM.toFixed(3)}) * ${BULGE_N_STEPS.toFixed(1)}, 0.0, ${(BULGE_N.length - 1).toFixed(1)});
	int nLow = min(int(nAt), ${BULGE_N.length - 2});
	float nT = nAt - float(nLow);
	vec3 md;
	vec3 mb;
	if (kind == ${TYPE_ELLIPTICAL}) {
		// A spheroid facing the camera, its major axis across the sight; any
		// direction across it when the sight is along the axis.
		vec3 across = axis - dot(axis, sight) * sight;
		if (dot(across, across) < 1e-8) across = cross(sight, abs(sight.x) < 0.9 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 1.0, 0.0));
		vec3 major = normalize(across);
		vec3 minor = cross(sight, major);
		vec2 pa = vec2(dot(ja, major), dot(jb, major));
		vec2 pb = vec2(dot(ja, minor), dot(jb, minor));
		mb = vec3(pa.x * pa.x, pa.x * pa.y, pa.y * pa.y) + q * q * vec3(pb.x * pb.x, pb.x * pb.y, pb.y * pb.y);
		md = mb;
		bulge = 1.0;
	} else {
		md = projected(ja, jb, axis, q);
		float rb = bulgeShape.y / ${DISC_HALF_LIGHT.toFixed(4)};
		mb = rb * rb * projected(ja, jb, axis, ${BULGE_FLATTENING.toFixed(3)});
	}
	${DISC_WEIGHTS.map((_, k) => `vec2 disc${k} = component(DISC_W[${k}] * (1.0 - bulge) * light, DISC_V[${k}], md, blur);`).join('\n\t')}
	${BULGE_VARIANCES.map((_, k) => `vec2 bulge${k} = component(mix(BULGE_W[nLow * ${BULGE_VARIANCES.length} + ${k}], BULGE_W[nLow * ${BULGE_VARIANCES.length} + ${BULGE_VARIANCES.length + k}], nT) * bulge * light, BULGE_V[${k}], mb, blur);`).join('\n\t')}
	${DISC_WEIGHTS.map((_, k) => `vDisc${k} = disc${k};`).join('\n\t')}
	${BULGE_VARIANCES.map((_, k) => `vBulge${k} = bulge${k};`).join('\n\t')}
	vDiscAdj = vec3(md.z, -md.y, md.x);
	vBulgeAdj = vec3(mb.z, -mb.y, mb.x);
	vColour = vec4(colour, blur);

	// The quad: on the axes of the light's covariance, out to where every
	// component is under the edge light. A component's ellipse reaches
	// t √(eᵀ M e) along e.
	vec3 cov = md + mb;
	float angle = 0.5 * atan(2.0 * cov.y, cov.x - cov.z);
	vec2 e1 = vec2(cos(angle), sin(angle));
	vec2 e2 = vec2(-e1.y, e1.x);
	float brightest = max(colour.r, max(colour.g, colour.b)) * ${(DISC_WEIGHTS.length + BULGE_VARIANCES.length).toFixed(1)};
	float h1 = 0.0;
	float h2 = 0.0;
	${reachCode('e1', 'h1')}
	${reachCode('e2', 'h2')}
	float cap = ${MAX_QUAD.toFixed(1)} * uViewportPx.y;
	h1 = min(h1, cap);
	h2 = min(h2, cap);
	if (h1 <= 0.0 || h2 <= 0.0) return;
	vPix = position.x * h1 * e1 + position.y * h2 * e2;
	// w is the depth in scene units, up to 1e20: SwiftShader interpolates
	// vPix wrongly across such a quad, so the quad is put at w 1.
	gl_Position = projectionMatrix * mv;
	gl_Position /= gl_Position.w;
	gl_Position.xy += vPix * 2.0 / uViewportPx;
	${clampToFarGlsl()}
}
`;

const FRAGMENT = /* glsl */ `
varying vec2 vPix;
${DISC_VARIANCES.map((_, k) => `flat varying vec2 vDisc${k};`).join('\n')}
${BULGE_VARIANCES.map((_, k) => `flat varying vec2 vBulge${k};`).join('\n')}
flat varying vec3 vDiscAdj;
flat varying vec3 vBulgeAdj;
flat varying vec4 vColour;

void main() {
	float x = vPix.x;
	float y = vPix.y;
	float r2 = x * x + y * y;
	float blur = vColour.a;
	float light = 0.0;
	// An elliptical has no disc.
	if (vDisc${DISC_WEIGHTS.length - 1}.x > 0.0) {
		float qd = vDiscAdj.x * x * x + 2.0 * vDiscAdj.y * x * y + vDiscAdj.z * y * y;
		${sums('vDisc', DISC_VARIANCES, 'qd')}
	}
	float qb = vBulgeAdj.x * x * x + 2.0 * vBulgeAdj.y * x * y + vBulgeAdj.z * y * y;
	${sums('vBulge', BULGE_VARIANCES, 'qb')}
	gl_FragColor = vec4(vColour.rgb * light, 1.0);
}
`;

/** The uniforms of the points that the sprites take theirs from: they share
 *  these objects. */
export interface SpriteUniforms {
	uFade: IUniform<number>;
	uShapeShare: IUniform<number>;
	uFloor: IUniform<number>;
	/** Rows whose sprite draws elsewhere. */
	uHidden: IUniform<Int32Array>;
	/** The Milky Way's row, which draws no sprite; −1 for none. */
	uShareRow: IUniform<number>;
	/** Rows whose card takes a share of the light, −1 for none, and the shares. */
	uCardRows: IUniform<Int32Array>;
	uCardShares: IUniform<Float32Array>;
}

/** No row: the uniforms of sprites that hide none and draw no card. */
export function noRows(): Pick<
	SpriteUniforms,
	'uHidden' | 'uShareRow' | 'uCardRows' | 'uCardShares'
> {
	return {
		uHidden: { value: new Int32Array(HIDDEN_ROWS).fill(-1) },
		uShareRow: { value: -1 },
		uCardRows: { value: new Int32Array(CARD_ROWS).fill(-1) },
		uCardShares: { value: new Float32Array(CARD_ROWS) }
	};
}

/** A node's sprites: instances ordered by half-light radius, largest first,
 *  so that a count draws the galaxies that can span SPRITE_FROM_PX. */
export interface GalaxySprites {
	mesh: Mesh<InstancedBufferGeometry, ShaderMaterial>;
	/** Half-light radius (pc) of each instance, in draw order. */
	radiusPc: Float32Array;
	/** How far (pc) the light of a sprite reaches from its galaxy's centre:
	 *  SPRITE_REACH half-light radii, more for a bulge wider than its galaxy. */
	reachPc: number;
}

/**
 * The sprites of a node's galaxies with a shape, or null for none: of the
 * rows `only`, else of all. `node` holds the point attributes (`position`
 * from `origin`, `mag`, `starColour`, `restColour`). The mesh is at `origin`.
 */
export function makeGalaxySprites(
	node: BufferGeometry,
	shapes: ShapeRows,
	origin: readonly [number, number, number],
	shared: StarUniforms,
	own: SpriteUniforms,
	only?: readonly number[]
): GalaxySprites | null {
	const order: number[] = [];
	for (const i of only ?? shapes.radiusPc.keys()) if (shapes.radiusPc[i] > 0) order.push(i);
	const n = order.length;
	if (n === 0) return null;
	const position = (node.getAttribute('position') as BufferAttribute).array as Float32Array;
	const mag = (node.getAttribute('mag') as BufferAttribute).array as Float32Array;
	const starColour = (node.getAttribute('starColour') as BufferAttribute).array as Uint8Array;
	const restColour = (node.getAttribute('restColour') as BufferAttribute).array as Float32Array;
	const centre = new Float32Array(3 * n);
	const mags = new Float32Array(n);
	const rest = new Float32Array(n);
	const colour = new Uint8Array(3 * n);
	const shape = new Float32Array(4 * n);
	const bulgeShape = new Float32Array(2 * n);
	const tilt = new Int16Array(4 * n);
	const row = new Float32Array(n);
	order.sort((a, b) => shapes.radiusPc[b] - shapes.radiusPc[a]);
	const radiusPc = new Float32Array(n);
	let reachPc = 0;
	for (const [at, i] of order.entries()) {
		radiusPc[at] = shapes.radiusPc[i];
		centre.set(position.subarray(3 * i, 3 * i + 3), 3 * at);
		colour.set(starColour.subarray(3 * i, 3 * i + 3), 3 * at);
		tilt.set(shapes.tilt.subarray(4 * i, 4 * i + 4), 4 * at);
		mags[at] = mag[i];
		rest[at] = restColour[i];
		shape[4 * at] = shapes.radiusPc[i];
		shape[4 * at + 1] = shapes.thickness[i];
		shape[4 * at + 2] = shapes.bulge[i];
		shape[4 * at + 3] = shapes.type[i];
		bulgeShape[2 * at] = shapes.bulgeIndex[i];
		bulgeShape[2 * at + 1] = shapes.bulgeRatio[i];
		row[at] = i;
		const wide = Math.max(1, shapes.bulgeRatio[i] / DISC_HALF_LIGHT);
		reachPc = Math.max(reachPc, shapes.radiusPc[i] * SPRITE_REACH * wide);
	}
	const geometry = new InstancedBufferGeometry();
	geometry.setAttribute(
		'position',
		new BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, -1, 1, 0, 1, 1, 0]), 3)
	);
	geometry.setIndex([0, 1, 2, 2, 1, 3]);
	geometry.setAttribute('centre', new InstancedBufferAttribute(centre, 3));
	geometry.setAttribute('mag', new InstancedBufferAttribute(mags, 1));
	geometry.setAttribute('restColour', new InstancedBufferAttribute(rest, 1));
	geometry.setAttribute('starColour', new InstancedBufferAttribute(colour, 3, true));
	geometry.setAttribute('shape', new InstancedBufferAttribute(shape, 4));
	geometry.setAttribute('bulgeShape', new InstancedBufferAttribute(bulgeShape, 2));
	geometry.setAttribute('tilt', new InstancedBufferAttribute(tilt, 4, true));
	geometry.setAttribute('row', new InstancedBufferAttribute(row, 1));
	geometry.instanceCount = n;
	const material = new ShaderMaterial({
		uniforms: {
			uLimit: shared.uLimit,
			uPixelRatio: shared.uPixelRatio,
			...galaxyLightUniforms,
			uGain: shared.uGain,
			uRedshift: shared.uRedshift,
			uGalaxyLight: shared.uGalaxyLight,
			uGalaxyViews: shared.uGalaxyViews,
			uViewportPx: shared.uViewportPx,
			uStarBase: { value: new Vector3(...origin) },
			...own
		},
		vertexShader: vertexShader(),
		fragmentShader: FRAGMENT,
		// Screen blending, as the points.
		blending: CustomBlending,
		blendEquation: AddEquation,
		blendSrc: OneMinusDstColorFactor,
		blendDst: OneFactor,
		transparent: true,
		depthTest: true,
		depthWrite: false
	});
	const mesh = new Mesh(geometry, material);
	mesh.position.set(...origin);
	mesh.updateMatrix();
	mesh.matrixAutoUpdate = false;
	// Culled with its node against the view cone.
	mesh.frustumCulled = false;
	mesh.name = 'galaxy-sprites';
	return { mesh, radiusPc, reachPc };
}

/** Draw the sprites whose galaxy, `distance` pc away or more, can span
 *  SPRITE_FROM_PX with pixels of `pixelRad`. */
export function showSprites(sprites: GalaxySprites, distance: number, pixelRad: number): void {
	const smallest = (SPRITE_FROM_PX * pixelRad * distance) / 2;
	const radii = sprites.radiusPc;
	let lo = 0;
	let hi = radii.length;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (radii[mid] >= smallest) lo = mid + 1;
		else hi = mid;
	}
	sprites.mesh.geometry.instanceCount = lo;
}

/** The vertex and fragment shaders, for a compile check. */
export const GALAXY_SPRITE_SHADERS = {
	get vertex(): string {
		return vertexShader();
	},
	fragment: FRAGMENT
};
