import { orbitPlacement, type PairOrbit } from '#lib/fetch/extrasolar/systems.ts';
import * as m from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/host.ts';

const NAMED = {
	epoch: m.placement_assumed_epoch,
	inclination: m.placement_assumed_inclination,
	masses: m.placement_assumed_masses,
	arg_periastron: m.placement_assumed_periastron,
	node: m.placement_assumed_node
};

// Of the values in NAMED.
const MOST = 3;

export function placementText(
	orbit: Pick<PairOrbit, 'assumed' | 'computed' | 'eccentricity'>
): string {
	if (orbitPlacement(orbit) === 'illustrative') return m.placement_illustrative();
	const kepler = orbit.computed.includes('semi_major_axis');
	const text = kepler ? m.placement_kepler() : m.placement_measured();
	const assumed = Object.entries(NAMED).filter(
		([name]) =>
			orbit.assumed.includes(name) && (name !== 'arg_periastron' || orbit.eccentricity > 0)
	);
	if (assumed.length === 0) return text;
	if (kepler && assumed.length >= MOST) return `${text} ${m.placement_assumed_most()}`;
	const list = new Intl.ListFormat(getLocale(), { type: 'conjunction' });
	return `${text} ${m.placement_assumed({ list: list.format(assumed.map(([, words]) => words())) })}`;
}
