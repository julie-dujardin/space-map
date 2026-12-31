import { BLOOM_THRESHOLD } from '#lib/scene/lighting.ts';
import { glslFloat } from './cloud-volume-shape';

/**
 * The light of a volumetric cloud, apart from the GPU. A source is the
 * radiance that a unit of optical depth sends to the camera, for a unit
 * irradiance of the light that falls on it. The scene's lights give the
 * irradiance, so the cloud is in the units of the ground and of the flat
 * shell, and takes the same exposure.
 *
 * - Sun, scattered once: the phase of the cloud times the Sun's
 *   transmittance to the point.
 * - Sun, scattered many times: the light that diffuses into the cloud from
 *   its lit face. Its strength is the cosine of the Sun on that face. The
 *   march takes it as the optical depth above the point over the optical
 *   depth to the Sun: in a flat layer, exactly the sine of the Sun's height;
 *   on a side that faces the Sun, near 1. It is even through a skin under
 *   that face, then falls off as a sum of exponentials, steep enough that the
 *   base of a thick cloud is dark within the little optical depth that the
 *   map's opacity gives it. The skin keeps the source near the face of an
 *   element apart close to the face's own radiance, so a ray along a lit face
 *   sees little more than a white Lambert face. A deck has none: there the
 *   fall-off under the face shades its relief.
 * - Its gain makes a flat layer of optical depth τ, under a Sun overhead,
 *   send (1 − e^−τ)/π of the light with the single scattering, seen from
 *   any height: a white Lambert surface of opacity 1 − e^−τ, as the flat
 *   shell draws it. The gain thus depends on the cosine of the view to the
 *   vertical, `muView`: a fall-off with depth alone would brighten a layer
 *   seen at a slant.
 * - Elements: the Sun shines in between those of a texel onto their sides. The
 *   lit sides take about what the shaded ones lose, so the mean stays that of
 *   the flat layer they fade in from. Under a dense cover the diffuse light
 *   spreads through the deck, so the shadow side of a lump in it takes no
 *   less than a flat top. A column whose elements do not resolve is such a
 *   deck ({@link sunDepths}).
 * - Sky and ground: the light of the sky from above and of the ground from
 *   below, each even through the skin and then falling off with the depth
 *   from its face. A thick flat layer sends 1/π of each, from any height.
 *   A column reflects its opacity's share of the ground's light, as the
 *   flat shell reflects the Sun's, so its top lets through only the rest.
 * - Under the cloud: the ground takes the direct light left in the beam and
 *   the diffuse light that the column's base sends, so a shadow is as deep as
 *   the base over it is dark ({@link groundTransmit}).
 *
 * Each function has a GLSL twin in {@link CLOUD_LIGHT_GLSL}, by the same name.
 * `cloud-light.test.ts` runs both and integrates flat layers to check the gains.
 */

/** Asymmetry of the forward and the back lobe of the phase, and the back lobe's share. */
const PHASE_FORWARD = 0.6;
const PHASE_BACK = -0.3;
const PHASE_BACK_SHARE = 0.3;
/** The diffuse light's fall-off with the depth under the lit face: shares and rates. */
const DIFFUSE_SHARES = [0.65, 0.3, 0.05];
const DIFFUSE_RATES = [2.4, 0.8, 0.15];
/** The sky's and the ground's fall-off with the depth from the top and from the base. */
const AMBIENT_RATE = 0.8;
/** Optical depth under a face through which its light is even. */
const SKIN = 1;
/** Depth that smooths the face's cosine in thin cloud, where it is the Sun's height. */
const FACE_DEPTH = 0.5;
/** Least cosine of the view to the vertical: a ray along a layer sees it as a thick one. */
export const MIN_VIEW = 0.05;
/** Reflectance of the ground under a cloud, for the light on its base. */
export const GROUND_ALBEDO = 0.1;
/** Least sine of the Sun's height for the depth of a flat layer under it. */
export const MIN_SUN = 0.1;
/** Weight of the optical depth to the Sun beyond a flat top's. The map's opacity
 *  saturates, so a drawn cloud holds far less depth than a real one, and its
 *  shadow side would stay as bright as its lit one. */
const SHADE = 2;
/** Most luma of a cloud under the fixed lights, with room for the air's light
 *  over it, so that no cloud blooms, and the luma from which it is held. */
