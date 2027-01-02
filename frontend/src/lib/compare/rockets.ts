/**
 * Launch vehicles the row can stand side by side. A rocket is no Object in
 * the catalogue — nothing orbits as one — so each is a standalone model
 * bundle reached by its slug, and named here. The comparison wants each
 * vehicle once, so it shows one model per rocket; its family's page shows the
 * other versions beside it.
 *
 * What the catalogue does know is the family: the launch-vehicle group the
 * satellite catalogue files launches under. That is the page a rocket opens.
 */

import { resolve } from '$app/paths';
import * as m from '#lib/paraglide/messages.js';
import { fetchModelIndex } from '#lib/fetch/models.ts';
import type { LineupBody } from '../../components/detail/charts/BodyLineup.svelte';
import { craftWidthRatio } from '../../components/detail/charts/lineup-fit';

export interface Rocket {
	/** Model bundle slug; also the id the row draws it under. */
	slug: string;
	label: () => string;
	/** The launch-vehicle group this is one member of — Falcon 9 and Falcon
	 *  Heavy share one. Absent where the catalogue files no launches under it. */
	group?: string;
	/** Which of its versions the model is, for a row that holds the others. */
	version?: () => string;
	/** For a version the comparison leaves out, the rocket it shows instead. */
	of?: string;
}

export const ROCKETS: Rocket[] = [
	{ slug: 'saturn-v', label: m.compare_rocket_saturn_v, group: 'lv-saturn' },
	{ slug: 'saturn-ib', label: m.compare_rocket_saturn_ib, group: 'lv-saturn' },
	{ slug: 'n1', label: m.compare_rocket_n1, group: 'lv-n1' },
	{ slug: 'sls-block-1', label: m.compare_rocket_sls, group: 'lv-sls' },
	{ slug: 'space-shuttle', label: m.compare_rocket_space_shuttle, group: 'lv-space-shuttle' },
	{
		slug: 'starship',
		label: m.compare_rocket_starship,
		group: 'lv-starship',
		version: m.model_name_starship_block_1
	},
	{ slug: 'new-glenn', label: m.compare_rocket_new_glenn, group: 'lv-new-glenn' },
	{ slug: 'falcon-heavy', label: m.compare_rocket_falcon_heavy, group: 'lv-falcon' },
	{
		slug: 'falcon-9-block-5',
		label: m.compare_rocket_falcon_9,
		group: 'lv-falcon',
		version: m.model_name_falcon_9_block_5
	},
	{ slug: 'vulcan-centaur', label: m.compare_rocket_vulcan_centaur, group: 'lv-vulcan' },
	{
		slug: 'atlas-v',
		label: m.compare_rocket_atlas_v,
		group: 'lv-atlas',
		version: m.model_name_atlas_v_401
	},
	{ slug: 'delta-ii', label: m.compare_rocket_delta_ii, group: 'lv-delta' },
	{ slug: 'ariane-5', label: m.compare_rocket_ariane_5, group: 'lv-ariane' },
	{ slug: 'ariane-6', label: m.compare_rocket_ariane_6, group: 'lv-ariane' },
	{ slug: 'vega-c', label: m.compare_rocket_vega_c, group: 'lv-vega' },
	{ slug: 'soyuz-fg', label: m.compare_rocket_soyuz_fg, group: 'lv-soyuz-rocket' },
	{ slug: 'proton-m', label: m.compare_rocket_proton_m, group: 'lv-proton-m' },
	{ slug: 'long-march-5', label: m.compare_rocket_long_march_5, group: 'lv-long-march' },
	{ slug: 'h-iia', label: m.compare_rocket_h_iia, group: 'lv-h-2' },
	{ slug: 'epsilon', label: m.compare_rocket_epsilon, group: 'lv-epsilon' },
	{ slug: 'm-v', label: m.compare_rocket_m_v, group: 'lv-mu-rocket' },
	{ slug: 'pslv', label: m.compare_rocket_pslv, group: 'lv-pslv' },
	{ slug: 'lvm3', label: m.compare_rocket_lvm3, group: 'lv-lvm3' },
	{ slug: 'electron', label: m.compare_rocket_electron, group: 'lv-electron' },
	{ slug: 'neutron', label: m.compare_rocket_neutron },
	{ slug: 'terran-1', label: m.compare_rocket_terran_1, group: 'lv-terran-1' },
	{ slug: 'firefly-alpha', label: m.compare_rocket_firefly_alpha, group: 'lv-firefly' },
	{
		slug: 'astra-rocket-3',
		label: m.compare_rocket_astra_rocket_3,
		group: 'lv-astra-rocket-3',
		version: m.model_name_astra_rocket_3_1
	},
	{ slug: 'mercury-atlas', label: m.compare_rocket_mercury_atlas, group: 'lv-atlas' },
	{ slug: 'mercury-redstone', label: m.compare_rocket_mercury_redstone },
	{ slug: 'falcon-1', label: m.compare_rocket_falcon_1, group: 'lv-falcon-1' },
	{ slug: 'vega-rocket', label: m.compare_rocket_vega, group: 'lv-vega' },
	{
		slug: 'saturn-i',
		label: m.compare_rocket_saturn_i,
		group: 'lv-saturn',
		version: m.model_name_saturn_i_block_2
	},
	{ slug: 'ariane-1', label: m.compare_rocket_ariane_1, group: 'lv-ariane' },
	{ slug: 'ariane-4', label: m.compare_rocket_ariane_4, group: 'lv-ariane' },
	{ slug: 'delta-iv-medium', label: m.compare_rocket_delta_iv_medium, group: 'lv-delta' },
	{ slug: 'delta-iv-heavy', label: m.compare_rocket_delta_iv_heavy, group: 'lv-delta' },
	{ slug: 'sea-dragon', label: m.compare_rocket_sea_dragon },
	{ slug: 'angara-a5', label: m.compare_rocket_angara_a5, group: 'lv-angara' },
	{ slug: 'angara-a3', label: m.compare_rocket_angara_a3, group: 'lv-angara' },
	{ slug: 'astra-rocket-1', label: m.compare_rocket_astra_rocket_1 },
	{ slug: 'astra-rocket-2', label: m.compare_rocket_astra_rocket_2 },
	{ slug: 'atlas-a', label: m.compare_rocket_atlas_a, group: 'lv-atlas' },
	{ slug: 'black-arrow', label: m.compare_rocket_black_arrow, group: 'lv-black-arrow' },
	{ slug: 'conestoga-1', label: m.compare_rocket_conestoga_1, group: 'lv-conestoga' },
	{ slug: 'conestoga-1620', label: m.compare_rocket_conestoga_1620, group: 'lv-conestoga' },
	{ slug: 'pegasus', label: m.compare_rocket_pegasus, group: 'lv-pegasus' },
	{ slug: 'shavit-2', label: m.compare_rocket_shavit_2, group: 'lv-shavit' }
];

