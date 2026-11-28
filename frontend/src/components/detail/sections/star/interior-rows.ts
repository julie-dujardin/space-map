/**
 * The rows above a star's cross-section: where its interior comes from, the
 * stage of the fit, and the centre of the star. A row shows the range of a
 * value where there is one: a fit gives the centre as ranges, a paper mostly
 * as values. Tier 3 has no centre values.
 */

import * as m from '#lib/paraglide/messages.js';
import {
	ASSUMED_SOLAR,
	CURATED_TIER,
	ROUGH_TIER,
	type StarInterior
} from '#lib/fetch/extrasolar/interior.ts';
import type { InteriorBlock } from '#lib/fetch/objects/object-data.ts';
import { ltrIsolate } from '#lib/format/bidi.ts';
import { densityReading } from '#lib/format/readings.ts';
import { formatSpan, joinParts, percentParts, quantityParts } from '#lib/format/quantities.ts';
import { centreTemperature, row, rows, type StarRowEntry } from './star-rows';

const STAGE_NAME: Record<string, () => string> = {
	main_sequence: m.star_stage_main_sequence,
	red_giant_branch: m.star_stage_red_giant_branch,
	core_helium_burning: m.star_stage_core_helium_burning,
	asymptotic_giant_branch: m.star_stage_asymptotic_giant_branch
};

const DENSITY_UNIT = 'gram_per_cubic_centimetre';

/** Where the interior comes from: the paper, or a fit and how sure its inputs are. */
export function modelRow(interior: StarInterior, block: InteriorBlock): StarRowEntry | null {
	if (interior.tier === CURATED_TIER) {
		const paper = block.sources?.[0];
		return paper ? { label: m.star_interior_model(), value: paper.title, href: paper.url } : null;
	}
	return {
		label: m.star_interior_model(),
		value: m.star_interior_model_fit(),
		note: fitNote(interior)
	};
}

/** What a fit rests on, by its tier. A tier-3 star with a metallicity of its
 *  own is there for its distance or its multiplicity. */
function fitNote(interior: StarInterior): string {
	if (interior.fehSource === ASSUMED_SOLAR) return m.star_interior_inputs_solar();
	if (interior.tier === 1) return m.star_interior_inputs_measured();
	if (interior.tier === 2) return m.star_interior_inputs_photometric();
	return m.star_interior_inputs_uncertain();
}

/** The range where there is one, as for the density and temperature. Ends
 *  that round alike read as one figure. */
function fractionText(block: InteriorBlock, material: string): string | null {
	const entry = block.centre_composition?.find((c) => c.material === material);
	if (entry?.share_range) {
		const [a, b] = entry.share_range.map((v) => percentParts(v, 3));
		return ltrIsolate(a.value === b.value ? joinParts(a) : formatSpan(a, b));
	}
	return entry?.share === undefined ? null : ltrIsolate(joinParts(percentParts(entry.share, 3)));
}

function densityText(gcm3: number | [number, number]): string {
	const parts = (v: number) => quantityParts({ value: v, unit: DENSITY_UNIT }, true);
	if (typeof gcm3 === 'number') return ltrIsolate(joinParts(parts(gcm3)));
	return ltrIsolate(formatSpan(parts(gcm3[0]), parts(gcm3[1])));
}

function centreDensityRow(block: InteriorBlock): StarRowEntry | null {
	const gcm3 = block.centre_density_range_g_cm3 ?? block.centre_density_g_cm3;
	if (gcm3 === undefined) return null;
	return {
		label: m.star_interior_centre_density(),
		...densityReading(gcm3, { text: densityText(gcm3) })
	};
}

export function starInteriorRows(interior: StarInterior, block: InteriorBlock): StarRowEntry[] {
	const stage = interior.stage ? STAGE_NAME[interior.stage]?.() : undefined;
	const centre = interior.tier !== ROUGH_TIER;
	return rows([
		modelRow(interior, block),
		row(m.star_row_evolutionary_stage(), stage),
		centre ? row(m.star_interior_centre_temperature(), centreTemperature(block)) : null,
		centre ? centreDensityRow(block) : null,
		row(m.star_interior_centre_hydrogen(), fractionText(block, 'hydrogen')),
		row(m.star_interior_centre_helium(), fractionText(block, 'helium'))
	]);
}
