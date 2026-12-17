/**
 * Compact objects in the scene, by their Metadata class.
 *
 * A remnant takes none of its point's light. A lens body is a remnant that
 * the lens quad draws: a black hole (`hole.ts`) or a neutron star. Both bend
 * light by the Schwarzschild radius of their mass. A neutron star also draws
 * its surface (`surface.ts`), and takes 1.4 solar masses, a radius of 12 km
 * and a surface temperature of 1e5 K where the export gives none.
 *
 * A neutron star with a measured magnitude of its home row keeps that light
 * as its starfield point. Its surface takes over where its image is a few
 * pixels wide (`imageShare`), as a photosphere does for a star.
 */
import {
	PULSAR_TIMING_SLUG,
	type ExtrasolarRecord,
	type TableRow
} from '#lib/fetch/extrasolar/lookup.ts';
import { systemNode } from '#lib/fetch/extrasolar/systems.ts';
import { positiveNumber } from '#lib/scene/starfield/record.ts';
import type { StarAnchor } from '#lib/types/objects.ts';
import { RS_KM_PER_SOLAR_MASS, holeRsKm } from './hole.ts';
import { PHOTON_SPHERE_RS, surfaceImpact } from './surface.ts';

/** The classes of a remnant. `compact object` is one of unknown kind. */
const REMNANT_CLASSES: ReadonlySet<string> = new Set([
	'black hole',
	'neutron star',
	'pulsar',
	'magnetar',
	'white dwarf',
	'compact object'
]);
const NEUTRON_STAR_CLASSES: ReadonlySet<string> = new Set(['neutron star', 'pulsar', 'magnetar']);
/** An unresolved pulsar and its companion. With no optical counterpart, its
 *  Pulsar timing row is its home, and it draws as its pulsar. */
const BINARY_PULSAR_CLASS = 'binary pulsar';

/** Values of a neutron star that the export does not give. */
export const NEUTRON_STAR_MASS = 1.4;
export const NEUTRON_STAR_RADIUS_KM = 12;
export const NEUTRON_STAR_KELVIN = 1e5;
/** Camera distance that frames a neutron star, in its radii: its lensed disc
 *  is about 3° across at the defaults. */
export const NEUTRON_STAR_VIEW_RADII = 50;

export type NeutronStarField = 'mass' | 'radius' | 'surface_temperature';
/** The row of a neutron star's mass: the System row of a held star, or the
 *  Pulsar timing row. */
export type NeutronMassRow = 'system' | 'timing';

/** A neutron star as the scene draws it. */
export interface NeutronStar {
	/** Solar masses. */
	mass: number;
	radiusKm: number;
	/** Radius that the scene draws and keeps the camera off, km. */
	drawnKm: number;
	/** Radius of its image to a distant observer, km. */
	imageKm: number;
	/** Surface temperature that a distant observer sees, K. */
	kelvin: number;
	/** The values that are the class defaults, which only the scene shows. */
	defaults: readonly NeutronStarField[];
	/** The mass is a held star's that a rule fills. */
	massAssumed: boolean;
	/** The temperature comes from the star's age. */
	estimated: boolean;
	/** The row of the mass, null for the default. */
	massRow: NeutronMassRow | null;
	/** The Pulsar timing row of the measured values. */
	timing: TableRow | null;
}

/** Whether a member of class `cls` is a remnant. */
export function isRemnantClass(cls: string | null): boolean {
	return cls !== null && REMNANT_CLASSES.has(cls);
}

/** Whether a member of class `cls` is a lens body. A binary pulsar is one
 *  only by its home (`isNeutronStar`). */
export function isLensClass(cls: string | null): boolean {
	return cls === 'black hole' || (cls !== null && NEUTRON_STAR_CLASSES.has(cls));
}

/** Whether `record` draws as a neutron star. */
export function isNeutronStar(record: ExtrasolarRecord): boolean {
	const cls = record.metadata.class;
	if (cls === BINARY_PULSAR_CLASS) return record.home === PULSAR_TIMING_SLUG;
	return cls !== null && NEUTRON_STAR_CLASSES.has(cls);
}

/** The neutron star of `record`, undefined for any other object. `timing`:
 *  its Pulsar timing row, which for a held star is on its point. The mass is
 *  a held star's measured System-row mass, else the timing mass, else a held
 *  mass that a rule fills, which is assumed. */
export function neutronStar(
	record: ExtrasolarRecord,
	timing: TableRow | null = record.rows.get(PULSAR_TIMING_SLUG) ?? null
): NeutronStar | undefined {
	if (!isNeutronStar(record)) return undefined;
	const measured = (column: string) => (timing && positiveNumber(timing, column)) ?? null;
	const held = systemNode(record)?.star;
	const heldMass = held?.mass || null;
	const heldAssumed = !!held?.assumed.includes('mass');
	const timingMass = measured('mass');
	const massRow: NeutronMassRow | null =
		heldMass && !heldAssumed ? 'system' : timingMass ? 'timing' : heldMass ? 'system' : null;
	const mass = (massRow === 'timing' ? timingMass : heldMass) ?? NEUTRON_STAR_MASS;
	const radiusKm = measured('radius');
	const kelvin = measured('surface_temperature');
	const defaults: NeutronStarField[] = [];
	if (!massRow) defaults.push('mass');
	if (!radiusKm) defaults.push('radius');
	if (!kelvin) defaults.push('surface_temperature');
	const rsKm = mass * RS_KM_PER_SOLAR_MASS;
	const radius = radiusKm ?? NEUTRON_STAR_RADIUS_KM;
	// A radius inside the photon sphere, as of a wrong mass, has no surface to draw.
	const drawnKm = Math.max(radius, PHOTON_SPHERE_RS * rsKm);
	return {
		mass,
		radiusKm: radius,
		drawnKm,
		imageKm: surfaceImpact(drawnKm / rsKm) * rsKm,
		kelvin: kelvin ?? NEUTRON_STAR_KELVIN,
		defaults,
		massAssumed: massRow === 'system' && heldAssumed,
		estimated: kelvin !== null && timing?.text('surface_temperature_basis') === 'age',
		massRow,
		timing
	};
}

/** The Schwarzschild radius (km) of a lens body: a black hole, null with no
 *  mass, or a neutron star. Undefined for any other object. */
export function lensRsKm(
	record: ExtrasolarRecord,
	star = neutronStar(record)
): number | null | undefined {
	return star ? star.mass * RS_KM_PER_SOLAR_MASS : holeRsKm(record);
}

/** Whether the starfield draws the point of `anchor`: a star that is no lens
 *  body, or a neutron star with a measured magnitude. */
export function hasStarPoint(anchor: StarAnchor): boolean {
	return anchor.lensRsKm === undefined || (!!anchor.neutronStar && anchor.absMag !== null);
}
