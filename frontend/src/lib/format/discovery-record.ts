import type { EntityRef, GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
import { earliestDate, sameYearDate } from '#lib/format/date.ts';

type Named = Pick<EntityRef, 'name'>;

/** Linked entities, or a catalogue's own text. */
type Credit<R> = R[] | string;

/** What `discoveryRecord` reads: an SEO page record holds less than a bundle. */
export interface DiscoverySource {
	discovery_year?: GlobalObjectData['discovery_year'];
	mpc_discovery?: Pick<
		NonNullable<GlobalObjectData['mpc_discovery']>,
		'date' | 'site' | 'discoverers'
	>;
	johnston?: Pick<
		NonNullable<GlobalObjectData['johnston']>,
		'discovery_date' | 'discoverers' | 'discovery_facility'
	>;
	wikidata?: Pick<NonNullable<GlobalObjectData['wikidata']>, 'discovery_date'>;
	sbdb?: Pick<NonNullable<GlobalObjectData['sbdb']>, 'first_obs'>;
}

export interface DiscoveryRecord<R extends Named = EntityRef> {
	discovered?: string;
	/** The start of the orbit's arc, only for a body of no known discovery. */
	firstObserved?: string;
	discoverers?: Credit<R>;
	severalDiscoverers: boolean;
	site?: Credit<R | EntityRef>;
}

/** A second person starts with initials, unlike the rest of the name of a survey
 *  ("Research and Education Collaborative Occultation Network"). */
const SEVERAL = /(?:, | and )\S{1,5}\.(?:[ ,]|$)|et al/;

const orText = <R>(refs: R[] | undefined, text: string | undefined): Credit<R> | undefined =>
	refs?.length ? refs : text;

/** The MPC writes a survey such as WISE as its own site. */
const mpcSite = (site: EntityRef, discoverers: string): EntityRef[] | undefined =>
	site.primary_id || site.name !== discoverers ? [site] : undefined;

/** Who found the body, when and where. The date is the MPC's for a numbered
 *  asteroid and JPL's for a moon, else Wikidata's, else Johnston's for an
 *  asteroid moon. Wikidata's discoverers come first, as they are links, but
 *  its sites do not: many are wrong (Wise Observatory for the WISE satellite). */
export function discoveryRecord<R extends Named = EntityRef>(
	global: DiscoverySource | null,
	localized: { discoverers?: R[]; discovery_site?: R[] } | null
): DiscoveryRecord<R> {
	const mpc = global?.mpc_discovery;
	const johnston = global?.johnston;
	const claimed = global?.wikidata?.discovery_date ?? [];
	const discovered =
		mpc?.date ??
		(global?.discovery_year != null
			? sameYearDate(global.discovery_year, claimed)
			: (earliestDate(claimed) ?? johnston?.discovery_date));
	const discoverers = orText(localized?.discoverers, mpc?.discoverers ?? johnston?.discoverers);
	return {
		discovered,
		firstObserved: discovered ? undefined : global?.sbdb?.first_obs,
		discoverers,
		severalDiscoverers:
			typeof discoverers === 'string' ? SEVERAL.test(discoverers) : (discoverers?.length ?? 0) > 1,
		site: mpc?.site
			? mpcSite(mpc.site, mpc.discoverers)
			: orText(localized?.discovery_site, johnston?.discovery_facility)
	};
}
