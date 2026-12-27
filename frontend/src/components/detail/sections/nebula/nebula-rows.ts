/**
 * What the panel of a nebula shows: its Extended row, the objects it links
 * to, and the provenance of its 3D shape. The catalogues and the papers behind
 * the values are listed in the sources footer.
 */

import { depthLabel } from '../galaxy/place-rows';
import * as m from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';
import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';
import {
	nebulaSemiAxesPc,
	type Cited,
	type NebulaDistance,
	type NebulaRow,
	type ShapeHeader,
	type ShapeBand,
	type ShapeInfo,
	type ShapeWork
} from '#lib/fetch/extrasolar/nebulae.ts';
import type { EntityRef } from '#lib/fetch/objects/object-data.ts';
import type { SystemCitation } from '#lib/fetch/extrasolar/systems.ts';
import {
	sourceCredits,
	starCredit,
	surfaceCredits,
	type StarCredit
} from '#lib/credits/star-sources.ts';

import { ltrIsolate } from '#lib/format/bidi.ts';
import {
	formatAtLeast,
	formatNumber,
	joinParts,
	sigFigures,
	type Parts
} from '#lib/format/quantities.ts';
import {
	lengthReading,
	lightYearsReading,
	shownLightYears,
	type Reading
} from '#lib/format/readings.ts';
import { PC_LY } from '#lib/math/units.ts';
import { formatDeclination, formatRightAscension } from '#lib/format/star.ts';
import { drawnBands, ionOf } from '#lib/scene/nebulae/colour.ts';
import type { Stat } from '../kit/StatCard.svelte';
import { surfaceReason, rows, type StarRowEntry, type StarSection } from '../star/star-rows';

const ARCSEC_PER_ARCMIN = 60;
const ARCSEC_PER_DEG = 3600;
/** Past this many of a unit, the next larger unit writes an angle. */
const NEXT_UNIT_AT = 120;
/** A bibcode: year, journal, volume, qualifier, page and initial, 19 characters. */
const BIBCODE = /^\d{4}[A-Za-z&.]{5}[\w.]{9}[A-Z.]$/;

/** The ions of the lines a shape may carry, as the spec lists them, by the
 *  part of a line's ID before `_`. */
const IONS: [string, () => string][] = [
	['halpha', m.nebula_line_halpha],
	['nii', m.nebula_line_nii],
	['sii', m.nebula_line_sii],
	['oiii', m.nebula_line_oiii],
	['hbeta', m.nebula_line_hbeta]
];

/** The export's distance methods (`distance_method`, `adopted_method`). */
const METHODS: Record<string, () => string> = {
	parallax: m.nebula_method_parallax,
	'proper-motion': m.nebula_method_proper_motion,
	expansion: m.nebula_method_expansion,
	'galactic-centre': m.nebula_method_galactic_centre,
	association: m.nebula_method_association,
	kinematic: m.nebula_method_kinematic,
	'spiral-arm': m.nebula_method_spiral_arm,
	dust: m.nebula_method_dust,
	absorption: m.nebula_method_absorption,
	sedov: m.nebula_method_sedov,
	estimate: m.nebula_method_estimate,
	statistical: m.nebula_method_statistical,
	star: m.nebula_method_star,
	whole: m.nebula_method_whole,
	host: m.nebula_method_host,
	surface: m.nebula_method_surface
};

/** The catalogues' morphologies in words: HASH's main classes of a
 *  planetary nebula, Green's radio structures of a remnant and Sharpless's
 *  forms of an H II region. */
const MORPHOLOGIES: Record<string, () => string> = {
	B: m.nebula_morphology_bipolar,
	E: m.nebula_morphology_elliptical,
	R: m.nebula_morphology_round,
	A: m.nebula_morphology_asymmetric,
	I: m.nebula_morphology_irregular,
	S: m.nebula_morphology_quasi_stellar,
	shell: m.nebula_morphology_shell,
	composite: m.nebula_morphology_composite,
	filled: m.nebula_morphology_filled_centre,
	circular: m.nebula_morphology_circular,
	elliptical: m.nebula_morphology_elliptical,
	irregular: m.nebula_morphology_irregular
};

