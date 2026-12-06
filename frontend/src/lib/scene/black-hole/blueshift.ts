/**
 * The gravitational blueshift of starlight for a static observer at `r`
 * Schwarzschild radii: every frequency is multiplied by `g = 1 / √(1 − 1/r)`.
 * `I_ν / ν³` is constant along a ray, so a black body at `T` is seen as a
 * black body at `g·T` over the image's solid angle, which the lens gives.
 *
 * The star points draw the flux through the G band, so the flux factor is the
 * ratio of the Planck functions at the band's pivot wavelength, not the
 * bolometric `g⁴`: from `g` for a hot star to `e^(x·(1 − 1/g))` for a cool
 * one, with `x = hc / (λkT)`.
 *
 * A star's temperature is read back from its drawn colour, by the same
 * Planckian fit that made it (`starfield/colour.ts`). `BH_SHIFT_GLSL` and
 * `blueshift` are the same code.
 */
import { glslFloat as f } from '#lib/scene/dust/glsl.ts';
import { planckianRgb } from '#lib/scene/starfield/colour.ts';

/** `hc / (λk)` in units of 1e6 K at the pivot of Gaia's G band, 621.8 nm
 *  (Riello et al. 2021, A&A 649, A3): `x` for one mired. */
export const BAND_X = 14387.77 / 0.6218 / 1e6;
/** Ends of the Planckian fit, in mired (1e6 / K). */
const MIRED_HOT = 1e6 / 25000;
const MIRED_COOL = 1e6 / 1667;
const INDEX_STEPS = 48;

/** The least shift that draws: 0.1%. */
export const SHIFT_FLOOR = 1.001;

export function blueshiftFactor(r: number): number {
	return 1 / Math.sqrt(1 - 1 / r);
}

/** A colour's place on the Planckian locus: blue over red, and past white 2
 *  less red over blue. It rises with temperature. */
function colourIndex([r, , b]: readonly number[]): number {
	return r >= b ? b / Math.max(r, 1e-6) : 2 - r / b;
}

const INDEX_TOP = colourIndex(planckianRgb(1e6 / MIRED_HOT, [0, 0, 0]));

/** Mired at `INDEX_STEPS + 1` even steps of the colour index from 0 to `INDEX_TOP`. */
const MIRED_BY_INDEX = ((): number[] => {
	const samples = 4000;
	const out: number[] = [];
	const rgb: [number, number, number] = [0, 0, 0];
	let k = 0;
	let last = { index: -1, mired: MIRED_COOL };
	for (let i = 0; i <= samples; i++) {
		const mired = MIRED_COOL + ((MIRED_HOT - MIRED_COOL) * i) / samples;
		const index = colourIndex(planckianRgb(1e6 / mired, rgb));
		while (k <= INDEX_STEPS && (k * INDEX_TOP) / INDEX_STEPS <= index) {
			const want = (k * INDEX_TOP) / INDEX_STEPS;
			const share = index > last.index ? (want - last.index) / (index - last.index) : 0;
			out.push(last.mired + (mired - last.mired) * Math.min(Math.max(share, 0), 1));
			k++;
		}
		last = { index, mired };
	}
	while (out.length <= INDEX_STEPS) out.push(MIRED_HOT);
	return out;
})();

/** Reciprocal temperature (mired) of the black body with the colour `rgb`. */
export function colourMired(rgb: readonly number[]): number {
	const at = Math.min(
		Math.max((colourIndex(rgb) * INDEX_STEPS) / INDEX_TOP, 0),
		INDEX_STEPS - 1e-3
	);
	const i = Math.floor(at);
	return MIRED_BY_INDEX[i] + (MIRED_BY_INDEX[i + 1] - MIRED_BY_INDEX[i]) * (at - i);
}

export interface Blueshifted {
	/** The colour seen, its largest channel as the source's. */
	rgb: [number, number, number];
	/** G-band flux seen over the source's, at the same solid angle. */
	gain: number;
}