const HELD_MOST = 0.9 * BLOOM_THRESHOLD;
const HELD_FROM = 0.7 * BLOOM_THRESHOLD;

/** The luma that a cloud of luma `luma` shows under the fixed lights. */
export function heldLuma(luma: number): number {
	const room = HELD_MOST - HELD_FROM;
	return luma <= HELD_FROM ? luma : HELD_MOST - room * Math.exp((HELD_FROM - luma) / room);
}
/** Vertical cosines of a view over which it goes from a column's top to its base. */
const VIEW_TURN = 0.2;
/** Mean vertical cosine of the diffuse light on level ground. */
const BASE_VIEW = 2 / 3;

export const LIGHT_CONSTANTS = {
	PHASE_FORWARD,
	PHASE_BACK,
	PHASE_BACK_SHARE,
	DIFFUSE_SHARES,
	DIFFUSE_RATES,
	AMBIENT_RATE,
	SKIN,
	FACE_DEPTH,
	GROUND_ALBEDO,
	BASE_VIEW,
	MIN_VIEW,
	MIN_SUN,
	SHADE,
	VIEW_TURN
};

function hg(mu: number, g: number): number {
	const g2 = g * g;
	return (1 - g2) / (4 * Math.PI * Math.max(1 + g2 - 2 * g * mu, 1e-4) ** 1.5);
}

/** Phase of the cloud per steradian, at the cosine `mu` between the view and the light. */
export function cloudPhase(mu: number): number {
	return (1 - PHASE_BACK_SHARE) * hg(mu, PHASE_FORWARD) + PHASE_BACK_SHARE * hg(mu, PHASE_BACK);
}

/**
 * Cosine of the Sun on the lit face of a cloud, at a point under `tauAbove`
 * of optical depth from its top and `tauSun` from the Sun, with the Sun at
 * sine `sunHeight` over the horizon.
 */
export function faceCosine(tauSun: number, tauAbove: number, sunHeight: number): number {
	const c = (tauAbove + FACE_DEPTH * Math.max(sunHeight, 0)) / (tauSun + FACE_DEPTH);
	return Math.min(Math.max(c, 0), 1);
}

/** Fall-off of the diffuse light at an optical depth `depth` under the lit face, with a skin `skin`. */
export function diffuseFalloff(depth: number, skin: number): number {
	const d = Math.max(depth - skin, 0);
	let sum = 0;
	for (let k = 0; k < 3; k++) sum += DIFFUSE_SHARES[k] * Math.exp(-DIFFUSE_RATES[k] * d);
	return sum;
}

/**
 * Gain of the diffuse source in a cloud whose column has optical depth `tau`,
 * seen at cosine `muView` to the vertical, with a skin `skin`: a flat layer
 * of it, the Sun overhead, then sends (1 − e^−τ)/π with the single
 * scattering. At least 0:
 * thin cloud seen near the horizon scatters more once than a Lambert shell
 * sends in all.
 */
export function diffuseGain(tau: number, muView: number, skin: number): number {
	const t = Math.max(tau, 1e-4);
	const mu = Math.max(muView, MIN_VIEW);
	const single = (cloudPhase(-mu) * -Math.expm1(-(1 + 1 / mu) * t)) / (1 + mu);
	const even = Math.min(t, skin);
	let below = 0;
	for (let k = 0; k < 3; k++) {
		const r = DIFFUSE_RATES[k];
		below += (DIFFUSE_SHARES[k] * -Math.expm1(-(r + 1 / mu) * (t - even))) / (1 + r * mu);
	}
	const diffuse = -Math.expm1(-even / mu) + Math.exp(-even / mu) * below;
	return Math.max((4 * Math.PI * (-Math.expm1(-t) / Math.PI - single)) / diffuse, 0);
}

/**
 * Source of the Sun scattered many times, per unit irradiance, at optical
 * depth `tauSun` from the Sun, on a face of cosine `cosFace`, in a column of
 * optical depth `tauColumn` seen at cosine `muView` to the vertical, as far
 * in a deck as `deck` (see {@link sunDepths}).
 */
export function diffuseSource(
	tauSun: number,
	cosFace: number,
	tauColumn: number,
	muView: number,
	deck: number
): number {
	const skin = SKIN * (1 - deck);
	return (
		(diffuseGain(tauColumn, muView, skin) / (4 * Math.PI)) *
		cosFace *
		diffuseFalloff(tauSun * cosFace, skin)
	);
}

