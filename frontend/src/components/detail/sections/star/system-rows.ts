/**
 * What the panel of a star system's node or held star shows, from its System
 * row. A node has no one-star values: its cards count what it holds, and its
 * rows are what is true of its point.
 */

import { placementText } from '#lib/format/placement.ts';
import * as m from '#lib/paraglide/messages.js';
import {
	POINT_SOURCE_SLUG,
	PULSAR_TIMING_SLUG,
	X_RAY_BINARY_SLUG,
	X_RAY_BINARY_SOURCES,
	astrometricOrbit,
	type ExtrasolarRecord
} from '#lib/fetch/extrasolar/lookup.ts';
import {
	orbitPlacement,
	pairMembers,
	type HeldStarValues,
	type PairOrbit,
	type SystemCitation,
	type SystemMember,
	type SystemNode
} from '#lib/fetch/extrasolar/systems.ts';
import { systemDepth } from '#lib/fetch/extrasolar/magellanic.ts';
import type { EntityRef } from '#lib/fetch/objects/object-data.ts';
import {
	isLensClass,
	isNeutronStar,
	isRemnantClass,
	neutronStar,
	type NeutronStar
} from '#lib/scene/black-hole/compact.ts';
import { holeDisk, type DiskNodeSource } from '#lib/scene/black-hole/disk.ts';
import { faintShare } from '#lib/scene/exoplanets/pair-orbits.ts';
import { RENDER_EPOCH } from '#lib/scene/starfield/record.ts';
import { formatJulianDate } from '#lib/format/date.ts';
import { tdbToUtc } from '#lib/time/jd.ts';
import { formatDeclination, formatRightAscension, starClassLabel } from '#lib/format/star.ts';
import { SUN_WORDS } from '#lib/format/light.ts';
import { SOLAR_MASS_KG } from '#lib/format/mass.ts';
import {
	earthRatioSpan,
	errorDecimals,
	formatUnit,
	fractionDigits,
	formatValueSpan,
	joinParts,
	powerOfTen,
	sigFigures
} from '#lib/format/quantities.ts';
import { massReading, solarMassReading, starTemperatureReading } from '#lib/format/readings.ts';
import { systemRows, type StarSystem, type SystemRow } from '#lib/state/star-system.ts';
import type { Stat } from '../kit/StatCard.svelte';
import { formatJulianDay } from '../planet/planet-rows';
import { formatPeriod } from '#lib/format/duration.ts';
import {
	neutronStarCitations,
	neutronStarSections,
	neutronStarStats,
	pulsarRows,
	spinCitations,
	withUlxSections
} from './compact-rows';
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
	starSections,
	distanceReason,
	sharedUncertainty,
	surfaceReason,
	units,
	withAccuracy,
	type DistanceCard,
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

interface NodeDistance {
	pc: number;
	/** Why it is of low accuracy. */
	reason: string | undefined;
	/** Why it is uncertain. */
	uncertainty: string | undefined;
}

/** The distance of a node. A held star shows its node's distance, where
 *  `system` has the node. A node with no method of its own shares the
 *  distance of its root, whose row says what it rests on. */
function nodeDistance(node: SystemNode, system: StarSystem | null): NodeDistance | null {
	const parent = node.star && node.parent !== null ? system?.nodes.get(node.parent) : undefined;
	const pc = node.distance ?? parent?.distance ?? null;
	if (pc === null) return null;
	const method =
		(parent ?? node).distanceMethod ?? system?.nodes.get(node.root)?.distanceMethod ?? null;
	const depth = systemDepth(method, pc);
	const reason = depth ? surfaceReason(depth) : distanceReason(method);
	return { pc, reason, uncertainty: sharedUncertainty(method) };
}

/** The distance card of a node or a held star. A node takes the distance of
 *  its Point source row first. */
function distanceCard(
	record: ExtrasolarRecord,
	node: SystemNode,
	system: StarSystem | null
): DistanceCard {
	const ps = node.star ? undefined : record.rows.get(POINT_SOURCE_SLUG);
	const point = ps && pointDistanceStat(ps, astrometricOrbit(record));
	if (point?.card) return point;
	const distance = nodeDistance(node, system);
	return {
		card: distance && distanceStat(distance.pc, distance.uncertainty),
		reason: distance?.reason
	};
}

