/**
 * What the panel of a star system's node or held star shows, from its System
 * row. A node has no one-star values: its cards count what it holds, and its
 * rows are what is true of its point.
 */

import * as m from '#lib/paraglide/messages.js';
import {
	POINT_SOURCE_SLUG,
	astrometricOrbit,
	type ExtrasolarRecord,
	type StarRadius
} from '#lib/fetch/extrasolar/lookup.ts';
import {
	pairMembers,
	type HeldStarValues,
	type PairOrbit,
	type SystemMember,
	type SystemNode
} from '#lib/fetch/extrasolar/systems.ts';
import type { EntityRef } from '#lib/fetch/objects/object-data.ts';
import { RENDER_EPOCH } from '#lib/scene/starfield/record.ts';
import { ltrIsolate } from '#lib/format/bidi.ts';
import { formatDeclination, formatRightAscension } from '#lib/format/star.ts';
import { SOLAR_MASS_KG } from '#lib/format/mass.ts';
import { formatUnit, joinParts, sigFigures } from '#lib/format/quantities.ts';
import { massReading, starTemperatureReading } from '#lib/format/readings.ts';
import { systemRows, type StarSystem, type SystemRow } from '#lib/state/star-system.ts';
import type { Stat } from '../kit/StatCard.svelte';
import { formatJulianDay, formatPeriod } from '../planet/planet-rows';
import {
	PC_LY,
	diameterRow,
	diameterStat,
	distanceStat,
	epochLabel,
	gravityRow,
	hostAgeRow,
	hostMetallicityRow,
	massStat,
	meanDensityRow,
	photosphere,
	pointDistanceStat,
	row,
	rows,
	spectralType,
	starClassLabel,
	starSections,
	units,
	type StarRowEntry,
	type StarSection
} from './star-rows';

/** Significant figures of a published element. */
const ELEMENT = 6;
/** Of a semi-major axis, which a distance can scale from an angle. */
const AXIS = 5;
/** Of an assumed element. The decimals of a default node mean nothing. */
const ASSUMED = 4;
/** Of a computed element. */
const COMPUTED = 3;
/** Decimals of a Julian day: under a second. */
const JD_DECIMALS = 5;

/** An object's link in a row. */
function objectRef(id: number, name: string): EntityRef {
	return { name, primary_type: 'x', primary_id: String(id) };
}

/** The note of a held star's distance, which is that of its node. */
function distanceNote(node: SystemNode): string | undefined {
	return node.star ? m.star_distance_system() : undefined;
}

function rowDistanceStat(node: SystemNode): Stat | null {
	return node.distance === null ? null : distanceStat(node.distance);
}

function massCard(star: HeldStarValues): Stat | null {
	return star.mass === null ? null : massStat(star.mass);
}

function heldStarStats(
	node: SystemNode,
	star: HeldStarValues,
	radius: StarRadius | null
): (Stat | null)[] {
	const diameter = radius && diameterStat(radius.solar);
	const code = spectralType(star.spectralType);
	const nature =
		star.teff !== null
			? { label: m.star_stat_temperature(), ...starTemperatureReading(star.teff) }
			: code
				? { label: m.star_stat_spectral_type(), value: code }
				: null;
	return [diameter ?? massCard(star), rowDistanceStat(node), nature, diameter && massCard(star)];
}

function nodeStats(record: ExtrasolarRecord, node: SystemNode, planets: number): (Stat | null)[] {
	const ps = record.rows.get(POINT_SOURCE_SLUG);
	return [
		{ label: m.system_stars(), value: String(node.stars) },
		planets > 0 ? { label: m.exoplanet_strip_planets(), value: String(planets) } : null,
		(ps && pointDistanceStat(ps, astrometricOrbit(record))) ?? rowDistanceStat(node)
	];
}

/** The cards of a node, which holds `planets` planets, or of a held star. */
export function systemStats(record: ExtrasolarRecord, node: SystemNode, planets: number): Stat[][] {
	const cards = node.star
		? heldStarStats(node, node.star, record.metadata.radius)
		: nodeStats(record, node, planets);
	return [cards.filter((card): card is Stat => card !== null).slice(0, 3)];
}

function degrees(value: number, digits: number): string {
	return joinParts({ value: sigFigures(value, digits), unit: m.symbol_degree(), tight: true });
}