/** The names of linked objects, by ID. */
export type LinkedNames = ReadonlyMap<number, string>;

/** How a distance was had, in words; the source's own words for a method the
 *  export added after this client. */
export function methodLabel(method: string | null, host: string | null = null): string | null {
	if (!method) return null;
	return depthLabel(method, host) ?? METHODS[method]?.() ?? ltrIsolate(method);
}

/** A morphology in words, where Green marks an uncertain one with `?`; the
 *  catalogue's own words for one the export added after this client. */
export function morphologyLabel(value: string): string {
	const sure = value.replace(/\?$/, '');
	const word = MORPHOLOGIES[sure]?.();
	if (!word) return ltrIsolate(value);
	return sure === value ? word : m.nebula_morphology_uncertain({ morphology: word });
}

/** Both axes of an angle on the sky in the unit of the larger one. */
function angularParts(major: number, minor: number | null): Parts {
	const [scale, unit] =
		major >= NEXT_UNIT_AT * ARCSEC_PER_ARCMIN
			? [ARCSEC_PER_DEG, m.symbol_degree()]
			: major >= NEXT_UNIT_AT
				? [ARCSEC_PER_ARCMIN, m.symbol_arcminute()]
				: [1, m.symbol_arcsecond()];
	const figure = (arcsec: number) => sigFigures(arcsec / scale);
	const value =
		minor === null || minor === major
			? figure(major)
			: `${figure(major)}${unit} × ${figure(minor)}`;
	return { value, unit, tight: true };
}

/** The catalogue's size on the sky; null where it gives none. */
export function angularSize(row: NebulaRow): string | null {
	if (row.axes)
		return ltrIsolate(joinParts(angularParts(row.axes.value.major, row.axes.value.minor)));
	if (row.areaDeg2) {
		const diameter = 2 * Math.sqrt(row.areaDeg2.value / Math.PI) * ARCSEC_PER_DEG;
		return ltrIsolate(joinParts(angularParts(diameter, null)));
	}
	return null;
}

/** The size in space at the adopted distance: both axes, or on a card the
 *  major axis, which it has room for. */
export function physicalSize(row: NebulaRow, { card }: { card?: boolean } = {}): Reading | null {
	const axes = nebulaSemiAxesPc(row);
	if (!axes) return null;
	const figures = (factor: number) => axes.map((semi) => sigFigures(2 * semi * PC_LY * factor));
	const [major, minor] = figures(1);
	if (card || major === minor) return lengthReading(2 * axes[0], { card });
	return lightYearsReading(shownLightYears(2 * axes[1]), (factor) => figures(factor).join(' × '));
}

/** The nebula's own distance, with its method where the source states one. */
function ownReading({ pc, errorPc, method }: NebulaDistance): Reading {
	const reading = lengthReading(pc, { error: errorPc });
	return method
		? {
				...reading,
				value: m.nebula_own_distance_method({
					distance: reading.value,
					method: methodLabel(method)!
				})
			}
		: reading;
}

/** The tooltip of a distance that its source marks as of low accuracy. */
function accuracy(distance: NebulaDistance): { tooltip?: string } {
	const tooltip = [
		distance.lowAccuracy && m.nebula_distance_low_accuracy(),
		distance.depth && surfaceReason(distance.depth)
	]
		.filter(Boolean)
		.join(' ');
	return tooltip ? { tooltip } : {};
}

/** The cards, one row: its size on the sky, in space, and its distance. */
export function nebulaStats(row: NebulaRow | null): Stat[][] {
	if (!row) return [];
	const apparent = angularSize(row);
	const size = physicalSize(row, { card: true });
	const adopted = row.adopted?.value;
	const cards: (Stat | null)[] = [
		apparent ? { label: m.nebula_stat_apparent_size(), value: apparent } : null,
		size && { label: m.nebula_stat_size(), ...size },
		adopted
			? {
					label: m.star_stat_distance(),
					...lengthReading(adopted.pc, { card: true }),
					...accuracy(adopted)
				}
			: null
	];
	const shown = cards.filter((card): card is Stat => card !== null);
	return shown.length ? [shown] : [];
}