function massCard(star: HeldStarValues): Stat | null {
	if (star.mass === null) return null;
	return { ...massStat(star.mass), note: assumedMass(star) };
}

function assumedMass(star: HeldStarValues): string | undefined {
	return star.assumed.includes('mass') ? m.exoplanet_assumed() : undefined;
}

function heldStarStats(
	record: ExtrasolarRecord,
	star: HeldStarValues,
	neutron: NeutronStar | undefined,
	distance: Stat | null
): (Stat | null)[] {
	if (neutron) return [...neutronStarStats(neutron), distance];
	const radius = record.metadata.radius;
	const diameter = radius && diameterStat(radius.solar);
	const code = spectralType(star.spectralType);
	const nature =
		star.teff !== null
			? { label: m.star_stat_temperature(), ...starTemperatureReading(star.teff) }
			: code
				? { label: m.star_stat_spectral_type(), value: code }
				: null;
	return [diameter ?? massCard(star), distance, nature, diameter && massCard(star)];
}

function nodeStats(node: SystemNode, planets: number, distance: Stat | null): (Stat | null)[] {
	return [
		{ label: m.system_stars(), value: String(node.stars) },
		planets > 0 ? { label: m.exoplanet_strip_planets(), value: String(planets) } : null,
		distance
	];
}

/** The cards of a node, which holds `planets` planets, or of a held star of
 *  `system`. */
export function systemStats(
	record: ExtrasolarRecord,
	node: SystemNode,
	planets: number,
	system: StarSystem | null = null
): Stat[][] {
	const distance = distanceCard(record, node, system);
	const cards = node.star
		? heldStarStats(record, node.star, heldNeutronStar(record, node, system), distance.card)
		: nodeStats(node, planets, distance.card);
	return [withAccuracy(cards, distance, distance.card ? placementCard(node, system) : undefined)];
}

/** The scene already flags a held star whose orbital placement is assumed. */
function placementCard(node: SystemNode, system: StarSystem | null): Stat | undefined {
	const parent = node.star && node.parent !== null ? system?.nodes.get(node.parent) : null;
	if (!parent?.orbit) return undefined;
	const { orbit } = parent;
	if (!pairMembers(parent, orbit).some((member) => member?.id === node.id)) return undefined;
	if (orbitPlacement(orbit) !== 'measured') return undefined;
	const oriented = orbit.nodeAscending && !orbit.assumed.includes('node');
	return {
		label: m.position_accuracy(),
		value: oriented ? m.position_accuracy_high() : m.position_accuracy_medium(),
		tooltip: placementText(orbit),
		dot: oriented ? 'bg-emerald-400' : 'bg-amber-400'
	};
}

function degrees(value: number, digits: number): string {
	return joinParts({ value: sigFigures(value, digits), unit: m.symbol_degree(), tight: true });
}

function arcseconds(value: number): string {
	return joinParts({ value: sigFigures(value), unit: m.symbol_arcsecond(), tight: true });
}

/** The element rows of a pair's orbit. A note marks each assumed or computed
 *  element, and an axis from assumed `masses` is assumed. */