function arcseconds(value: number): string {
	return joinParts({ value: sigFigures(value), unit: m.symbol_arcsecond(), tight: true });
}

/** The element rows of a pair's orbit. An assumed or computed element says so. */
function orbitElements(orbit: PairOrbit): {
	period: StarRowEntry;
	axis: StarRowEntry;
	shape: StarRowEntry[];
} {
	const assumed = (name: string) => orbit.assumed.includes(name);
	const computed = (name: string) => orbit.computed.includes(name);
	const note = (name: string) =>
		assumed(name) ? m.exoplanet_assumed() : computed(name) ? m.exoplanet_computed() : undefined;
	const digits = (name: string, published = ELEMENT) =>
		assumed(name) ? ASSUMED : computed(name) ? COMPUTED : published;
	const angle = (label: string, name: string, value: number) => ({
		label,
		value: degrees(value, digits(name)),
		note: note(name)
	});
	const epoch = formatJulianDay(Number(orbit.periastronTime.toFixed(JD_DECIMALS)));
	const angular = orbit.semiMajorAxisArcsec;
	return {
		period: {
			label: m.orbital_period(),
			value: formatPeriod(orbit.period, digits('period')),
			note: note('period')
		},
		axis: {
			label: m.semi_major_axis(),
			value: joinParts({
				value: sigFigures(orbit.semiMajorAxis, digits('semi_major_axis', AXIS)),
				unit: formatUnit('astronomical_unit', true)
			}),
			note: note('semi_major_axis'),
			tooltip: angular === null ? undefined : arcseconds(angular)
		},
		shape: rows([
			{
				label: m.eccentricity(),
				value: sigFigures(orbit.eccentricity, digits('eccentricity')),
				note: note('eccentricity')
			},
			angle(m.inclination(), 'inclination', orbit.inclination),
			angle(
				orbit.nodeAscending ? m.exoplanet_row_node() : m.system_row_either_node(),
				'node',
				orbit.node
			),
			angle(m.exoplanet_row_omega(), 'arg_periastron', orbit.argPeriastron),
			{
				label: m.exoplanet_row_periastron_time(),
				value: epoch.value,
				note: note('epoch'),
				tooltip: epoch.tooltip
			},
			orbit.centre === 'primary' ? row(m.system_orbit_centre(), m.system_member_primary()) : null
		])
	};
}

function orbitRows(orbit: PairOrbit): StarRowEntry[] {
	const { period, axis, shape } = orbitElements(orbit);
	return [period, axis, ...shape];
}

/** The two members of a node that make a pair. They are the members of its
 *  orbit, else its only two. None for a node of three or more with no orbit. */
function pairOf(node: SystemNode): readonly (SystemMember | undefined)[] {
	if (node.orbit) return pairMembers(node, node.orbit);
	return node.members.length === 2 ? node.members : [];
}

/** The pair of a held star, its orbit partner, and the size of their orbit.
 *  The third star of a point of three is only part of the point. */
function pairRows(node: SystemNode, system: StarSystem | null): StarRowEntry[] {
	const pair = node.parent === null ? undefined : system?.nodes.get(node.parent);
	if (!system || !pair) return [];
	const name = system.names.get(pair.id) || String(pair.id);
	const link = [objectRef(pair.id, name)];
	const [first, second] = pairOf(pair);
	const partner = first?.id === node.id ? second : second?.id === node.id ? first : undefined;
	if (!partner) return [{ label: m.property_name_part_of(), value: '', entities: link }];
	const other = systemRows(system, pair.id).find(
		({ depth, member }) => depth === 0 && member === partner
	);
	const out: StarRowEntry[] = [{ label: m.system_row_pair(), value: '', entities: link }];
	if (other) {
		const { id } = partner;
		out.push({
			label: m.system_row_partner(),
			value: '',
			entities: [id === null ? { name: other.name } : objectRef(id, other.name)]
		});
	}
	if (pair.orbit) {
		const { period, axis } = orbitElements(pair.orbit);
		out.push(period, axis);
	}
	return out;
}

