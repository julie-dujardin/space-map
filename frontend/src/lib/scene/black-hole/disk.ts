/**
 * The thin accretion disk of a black hole: the `disk` item of its System row,
 * which `holeDisk` alone reads, and what the renderer draws from it.
 *
 * The disk is flat, opaque and in circular Keplerian orbits, and its surface
 * is a black body. A bright disk has the temperature of a steady thin disk
 * about a hole with no spin, `T⁴ ∝ r⁻³ · (1 − √(3 r_s / r))`, cut at the
 * record's edges and no hotter than at the Eddington rate. A quiescent disk
 * is on the cold branch: one temperature, 3,000 to 6,000 K, with a hole
 * inside its inner edge. The temperature's scale is the one that gives the
 * record's magnitude within those bounds: the light of one face through the
 * G band, seen at the record's inclination, against the Sun's disc at the
 * Sun's magnitude. Lensing and the shifts are left out of that sum: the
 * visible light comes from far out.
 */
import { Vector3 } from 'three';
import { SUN_ABS_G, SUN_TEFF } from '#lib/constants.ts';
import { type ExtrasolarRecord, SYSTEM_SLUG, TableRow } from '#lib/fetch/extrasolar/lookup.ts';
import { citations, type SystemCitation } from '#lib/fetch/extrasolar/systems.ts';
import { equatorialToScene, SOLAR_RADIUS_KM } from '#lib/math/units.ts';
import { planckianRgb } from '#lib/scene/starfield/colour.ts';
import { BAND_X } from './blueshift.ts';

export const DISK_FIELDS = [
	'state',
	'inner_radius',
	'outer_radius',
	'inclination',
	'position_angle',
	'abs_mag'
] as const;
export type DiskField = (typeof DISK_FIELDS)[number];

export const DISK_STATES = ['quiescent', 'bright'] as const;
/** A transient draws quiescent, a persistent source bright. */
export type DiskState = (typeof DISK_STATES)[number];

const NODE_SOURCES = ['orbit', 'jet'] as const;
/** What a paper measures a disk's node from: the axis of the orbit, the
 *  approaching jet, which stands for it, or a kind this build does not name. */
export type DiskNodeSource = (typeof NODE_SOURCES)[number] | 'other';

/** A black hole's disk in the state the object is drawn in. */
export interface DiskRecord {
	state: DiskState;
	/** Inner edge, km. Null: the disk reaches the innermost stable orbit. */
	innerKm: number | null;
	/** Outer edge, km. */
	outerKm: number;
	/** Angle (degrees, 0 to 180) from the direction of the Sun to the disk's
	 *  spin axis. Over 90 the disk turns clockwise on the sky. */
	inclination: number;
	/** Position angle (degrees east of north, ICRS) of the node where the
	 *  disk's gas crosses the plane of the sky away from the Sun. */
	positionAngle: number;
	/** Null where no paper measures the node: `positionAngle` is the
	 *  convention. */
	nodeSource: DiskNodeSource | null;
	/** Absolute magnitude of the disk's own light in Gaia G, with no dust and
	 *  no companion, as the Sun's side sees it at `inclination`. */
	absMag: number;
	/** The fields that are a convention or a model's value, not a measurement. */
	assumed: readonly DiskField[];
	/** The papers of the inclination and of the node. */
	references: readonly SystemCitation[];
}

/** Position angle of a disk whose node nobody measured: its long axis lies
 *  east-west on the sky. */
export const DISK_NODE_CONVENTION = 90;
/** The innermost stable orbit, Schwarzschild radii. */
export const DISK_ISCO_RS = 3;

function listItems(row: TableRow, list: string): TableRow[] {
	if (!row.has(list)) return [];
	const span = row.container.list(list).items(row.row);
	const out: TableRow[] = [];
	for (let i = span?.[0] ?? 0; i < (span?.[1] ?? 0); i++) {
		out.push(new TableRow(row.slug, row.table, row.container, i));
	}
	return out;
}

/**
 * The disk of a record: the `disk` item of its System row. Null for an
 * object with none, or one that lacks a state, a size, an inclination or a
 * magnitude. A node that the export leaves empty takes the convention.
 */
export function holeDisk(record: ExtrasolarRecord): DiskRecord | null {
	const row = record.rows.get(SYSTEM_SLUG);
	const item = row && listItems(row, 'disk')[0];
	if (!item) return null;
	const state = DISK_STATES.find((name) => name === item.text('disk.state'));
	const outerKm = item.number('disk.outer_radius');
	const inclination = item.number('disk.inclination');
	const absMag = item.number('disk.abs_mag');
	if (!state || !outerKm || outerKm < 0 || inclination === null || absMag === null) return null;
	const node = item.number('disk.position_angle');
	const kind = NODE_SOURCES.find((name) => name === item.text('disk.position_angle_source'));
	const named = listItems(item, 'disk.assumed').map((entry) => entry.text('disk.assumed.item'));
	return {
		state,
		innerKm: item.number('disk.inner_radius'),
		outerKm,
		inclination,
		positionAngle: node ?? DISK_NODE_CONVENTION,
		nodeSource: node === null ? null : (kind ?? 'other'),
		absMag,
		assumed: DISK_FIELDS.filter((field) => named.includes(field)),
		references: citations(item, 'disk.references')
	};
}