function link(
	label: string,
	ids: readonly (number | null)[],
	names: LinkedNames
): StarRowEntry | null {
	const entities: EntityRef[] = ids
		.filter((id): id is number => id !== null)
		.map((id) => ({
			name: names.get(id) ?? String(id),
			primary_type: 'x',
			primary_id: String(id)
		}));
	return entities.length ? { label, value: '', entities } : null;
}

function cited<T>(
	label: string,
	value: Cited<T> | null,
	write: (value: T) => string
): StarRowEntry | null {
	return value ? { label, value: write(value.value) } : null;
}

/**
 * The sections of a nebula's panel, in order; an empty one is left out.
 * `parent` is the nebula or galaxy it is part of, null for the Sun's galaxy,
 * `names` the names of the linked objects, and `shape` the header of its 3D
 * shape and the lines that light it, once it loads.
 */
export function nebulaSections(
	row: NebulaRow | null,
	parent: number | null,
	names: LinkedNames,
	shape: ShapeInfo | null,
	host: string | null = null
): StarSection[] {
	if (!row) return [];
	const { ra, dec } = row;
	const adopted = row.adopted?.value;
	const own = ownDistance(row);
	const size = physicalSize(row);
	const place = ra !== null && dec !== null;
	const status = row.status?.value;
	const sections: StarSection[] = [
		{
			key: 'classification',
			title: m.classification(),
			rows: rows([
				status === 'candidate' || status === 'confirmed'
					? {
							label: m.nebula_row_status(),
							value:
								status === 'candidate' ? m.nebula_status_candidate() : m.nebula_status_confirmed()
						}
					: null,
				cited(m.galaxy_row_morphology(), row.morphology, morphologyLabel),
				cited(m.nebula_row_brightness_class(), row.brightnessClass, ltrIsolate),
				cited(m.nebula_row_opacity_class(), row.opacityClass, formatNumber),
				row.localBubbleWall?.value
					? { label: m.nebula_row_local_bubble(), value: m.nebula_local_bubble_wall() }
					: null
			])
		},
		{
			key: 'size',
			title: m.nebula_section_size(),
			rows: rows([
				(() => {
					const value = angularSize(row);
					return value ? { label: m.nebula_stat_apparent_size(), value } : null;
				})(),
				size && { label: m.nebula_stat_size(), ...size },
				cited(m.nebula_row_position_angle(), row.positionAngle, (deg) =>
					joinParts({ value: sigFigures(deg), unit: m.symbol_degree(), tight: true })
				)
			])
		},
		{
			key: 'light',
			title: m.nebula_section_light(),
			rows: rows([
				cited(m.nebula_row_peak_extinction(), row.peakExtinction, (mag) =>
					joinParts({ value: sigFigures(mag), unit: m.symbol_mag() })
				),
				cited(m.nebula_row_flux_1ghz(), row.flux1Ghz, ({ jy, lowerLimit }) => {
					const text = joinParts({ value: sigFigures(jy), unit: m.symbol_jansky() });
					return lowerLimit ? formatAtLeast(text) : text;
				})
			])
		},
		{
			key: 'links',
			title: m.nebula_section_links(),
			rows: rows([
				link(m.nebula_row_central_star(), [row.centralStar], names),
				link(m.nebula_row_pulsar(), [row.pulsar], names),
				link(m.nebula_row_illuminating_star(), [row.illuminatingStar], names),
				link(m.nebula_row_ionising_cluster(), [row.ionisingCluster], names),
				link(m.nebula_row_part_of(), [parent], names),
				link(m.nebula_row_parts(), row.parts, names)
			])
		},
		{
			key: 'position',
			title: m.star_section_position(),
			rows: rows([
				place ? { label: m.star_row_ra(), value: formatRightAscension(ra!, dec!, null) } : null,
				place ? { label: m.star_row_dec(), value: formatDeclination(dec!, null) } : null,
				adopted
					? {
							label: m.star_row_distance(),
							...lengthReading(adopted.pc, { error: adopted.errorPc }),
							...accuracy(adopted)
						}
					: null,
				adopted?.method
					? {
							label: m.nebula_row_distance_method(),
							value: methodLabel(adopted.method, host)!
						}
					: null,
				own && {
					label: m.nebula_row_own_distance(),
					...ownReading(own.value),
					...accuracy(own.value)
				}
			])
		},
		...shapeSections(row, shape)
	];
	return sections.filter((section) => section.rows.length > 0);
}

