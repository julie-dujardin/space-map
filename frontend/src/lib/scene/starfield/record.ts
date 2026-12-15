/**
 * A star's place, magnitude and colour from its Point source row, by the
 * rules the render tree is built with (`docs/export-format/extrasolar.md`,
 * "Milky Way render tree"). So the star a page focuses is the one the tree
 * draws, at the record's full precision. `orbit` is the star's astrometric
 * table-2 row, which gives the distance where it has one.
 */

import { starDistance, type MetadataRow, type TableRow } from '#lib/fetch/extrasolar/lookup.ts';
import type { Planet } from '#lib/fetch/extrasolar/planets.ts';
import type { PrintedAge } from '#lib/format/age.ts';
import { SOLAR_RADIUS_KM } from '#lib/math/units.ts';
import { bpRpFromTeff } from './colour';
import { icrsToTree, treeToScene, type Vec3 } from './tree';

const MAS_PER_RAD = (180 / Math.PI) * 3.6e6;

/** Epoch of the render tree's positions (Julian year). */
export const RENDER_EPOCH = 2017.5;
/** Magnitudes in the tree are multiples of this. */
const MAG_STEP = 1 / 1024;

export function positiveNumber(row: TableRow, name: string): number | null {
	const value = row.number(name);
	return value !== null && Number.isFinite(value) && value > 0 ? value : null;
}

/** Whether the export's compact-star test holds for a row: a white dwarf or
 *  a neutron star. Gaia's FLAME and GSP-Phot fit it as a normal star. */
export function isCompact(row: TableRow): boolean {
	return row.flag('compact') === true;
}

/** The star's radius in km, as every view draws it; null for none. */
export function starRadiusKm({ radius }: MetadataRow): number | null {
	return radius && radius.solar * SOLAR_RADIUS_KM;
}

/** Effective temperature (K), as the export chooses it. */
export function starTeff(row: TableRow): number | null {
	return positiveNumber(row, 'teff');
}

/** FLAME's run on the GSP-Phot parameters (`''`) or on the GSP-Spec ones
 *  (`'_spec'`), as its column names end. */
export type FlameRun = '' | '_spec';

/** The column that gives a star's mass. */
export type StarMassSource =
	| 'mass_literature'
	| 'mass_relation'
	| 'mass_flame'
	| 'mass_flame_spec'
	| 'host_mass'
	| 'star_mass';

export interface StarMass {
	solar: number;
	source: StarMassSource;
}

/** Whether FLAME's digit C marks the run's mass as under 0.5 M☉, where "one
 *  should be aware that ages are very uncertain" (Gaia DR4 documentation,
 *  Sect. 16.3.5.7). In DR4 every mass under 0.5 M☉ has C 2 or 3, and no
 *  other mass has. */
export function flameLowMass(row: TableRow, run: FlameRun): boolean {
	const c = row.text(`flags_flame${run}`)?.[2];
	return c === '2' || c === '3';
}

/** FLAME's runs, the photometric one first, a run with a low mass after the
 *  other. The flag digits drop no mass, as "a non-zero flag does not mean
 *  that the result is bad or should be discarded" (same section). */
export function flameRuns(row: TableRow): FlameRun[] {
	const runs: FlameRun[] = ['', '_spec'];
	return runs.sort((a, b) => +flameLowMass(row, a) - +flameLowMass(row, b));
}

/** The age of a star from a paper, as the paper prints it. Null with none. */
export function literatureAge(row: TableRow): PrintedAge | null {
	const age = {
		value: row.number('age_literature'),
		lower: row.number('age_literature_lower'),
		upper: row.number('age_literature_upper')
	};
	return Object.values(age).some((figure) => figure !== null) ? age : null;
}

/** The age catalogues, in the order that a star takes its age from. Each
 *  dates the class of star that its authors validate, so few stars are in two. */
export const AGE_CATALOGUES = [
	'apokasc3',
	'xiang_rix',
	'mamajek_hillenbrand',
	'stock',
	'casagrande',
	'david_hillenbrand'
] as const;
export type AgeCatalogue = (typeof AGE_CATALOGUES)[number];

/** The age of a star from the first catalogue that dates it. Null with none. */
export function catalogueAge(row: TableRow): { catalogue: AgeCatalogue; age: PrintedAge } | null {
	for (const catalogue of AGE_CATALOGUES) {
		const value = row.number(`age_${catalogue}`);
		if (value === null) continue;
		return {
			catalogue,
			age: {
				value,
				lower: row.number(`age_${catalogue}_lower`),
				upper: row.number(`age_${catalogue}_upper`)
			}
		};
	}
	return null;
}