/** A star of drawn colour `rgb` (linear, largest channel 1 or under), seen with its light shifted by `g`. */
export function blueshift(rgb: readonly number[], g: number): Blueshifted {
	const mired = colourMired(rgb);
	const own = planckianRgb(1e6 / mired, [0, 0, 0]);
	const seen = planckianRgb((1e6 * g) / mired, [0, 0, 0]);
	// What the colour has that its black body has not fades with the shift.
	const keep = 1 / (g * g);
	const out = seen.map((c, k) => Math.max(c + (rgb[k] - own[k]) * keep, 0));
	const scale = Math.max(...rgb) / Math.max(...out, 1e-6);
	const x = BAND_X * mired;
	return {
		rgb: [out[0] * scale, out[1] * scale, out[2] * scale],
		gain: Math.expm1(x) / Math.expm1(x / g)
	};
}

export const BH_SHIFT_GLSL = /* glsl */ `
const float BH_MIRED[${INDEX_STEPS + 1}] = float[](${MIRED_BY_INDEX.map(f).join(', ')});

float bhColourMired(vec3 rgb) {
	float index = rgb.r >= rgb.b ? rgb.b / max(rgb.r, 1e-6) : 2.0 - rgb.r / rgb.b;
	float at = clamp(index * ${f(INDEX_STEPS / INDEX_TOP)}, 0.0, ${f(INDEX_STEPS - 1e-3)});
	int i = int(at);
	return mix(BH_MIRED[i], BH_MIRED[i + 1], at - float(i));
}

// planckianRgb of starfield/colour.ts, from the mired.
vec3 bhPlanckRgb(float mired) {
	float t1 = clamp(mired, ${f(MIRED_HOT)}, ${f(MIRED_COOL)}) * 1e-3;
	float t2 = t1 * t1;
	float t3 = t2 * t1;
	float x = t1 >= 0.25
		? -0.2661239 * t3 - 0.2343589 * t2 + 0.8776956 * t1 + 0.17991
		: -3.0258469 * t3 + 2.1070379 * t2 + 0.2226347 * t1 + 0.24039;
	float x2 = x * x;
	float x3 = x2 * x;
	float y = 3.081758 * x3 - 5.8733867 * x2 + 3.75112997 * x - 0.37001483;
	if (t1 >= ${f(1e3 / 2222)}) y = -1.1063814 * x3 - 1.3481102 * x2 + 2.18555832 * x - 0.20219683;
	else if (t1 >= 0.25) y = -0.9549476 * x3 - 1.37418593 * x2 + 2.09137015 * x - 0.16748867;
	vec3 xyz = vec3(x / y, 1.0, (1.0 - x - y) / y);
	vec3 rgb = max(vec3(
		dot(xyz, vec3(3.2404542, -1.5371385, -0.4985314)),
		dot(xyz, vec3(-0.969266, 1.8760108, 0.041556)),
		dot(xyz, vec3(0.0556434, -0.2040259, 1.0572252))), 0.0);
	return rgb / max(rgb.r, max(rgb.g, rgb.b));
}

// A star of drawn colour rgb, its light shifted by g. rgb: the colour seen,
// its largest channel as the source's. a: G-band flux seen over the source's.
vec4 bhBlueshift(vec3 rgb, float g) {
	float mired = bhColourMired(rgb);
	// What the colour has that its black body has not fades with the shift.
	vec3 seen = max(bhPlanckRgb(mired / g) + (rgb - bhPlanckRgb(mired)) / (g * g), 0.0);
	float scale = max(rgb.r, max(rgb.g, rgb.b)) / max(max(seen.r, max(seen.g, seen.b)), 1e-6);
	float x = ${f(BAND_X)} * mired;
	return vec4(seen * scale, (exp(x) - 1.0) / (exp(x / g) - 1.0));
}
`;
