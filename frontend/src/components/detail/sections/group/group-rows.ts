/**
 * What the panel of a group, a cluster or a supercluster of galaxies shows:
 * its Galaxy group row. The sources footer credits the catalogues that its
 * `*_source` columns name.
 */

import * as m from '#lib/paraglide/messages.js';
import type { GroupMass, GroupRow } from '#lib/fetch/extrasolar/groups.ts';
import { formatNumber } from '#lib/format/quantities.ts';
import { lengthReading, solarMassReading } from '#lib/format/readings.ts';
import type { Stat } from '../kit/StatCard.svelte';
import {
	distanceCard,
	distanceRows,
	magnitudeValue,
	measuredValue,
	positionRows
} from '../galaxy/place-rows';
import { rows, units, type StarRowEntry, type StarSection } from '../star/star-rows';

/** What a catalogue's mass is the mass of. */
const MASS_DEFINITIONS: Record<string, () => string> = {
	m500: m.galaxy_group_mass_m500,
	m200: m.galaxy_group_mass_m200,
	virial: m.galaxy_group_mass_virial,
	luminosity: m.galaxy_group_mass_luminosity
};

function massDefinition(mass: GroupMass): string | undefined {
	return mass.definition ? MASS_DEFINITIONS[mass.definition]?.() : undefined;
}

function massRow(mass: GroupMass | null): StarRowEntry | null {
	if (!mass) return null;
	return {
		label: m.star_stat_mass(),
		...solarMassReading(mass),
		note: massDefinition(mass)
	};
}

function catalogueMembersRow(group: GroupRow): StarRowEntry | null {
	const count = group.memberCount;
	return (
		count && {
			label: m.galaxy_group_row_catalogue_members(),
			definition: m.tooltip_catalogue_members(),
			value: formatNumber(count.value)
		}
	);
}

/** The sections of a group's panel, in order; an empty one is left out. */
export function groupSections(group: GroupRow | null): StarSection[] {
	if (!group) return [];
	const { measured, richness } = group;
	const sections: StarSection[] = [
		{
			key: 'distance',
			title: m.star_stat_distance(),
			rows: rows([
				...distanceRows(group.adopted, null, group.redshift),
				measured && {
					label: m.galaxy_row_distance_modulus(),
					value: magnitudeValue(measured.modulus, measured.error)
				}
			])
		},
		{
			key: 'mass',
			title: m.star_stat_mass(),
			rows: rows([
				catalogueMembersRow(group),
				massRow(group.mass),
				group.velocityDispersion && {
					label: m.galaxy_group_row_velocity_dispersion(),
					value: measuredValue(group.velocityDispersion, units().kms, 0)
				},
				group.r500 && {
					label: m.galaxy_group_row_r500(),
					definition: m.tooltip_r500(),
					...lengthReading(group.r500.value, { error: group.r500.error })
				},
				richness && {
					label: m.galaxy_group_row_richness(),
					definition: m.tooltip_richness(),
					value: formatNumber(richness.value)
				},
				richness?.class != null
					? { label: m.galaxy_group_row_richness_class(), value: formatNumber(richness.class) }
					: null
			])
		},
		{
			key: 'position',
			title: m.star_section_position(),
			rows: rows(positionRows(group.ra, group.dec))
		}
	];
	return sections.filter((section) => section.rows.length > 0);
}

/** The cards, one row: how far, how many members, how heavy. The members
 *  are those that the panel lists, so the card and the list agree. A card
 *  holds the value alone, as the distance card does: a note would not fit,
 *  so the bounds and the mass's definition are in the row. */
export function groupStats(group: GroupRow | null): Stat[][] {
	if (!group) return [];
	const { mass, held } = group;
	const cards: (Stat | null)[] = [
		distanceCard(group.adopted),
		held > 0 ? { label: m.group_stat_members(), value: formatNumber(held) } : null,
		mass && {
			label: m.star_stat_mass(),
			...solarMassReading({ value: mass.value }, { card: true })
		}
	];
	const shown = cards.filter((card): card is Stat => card !== null);
	return shown.length ? [shown] : [];
}