/** The place of a row with no Point source row. */
function placeRows(node: SystemNode): StarRowEntry[] {
	const { ra, dec, distance } = node;
	return rows([
		ra !== null && dec !== null ? row(m.star_row_ra(), formatRightAscension(ra, dec, null)) : null,
		dec !== null ? row(m.star_row_dec(), formatDeclination(dec, null)) : null,
		dec !== null ? row(m.orbit_epoch(), epochLabel(RENDER_EPOCH)) : null,
		distance !== null
			? {
					label: m.star_row_distance(),
					value: joinParts({ value: sigFigures(distance * PC_LY), unit: units().ly }),
					note: distanceNote(node)
				}
			: null
	]);
}

function positionSection(node: SystemNode): StarSection {
	return { key: 'position', title: m.star_section_position(), rows: placeRows(node) };
}

/** What the class of a black hole rests on, graded as a position accuracy is. */
const CLASS_BASES: Record<string, { label: () => string; tooltip: () => string; dot: string }> = {
	candidate: {
		label: m.star_class_candidate,
		tooltip: m.tooltip_star_class_candidate,
		dot: 'bg-amber-400'
	},
	confirmed: {
		label: m.star_class_confirmed,
		tooltip: m.tooltip_star_class_confirmed,
		dot: 'bg-emerald-400'
	}
};

/** The class of a held star whose class has a basis. */
function classRow(cls: string | null, basis: string | null): StarRowEntry | null {
	const graded = basis === null ? undefined : CLASS_BASES[basis];
	if (!cls || !graded) return null;
	return {
		label: m.exoplanet_row_class(),
		value: starClassLabel(cls),
		note: graded.label(),
		tooltip: graded.tooltip(),
		dot: graded.dot
	};
}

function heldStarSections(
	node: SystemNode,
	star: HeldStarValues,
	record: ExtrasolarRecord,
	system: StarSystem | null
): StarSection[] {
	const radius = record.metadata.radius;
	const diameter = diameterRow(radius, null, star.hostRadiusError);
	const mass =
		star.mass === null
			? null
			: { label: m.star_stat_mass(), ...massReading(star.mass * SOLAR_MASS_KG) };
	const type = row(m.star_stat_spectral_type(), spectralType(star.spectralType));
	return [
		{ key: 'orbit', title: m.orbit(), rows: pairRows(node, system) },
		{
			key: 'classification',
			title: m.classification(),
			rows: rows([classRow(record.metadata.class, star.classBasis), type, hostAgeRow(star.age)])
		},
		{
			key: 'atmosphere',
			title: m.atmosphere(),
			rows: rows([hostMetallicityRow(star.metallicity)])
		},
		{
			key: 'surface',
			title: m.surface(),
			rows: rows([diameter, gravityRow(star.logg)]),
			temperature: photosphere(star.teff)
		},
		{
			key: 'interior',
			title: m.interior(),
			rows: rows([mass, meanDensityRow(star.mass, radius?.solar ?? null)])
		},
		positionSection(node)
	];
}

/** The sections of a node or a held star, in panel order. */
export function systemSections(
	record: ExtrasolarRecord,
	node: SystemNode,
	system: StarSystem | null
): StarSection[] {
	if (node.star) {
		return heldStarSections(node, node.star, record, system).filter(
			({ rows, temperature }) => rows.length > 0 || temperature
		);
	}
	const point = starSections(record, { node });
	return [
		{ key: 'orbit', title: m.orbital_elements(), rows: node.orbit ? orbitRows(node.orbit) : [] },
		...(point.length > 0 ? point : [positionSection(node)])
	].filter(({ rows }) => rows.length > 0);
}

/** A list row's figures: what the star is, then where it is. A star's class
 *  other than `star` comes first. */
export function memberFigures(row: SystemRow): { what: string; where: string } {
	const { member, stars, held } = row;
	const { separation, period } = member;
	const mass = member.mass ?? held?.mass ?? null;
	const code = spectralType(member.spectralType ?? held?.spectralType ?? null);
	const solar =
		mass === null ? null : ltrIsolate(`${sigFigures(mass)}\u00a0${m.symbol_solar_mass()}`);
	const kind = row.class && row.class !== 'star' ? starClassLabel(row.class) : null;
	const what = stars === null ? [kind, code, solar] : [m.system_star_count({ count: stars })];
	const where = [
		separation === null ? null : arcseconds(separation),
		period === null ? null : formatPeriod(period)
	];
	return { what: what.filter(Boolean).join(' · '), where: where.filter(Boolean).join(' · ') };
}