/** The ions whose light the renderer draws (`drawnBands`), each with the ion
 *  of the band whose geometry it follows, if any, and the others of `IONS`,
 *  each list by name in the reader's language. */
function shapeLines({ header, lines }: ShapeInfo): { drawn: string; missing: string } {
	const drawn = drawnBands(header.bands, lines);
	const follows = new Map<string, string | null>();
	header.bands.forEach((band, b) => {
		if (!drawn[b]) return;
		const from = header.bands.find((other) => other.id === band.follows);
		for (const line of band.lines) follows.set(ionOf(line), from ? ionOf(from.lines[0]) : null);
	});
	const name = (ion: string) => ltrIsolate(IONS.find(([id]) => id === ion)?.[1]() ?? ion);
	const items = (keep: boolean) =>
		IONS.filter(([ion]) => follows.has(ion) === keep).map(([ion]) => {
			const from = follows.get(ion);
			return from ? m.nebula_shape_line_scaled({ line: name(ion), from: name(from) }) : name(ion);
		});
	const list = new Intl.ListFormat(getLocale(), { type: 'unit' });
	return { drawn: list.format(items(true)), missing: list.format(items(false)) };
}

/** What the 3D shape rests on, the lines it draws and those it lacks, and
 *  what it lacks or assumes. The notes are the shape file's, in English, and
 *  long: prose under the rows. */
function shapeSections(row: NebulaRow, info: ShapeInfo | null): StarSection[] {
	const shape = row.shape;
	if (!shape) return [];
	const kind =
		shape.kind === 'measured'
			? m.nebula_shape_measured()
			: shape.kind === 'rebuilt-from-paper'
				? m.nebula_shape_rebuilt()
				: shape.kind;
	const notes = [
		{
			label: m.nebula_row_shape_brightness(),
			items: info?.header.brightness ? [info.header.brightness] : []
		},
		{ label: m.nebula_row_shape_assumes(), items: info?.header.assumes ?? [] },
		{ label: m.nebula_row_shape_lacks(), items: info?.header.lacks ?? [] }
	].filter((note) => note.items.length > 0);
	const lines = info ? shapeLines(info) : null;
	return [
		{
			key: 'shape',
			title: m.nebula_section_shape(),
			rows: rows([
				{ label: m.nebula_row_shape_kind(), value: kind },
				lines && {
					label: m.nebula_row_shape_lines(),
					value: lines.drawn || m.nebula_shape_lines_none()
				},
				lines?.missing ? { label: m.nebula_row_shape_lines_missing(), value: lines.missing } : null
			]),
			notes
		}
	];
}

/** The nebula's own distance where the adopted one is another. */
function ownDistance(row: NebulaRow): Cited<NebulaDistance> | null {
	const { own, adopted } = row;
	if (!own || !adopted) return own;
	const same = own.source === adopted.source && own.value.pc === adopted.value.pc;
	return same ? null : own;
}

/** Every value of the row with its catalogue and its paper. */
function citedValues(row: NebulaRow): [() => string, Cited<unknown> | null][] {
	return [
		[m.nebula_stat_apparent_size, row.axes ?? row.areaDeg2],
		[m.nebula_row_position_angle, row.positionAngle],
		[m.star_row_distance, row.adopted],
		[m.nebula_row_own_distance, ownDistance(row)],
		[m.nebula_row_status, row.status],
		[m.galaxy_row_morphology, row.morphology],
		[m.nebula_row_brightness_class, row.brightnessClass],
		[m.nebula_row_opacity_class, row.opacityClass],
		[m.nebula_row_peak_extinction, row.peakExtinction],
		[m.nebula_row_flux_1ghz, row.flux1Ghz],
		[m.nebula_row_local_bubble, row.localBubbleWall]
	];
}