/**
 * Source of an ambient light per unit irradiance on its face, at optical
 * depth `depth` from that face, seen at cosine `muView` to the vertical: the
 * sky's from the top, the ground's from the base.
 */
export function ambientSource(depth: number, muView: number): number {
	const mu = Math.max(muView, MIN_VIEW);
	const deep = (Math.exp(-SKIN / mu) * AMBIENT_RATE * mu) / (1 + AMBIENT_RATE * mu);
	return Math.exp(-AMBIENT_RATE * Math.max(depth - SKIN, 0)) / (Math.PI * (1 - deep));
}

/**
 * Optical depths to the Sun for the single and the diffuse light at a point
 * `tauAbove` under its element's top and `tauSun` from the Sun along the
 * march, with the Sun at sine `sunHeight`, as far in a deck as `deck` (0 to
 * 1: a dense cover, or a column whose elements do not resolve). Apart, the
 * depth over a flat top's weighs `SHADE`. Only the diffuse light takes a lit
 * side's own lesser depth: the single scattering would make a cloud against
 * the Sun glow through. In a deck the diffuse depth is at most the flat top's.
 * In a flat layer both are `tauSun`, for a Sun over `MIN_SUN`.
 */
export function sunDepths(
	tauSun: number,
	tauAbove: number,
	sunHeight: number,
	deck: number
): [number, number] {
	const level = tauAbove / Math.max(sunHeight, MIN_SUN);
	const over = level + SHADE * Math.max(tauSun - level, 0);
	const side = Math.min(tauSun, level);
	const face = over + side - level;
	return [over + (tauSun - over) * deck, face + (side - face) * deck];
}

/**
 * Share of the ground's light on a column's base that a view at vertical
 * cosine `rise` (up is positive) takes from a column of optical depth `tau`:
 * all of it from below, the column's transmittance from above.
 */
export function groundThrough(tau: number, rise: number): number {
	const t = Math.exp(-tau);
	const s = Math.min(Math.max((rise + VIEW_TURN) / (2 * VIEW_TURN), 0), 1);
	return t + (1 - t) * s * s * (3 - 2 * s);
}

/**
 * Share of the sunlight on level ground that reaches it under a cloud: the
 * share `direct` left in the beam, and what the base of a column of vertical
 * optical depth `tau` sends of the diffuse light. The column is a deck: the
 * ground sees the bases of many elements.
 */
export function groundTransmit(direct: number, tau: number): number {
	const t = Math.max(tau, 0);
	let base = 0;
	for (let k = 0; k < 3; k++) {
		const r = DIFFUSE_RATES[k];
		base +=
			(DIFFUSE_SHARES[k] * (Math.exp(-r * t) - Math.exp(-t / BASE_VIEW))) / (1 - r * BASE_VIEW);
	}
	return direct + (diffuseGain(t, BASE_VIEW, 0) / 4) * base;
}

const f = glslFloat;

