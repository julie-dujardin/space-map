/**
 * A body's mass and density as the export chose them, for the rows and the
 * stat cards that show them. A system mass, and the density over it, say they
 * are the system's: a reader would take them for the body's.
 */
import * as m from '#lib/paraglide/messages.js';
import type {
	BodyAge,
	BodyAgeKind,
	GlobalObjectData,
	QuantityWithUnit
} from '#lib/fetch/objects/object-data.ts';
import { PAPER_YEARS, timeReading } from '#lib/format/age.ts';
import { published, written } from '#lib/format/published.ts';
import { densityReading, massReading } from '#lib/format/readings.ts';

export interface BodyValueRow {
	label: string;
	/** What the label means, where the label alone does not say. */
	tooltip?: string;
	value: string;
	/** What the figure comes to against one a reader knows. */
	valueTooltip?: string;
	/** The word after a value that is not a measurement. */
	note?: string;
}

/** The word on a nominal value, as a planet's estimated values carry it. */
export function nominalNote(nominal: boolean | undefined): string | undefined {
	return nominal ? m.exoplanet_estimated() : undefined;
}

export function massRow(global: GlobalObjectData | null): BodyValueRow | null {
	const kg = global?.mass_kg;
	if (kg == null) return null;
	const system = global?.mass_system === true;
	const { value, tooltip } = massReading(kg, { self: global?.id });
	return {
		label: system ? m.binary_system_mass() : m.property_name_mass(),
		tooltip: system ? m.tooltip_system_mass() : undefined,
		value,
		valueTooltip: tooltip,
		note: nominalNote(global?.mass_nominal)
	};
}

/** The Binary system section's system mass, from AsterSat's orbit fit or
 *  Johnston's paper. None where the export's mass is the system's: that one
 *  shows once, as the body's mass. */
export function binarySystemMass(global: GlobalObjectData): QuantityWithUnit | undefined {
	if (global.mass_system) return undefined;
	return global.astersat?.system_mass ?? global.johnston?.mass;
}

/** The word on `binarySystemMass` where it is Johnston's assumed or
 *  estimated mass. */
export function binarySystemMassNote(global: GlobalObjectData): string | undefined {
	if (!binarySystemMass(global) || global.astersat?.system_mass) return undefined;
	return nominalNote(global.johnston?.mass_nominal);
}

export function densityRow(global: GlobalObjectData | null): BodyValueRow | null {
	const density = global?.mean_density_g_cm3;
	if (density == null) return null;
	const system = global?.mass_system === true;
	const { value, tooltip } = densityReading(density);
	return {
		label: system ? m.system_density() : m.property_name_density(),
		tooltip: system ? m.tooltip_system_density() : undefined,
		value,
		valueTooltip: tooltip,
		note: nominalNote(global?.mean_density_nominal)
	};
}

interface AgeKind {
	label: () => string;
	/** What the label means, where it does not say. */
	definition?: () => string;
	/** It dates an event. The others are the ages of something. */
	event?: true;
}

const AGE_KINDS: Record<BodyAgeKind, AgeKind> = {
	formation: { label: m.body_age_formation, event: true },
	accretion_midpoint: { label: m.body_age_accretion_midpoint, event: true },
	core_formation: { label: m.body_age_core_formation, event: true },
	differentiation: { label: m.body_age_differentiation, event: true },
	surface: { label: m.activity_surface_age, definition: m.body_age_surface_definition },
	oldest_surface: {
		label: m.body_age_oldest_surface,
		definition: m.body_age_surface_definition
	},
	ring_exposure: {
		label: m.body_age_ring_exposure,
		definition: m.body_age_ring_exposure_definition
	},
	parent_body_accretion: {
		label: m.body_age_parent_body_accretion,
		definition: m.body_age_parent_body_definition,
		event: true
	}
};

/** The published ages of a body, each under the name of what it dates and
 *  in the frame of its paper. */
export function ageRows(ages: readonly BodyAge[] | undefined): BodyValueRow[] {
	return (ages ?? []).flatMap((age) => {
		// An export newer than the app can name a kind that has no label here.
		const kind = AGE_KINDS[age.kind] as AgeKind | undefined;
		const write = written(age);
		if (!kind || !write) return [];
		const afterCais = age.frame === 'after_cais';
		const years = PAPER_YEARS[age.unit];
		const { value } = timeReading(
			(age.value ?? age.upper ?? age.lower)! * years,
			(factor) => write(published('', { factor: years * factor })),
			{ ago: kind.event && !afterCais }
		);
		return [
			{
				label: age.feature ? m.body_age_surface_of({ feature: age.feature }) : kind.label(),
				tooltip: kind.definition?.(),
				value: afterCais ? m.body_age_after_cais({ age: value }) : value,
				valueTooltip: afterCais ? m.body_age_cais_definition() : undefined
			}
		];
	});
}
