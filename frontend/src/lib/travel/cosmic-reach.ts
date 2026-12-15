/**
 * How far the expansion of the universe lets the planner go.
 *
 * The planner holds space still: a crossing is a line between two places that
 * stay where they are, priced in flat spacetime. That holds where gravity holds
 * space together against the expansion. Around the Local Group, that region ends
 * at the zero-velocity surface: inside it, galaxies fall toward the group's
 * barycentre, and outside it, they recede with the Hubble flow. Kashibadze &
 * Karachentsev (2018, A&A 609, A11) put that surface at R0 = 0.91 ± 0.05 Mpc
 * around a barycentre at 0.55 of the way from the Milky Way to M31 (0.43 Mpc).
 *
 * A trip with an end outside it has no price here. The craft would have to
 * catch up with a place that space carries away the whole time, so a line
 * between two fixed places gives no real date. Past the cosmic event horizon,
 * no craft reaches the place at all, not even light sent today.
 *
 * Places are comoving distances: the map draws each galaxy where it is today
 * (`docs/export-format/extrasolar.md`, "Frame").
 */

import { norm, scale, sub, type Vec3 } from '#lib/math/travel/index.ts';
import { EARTH_OBLIQUITY_DEG, KM_PER_PC } from '#lib/math/units.ts';

/** Kilometres in a megaparsec. */
const KM_PER_MPC = 1e6 * KM_PER_PC;

/** The radius of the Local Group's zero-velocity surface, km
 *  (Kashibadze & Karachentsev 2018, Sect. 4). */
export const LOCAL_GROUP_R0_KM = 0.91 * KM_PER_MPC;

/** M31, ICRS (J2000), degrees, and how far the Local Group's barycentre is
 *  from the Milky Way toward it, km (Kashibadze & Karachentsev 2018, Sect. 4). */
const M31_RA_DEG = 10.684708;
const M31_DEC_DEG = 41.26875;
const BARYCENTRE_KM = 0.43 * KM_PER_MPC;

/** A direction on the sky as a unit vector on the ecliptic axes of J2000. */
function eclipticDirection(raDeg: number, decDeg: number): Vec3 {
	const ra = (raDeg * Math.PI) / 180;
	const dec = (decDeg * Math.PI) / 180;
	const x = Math.cos(dec) * Math.cos(ra);
	const y = Math.cos(dec) * Math.sin(ra);
	const z = Math.sin(dec);
	const obl = (EARTH_OBLIQUITY_DEG * Math.PI) / 180;
	return [x, y * Math.cos(obl) + z * Math.sin(obl), -y * Math.sin(obl) + z * Math.cos(obl)];
}

/** The barycentre of the Local Group, km, on the ecliptic axes of J2000 from the
 *  solar-system barycentre. The Sun is 8 kpc from the Milky Way's centre, under
 *  the error of the barycentre's place (0.05 of the way to M31, 39 kpc). */
export const LOCAL_GROUP_BARYCENTRE_KM: Vec3 = scale(
	eclipticDirection(M31_RA_DEG, M31_DEC_DEG),
	BARYCENTRE_KM
);

/** The cosmology that places the galaxies (`data/.../galaxies/cosmology.py`):
 *  flat ΛCDM with the H0 of Cosmicflows-4 and the matter density of Planck 2018. */
const H0_KMS_MPC = 74.6;
const OMEGA_M = 0.315;
const OMEGA_LAMBDA = 1 - OMEGA_M;
const C_KMS = 299_792.458;

/**
 * The comoving distance of the cosmic event horizon today, km: how far light
 * sent now ever gets, (c / H0) ∫₁^∞ da / (a² E(a)). With x = 1 / a it is
 * (c / H0) ∫₀¹ dx / √(Ωm x³ + ΩΛ), smooth on the whole span, so Simpson's rule
 * on 64 steps holds it to far under a parsec. About 4.62 Gpc.
 */
function eventHorizonKm(): number {
	const steps = 64;
	const f = (x: number) => 1 / Math.sqrt(OMEGA_M * x ** 3 + OMEGA_LAMBDA);
	let sum = f(0) + f(1);
	for (let i = 1; i < steps; i++) sum += (i % 2 === 1 ? 4 : 2) * f(i / steps);
	return (C_KMS / H0_KMS_MPC) * (sum / (3 * steps)) * KM_PER_MPC;
}

export const EVENT_HORIZON_KM = eventHorizonKm();

/** What the expansion leaves of a trip.
 *  - `bound`: both ends inside the Local Group, where the planner prices it.
 *  - `receding`: an end outside the Local Group; space carries it away.
 *  - `beyond-horizon`: the ends are farther apart than the event horizon, so
 *    nothing leaving one now ever reaches the other. */
export type CosmicReach = 'bound' | 'receding' | 'beyond-horizon';

function distance(a: Vec3, b: Vec3): number {
	return norm(sub(a, b));
}

/** Whether a place, km on the ecliptic axes of J2000 from the solar-system
 *  barycentre, is inside the Local Group's zero-velocity surface. */
export function inLocalGroup(placeKm: Vec3): boolean {
	return distance(placeKm, LOCAL_GROUP_BARYCENTRE_KM) <= LOCAL_GROUP_R0_KM;
}

/** The solar system, at this scale: its barycentre. */
const SOLAR_SYSTEM_KM: Vec3 = [0, 0, 0];

/** What the expansion leaves of a trip between two places, km on the ecliptic
 *  axes of J2000 from the solar-system barycentre. Null is an end in the solar
 *  system. */
export function cosmicReach(originKm: Vec3 | null, targetKm: Vec3 | null): CosmicReach {
	const from = originKm ?? SOLAR_SYSTEM_KM;
	const to = targetKm ?? SOLAR_SYSTEM_KM;
	if (distance(from, to) > EVENT_HORIZON_KM) return 'beyond-horizon';
	return inLocalGroup(from) && inLocalGroup(to) ? 'bound' : 'receding';
}
