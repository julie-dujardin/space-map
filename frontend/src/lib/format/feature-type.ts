/** Display strings for surface-feature types.
 *
 *  One name per type, keyed by the readable slug stem of its `ft-` page
 *  (`feature_type_label_crater`) — generated per locale by
 *  `data/.../export/localization.py` from the type's Wikidata entity, with the
 *  in-repo IAU constants backfilling the four codes that have no entity. */

import * as m from '#lib/paraglide/messages.js';
import {
	FEATURE_TYPE_SLUG_PREFIX,
	FT_OBSERVATORY,
	FT_TELESCOPE
} from '#lib/fetch/groups/registry.ts';
import type { ObservatoryPlace } from '#lib/fetch/nomenclature/observatories.ts';
import type { TelescopeKind } from '#lib/fetch/nomenclature/details.ts';

// Generated keys, looked up dynamically.
const messages = m as unknown as Record<string, (() => string) | undefined>;

/** Localized type name for an `ft-` slug; `undefined` before the slug resolves. */
export function featureTypeLabel(slug: string | undefined): string | undefined {
	if (!slug) return undefined;
	return messages[`feature_type_label_${stem(slug)}`]?.();
}

/** What the type is ("A circular depression"), when the export says. */
export function featureTypeDescription(slug: string | undefined): string | undefined {
	if (!slug) return undefined;
	return messages[`feature_type_description_${stem(slug)}`]?.();
}

/** The types without a page, by their code. In search, each is listed after the
 *  type that `after` names. */
export const PAGELESS_FEATURE_TYPES: Record<string, { label: () => string; after: string }> = {
	L2: { label: m.travel_launch_pad, after: 'ft-launch-site' }
};

export const TELESCOPE_TYPE = 'O3';

/** The codes of observatories, ground stations and telescopes. */
export const OBSERVATORY_TYPES: ReadonlySet<string> = new Set(['O1', 'O2', TELESCOPE_TYPE]);

/** Their pages, with the type of place that each lists. */
export const OBSERVATORY_TYPE_SLUGS: Record<string, ObservatoryPlace['type']> = {
	[FT_OBSERVATORY]: 'observatory',
	'ft-ground-station': 'ground-station',
	[FT_TELESCOPE]: 'telescope'
};

/** Localized name of a type code. `slugs` has the page of each code that has one. */
export function featureTypeLabelOfCode(code: string, slugs: Record<string, string>): string {
	return featureTypeLabel(slugs[code]) ?? PAGELESS_FEATURE_TYPES[code]?.label() ?? code;
}

const TELESCOPE_KINDS: Record<TelescopeKind, () => string> = {
	optical: m.telescope_kind_optical,
	radio: m.telescope_kind_radio,
	solar: m.telescope_kind_solar,
	radar: m.telescope_kind_radar,
	'gamma-ray': m.telescope_kind_gamma_ray,
	'cosmic-ray': m.telescope_kind_cosmic_ray,
	neutrino: m.telescope_kind_neutrino,
	'gravitational-wave': m.telescope_kind_gravitational_wave
};

/** What a telescope of `kind` observes: "Radio waves", "The Sun". */
export function telescopeKindLabel(kind: TelescopeKind): string {
	return TELESCOPE_KINDS[kind]();
}

function stem(slug: string): string {
	return slug.startsWith(FEATURE_TYPE_SLUG_PREFIX)
		? slug.slice(FEATURE_TYPE_SLUG_PREFIX.length)
		: slug;
}
