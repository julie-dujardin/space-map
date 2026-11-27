/**
 * Names for the interior cross-section's layers: what a shell is called, what
 * phase it is in, and what rock it is where anyone has named one.
 *
 * The pipeline ships keys and the names live here, the same contract the
 * composition bar's materials use, so the prose stays translatable.
 */

import * as m from '#lib/paraglide/messages.js';
import { ltrIsolate } from '#lib/format/bidi.ts';
import { named } from '#lib/charts/vocabulary.ts';
import { formatKm, formatKmRangeRounded } from '#lib/format/distance.ts';
import type { InteriorBand } from '#lib/charts/interior-cross-section.ts';

const LAYER_NAME: Record<string, () => string> = {
	crust: m.interior_layer_crust,
	oceanic_crust: m.interior_layer_oceanic_crust,
	ice_shell: m.interior_layer_ice_shell,
	ocean: m.interior_layer_ocean,
	sea: m.interior_layer_sea,
	mantle: m.interior_layer_mantle,
	ice_mantle: m.interior_layer_ice_mantle,
	magma: m.interior_layer_magma,
	envelope: m.interior_layer_envelope,
	metallic_hydrogen: m.interior_layer_metallic_hydrogen,
	radiative_zone: m.interior_layer_radiative_zone,
	convective_zone: m.interior_layer_convective_zone,
	convective_core: m.interior_layer_convective_core,
	core: m.interior_layer_core,
	outer_core: m.interior_layer_outer_core,
	inner_core: m.interior_layer_inner_core,
	bulk: m.interior_layer_bulk
};

const STATE_NAME: Record<string, () => string> = {
	solid: m.interior_state_solid,
	liquid: m.interior_state_liquid,
	partial_melt: m.interior_state_partial_melt,
	fluid: m.interior_state_fluid,
	plasma: m.interior_state_plasma
};

/** The numeral rather than a message key per polymorph: ice VI is ice VI in
 *  every language, so one parameterized name covers the phases we ship and the
 *  ones we do not yet. */
const ICE_NUMERAL: Record<string, string> = {
	ice_i: 'I',
	ice_iii: 'III',
	ice_v: 'V',
	ice_vi: 'VI',
	ice_vii: 'VII'
};

const ROCK_NAME: Record<string, () => string> = {
	basalt: m.interior_rock_basalt,
	andesite: m.interior_rock_andesite,
	anorthosite: m.interior_rock_anorthosite,
	peridotite: m.interior_rock_peridotite
};

/** Notes that name the shell instead of footnoting it: what the numbers are of
 *  is the shell's identity, and Earth's crust card is entirely continental.
 *  Every other layer note is provenance metadata a card already conveys — the
 *  published range around a modelled value — so none of them earn a sentence. */
const NAME_BY_NOTE: Record<string, () => string> = {
	continental_crust_only: m.interior_layer_continental_crust
};

export function layerName(role: string, note?: string): string {
	const byNote = note ? NAME_BY_NOTE[note] : undefined;
	if (byNote) return byNote();
	return named(LAYER_NAME, role, 'interior layer name', role);
}

/** Null where the phase is one we have no name for, so the caller can fall back
 *  to the state rather than print a key. */
export function phaseName(phase: string): string | null {
	const numeral = ICE_NUMERAL[phase];
	if (!numeral) {
		console.warn(`Missing interior phase name: ${phase}`);
		return null;
	}
	return m.interior_phase_ice({ numeral: ltrIsolate(numeral) });
}

/** Null for a rock we have no name for, so the caller falls back to the state
 *  rather than printing a key — the vocabulary grows as the curation does. */
export function rockName(rock: string): string | null {
	return named(ROCK_NAME, rock, 'interior rock name', null);
}

export function stateName(state: string): string {
	return named(STATE_NAME, state, 'interior state name', state);
}

/** What found the layer. Separate from `standing` on purpose: the two answer
 *  different questions, and a reader wants "magnetic induction" as much as
 *  "disputed". Set on established layers too, wherever a source is crisp. */
const EVIDENCE_NAME: Record<string, () => string> = {
	sampled: m.interior_evidence_sampled,
	sounding: m.interior_evidence_sounding,
	seismic: m.interior_evidence_seismic,
	induction: m.interior_evidence_induction,
	libration: m.interior_evidence_libration,
	tidal: m.interior_evidence_tidal,
	gravity: m.interior_evidence_gravity,
	thermal_model: m.interior_evidence_thermal_model,
	bulk_density: m.interior_evidence_bulk_density
};

/** Where the claim sits in the literature. Only three: an absent `standing`
 *  means established, which is most of the table and needs no caveat drawn. */
const STANDING_NAME: Record<string, () => string> = {
	probable: m.interior_standing_probable,
	disputed: m.interior_standing_disputed,
	hypothetical: m.interior_standing_hypothetical
};

/** Null for a vocabulary we have no name for yet, so a new pipeline key is a
 *  missing clause rather than a raw slug on the card. */
export function evidenceName(evidence: string): string | null {
	return named(EVIDENCE_NAME, evidence, 'interior evidence name', null);
}

export function standingName(standing: string): string | null {
	return named(STANDING_NAME, standing, 'interior standing name', null);
}

/** How thick a band is: a range where an edge is a range, null where an edge
 *  is not known. The chart and the card write it alike. A range from 0 reads
 *  "up to", since "0–7,490 km" sounds like a layer known to reach the surface. */
export function thicknessText(band: InteriorBand): string | null {
	const range = band.thicknessRangeKm;
	if (range?.[0] === 0) {
		const top = ltrIsolate(formatKm(Number(range[1].toPrecision(3))));
		return m.structure_span_up_to({ value: top });
	}
	if (range) return ltrIsolate(formatKmRangeRounded(range[0], range[1]));
	return band.thicknessKm === null ? null : ltrIsolate(formatKm(band.thicknessKm));
}