/**
 * The mass of a star, the most accurate one it has. Every view of a star
 * uses this function. `row` is the Point source row of the star.
 *
 * The rank is by method, as the sources give no comparable errors: the
 * planet catalogues print none, and FLAME's percentiles leave out the
 * systematics of its grid. A paper on the star comes first: a dynamical,
 * eclipsing, asteroseismic or interferometric mass where one exists. Then a
 * paper's estimate from an empirical relation, such as Mann et al. 2019's
 * for M dwarfs, which names its method and its interval. Then the planet
 * catalogue's host mass, from a study of that star that the catalogue does
 * not tell apart. Then FLAME, a grid fit to Gaia's survey parameters, by
 * {@link flameRuns}, not for a compact star. The star mass of `planet`'s fit
 * comes last, so that a planet's host has the mass of the host's own view.
 */
export function starMass(row: TableRow | null, planet: Planet | null = null): StarMass | null {
	const paper = row && positiveNumber(row, 'mass_literature');
	if (paper) return { solar: paper, source: 'mass_literature' };
	const relation = row && positiveNumber(row, 'mass_relation');
	if (relation) return { solar: relation, source: 'mass_relation' };
	const host = row && positiveNumber(row, 'host_mass');
	if (host) return { solar: host, source: 'host_mass' };
	if (row !== null && !isCompact(row)) {
		for (const run of flameRuns(row)) {
			const solar = row.number(`mass_flame${run}`);
			if (solar !== null) return { solar, source: `mass_flame${run}` };
		}
	}
	const fit = planet?.values.star_mass;
	return typeof fit === 'number' && fit > 0 ? { solar: fit, source: 'star_mass' } : null;
}

/** G − V from B − V, ascending powers (Gaia DR2 documentation §5.3.7). */
const G_MINUS_V = [-0.02907, -0.02385, -0.2297, -0.001768];
const B_V_RANGE: [number, number] = [-0.3, 2.4];
const G_MINUS_HP = -0.28;
/** BP − RP from V − I, ascending powers (Riello et al. 2021, Table C.2). */
const BP_RP_FROM_V_I = [-0.01612, 1.274, -0.08143];
const V_I_RANGE: [number, number] = [-0.5, 3.5];

export interface StarPlace {
	/** ICRS at the render epoch, degrees. */
	ra: number;
	dec: number;
	distancePc: number;
	/** In the tree's frame, pc. */
	tree: Vec3;
	/** In the scene, barycentre origin, scene units. */
	scene: Vec3;
}

function clamp(x: number, [lo, hi]: [number, number]): number {
	return Math.min(Math.max(x, lo), hi);
}

function poly(x: number, coefficients: readonly number[]): number {
	let out = 0;
	for (let i = coefficients.length - 1; i >= 0; i--) out = out * x + coefficients[i];
	return out;
}

/**
 * A position moved by its proper motion over `years`, in a straight line at
 * constant speed with no radial velocity. `pmra` is on ra·cos dec, mas/yr.
 */
export function propagate(
	raDeg: number,
	decDeg: number,
	pmra: number,
	pmdec: number,
	years: number
): [number, number] {
	const ra = (raDeg * Math.PI) / 180;
	const dec = (decDeg * Math.PI) / 180;
	const rate = years / MAS_PER_RAD;
	const [cr, sr, cd, sd] = [Math.cos(ra), Math.sin(ra), Math.cos(dec), Math.sin(dec)];
	const x = cd * cr + rate * (pmra * -sr + pmdec * -sd * cr);
	const y = cd * sr + rate * (pmra * cr + pmdec * -sd * sr);
	const z = sd + rate * (pmdec * cd);
	const n = Math.hypot(x, y, z);
	const raOut = ((((Math.atan2(y / n, x / n) * 180) / Math.PI) % 360) + 360) % 360;
	const decOut = (Math.asin(Math.min(Math.max(z / n, -1), 1)) * 180) / Math.PI;
	return [raOut, decOut];
}

/** Where the star is drawn; null when it has no distance. */
export function starPlace(row: TableRow, orbit: TableRow | null): StarPlace | null {
	const distancePc = starDistance(row, orbit)?.pc ?? null;
	let ra = row.number('ra');
	let dec = row.number('dec');
	if (distancePc === null || ra === null || dec === null) return null;
	const years = RENDER_EPOCH - (row.number('epoch') ?? RENDER_EPOCH);
	const pmra = row.number('pmra');
	if (years !== 0 && pmra !== null) {
		[ra, dec] = propagate(ra, dec, pmra, row.number('pmdec') ?? 0, years);
	}
	const tree = icrsToTree(ra, dec, distancePc);
	const s = treeToScene(tree[0], tree[1], tree[2], { x: 0, y: 0, z: 0 });
	return { ra, dec, distancePc, tree, scene: [s.x, s.y, s.z] };
}