/**
 * The works behind a nebula's panel: the catalogue of each value, then the
 * papers that the catalogue cites for it, each labelled by its authors and
 * title, and the source of its 3D shape. Then, once the shape loads (`shape`),
 * what its drawn light rests on: the catalogue of a total taken from Extended,
 * else the papers of the total, and those of its extinction. A bibcode that
 * names no work of the export is left out: its value credits its catalogue
 * only. `credits` are the export's.
 */
export function nebulaCredits(
	row: NebulaRow | null,
	credits: readonly ExtrasolarCredit[],
	shape: ShapeInfo | null
): StarCredit[] {
	if (!row) return [];
	const values = citedValues(row).filter(
		(entry): entry is [() => string, Cited<unknown>] => entry[1] !== null
	);
	const header = shape?.header;
	const drawn = shape ? drawnBands(shape.header.bands, shape.lines) : [];
	const lit = header?.bands.filter((_, b) => drawn[b]) ?? [];
	const totals = lit.map((band) => band.total?.source ?? null);
	const catalogues = sourceCredits(
		[...values.map(([, value]) => value.source), ...totals],
		credits
	);
	const source = row.shape && credits.find((credit) => credit.citation === row.shape!.reference);
	if (source) catalogues.push(starCredit(source));
	const papers = new Map<string, StarCredit>();
	for (const [label, value] of values) {
		for (const reference of value.reference?.split(';') ?? []) {
			const paper = paperCredit(reference, row.citations, label());
			if (paper && !papers.has(paper.key)) papers.set(paper.key, paper);
		}
	}
	const depth = row.adopted?.value.depth ?? null;
	return [
		...catalogues,
		...surfaceCredits(depth, credits),
		...papers.values(),
		...lightCredits(lit, header?.extinction)
	];
}

/** The papers of the drawn bands' totals, each once with the ions it gives
 *  the light of, then those of the extinction. A total from Extended credits
 *  its catalogue instead. */
function lightCredits(
	bands: readonly ShapeBand[],
	extinction: ShapeHeader['extinction']
): StarCredit[] {
	const totals = new Map<string, { work: ShapeWork; ions: Set<string> }>();
	for (const { total, lines } of bands) {
		if (!total || total.source) continue;
		for (const work of total.works ?? []) {
			const entry = totals.get(work.citation) ?? { work, ions: new Set() };
			for (const line of lines) entry.ions.add(ionOf(line));
			totals.set(work.citation, entry);
		}
	}
	const list = new Intl.ListFormat(getLocale(), { type: 'unit' });
	const credit = (work: ShapeWork, note: string): StarCredit => ({
		...paperCredit(work.citation, [], note)!,
		url: work.url ?? undefined
	});
	return [
		...[...totals.values()].map(({ work, ions }) => {
			const named = IONS.filter(([ion]) => ions.has(ion)).map(([, name]) => ltrIsolate(name()));
			return credit(work, m.nebula_credit_total({ lines: list.format(named) }));
		}),
		...(extinction?.works ?? [])
			.filter((work) => !totals.has(work.citation))
			.map((work) => credit(work, m.nebula_credit_extinction()))
	];
}

/** The credit of one reference: the work of a bibcode, else the catalogue's
 *  own words for it. Null for a bibcode that names no work. */
function paperCredit(
	reference: string,
	citations: readonly SystemCitation[],
	value: string
): StarCredit | null {
	if (!BIBCODE.test(reference)) return { key: reference, label: reference, note: value };
	const work = citations.find((citation) => citation.reference === reference);
	if (!work?.short) return null;
	return {
		key: reference,
		label: work.title || work.short,
		url: work.url ?? undefined,
		note: work.title ? `${work.short} · ${value}` : value
	};
}