function orbitElements(orbit: PairOrbit): {
	period: StarRowEntry;
	axis: StarRowEntry;
	shape: StarRowEntry[];
} {
	const assumed = (name: string) =>
		orbit.assumed.includes(name) ||
		(name === 'semi_major_axis' &&
			orbit.computed.includes(name) &&
			(orbit.assumed.includes('masses') || orbit.assumed.includes('period')));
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
	const epoch = Number(orbit.periastronTime.toFixed(JD_DECIMALS));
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
				// A catalogue's epoch is TDB, the shown time UTC.
				value: formatJulianDate(tdbToUtc(epoch), fractionDigits(epoch) > 0),
				note: note('epoch'),
				tooltip: m.tooltip_julian_day({ value: formatJulianDay(epoch).value })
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
function placeRows(node: SystemNode, system: StarSystem | null): StarRowEntry[] {
	const { ra, dec } = node;
	const distance = nodeDistance(node, system);
	return rows([
		ra !== null && dec !== null ? row(m.star_row_ra(), formatRightAscension(ra, dec, null)) : null,
		dec !== null ? row(m.star_row_dec(), formatDeclination(dec, null)) : null,
		dec !== null ? row(m.orbit_epoch(), epochLabel(RENDER_EPOCH)) : null,
		distance !== null
			? {
					label: m.star_row_distance(),
					value: joinParts({ value: sigFigures(distance.pc * PC_LY), unit: units().ly }),
					note: distanceNote(node),
					tooltip: distance.reason ?? distance.uncertainty
				}
			: null
	]);
}

function positionSection(node: SystemNode, system: StarSystem | null): StarSection {
	return { key: 'position', title: m.star_section_position(), rows: placeRows(node, system) };
}

/** What a class rests on: a dark companion of a Gaia DR4 orbit, the compact
 *  object of an X-ray binary, the mass of a galaxy's central black hole, or
 *  the X-ray luminosity of a ULX candidate. */
export type ClassEvidence = 'orbit' | 'x-ray' | 'central' | 'ulx';

interface ClassBasis {
	label: () => string;
	/** The class with its basis, in a list of stars. */
	figure: (inputs: { class: string }) => string;
	/** Why, by the evidence. */
	tooltips: Partial<Record<ClassEvidence, () => string>>;
	dot: string;
}

/** What the class of a black hole or a ULX rests on, graded as a position
 *  accuracy is. */
const CLASS_BASES: Record<string, ClassBasis> = {
	candidate: {
		label: m.star_class_candidate,
		figure: m.star_class_graded_candidate,
		tooltips: {
			orbit: m.tooltip_star_class_candidate,
			'x-ray': m.tooltip_star_class_candidate_x_ray,
			ulx: m.tooltip_star_class_candidate_ulx
		},
		dot: 'bg-amber-400'
	},
	confirmed: {
		label: m.star_class_confirmed,
		figure: m.star_class_graded_confirmed,
		tooltips: {
			orbit: m.tooltip_star_class_confirmed,
			'x-ray': m.tooltip_star_class_confirmed_x_ray,
			central: m.tooltip_star_class_confirmed_central
		},
		dot: 'bg-emerald-400'
	}
};

/** The class of an object whose class has a basis. */
export function classRow(
	cls: string | null,
	basis: string | null,
	evidence: ClassEvidence
): StarRowEntry | null {
	const graded = basis === null ? undefined : CLASS_BASES[basis];
	if (!cls || !graded) return null;
	return {
		label: m.exoplanet_row_class(),
		value: starClassLabel(cls),
		note: graded.label(),
		tooltip: graded.tooltips[evidence]?.(),
		dot: graded.dot
	};
}

/** The evidence of a held star's class. */
function heldEvidence(node: SystemNode): ClassEvidence {
	return node.sources.some((source) => X_RAY_BINARY_SOURCES.has(source)) ? 'x-ray' : 'orbit';
}

/** The point whose Pulsar timing and X-ray binary rows a held neutron star
 *  shows, of those that `nodeOf` finds. The point keeps both, as
 *  they cannot tell its two stars apart. */
function pulsarPoint(
	record: ExtrasolarRecord,
	node: SystemNode,
	nodeOf: (id: number) => SystemNode | undefined
): SystemNode | undefined {
	if (!isNeutronStar(record) || node.parent === null) return undefined;
	return nodeOf(node.parent);
}

/** The neutron star of a held star, with the Pulsar timing row of its point
 *  where `system` has it. */
function heldNeutronStar(
	record: ExtrasolarRecord,
	node: SystemNode,
	system: StarSystem | null
): NeutronStar | undefined {
	const point = pulsarPoint(record, node, (id) => system?.nodes.get(id));
	return neutronStar(record, point?.timing ?? null);
}

/** The timing rows of a held pulsar or neutron star, where `system` has its
 *  point. */
function heldPulsarRows(
	record: ExtrasolarRecord,
	node: SystemNode,
	system: StarSystem | null
): ReturnType<typeof pulsarRows> {
	const point = pulsarPoint(record, node, (id) => system?.nodes.get(id));
	return pulsarRows(point?.timing ?? null, point?.xRayBinary ?? null);
}

/** A held star's mass. An assumed one is the middle of the mass range on the
 *  X-ray binary row of its parent and shows that range, so the row waits for
 *  `system`; the Orbit rows appear with it. */
function heldMassRow(
	node: SystemNode,
	star: HeldStarValues,
	system: StarSystem | null
): StarRowEntry | null {
	if (star.mass === null) return null;
	const kg = star.mass * SOLAR_MASS_KG;
	const label = m.star_stat_mass();
	const note = assumedMass(star);
	if (!note) return { label, ...massReading(kg) };
	if (!system) return null;
	const binary = node.parent === null ? undefined : system.nodes.get(node.parent)?.xRayBinary;
	const lower = binary?.number('compact_mass_lower') ?? null;
	const upper = binary?.number('compact_mass_upper') ?? null;
	if (lower === null || upper === null || !(upper > lower)) {
		return { label, ...massReading(kg), note };
	}
	const power = powerOfTen(kg, 3);
	const scale = SOLAR_MASS_KG * 10 ** -power;
	return {
		label,
		value: formatValueSpan(
			star.mass * scale,
			lower * scale,
			upper * scale,
			errorDecimals(((upper - lower) * scale) / 2, true),
			{ unit: formatUnit('kilogram', true) },
			power
		),
		tooltip: earthRatioSpan(lower, upper, { words: SUN_WORDS }),
		note
	};
}

const NODE_NOTES: Record<DiskNodeSource | 'none', () => string> = {
	orbit: m.hole_disk_node_orbit,
	jet: m.hole_disk_node_jet,
	other: m.hole_disk_node_measured,
	none: m.hole_disk_node_none
};

/** How the orientation of a black hole's disk is known, as a note: a paper
 *  measures it, or the drawing takes a convention. */
function diskSections(record: ExtrasolarRecord): StarSection[] {
	const disk = holeDisk(record);
	if (!disk) return [];
	const items = [NODE_NOTES[disk.nodeSource ?? 'none']()];
	if (disk.assumed.includes('inclination')) {
		items.push(m.hole_disk_inclination_assumed({ inclination: degrees(disk.inclination, 2) }));
	}
	return [
		{
			key: 'disk',
			title: m.hole_disk_section(),
			rows: [],
			notes: [{ label: m.hole_disk_orientation(), items }]
		}
	];
}

/** Whether the scene draws `star`, a dark companion of `record`, as a
 *  main-sequence star of its mass, as `describeMembers` picks it: no remnant
 *  class, and faint enough beside the heaviest star of its pair that the
 *  scene gives light. A lit star is no lens body. It has light in a point,
 *  which splits its own, or by a magnitude of its own, and either needs the
 *  pair's distance. */
function drawnByMass(
	record: ExtrasolarRecord,
	node: SystemNode,
	star: HeldStarValues,
	system: StarSystem | null
): boolean {
	if (!star.dark || star.classBasis !== null || node.parent === null) return false;
	if (isRemnantClass(record.metadata.class)) return false;
	const pair = system?.nodes.get(node.parent);
	if (!pair || pair.distance === null) return false;
	const tree = system!.root.tree ?? [];
	const lit = pair.members.flatMap((member) => {
		if (member.id === null) return [];
		const cls = tree.find(({ id }) => id === member.id)?.class ?? null;
		const held = system!.nodes.get(member.id)?.star;
		if (isLensClass(cls) || (held && (held.dark || held.classBasis !== null))) return [];
		const mass = held?.mass ?? member.mass;
		const shines = pair.point || (member.gMag ?? member.vMag) !== null;
		return mass !== null && shines ? [mass] : [];
	});
	return lit.length > 0 && faintShare(star.mass, Math.max(...lit)) > 0;
}

function heldStarSections(
	node: SystemNode,
	star: HeldStarValues,
	record: ExtrasolarRecord,
	system: StarSystem | null
): StarSection[] {
	const radius = record.metadata.radius;
	const diameter = diameterRow(radius, null, star.hostRadiusError);
	const neutron = heldNeutronStar(record, node, system);
	const heldMass = heldMassRow(node, star, system);
	// A neutron star's section has its mass, which a System row can give.
	const neutronSections = neutronStarSections(
		neutron,
		neutron?.massRow === 'system' ? heldMass : undefined
	);
	const mass = neutron ? null : heldMass;
	const type = row(m.star_stat_spectral_type(), spectralType(star.spectralType));
	const pair = pairRows(node, system);
	const pulsar = heldPulsarRows(record, node, system);
	const paired = new Set(pair.map(({ label }) => label));
	const orbit = [...pair, ...pulsar.orbit.filter(({ label }) => !paired.has(label))];
	return [
		{ key: 'orbit', title: m.orbit(), rows: orbit },
		{
			key: 'classification',
			title: m.classification(),
			rows: rows([
				classRow(record.metadata.class, star.classBasis, heldEvidence(node)),
				type,
				hostAgeRow(star.age)
			])
		},
		...neutronSections,
		{ key: 'timing', title: m.exoplanet_method_pulsar_timing(), rows: pulsar.timing },
		{
			key: 'atmosphere',
			title: m.atmosphere(),
			rows: rows([hostMetallicityRow(star.metallicity)])
		},
		{
			key: 'surface',
			title: m.surface(),
			rows: rows([diameter, gravityRow(star.logg)]),
			temperature: photosphere(star.teff),
			notes: drawnByMass(record, node, star, system)
				? [{ label: m.star_faint_companion_label(), items: [m.star_faint_companion_note()] }]
				: undefined
		},
		{
			key: 'interior',
			title: m.interior(),
			rows: rows([mass, meanDensityRow(star.mass, radius?.solar ?? null)])
		},
		...diskSections(record),
		positionSection(node, system)
	];
}

/** The sections of a node or a held star, in panel order. A node that is a
 *  ULX shows its X-ray values before its place. */
export function systemSections(
	record: ExtrasolarRecord,
	node: SystemNode,
	system: StarSystem | null
): StarSection[] {
	if (node.star) {
		return heldStarSections(node, node.star, record, system).filter(
			({ rows, temperature, notes }) => rows.length > 0 || temperature || notes?.length
		);
	}
	const orbit = node.orbit ? orbitRows(node.orbit) : [];
	const shown = new Set(orbit.map(({ label }) => label));
	const point = starSections(record, { node }).map((section) =>
		section.key === 'binary'
			? { ...section, rows: section.rows.filter(({ label }) => !shown.has(label)) }
			: section
	);
	return withUlxSections(record, [
		{ key: 'orbit', title: m.orbital_elements(), rows: orbit },
		...(point.length > 0 ? point : [positionSection(node, system)])
	]).filter(({ rows }) => rows.length > 0);
}

/** The papers behind the values that the panel of `record` shows from the
 *  System rows `nodes`, from its black hole's disk, from the X-ray binary
 *  row that gives its spin and from its neutron star's Pulsar timing row. A
 *  held star shows the spin of its point. */
export function systemCitations(
	record: ExtrasolarRecord,
	nodes: readonly SystemNode[]
): SystemCitation[] {
	const own = nodes.find(({ id }) => id === record.id);
	const point = own?.star
		? pulsarPoint(record, own, (id) => nodes.find((n) => n.id === id))
		: undefined;
	const timing = own?.star
		? (point?.timing ?? null)
		: (record.rows.get(PULSAR_TIMING_SLUG) ?? null);
	const binary = own?.star
		? (point?.xRayBinary ?? null)
		: (record.rows.get(X_RAY_BINARY_SLUG) ?? null);
	return [
		...nodes.flatMap((n) => [...(n.orbit?.references ?? []), ...(n.star?.references ?? [])]),
		...spinCitations(timing, binary),
		...neutronStarCitations(neutronStar(record, timing)),
		...(holeDisk(record)?.references ?? [])
	];
}

/** A held star's class in a list, with what it rests on where it has a
 *  basis. */
function classFigure(cls: string, held: HeldStarValues | null): string {
	const graded = CLASS_BASES[held?.classBasis ?? ''];
	return graded ? graded.figure({ class: starClassLabel(cls) }) : starClassLabel(cls);
}

/** A list row's figures: what the star is, then where it is. A star's class
 *  other than `star` comes first. */
export function memberFigures(row: SystemRow): { what: string; where: string } {
	const { member, stars, held } = row;
	const { separation, period } = member;
	const mass = member.mass ?? held?.mass ?? null;
	const code = spectralType(member.spectralType ?? held?.spectralType ?? null);
	const solar = mass === null ? null : solarMassReading({ value: mass }).value;
	const kind = row.class && row.class !== 'star' ? classFigure(row.class, held) : null;
	const what = stars === null ? [kind, code, solar] : [m.system_star_count({ count: stars })];
	const where = [
		separation === null ? null : arcseconds(separation),
		period === null ? null : formatPeriod(period)
	];
	return { what: what.filter(Boolean).join(' · '), where: where.filter(Boolean).join(' · ') };
}