/** GLSL of the functions above, by the same names. `cloudHg` is `hg`. */
export const CLOUD_LIGHT_GLSL = /* glsl */ `
float cloudHg( float mu, float g ) {
	float g2 = g * g;
	return ( 1.0 - g2 ) / ( 4.0 * PI * pow( max( 1.0 + g2 - 2.0 * g * mu, 1e-4 ), 1.5 ) );
}

float cloudPhase( float mu ) {
	return ${f(1 - PHASE_BACK_SHARE)} * cloudHg( mu, ${f(PHASE_FORWARD)} ) + ${f(PHASE_BACK_SHARE)} * cloudHg( mu, ${f(PHASE_BACK)} );
}

float faceCosine( float tauSun, float tauAbove, float sunHeight ) {
	return clamp( ( tauAbove + ${f(FACE_DEPTH)} * max( sunHeight, 0.0 ) ) / ( tauSun + ${f(FACE_DEPTH)} ), 0.0, 1.0 );
}

float diffuseFalloff( float depth, float skin ) {
	float d = max( depth - skin, 0.0 );
	return ${f(DIFFUSE_SHARES[0])} * exp( - ${f(DIFFUSE_RATES[0])} * d ) + ${f(DIFFUSE_SHARES[1])} * exp( - ${f(DIFFUSE_RATES[1])} * d ) + ${f(DIFFUSE_SHARES[2])} * exp( - ${f(DIFFUSE_RATES[2])} * d );
}

float diffuseGain( float tau, float muView, float skin ) {
	float t = max( tau, 1e-4 );
	float mu = max( muView, ${f(MIN_VIEW)} );
	float single = cloudPhase( - mu ) * ( 1.0 - exp( - ( 1.0 + 1.0 / mu ) * t ) ) / ( 1.0 + mu );
	float even = min( t, skin );
	float b = t - even;
	float below = ${f(DIFFUSE_SHARES[0])} * ( 1.0 - exp( - ( ${f(DIFFUSE_RATES[0])} + 1.0 / mu ) * b ) ) / ( 1.0 + ${f(DIFFUSE_RATES[0])} * mu )
		+ ${f(DIFFUSE_SHARES[1])} * ( 1.0 - exp( - ( ${f(DIFFUSE_RATES[1])} + 1.0 / mu ) * b ) ) / ( 1.0 + ${f(DIFFUSE_RATES[1])} * mu )
		+ ${f(DIFFUSE_SHARES[2])} * ( 1.0 - exp( - ( ${f(DIFFUSE_RATES[2])} + 1.0 / mu ) * b ) ) / ( 1.0 + ${f(DIFFUSE_RATES[2])} * mu );
	float diffuse = 1.0 - exp( - even / mu ) + exp( - even / mu ) * below;
	return max( 4.0 * PI * ( ( 1.0 - exp( - t ) ) / PI - single ) / diffuse, 0.0 );
}

float diffuseSource( float tauSun, float cosFace, float tauColumn, float muView, float deck ) {
	float skin = ${f(SKIN)} * ( 1.0 - deck );
	return diffuseGain( tauColumn, muView, skin ) / ( 4.0 * PI ) * cosFace * diffuseFalloff( tauSun * cosFace, skin );
}

float ambientSource( float depth, float muView ) {
	float mu = max( muView, ${f(MIN_VIEW)} );
	float deep = exp( - ${f(SKIN)} / mu ) * ${f(AMBIENT_RATE)} * mu / ( 1.0 + ${f(AMBIENT_RATE)} * mu );
	return exp( - ${f(AMBIENT_RATE)} * max( depth - ${f(SKIN)}, 0.0 ) ) / ( PI * ( 1.0 - deep ) );
}

vec2 sunDepths( float tauSun, float tauAbove, float sunHeight, float deck ) {
	float level = tauAbove / max( sunHeight, ${f(MIN_SUN)} );
	float over = level + ${f(SHADE)} * max( tauSun - level, 0.0 );
	float side = min( tauSun, level );
	float face = over + side - level;
	return vec2( mix( over, tauSun, deck ), mix( face, side, deck ) );
}

float heldLuma( float luma ) {
	return luma <= ${f(HELD_FROM)} ? luma : ${f(HELD_MOST)} - ${f(HELD_MOST - HELD_FROM)} * exp( ( ${f(HELD_FROM)} - luma ) / ${f(HELD_MOST - HELD_FROM)} );
}

float groundThrough( float tau, float rise ) {
	return mix( exp( - tau ), 1.0, smoothstep( - ${f(VIEW_TURN)}, ${f(VIEW_TURN)}, rise ) );
}

float groundTransmit( float direct, float tau ) {
	float t = max( tau, 0.0 );
	float beam = exp( - t / ${f(BASE_VIEW)} );
	float base = ${f(DIFFUSE_SHARES[0] / (1 - DIFFUSE_RATES[0] * BASE_VIEW))} * ( exp( - ${f(DIFFUSE_RATES[0])} * t ) - beam )
		+ ${f(DIFFUSE_SHARES[1] / (1 - DIFFUSE_RATES[1] * BASE_VIEW))} * ( exp( - ${f(DIFFUSE_RATES[1])} * t ) - beam )
		+ ${f(DIFFUSE_SHARES[2] / (1 - DIFFUSE_RATES[2] * BASE_VIEW))} * ( exp( - ${f(DIFFUSE_RATES[2])} * t ) - beam );
	return direct + diffuseGain( t, ${f(BASE_VIEW)}, 0.0 ) / 4.0 * base;
}
`;