const DEG = Math.PI / 180;
type Triple = readonly [number, number, number];

/** North and east on the sky at `sight`, the unit direction from the Sun, on
 *  the scene's axes. */
function skyAxes(sight: Vector3): { north: Vector3; east: Vector3 } {
	const pole = equatorialToScene(0, 0, 1, new Vector3());
	const east = pole.cross(sight);
	// At a celestial pole east has no direction.
	if (east.lengthSq() < 1e-20) east.set(1, 0, 0).addScaledVector(sight, -sight.x);
	east.normalize();
	return { north: new Vector3().crossVectors(sight, east), east };
}

/** The spin axis (scene axes, unit) of a disk seen from the Sun along
 *  `sight` at `inclination` and `positionAngle`, as `DiskRecord` has them. */
export function diskAxis(inclination: number, positionAngle: number, sight: Triple): Vector3 {
	const line = new Vector3(...sight).normalize();
	const { north, east } = skyAxes(line);
	const tilt = Math.sin(inclination * DEG);
	const node = positionAngle * DEG;
	return north
		.multiplyScalar(-Math.sin(node) * tilt)
		.addScaledVector(east, Math.cos(node) * tilt)
		.addScaledVector(line, -Math.cos(inclination * DEG))
		.normalize();
}

/** The inverse of `diskAxis`: the record's angles (degrees) of a spin axis. */
export function diskAngles(
	axis: Triple,
	sight: Triple
): { inclination: number; positionAngle: number } {
	const line = new Vector3(...sight).normalize();
	const spin = new Vector3(...axis).normalize();
	const { north, east } = skyAxes(line);
	const node = Math.atan2(-spin.dot(north), spin.dot(east)) / DEG;
	return {
		inclination: Math.acos(Math.min(Math.max(-spin.dot(line), -1), 1)) / DEG,
		positionAngle: (node + 360) % 360
	};
}

/** `hc / λk` at the G band's pivot, K. */
export const BAND_KELVIN = BAND_X * 1e6;
/** Least share of its face that a disk shows: its gas has a height. */
const EDGE_ON_SHARE = 0.1;
/** Rings of the sums over the disk, even in `ln r`. */
const RINGS = 256;
/** Ends of the cold branch, K: under the ionisation of hydrogen. */
export const QUIESCENT_KELVIN: readonly [number, number] = [3000, 6000];
/**
 * `3c³·m_p / (8·σ_SB·η·σ_T)` in K⁴·km, with `η = 1 − √(8/9)`, the share of
 * the rest energy that gas gives up down to the innermost orbit: over the
 * Schwarzschild radius (km), the fourth power of the temperature scale of a
 * thin disk at the Eddington rate.
 */
const EDDINGTON_K4_KM =
	(3 * 299792458 ** 3 * 1.67262192e-27) /
	(8 * 5.670374419e-8 * (1 - Math.sqrt(8 / 9)) * 6.6524587e-29 * 1e3);

/** Band light of a black body at `kelvin`, in units of `2hc²/λ⁵`. */
export function bandLight(kelvin: number): number {
	return kelvin > 0 ? 1 / Math.expm1(BAND_KELVIN / kelvin) : 0;
}

/** A bright disk's temperature over its scale at `rs` Schwarzschild radii. */
export function diskProfile(rs: number): number {
	return rs > DISK_ISCO_RS ? ((1 - Math.sqrt(DISK_ISCO_RS / rs)) / rs ** 3) ** 0.25 : 0;
}

/** The temperature scale (K) of a thin disk at the Eddington rate about a
 *  hole of Schwarzschild radius `rsKm`. */
export function eddingtonScale(rsKm: number): number {
	return (EDDINGTON_K4_KM / rsKm) ** 0.25;
}

const cosShare = (cos: number) => Math.max(Math.abs(cos), EDGE_ON_SHARE);

/** A disk as the renderer draws it, about a hole of a given size. */
export class DiskModel {
	/** Edges, Schwarzschild radii. */
	readonly innerRs: number;
	readonly outerRs: number;
	/** Spin axis, scene axes. */
	readonly axis: Vector3;
	/** One temperature all over: the quiescent state. */
	readonly flat: boolean;
	/** The temperature (K) over its profile. */
	readonly tempScale: number;
	/** The record's magnitude needs a temperature past the state's bounds:
	 *  the disk draws at the bound, and `absMag` is not the record's. */
	readonly clamped: boolean;
	/** Absolute G magnitude of the light drawn, at the record's inclination. */
	readonly absMag: number;
	/** Linear colour of the whole disk's light, its largest channel at 1. */
	readonly colour: [number, number, number];