/** Where a galaxy (Redshift), a star cluster (Population), a group of
 *  galaxies or a galaxy's central black hole (Black-hole mass) is drawn: at
 *  its `adopted_distance` along its `ra` and `dec`, which the tree does not
 *  move. Null where it has no adopted distance. */
export function adoptedPlace(row: TableRow): StarPlace | null {
	const distancePc = positiveNumber(row, 'adopted_distance');
	const ra = row.number('ra');
	const dec = row.number('dec');
	if (distancePc === null || ra === null || dec === null) return null;
	const tree = icrsToTree(ra, dec, distancePc);
	const s = treeToScene(tree[0], tree[1], tree[2], { x: 0, y: 0, z: 0 });
	return { ra, dec, distancePc, tree, scene: [s.x, s.y, s.z] };
}

/** Gaia G from Johnson V and B − V, else from Hp; null where neither. */
export function gEstimate(v: number | null, bv: number | null, hp: number | null): number | null {
	if (v !== null && bv !== null) return v + poly(clamp(bv, B_V_RANGE), G_MINUS_V);
	return hp === null ? null : hp + G_MINUS_HP;
}

/** B − V from the catalogue, else from SIMBAD; null where neither. */
export function colourBv(row: TableRow): number | null {
	const v = row.number('simbad_v_mag');
	const b = row.number('simbad_b_mag');
	return row.number('b_v') ?? (v !== null && b !== null ? b - v : null);
}

/** Apparent G: Gaia's, then SIMBAD's, then the estimate from Hipparcos, then
 *  the estimate from SIMBAD's V and B − V, then a planet host's G or V from
 *  its exoplanet catalogue, then a paper's magnitude in its own band. */
export function apparentG(row: TableRow): number | null {
	const simbadV = row.number('simbad_v_mag');
	const simbadB = row.number('simbad_b_mag');
	return (
		row.number('phot_g_mean_mag') ??
		row.number('simbad_g_mag') ??
		gEstimate(row.number('v_mag'), row.number('b_v'), row.number('hp_mag')) ??
		gEstimate(simbadV, simbadV !== null && simbadB !== null ? simbadB - simbadV : null, null) ??
		row.number('host_g_mag') ??
		row.number('host_v_mag') ??
		row.number('mag_literature')
	);
}

/** Absolute G at the star's distance, with no extinction, as the tree rounds it. */
export function absoluteG(row: TableRow, orbit: TableRow | null): number | null {
	const g = apparentG(row);
	const distance = starDistance(row, orbit);
	if (g === null || distance === null) return null;
	return Math.round((g - 5 * Math.log10(distance.pc) + 5) / MAG_STEP) * MAG_STEP;
}

/** Absolute G of a planet host with no magnitude: faint, so the host draws
 *  only near its system. */
const HOST_PLACEHOLDER_ABS_MAG = 15;

/** Absolute G as the tree draws the star: a placed planet host with no
 *  magnitude takes HOST_PLACEHOLDER_ABS_MAG. */
export function drawnAbsoluteG(row: TableRow, orbit: TableRow | null): number | null {
	const absolute = absoluteG(row, orbit);
	if (absolute !== null || row.text('host_star_source') === null) return absolute;
	return starDistance(row, orbit) === null ? null : HOST_PLACEHOLDER_ABS_MAG;
}

/** The measured colour: Gaia BP − RP, else from the Hipparcos V − I; null
 *  where neither. The star kind reads this colour only. */
export function photometricBpRp(row: TableRow): number | null {
	const bp = row.number('phot_bp_mean_mag');
	const rp = row.number('phot_rp_mean_mag');
	if (bp !== null && rp !== null) return bp - rp;
	const vi = row.number('v_i');
	return vi === null ? null : poly(clamp(vi, V_I_RANGE), BP_RP_FROM_V_I);
}

/** The colour the tree draws: the measured colour, else that of a dwarf of
 *  the star's Teff; null where neither. */
export function renderBpRp(row: TableRow): number | null {
	const teff = starTeff(row);
	return photometricBpRp(row) ?? (teff === null ? null : bpRpFromTeff(teff));
}