/** The versions whose model is not the one the comparison shows. */
const ROCKET_VERSIONS: Rocket[] = [
	{ slug: 'atlas-v-501', label: m.model_name_atlas_v_501, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-511', label: m.model_name_atlas_v_511, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-521', label: m.model_name_atlas_v_521, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-531', label: m.model_name_atlas_v_531, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-541', label: m.model_name_atlas_v_541, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-551', label: m.model_name_atlas_v_551, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-411', label: m.model_name_atlas_v_411, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-421', label: m.model_name_atlas_v_421, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-431', label: m.model_name_atlas_v_431, group: 'lv-atlas', of: 'atlas-v' },
	{ slug: 'atlas-v-n22', label: m.model_name_atlas_v_n22, group: 'lv-atlas', of: 'atlas-v' },
	{
		slug: 'falcon-9-full-thrust',
		label: m.model_name_falcon_9_full_thrust,
		group: 'lv-falcon',
		of: 'falcon-9-block-5'
	},
	{
		slug: 'falcon-9-block-4',
		label: m.model_name_falcon_9_block_4,
		group: 'lv-falcon',
		of: 'falcon-9-block-5'
	},
	{
		slug: 'falcon-9-crew-dragon',
		label: m.model_name_falcon_9_crew_dragon,
		group: 'lv-falcon',
		of: 'falcon-9-block-5'
	},
	{
		slug: 'falcon-9-landed-booster',
		label: m.model_name_falcon_9_landed_booster,
		group: 'lv-falcon',
		of: 'falcon-9-block-5'
	},
	{
		slug: 'starship-block-3',
		label: m.model_name_starship_block_3,
		group: 'lv-starship',
		of: 'starship'
	},
	{
		slug: 'saturn-v-skylab',
		label: m.model_name_saturn_v_skylab,
		group: 'lv-saturn',
		of: 'saturn-v'
	},
	{
		slug: 'saturn-ib-apollo-5',
		label: m.model_name_saturn_ib_apollo_5,
		group: 'lv-saturn',
		of: 'saturn-ib'
	},
	{
		slug: 'saturn-ib-as-203',
		label: m.model_name_saturn_ib_as_203,
		group: 'lv-saturn',
		of: 'saturn-ib'
	},
	{
		slug: 'saturn-i-block-1',
		label: m.model_name_saturn_i_block_1,
		group: 'lv-saturn',
		of: 'saturn-i'
	},
	{
		slug: 'saturn-i-apollo',
		label: m.model_name_saturn_i_apollo,
		group: 'lv-saturn',
		of: 'saturn-i'
	},
	{
		slug: 'delta-iv-m-plus-4-2',
		label: m.model_name_delta_iv_m_plus_4_2,
		group: 'lv-delta',
		of: 'delta-iv-medium'
	},
	{
		slug: 'delta-iv-m-plus-5-2',
		label: m.model_name_delta_iv_m_plus_5_2,
		group: 'lv-delta',
		of: 'delta-iv-medium'
	},
	{
		slug: 'delta-iv-m-plus-5-4',
		label: m.model_name_delta_iv_m_plus_5_4,
		group: 'lv-delta',
		of: 'delta-iv-medium'
	},
	{ slug: 'ariane-2', label: m.model_name_ariane_2, group: 'lv-ariane', of: 'ariane-1' },
	{ slug: 'ariane-3', label: m.model_name_ariane_3, group: 'lv-ariane', of: 'ariane-1' },
	{ slug: 'vega-e', label: m.model_name_vega_e, group: 'lv-vega', of: 'vega-c' },
	{
		slug: 'astra-rocket-3-3',
		label: m.model_name_astra_rocket_3_3,
		group: 'lv-astra-rocket-3',
		of: 'astra-rocket-3'
	}
];

