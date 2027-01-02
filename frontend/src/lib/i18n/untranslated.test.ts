import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import { baseLocale, locales } from '#lib/paraglide/runtime.js';

const messagesDir = new URL('../../../messages/', import.meta.url);

function readMessages(locale: string): Record<string, unknown> {
	return JSON.parse(fs.readFileSync(new URL(`${locale}.json`, messagesDir), 'utf8'));
}

/** Filled from Wikidata by the data export (`GENERATED_PREFIXES` in
 *  `localization.py`), which leaves a key out where Wikidata has no label. */
const GENERATED =
	/^(unit_name|unit_symbol|property_name|feature_type_(label|description)|group_name)_/;

/** Catalogues, citations, rockets and 3D models, whose names mostly read the
 *  same everywhere. */
const NAMES =
	/^(star_xid|nebula_xid|ulx_archival|cite|compare_rocket|model_name|network|provider|source_archive)_|^source_\w+_name$/;

/** Proper names outside those families. */
const PROPER_NAMES = new Set([
	'page_title',
	'nav_sdk',
	'nav_spaceguesser',
	'nav_github',
	'nasa_science',
	'mass_budget_source',
	'galaxy_activity_liner',
	'spacecraft_variant_star_48'
]);

/** Words are four letters or more, so symbols and units don't count. A name
 *  with a lowercase word in it ("DESI DR1 white dwarfs") is prose too. */
function isProse(key: string, message: unknown): boolean {
	if (GENERATED.test(key) || PROPER_NAMES.has(key)) return false;
	const texts =
		typeof message === 'string'
			? [message]
			: (message as { match: Record<string, string> }[]).flatMap((v) => Object.values(v.match));
	const word = NAMES.test(key) ? /\b[a-z]{4,}\b/ : /[A-Za-z]{4,}/;
	return texts.some((text) => word.test(text.replace(/\{\w+\}/g, '')));
}

// Paraglide falls back to English without a warning.
describe('prose has a translation in every locale', () => {
	const prose = Object.entries(readMessages(baseLocale))
		.filter(([key, message]) => isProse(key, message))
		.map(([key]) => key);

	it.each(locales.filter((locale) => locale !== baseLocale))('%s', (locale) => {
		const messages = readMessages(locale);
		expect(prose.filter((key) => !(key in messages))).toEqual([]);
	});
});
