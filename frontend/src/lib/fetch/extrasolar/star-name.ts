/** The name of a star's page, for the page and for its label in the scene. */

import { host, type CoreMessages } from '#lib/host.ts';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import { extrasolarObjectId } from './ids';
import { systemNode } from './systems';
import {
	BLACK_HOLE_MASS_SLUG,
	PULSAR_TIMING_SLUG,
	SYSTEM_SLUG,
	X_RAY_BINARY_SOURCES,
	extrasolarLookup,
	systemPrimary,
	type ExtrasolarRecord
} from './lookup';

/** The component letter at the end of a name: "HQ Tau A", "HIP 1234 Ab". */
const COMPONENT_LETTER = /\s+[A-Z][a-z]?\d?$/;

/** A pulsar's J or B name, which takes the prefix PSR. */
const PULSAR_DESIGNATION = /^[BJ]\d/;

/** The pulsar catalogue that holds the two stars of a binary pulsar. */
const ATNF = 'atnf-psrcat';

type HeldName = Extract<keyof CoreMessages, `held_star_name_${string}`>;

/** The message that names a held compact object with no name of its own, by
 *  its class: the name of its node and what it is. */
const HELD_NAMES: Partial<Record<string, HeldName>> = {
	'black hole': 'held_star_name_black_hole',
	'neutron star': 'held_star_name_neutron_star',
	'compact object': 'held_star_name_compact_object',
	pulsar: 'held_star_name_pulsar',
	'white dwarf': 'held_star_name_white_dwarf'
};

/** The message that names a held star with no name of its own: a compact
 *  object by its class, a star by its role in an X-ray binary or a binary
 *  pulsar. Undefined for any other star and for a record that is no held
 *  star. */
function heldName(record: ExtrasolarRecord): HeldName | undefined {
	if (record.home !== SYSTEM_SLUG || systemPrimary(record) !== null) return undefined;
	const cls = record.metadata.class ?? '';
	if (cls !== 'star') return HELD_NAMES[cls];
	const sources = systemNode(record)?.sources ?? [];
	if (sources.some((source) => X_RAY_BINARY_SOURCES.has(source))) return 'held_star_name_donor';
	return sources.includes(ATNF) ? 'held_star_name_companion' : undefined;
}

/** The catalogue name of a pulsar from its Pulsar timing row: the B name,
 *  else the J name. */
function pulsarName(record: ExtrasolarRecord): string | null {
	const timing = record.rows.get(PULSAR_TIMING_SLUG);
	const name = timing?.text('pulsar_b_name') ?? timing?.text('pulsar_name') ?? null;
	return name && PULSAR_DESIGNATION.test(name) ? `PSR ${name}` : name;
}

async function liveRecord(id: number): Promise<ExtrasolarRecord | null> {
	const found = await extrasolarLookup.live(id);
	return found.kind === 'live' ? found.record : null;
}

async function liveName(id: number): Promise<string> {
	const record = await liveRecord(id);
	return record ? starPageName(record) : '';
}

/** A star's name: the one of its object entry in the reader's language, else
 *  the one of its Metadata row, else a pulsar's catalogue name. A held pulsar
 *  with none takes the catalogue name of its point's Pulsar timing row. Any
 *  other held compact object with none takes its node's name and its class,
 *  and the star of an X-ray binary or a binary pulsar its node's name and
 *  its role. The central black hole of a galaxy with none takes its galaxy's
 *  name with an asterisk. A star system with no name takes its primary's,
 *  without the component letter. */
export async function starPageName(record: ExtrasolarRecord): Promise<string> {
	const meta = record.metadata;
	const own = await fetchObjectDetail(
		extrasolarObjectId(record.id),
		meta.object,
		undefined,
		true
	).catch(() => null);
	const name = own?.localized?.name ?? meta.name ?? pulsarName(record);
	if (name) return name;
	if (record.home === BLACK_HOLE_MASS_SLUG && meta.parent !== null) {
		const galaxy = await liveName(meta.parent);
		return galaxy ? host().messages.central_black_hole_name({ galaxy }) : '';
	}
	const held = heldName(record);
	const node = record.rows.get(SYSTEM_SLUG)?.number('parent') ?? null;
	if (held && node !== null) {
		const parent = await liveRecord(node);
		if (!parent) return '';
		const catalogue = meta.class === 'pulsar' ? pulsarName(parent) : null;
		if (catalogue) return catalogue;
		const system = await starPageName(parent);
		return system ? host().messages[held]({ system }) : '';
	}
	const primary = systemPrimary(record);
	if (primary === null || primary === record.id) return '';
	return (await liveName(primary)).replace(COMPONENT_LETTER, '');
}