/** Every rocket with a model, each named by its version where it has one. */
export const ROCKET_MODELS: Rocket[] = [...ROCKETS, ...ROCKET_VERSIONS].map((r) => ({
	...r,
	label: r.version ?? r.label
}));

/** A rocket of the comparison. */
export function rocketBySlug(id: string): Rocket | undefined {
	return ROCKETS.find((r) => r.slug === id);
}

/** The members of one family in all their versions, in the list's order. */
export function rocketsOf(group: string): Rocket[] {
	return ROCKET_MODELS.filter((r) => r.group === group);
}

/** The whole rocket lineup on the compare page, opened on one of them. */
export function rocketsCompareHref(rocket: Rocket): string {
	return `${resolve('/compare')}?m=${ROCKETS.map((r) => r.slug).join(',')}&on=${rocket.of ?? rocket.slug}`;
}

/**
 * Row bodies for `rockets`, sized off their bundles: a rocket is all vehicle,
 * so the manifest span is its size whole, with none of it read as a boom.
 * `href` says where each links from the row — its family's page, or the
 * comparison — and null where it links nowhere. One with no measured bundle
 * is dropped: a rocket of unknown height has no place in a size comparison.
 */
export async function rocketBodies(
	rockets: readonly Rocket[],
	href: (rocket: Rocket) => string | null
): Promise<LineupBody[]> {
	const index = await fetchModelIndex().catch(() => null);
	if (!index) return [];
	const bodies: LineupBody[] = [];
	for (const rocket of rockets) {
		const entry = index.find((e) => e.slug === rocket.slug);
		if (!entry?.scale_meters) continue;
		bodies.push({
			id: rocket.slug,
			name: rocket.label(),
			radiusKm: entry.scale_meters / 2000,
			model: rocket.slug,
			craft: true,
			aspect: entry.span_ratios ? craftWidthRatio(entry.span_ratios) || undefined : undefined,
			href: href(rocket),
			compare: rocket.of ? false : undefined
		});
	}
	return bodies;
}
