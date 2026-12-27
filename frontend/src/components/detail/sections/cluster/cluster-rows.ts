/**
 * What the panel of a star cluster or an association shows: its Population
 * row. The sources footer credits the catalogues that its `*_source` columns
 * name.
 */

import * as m from '#lib/paraglide/messages.js';
import type { ClusterAge, ClusterRow, Measured } from '#lib/fetch/extrasolar/clusters.ts';
import { printedAge, yearsReading } from '#lib/format/age.ts';
import { formatNumber, isolatedQuantity, sigFigures } from '#lib/format/quantities.ts';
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

/** A Measured row, or null. */
function measuredRow(
	label: string,
	value: Measured | null,
	unit = '',
	decimals = 2
): StarRowEntry | null {
	return value && { label, value: measuredValue(value, unit, decimals) };
}

function magnitudeRow(label: string, value: Measured | null): StarRowEntry | null {
	return value && { label, value: magnitudeValue(value.value, value.error) };
}

function radiusRow(label: string, pc: number | null, definition?: string): StarRowEntry | null {
	return pc === null ? null : { label, definition, ...lengthReading(pc) };
}

/** A measured age at the panel's figures; a range or a limit as printed. */
function ageRow(age: ClusterAge | null, style?: { card: boolean }): StarRowEntry | null {
	if (!age) return null;
	const label = m.star_row_age();
	if (age.value !== null) return { label, ...yearsReading(age.value * 1e6, style) };
	const gyr = (myr: number | null) => (myr === null ? null : myr / 1e3);
	const bounds = { value: null, lower: gyr(age.lower), upper: gyr(age.upper) };
	const printed = printedAge(bounds, style);
	return printed && { label, ...printed };
}

function massRow(mass: Measured | null): StarRowEntry | null {
	if (!mass) return null;
	const { value, error } = mass;
	const bounded = error !== null;
	return {
		label: m.star_stat_mass(),
		...solarMassReading({
			value,
			lower: bounded ? value - error : null,
			upper: bounded ? value + error : null
		})
	};
}

/** The sections of a cluster's panel, in order; an empty one is left out. */
export function clusterSections(
	cluster: ClusterRow | null,
	host: string | null = null
): StarSection[] {
	if (!cluster) return [];
	const { radii } = cluster;
	const sections: StarSection[] = [
		{
			key: 'classification',
			title: m.classification(),
			rows: rows([
				ageRow(cluster.age),
				measuredRow(m.star_row_metallicity_feh(), cluster.metallicity, units().dex),
				magnitudeRow(m.cluster_row_extinction(), cluster.extinction)
			])
		},
		{
			key: 'distance',
			title: m.star_stat_distance(),
			rows: rows([
				...distanceRows(cluster.adopted, null, null, host),
				measuredRow(m.star_row_parallax(), cluster.parallax, units().mas, 3)
			])
		},
		{
			key: 'structure',
			title: m.tab_structure(),
			rows: rows([
				radiusRow(m.cluster_row_core_radius(), radii?.core ?? null),
				radiusRow(
					m.cluster_row_half_member_radius(),
					radii?.half ?? null,
					m.tooltip_half_member_radius()
				),
				radiusRow(m.galaxy_row_half_light_radius(), radii?.halfLight ?? null),
				radiusRow(m.cluster_row_tidal_radius(), radii?.tidal ?? null),
				cluster.diameter && {
					label: m.galaxy_row_angular_diameter(),
					value: isolatedQuantity({
						value: sigFigures(cluster.diameter.value),
						unit: m.symbol_arcminute(),
						tight: true
					})
				}
			])
		},
		{
			key: 'mass',
			title: m.star_stat_mass(),
			rows: rows([
				massRow(cluster.mass),
				cluster.memberCount && {
					label: m.group_stat_members(),
					value: formatNumber(cluster.memberCount.value)
				}
			])
		},
		{
			key: 'motion',
			title: m.cluster_section_motion(),
			rows: rows([
				measuredRow(m.star_row_pm_ra(), cluster.pmra, units().masPerYear, 3),
				measuredRow(m.star_row_pm_dec(), cluster.pmdec, units().masPerYear, 3),
				measuredRow(m.star_row_radial_velocity(), cluster.radialVelocity, units().kms, 1)
			])
		},
		{
			key: 'brightness',
			title: m.star_section_brightness(),
			rows: rows([
				magnitudeRow(m.cluster_row_integrated_v(), cluster.integratedV),
				magnitudeRow(m.cluster_row_members_g(), cluster.membersG)
			])
		},
		{
			key: 'position',
			title: m.star_section_position(),
			rows: rows(positionRows(cluster.ra, cluster.dec))
		}
	];
	return sections.filter((section) => section.rows.length > 0);
}

/** The cards, one row: how far, how old, and how heavy or else how many members. */
export function clusterStats(cluster: ClusterRow | null): Stat[][] {
	if (!cluster) return [];
	const age = ageRow(cluster.age, { card: true });
	const { mass, memberCount: members } = cluster;
	// A card holds the value alone, as the distance card does: the error is in the row.
	const cards: (Stat | null)[] = [
		distanceCard(cluster.adopted),
		age && { label: m.star_row_age(), value: age.value, tooltip: age.tooltip },
		mass
			? { label: m.star_stat_mass(), ...solarMassReading({ value: mass.value }, { card: true }) }
			: members && { label: m.group_stat_members(), value: formatNumber(members.value) }
	];
	const shown = cards.filter((card): card is Stat => card !== null);
	return shown.length ? [shown] : [];
}