	/** `rsKm`: the hole's Schwarzschild radius. `sight`: the direction of the
	 *  hole from the Sun, scene axes. A disk with no width has no model: see
	 *  `diskModel`. */
	constructor(
		readonly record: DiskRecord,
		rsKm: number,
		sight: Triple
	) {
		this.innerRs = Math.max((record.innerKm ?? 0) / rsKm, DISK_ISCO_RS);
		this.outerRs = record.outerKm / rsKm;
		this.axis = diskAxis(record.inclination, record.positionAngle, sight);
		this.flat = record.state === 'quiescent';
		const from = Math.log(this.innerRs);
		const step = (Math.log(this.outerRs) - from) / RINGS;
		const rgb: [number, number, number] = [0, 0, 0];
		/** Band light times area (r_s², over π) of the disk at `scale`, and
		 *  its colour summed into `into`. */
		const sum = (scale: number, into?: number[]): number => {
			let light = 0;
			for (let k = 0; k < RINGS; k++) {
				const rs = Math.exp(from + (k + 0.5) * step);
				const kelvin = scale * (this.flat ? 1 : diskProfile(rs));
				const ring = bandLight(kelvin) * 2 * rs * rs * step;
				light += ring;
				if (into) planckianRgb(kelvin, rgb).forEach((c, i) => (into[i] += c * ring));
			}
			return light;
		};
		// The Sun's disc in the same units, at magnitude 0 face on.
		const zero = (SOLAR_RADIUS_KM / rsKm) ** 2 * bandLight(SUN_TEFF) * 10 ** (0.4 * SUN_ABS_G);
		const share = cosShare(Math.cos(record.inclination * DEG));
		const want = (zero * 10 ** (-0.4 * record.absMag)) / share;
		let [low, high] = this.flat ? QUIESCENT_KELVIN : [0, eddingtonScale(rsKm)];
		this.clamped = sum(low) > want || sum(high) < want;
		if (this.clamped) low = high = sum(low) > want ? low : high;
		// The light rises with the scale.
		for (let i = 0; i < 60 && high > low; i++) {
			const middle = (low + high) / 2;
			if (sum(middle) < want) low = middle;
			else high = middle;
		}
		this.tempScale = (low + high) / 2;
		const colour = [0, 0, 0];
		const light = sum(this.tempScale, colour);
		this.absMag = -2.5 * Math.log10((light * share) / zero);
		const peak = Math.max(...colour, 1e-300);
		this.colour = [colour[0] / peak, colour[1] / peak, colour[2] / peak];
	}

	/** Surface temperature (K) at `rs` Schwarzschild radii. */
	temperature(rs: number): number {
		return this.tempScale * (this.flat ? 1 : diskProfile(rs));
	}

	/** Absolute G magnitude of the disk seen with its spin axis at an angle of
	 *  cosine `cosTilt` from the line of sight. */
	magnitude(cosTilt: number): number {
		const record = cosShare(Math.cos(this.record.inclination * DEG));
		return this.absMag + 2.5 * Math.log10(record / cosShare(cosTilt));
	}
}

/** Whether `record` draws about a hole of `rsKm`: its outer edge is outside
 *  its inner one. */
export function diskDraws(record: DiskRecord, rsKm: number): boolean {
	const inner = Math.max((record.innerKm ?? 0) / rsKm, DISK_ISCO_RS);
	return record.outerKm / rsKm > inner * 1.001;
}

/** The model of `record`, or null for a disk that does not draw. */
export function diskModel(record: DiskRecord, rsKm: number, sight: Triple): DiskModel | null {
	return diskDraws(record, rsKm) ? new DiskModel(record, rsKm, sight) : null;
}

/**
 * The screen box that holds the disk's direct image and its first image
 * around the hole, for a camera `r` Schwarzschild radii out whose line of
 * sight is at an angle of cosine `cosTilt` from the spin axis: the tangents
 * of its half-angles from the hole's centre, `along` the disk's long axis on
 * the screen and `across` it. Null where the box is the screen: the disk
 * spans over `fullReach` rad.
 */
export function diskBox(
	outerRs: number,
	r: number,
	cosTilt: number,
	fullReach: number
): { along: number; across: number } | null {
	if (r <= outerRs || Math.asin(outerRs / r) > fullReach) return null;
	// The farthest image of the rim behind the hole: the Einstein radius of
	// a source there, and what the strong field adds near the shadow.
	const lens = (Math.sqrt((2 * outerRs * r) / (r + outerRs)) + 3) / r;
	const flat = outerRs / Math.sqrt(r * r - outerRs * outerRs);
	const cos = Math.min(Math.abs(cosTilt), 1);
	// The near side of the rim is the widest across.
	const near = (outerRs * cos) / (r - outerRs * Math.sqrt(1 - cos * cos));
	return { along: flat + lens, across: Math.min(near, flat) + lens };
}
