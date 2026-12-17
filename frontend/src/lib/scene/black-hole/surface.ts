/**
 * The surface of a neutron star, which the quad of the black hole lens draws
 * (`hole-quad.ts`). Outside the star the spacetime is Schwarzschild for its
 * mass, so the view rays are those of the lens. A ray whose impact parameter
 * is under that of the surface's edge (`surfaceImpact`) meets the surface.
 * Lengths are in Schwarzschild radii.
 *
 * Where a ray lands comes from Beloborodov's approximation (2002, ApJ 566,
 * L85): a ray that leaves radius R at α from the vertical sweeps ψ about the
 * centre on its way out, with 1 − cos α = (1 − cos ψ)(1 − 1/R). The tests
 * check it against the geodesic.
 *
 * The surface is a black body at one temperature, the one a distant observer
 * sees. Every ray from it has the same redshift, so the image is a uniform
 * disc of a black body at that temperature. A black body is isotropic, so the
 * disc has no limb darkening. A static observer near the star sees it
 * blueshifted by its own depth in the field. Under the physical exposure its light is its
 * luminance, as for the star surfaces. With the display exposure it draws at
 * their level, which is the same for every star.
 */
import { SUN_ABS_G, SUN_TEFF } from '#lib/constants.ts';
import { SOLAR_RADIUS_KM } from '#lib/math/units.ts';
import { starDiscLuminance } from '#lib/scene/exposure/units.ts';
import { planckianRgb } from '#lib/scene/starfield/colour.ts';
import { SUN_HDR_MULTIPLIER } from '#lib/scene/objects/sun.ts';
import { blueshiftFactor } from './blueshift.ts';
import { bandLight } from './disk.ts';

/** Radius of the photon sphere. */
export const PHOTON_SPHERE_RS = 1.5;
/** Impact parameter of the shadow's edge: 3√3 / 2. */
const SHADOW_IMPACT = PHOTON_SPHERE_RS * Math.sqrt(3);

/** Impact parameter of the edge of a sphere of radius `radius`: the ray that
 *  grazes it. A sphere inside the photon sphere shows the shadow's edge. */
export function surfaceImpact(radius: number): number {
	return radius > PHOTON_SPHERE_RS ? radius / Math.sqrt(1 - 1 / radius) : SHADOW_IMPACT;
}

/** The angle about the centre that a ray of impact parameter `impact` sweeps
 *  from radius `r` out to infinity, before any apsis. Null for a ray that
 *  has its apsis outside `r`. */
export function escapeAngle(impact: number, r: number): number | null {
	const sin = (impact * Math.sqrt(1 - 1 / r)) / r;
	if (sin > 1) return null;
	const cos = Math.sqrt(1 - sin * sin);
	// The half angles keep the precision of a small ψ.
	const half = sin / Math.sqrt(2 * (1 + cos));
	return 2 * Math.asin(Math.min(half / Math.sqrt(1 - 1 / r), 1));
}

/** Where a view ray lands on a sphere of `radius`, for a static observer at
 *  `observer`: the angle about the centre from the observer to that point,
 *  and the cosine of the ray's angle to the vertical there. Null for a ray
 *  of `impact` that misses. */
export function surfaceLanding(
	impact: number,
	observer: number,
	radius: number
): { turn: number; cosEmission: number } | null {
	if (impact >= surfaceImpact(radius)) return null;
	const sin = (impact * Math.sqrt(1 - 1 / radius)) / radius;
	return {
		turn: escapeAngle(impact, radius)! - escapeAngle(impact, observer)!,
		cosEmission: Math.sqrt(1 - sin * sin)
	};
}

/** The share of a sphere of `radius` that an observer far away sees. */
export function visibleShare(radius: number): number {
	return (1 - Math.cos(escapeAngle(surfaceImpact(radius), radius)!)) / 2;
}

/** The light of a surface as an observer sees it. */
export interface SurfaceLight {
	/** Linear colour, its largest channel at 1. */
	colour: [number, number, number];
	/** Light with the display exposure. */
	level: number;
	/** Mean luminance (cd/m²) of the disc. */
	luminance: number;
}

/** A neutron star's surface as the quad draws it. */
export class SurfaceModel {
	/** Radius and the impact parameter of the edge, Schwarzschild radii. */
	readonly radiusRs: number;
	readonly impactRs: number;
	/** Absolute G magnitude of the star. */
	readonly absMag: number;
	/** Temperature that a distant observer sees, K. */
	readonly kelvin: number;
	/** The light that a distant observer sees. */
	readonly far: SurfaceLight;

	/** `radiusKm` is outside the photon sphere (`NeutronStar.drawnKm`). */
	constructor(radiusKm: number, rsKm: number, kelvin: number) {
		this.radiusRs = radiusKm / rsKm;
		this.impactRs = surfaceImpact(this.radiusRs);
		this.kelvin = kelvin;
		const apparentKm = this.impactRs * rsKm;
		// The Sun's disc in the same units, at magnitude 0.
		const zero = SOLAR_RADIUS_KM ** 2 * bandLight(SUN_TEFF) * 10 ** (0.4 * SUN_ABS_G);
		this.absMag = -2.5 * Math.log10((apparentKm ** 2 * bandLight(kelvin)) / zero);
		this.far = {
			colour: peakColour(kelvin),
			level: SUN_HDR_MULTIPLIER,
			luminance: starDiscLuminance(this.absMag, apparentKm)
		};
	}

	/** The light that a static observer at `r` Schwarzschild radii sees. The
	 *  observer sees the surface hotter by `blueshiftFactor(r)`, as the lensed
	 *  sky's shift does. */
	seenFrom(r: number): SurfaceLight {
		const kelvin = this.kelvin * blueshiftFactor(r);
		const gain = bandLight(kelvin) / bandLight(this.kelvin);
		return {
			colour: peakColour(kelvin),
			level: this.far.level * gain,
			luminance: this.far.luminance * gain
		};
	}
}

/** The linear colour of a black body at `kelvin`, its largest channel at 1. */
function peakColour(kelvin: number): [number, number, number] {
	const [r, g, b] = planckianRgb(kelvin, [0, 0, 0]);
	const peak = Math.max(r, g, b, 1e-300);
	return [r / peak, g / peak, b / peak];
}

/** The surface in GLSL, for the quad's fragment shader after `BH_LENS_GLSL`.
 *  `nsCover` is the share of a pixel on the surface. `nsLanding` is
 *  `surfaceLanding`, as the unit normal (view axes) of the point hit. */
export const NS_SURFACE_GLSL = /* glsl */ `
// x: the radius. y: the impact parameter of its edge.
uniform vec2 uSurface;

float nsEscape(float sinAlpha, float u) {
	float cosAlpha = sqrt(max(1.0 - sinAlpha * sinAlpha, 0.0));
	float halfSin = sinAlpha / sqrt(2.0 * (1.0 + cosAlpha));
	return 2.0 * asin(min(halfSin / sqrt(1.0 - u), 1.0));
}

float nsCover(vec3 hole, vec3 off, float pixel) {
	vec3 view = bhView(hole, off);
	float edge = asin(min(uSurface.y * view.x * sqrt(1.0 - view.x), 1.0));
	return clamp(0.5 + (edge - atan(view.y, view.z)) / pixel, 0.0, 1.0);
}

vec3 nsLanding(vec3 hole, vec3 off) {
	vec3 view = bhView(hole, off);
	// sin α at the surface: the impact parameter is sin ψ / (u √(1 − u)).
	float scale = sqrt(1.0 - 1.0 / uSurface.x) / (uSurface.x * view.x * sqrt(1.0 - view.x));
	float turn = nsEscape(min(view.y * scale, 1.0), 1.0 / uSurface.x) - nsEscape(view.y, view.x);
	vec3 outward = -normalize(hole);
	vec3 side = cross(cross(outward, off), outward);
	side /= max(length(side), 1e-30);
	return cos(turn) * outward + sin(turn) * side;
}
`;
