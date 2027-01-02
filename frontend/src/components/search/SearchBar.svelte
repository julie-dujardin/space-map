<script lang="ts">
	import { getContext, tick, untrack, type Snippet } from 'svelte';
	import { page } from '$app/state';
	import SearchIcon from '@lucide/svelte/icons/search';
	import XIcon from '@lucide/svelte/icons/x';
	import ChevronUpIcon from '@lucide/svelte/icons/chevron-up';
	import SlidersIcon from '@lucide/svelte/icons/sliders-horizontal';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import {
		fetchGroupCatalog,
		catalogCount,
		catalogFacets,
		fetchConstellationNames,
		fetchObjectNames,
		isSearchEnabled,
		ARRAY_FACETS,
		BOOL_FACETS,
		MAX_TOTAL_HITS,
		type ArrayFacet,
		type BoolFacet,
		type SearchHit,
		type GroupHit,
		type FacetDistribution,
		type RangeFacet,
		type RangeBound,
		hasBound
	} from '#lib/search/client.ts';
	import {
		capitalize,
		groupName,
		hitName,
		optionDomId,
		secondaryLine,
		typeLabel
	} from '#lib/search/format.ts';
	import type { TextLine } from '#lib/format/bidi.ts';
	import { formatCappedCount, formatCompactNumber, joinParts } from '#lib/format/quantities.ts';
	import { announce } from '#lib/a11y/announcer.svelte.ts';
	import { RANGE_DEFS, rangeDef } from '#lib/search/ranges.ts';
	import { SearchModel, type FilterToken } from '#lib/search/model.svelte.ts';
	import { parseSearchSuffix } from '#lib/search/url.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import { COLLECTION_SECTIONS, type FilterNode, type FilterLeaf } from '#lib/search/tree.ts';
	import { categoryLabel, collectionTypeLabel, groupTypeLabelPlural } from '#lib/format/group.ts';
	import { ltrIsolate } from '#lib/format/bidi.ts';
	import { classNameFromSlug } from '#lib/charts/orbit-zones.ts';
	import {
		CAT_GALAXIES,
		CAT_NEBULAE,
		CAT_PLANETARY_SYSTEMS,
		CAT_PLANETS,
		CAT_SATELLITE_SYSTEMS,
		CAT_STARS,
		CAT_STAR_SYSTEMS,
		fetchGroupIndex
	} from '#lib/fetch/groups/registry.ts';
	import { featureTypeLabelOfCode, PAGELESS_FEATURE_TYPES } from '#lib/format/feature-type.ts';
	import { starClassLabel } from '#lib/format/star.ts';
	import {
		discoveryMethodLabel,
		planetStatusLabel
	} from '../detail/sections/planet/planet-rows.ts';
	import {
		smallBodyCategory,
		CAT_PROBES,
		CAT_SATELLITES,
		CAT_SURFACE_FEATURES,
		type GroupType
	} from '#lib/fetch/groups/registry.ts';
	import { fetchGroupDetail, type FeatureFamily } from '#lib/fetch/groups/details.ts';
	import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
	import { Skeleton } from '#lib/components/ui/skeleton/index.js';
	import SortMenu from './SortMenu.svelte';
	import FilterDrill from './FilterDrill.svelte';
	import SearchResults from './SearchResults.svelte';
	import SearchProof from './SearchProof.svelte';

	type Props = {
		onSelect: (hit: SearchHit) => void;
		onExpandedChange?: (expanded: boolean) => void;
		/** Ends the collapsed pill, where the site row keeps its menu button; the
		 *  magnifier goes since the placeholder already says what the field is. */
		trailing?: Snippet;
		/** Set where the search has a dialog of its own: it opens expanded, and
		 *  collapsing it closes the dialog. */
		onClose?: () => void;
	};

	let { onSelect, onExpandedChange, trailing, onClose }: Props = $props();

	// Both absent off the map: names then come from the catalog alone, and the
	// URL belongs to the page.
	const ctx = getContext<ContextManager | undefined>('ctx');
	const appState = getContext<AppState | undefined>('appState');
	const enabled = isSearchEnabled();

	const model = new SearchModel();
	// Hydrate from a shared link / reload: restore query+filters and open the
	// panel. Ephemeral after this: popstate doesn't restore it, only a fresh load does.
	const hydrated = enabled && appState ? parseSearchSuffix(page.url.searchParams) : null;
	if (hydrated) model.applyUrlState(hydrated);
	// Whether the search has a dialog of its own is fixed for its life.
	// svelte-ignore state_referenced_locally
	let expanded = $state(hydrated !== null || onClose !== undefined);
	// Let the parent raise the search panel above the detail drawer while it's
	// open, and drop it back under the drawer once collapsed.
	$effect(() => onExpandedChange?.(expanded));

	// Mirror the live search into the URL while the panel is open with something
	// active; clear it once collapsed/picked. AppState writes via replaceState and
	// dedups, so firing on every keystroke is cheap.
	$effect(() => {
		if (!enabled || !appState) return;
		const active = expanded && model.hasResults;
		appState.setSearch(
			active
				? {
						query: model.query,
						filters: model.filters,
						sort: model.sort,
						reverse: model.reverse,
						page: model.page
					}
				: null
		);
	});
	let filterOpen = $state(false);
	// Drill node to open onto when editing a chip; undefined = root level.
	let filterOpenTo = $state<string | undefined>(undefined);

	// Edit a clicked chip: range chips jump to the sliders, the rest to root.
	function editToken(t: FilterToken) {
		if (t.key !== 'ranges') filterOpenTo = undefined;
		else filterOpenTo = rangeDef(t.value as RangeFacet).unit === 'count' ? 'system' : 'ranges';
		filterOpen = true;
	}
	let groupCatalog = $state<GroupHit[]>([]);
	// undefined while the first stats call is in flight, then the count, or
	// null if the catalog index is unreachable. Null drives the "catalog
	// unavailable" hint instead of a misleading "0 entries".
	let catalogTotal = $state<number | null | undefined>(undefined);
	let facetUniverse = $state<FacetDistribution>({});
	let inputEl: HTMLInputElement | undefined = $state();

	const groupBySlug = $derived(new Map(groupCatalog.map((g) => [g.slug, g])));

	// The three loads below wait for the panel to open. A closed panel then
	// asks the index for nothing, so it calls for no proof of a person. A load
	// that fails leaves its list empty, and the next opening asks again.

	// Group/collection taxonomy for the filter tree + token labels (one fetch).
	$effect(() => {
		if (enabled && expanded) {
			fetchGroupCatalog(getLocale()).then(
				(g) => (groupCatalog = g),
				() => {}
			);
		}
	});

	// Catalog size for the idle hint. catalogCount() doesn't cache failures, so a
	// re-call after a null (see onfocus) re-hits the server.
	function loadCatalogCount() {
		if (enabled) catalogCount().then((n) => (catalogTotal = n));
	}
	$effect(() => {
		if (expanded) loadCatalogCount();
	});

	// Full facet vocabulary (locale-agnostic codes) so bounded facets can list
	// every value even once a query/filter narrows the live distribution.
	$effect(() => {
		if (enabled && expanded) {
			catalogFacets().then(
				(d) => (facetUniverse = d),
				() => {}
			);
		}
	});

	// Debounced reset on query/filter/sort change; `page` is not a dep, so
	// scrolling updates the anchor without retriggering a reset.
	let debounceTimer: ReturnType<typeof setTimeout> | undefined;
	/** A search waits out the debounce. */
	let searchPending = $state(false);
	/** Enter came before the results of the last keystroke. A new keystroke
	 *  cancels it. */
	let pickTopWhenSettled = $state(false);
	$effect(() => {
		const snap = {
			query: model.query,
			filters: model.filters,
			sort: model.sort,
			reverse: model.reverse,
			locale: getLocale()
		};
		searchPending = true;
		pickTopWhenSettled = false;
		clearTimeout(debounceTimer);
		debounceTimer = setTimeout(() => {
			searchPending = false;
			model.runSearch(snap);
		}, 150);
		return () => clearTimeout(debounceTimer);
	});
	/** The hits are those of the query as it stands. */
	const searchSettled = $derived(!searchPending && !model.loading);
	$effect(() => {
		if (!pickTopWhenSettled || !searchSettled) return;
		pickTopWhenSettled = false;
		const top = model.hits[0];
		if (top) untrack(() => pick(top));
	});

	// Announce the settled result count / "no results" to screen readers (WCAG
	// 4.1.3), skipped mid-load so it speaks the final tally, not every
	// intermediate value. The error case is left to the results panel's
	// role="alert" to avoid a double announcement.
	$effect(() => {
		if (!expanded || model.loading || model.error || !model.hasResults) return;
		announce(
			model.total === 0
				? m.search_no_results()
				: m.search_results_announce({ count: formatCappedCount(model.total, MAX_TOTAL_HITS) })
		);
	});

	const messages = m as unknown as Record<
		string,
		((args?: Record<string, unknown>) => string) | undefined
	>;

	// Facet values are IAU codes but the names live on each type's `ft-` slug;
	// the group index (fetched once, cached) is the bridge.
	let featureTypeSlugByCode = $state<Record<string, string>>({});
	$effect(() => {
		fetchGroupIndex().then((index) => {
			const out: Record<string, string> = {};
			for (const [slug, entry] of Object.entries(index)) {
				if (entry.code) out[entry.code] = slug;
			}
			featureTypeSlugByCode = out;
		});
	});
	function featureTypeLabel(code: string): string {
		return featureTypeLabelOfCode(code, featureTypeSlugByCode);
	}
	// Landform families for the type drill: same curated grouping the Surface
	// Features page shows, read from its bundle rather than duplicated here.
	// Until it lands the drill falls back to one flat list of types.
	let featureFamilies = $state<FeatureFamily[]>([]);
	$effect(() => {
		fetchGroupDetail(CAT_SURFACE_FEATURES).then((d) => {
			featureFamilies = d.global?.feature_families ?? [];
		});
	});
	// IAU naming authority split: WGPSN names the planets' moons, WGSBN the
	// minor planets' (dwarf planets included: Pluto is minor planet 134340).
	const MOON_CLASS_NAME = {
		planetary: m.moon_class_planetary,
		minor_planet: m.moon_class_minor_planet
	};
	const FAMILY_NAME: Record<string, () => string> = {
		impact: m.feature_family_impact,
		volcanic: m.feature_family_volcanic,
		tectonic: m.feature_family_tectonic,
		erosional: m.feature_family_erosional,
		liquid: m.feature_family_liquid,
		relief: m.feature_family_relief,
		albedo: m.feature_family_albedo,
		human: m.feature_family_human,
		built: m.feature_family_built
	};
	// Plural category labels for the filter tree (standalone headers, e.g.
	// "Asteroids", "Launch sites"). Separate keys from `type_*`/`group_type_*`,
	// which are singular for inline/sentence use. Falls back to the singular.
	function typeLabelPlural(type: string): string {
		return messages[`search_cat_${type}`]?.() ?? typeLabel(type);
	}
	// Body labels for filter leaves/tokens, which only ever hold an id. The
	// scene knows the bodies it has loaded, rarely a minor planet, so anything
	// it misses is looked up in the catalog (batched, cached, localized).
	let catalogNames = $state(new Map<string, string>());
	function bodyName(bodyId: string): string {
		return ctx?.getBody(bodyId)?.data.name ?? catalogNames.get(bodyId) ?? bodyId;
	}
	// Ids the scene can't name, gathered from every facet that labels by body. It
	// holds most minor planets with no name until a page loads their entry.
	let unnamedBodyIds = $derived.by(() => {
		const dist = model.hasResults ? model.facets : facetUniverse;
		const ids = (['moonHost', 'featureBody'] as ArrayFacet[]).flatMap((facet) =>
			Object.keys(dist[ARRAY_FACETS[facet].attr] ?? {})
		);
		return ids.filter((id) => !ctx?.getBody(id)?.data.name && !catalogNames.has(id));
	});
	$effect(() => {
		const ids = unnamedBodyIds;
		const locale = getLocale();
		if (!ids.length) return;
		untrack(() => fetchObjectNames(ids, locale)).then((named) => {
			if (!named.size) return;
			catalogNames = new Map([...catalogNames, ...named]);
		});
	});
	// Names of the constellation leaves and chips, which hold an abbreviation.
	let constellationNames = $state(new Map<string, string>());
	$effect(() => {
		if (enabled && expanded) {
			fetchConstellationNames(getLocale()).then(
				(names) => (constellationNames = names),
				() => {}
			);
		}
	});
	function constellationLabel(abbreviation: string): string {
		return constellationNames.get(abbreviation) ?? abbreviation;
	}
	// The classes of the Metadata rows that the index tells apart within a type,
	// as `class-<class with dashes>` among a document's classes.
	const CLUSTER_CLASSES = [
		'open cluster',
		'globular cluster',
		'stellar association',
		'OB association',
		'moving group'
	];
	const GALAXY_GROUP_CLASSES = [
		'supercluster',
		'galaxy cluster',
		'galaxy group',
		'galaxy association'
	];
	const classSlug = (cls: string) => `class-${cls.replaceAll(' ', '-')}`;
	const CLASS_BY_SLUG = new Map(
		[...CLUSTER_CLASSES, ...GALAXY_GROUP_CLASSES].map((cls) => [classSlug(cls), cls])
	);
	function kindLabel(k: string): string {
		if (k === 'object') return m.search_kind_object();
		if (k === 'feature') return m.search_kind_feature();
		if (k === 'group') return m.search_kind_group();
		if (k === 'planet') return m.search_kind_planet();
		return k;
	}
	function rowName(hit: SearchHit): string {
		return hitName(hit, getLocale());
	}
	function rowSecondary(hit: SearchHit): TextLine {
		return secondaryLine(hit, { bodyName, featureTypeLabel });
	}

	// Root nodes are object types (+ surface features, collections); drilling into
	// a type reveals the sub-filters relevant to it (orbit class, org, …) plus an
	// "All" toggle and the small-body flags. Selections stay flat: same facet ORs,
	// different facets AND; the tree only organizes which filters appear where.
	const SPACECRAFT_GROUP_TYPES: GroupType[] = [
		'organization',
		'constellation',
		'bus',
		'launch_vehicle',
		'launch_site',
		'country',
		'earth_orbit_class'
	];

	const tree = $derived.by((): FilterNode => {
		// Live distribution once narrowing, else the whole-catalog universe so every
		// node lists its full value set with idle counts.
		const small = model.hasResults ? model.facets : facetUniverse;
		const locale = getLocale();
		// Counts arrive keyed by Meili attribute; the facet table is the only
		// place that says which attribute a facet is.
		const dist = (facet: ArrayFacet) => small[ARRAY_FACETS[facet].attr] ?? {};
		const flagCount = (facet: BoolFacet) => small[BOOL_FACETS[facet].attr]?.['true'] ?? 0;
		const typeDist = dist('type');
		const groupDist = dist('groups');
		const featDist = dist('featureType');
		const featBodyDist = dist('featureBody');
		const gtypeDist = dist('groupType');
		const kindDist = dist('kind');
		const neoCount = flagCount('neo');
		const phaCount = flagCount('pha');
		const selTypes = new Set(model.filters.type ?? []);

		const sumType = (keys: string[]) => keys.reduce((n, k) => n + (typeDist[k] ?? 0), 0);
		const allLeaf = (id: string, values: string[], count: number): FilterLeaf => ({
			id,
			kind: 'array',
			facet: 'type',
			values,
			label: m.search_filter_all(),
			count
		});
		const flagLeaves = (idp: string): FilterLeaf[] => [
			{ id: `${idp}-neo`, kind: 'bool', facet: 'neo', label: m.search_prop_neo(), count: neoCount },
			{ id: `${idp}-pha`, kind: 'bool', facet: 'pha', label: m.search_prop_pha(), count: phaCount }
		];
		// Group memberships → leaves (drop 0-count unless currently selected).
		const groupLeaves = (
			idp: string,
			gs: GroupHit[],
			facet: 'groups' | 'launchVehicle' = 'groups'
		): FilterLeaf[] =>
			gs
				.map((g) => ({
					slug: g.slug,
					label: groupName(g, locale),
					count: dist(facet)[g.slug] ?? 0
				}))
				.filter((l) => l.count > 0 || model.filters[facet]?.includes(l.slug))
				.sort((a, b) => b.count - a.count)
				.slice(0, 80)
				.map((l) => ({
					id: `${idp}-${l.slug}`,
					kind: 'array',
					facet,
					values: [l.slug],
					label: l.label,
					count: l.count
				}));

		const byType = new Map<string, GroupHit[]>();
		for (const g of groupCatalog) {
			const list = byType.get(g.type);
			if (list) list.push(g);
			else byType.set(g.type, [g]);
		}
		const orbit = byType.get('orbit_class') ?? [];
		const cometClass = (g: GroupHit) =>
			smallBodyCategory(classNameFromSlug(g.slug) ?? '') === 'comet';
		// A drillable sub-category from one group type (null when it has no leaves).
		const groupTypeNode = (id: string, type: GroupType): FilterNode | null => {
			// A spacecraft is no member of its rocket's page, whose members are stages.
			const facet = type === 'launch_vehicle' ? 'launchVehicle' : 'groups';
			const lv = groupLeaves(id, byType.get(type) ?? [], facet);
			return lv.length ? { id, label: groupTypeLabelPlural(type), leaves: lv } : null;
		};

		const familiesOf = new Map<string, GroupHit[]>();
		for (const g of groupCatalog) {
			for (const parent of g.parents ?? []) {
				const list = familiesOf.get(parent);
				if (list) list.push(g);
				else familiesOf.set(parent, [g]);
			}
		}
		const classLeaf = (id: string, value: string, label: string): FilterLeaf => ({
			id,
			kind: 'array',
			facet: 'type',
			values: [value],
			label,
			count: typeDist[value] ?? 0
		});
		const shownFamilies = (page: string) =>
			(familiesOf.get(page) ?? [])
				.filter((g) => (typeDist[g.slug] ?? 0) > 0 || selTypes.has(g.slug))
				.sort((a, b) => (typeDist[b.slug] ?? 0) - (typeDist[a.slug] ?? 0));
		// A class that holds several kinds of document, so a class page is what
		// selects it: All, any `extra` leaves, the families with families of their
		// own, then the others. A family with two parents shows under both.
		const classNode = (
			id: string,
			label: string,
			page: string,
			extra: FilterLeaf[] = []
		): FilterNode => {
			const drills: FilterNode[] = [];
			const families: FilterLeaf[] = [];
			for (const g of shownFamilies(page)) {
				const name = groupName(g, locale);
				if (shownFamilies(g.slug).length) drills.push(classNode(g.slug, name, g.slug));
				else families.push(classLeaf(`family-${g.slug}`, g.slug, name));
			}
			return {
				id,
				label,
				count: typeDist[page] ?? 0,
				leaves: [classLeaf(`${id}-all`, page, m.search_filter_all()), ...extra],
				sections: [{ id: 'rest', leaves: families }],
				children: drills
			};
		};

		// A type that the index splits by the class of its rows: All, then the
		// classes that count something.
		const typeNode = (type: string, classes: string[]): FilterNode => ({
			id: type,
			label: typeLabelPlural(type),
			count: typeDist[type] ?? 0,
			leaves: [
				classLeaf(`${type}-all`, type, m.search_filter_all()),
				...classes
					.filter((cls) => (typeDist[classSlug(cls)] ?? 0) > 0 || selTypes.has(classSlug(cls)))
					.map((cls) => classLeaf(`${type}-${classSlug(cls)}`, classSlug(cls), starClassLabel(cls)))
			]
		});

		const children: FilterNode[] = [];

		// Numeric range sliders: one drill node, applied across all kinds.
		children.push({
			id: 'ranges',
			label: m.search_facet_properties(),
			ranges: ['diameter', 'magnitude', 'inception', 'distance']
		});

		// Constellations: where in the sky, across every kind beyond the Solar System.
		{
			const conDist = dist('constellation');
			const selected = model.filters.constellation ?? [];
			const leaves = [...new Set([...Object.keys(conDist), ...selected])]
				.map((value) => ({
					value,
					label: constellationLabel(value),
					count: conDist[value] ?? 0
				}))
				.filter((l) => l.count > 0 || selected.includes(l.value))
				.sort((a, b) => a.label.localeCompare(b.label, locale))
				.map(
					(l): FilterLeaf => ({
						id: `con-${l.value}`,
						kind: 'array',
						facet: 'constellation',
						values: [l.value],
						label: l.label,
						count: l.count
					})
				);
			if (leaves.length)
				children.push({
					id: 'constellation',
					label: groupTypeLabelPlural('sky_constellation'),
					leaves
				});
		}

		// The kinds of object run from the largest to the smallest.
		children.push(
			typeNode('galaxy_group', GALAXY_GROUP_CLASSES),
			classNode('galaxy', typeLabelPlural('galaxy'), CAT_GALAXIES),
			classNode('nebula', categoryLabel(CAT_NEBULAE), CAT_NEBULAE),
			typeNode('star_cluster', CLUSTER_CLASSES),
			{
				id: 'system',
				label: m.search_facet_systems(),
				leaves: [CAT_STAR_SYSTEMS, CAT_PLANETARY_SYSTEMS, CAT_SATELLITE_SYSTEMS].map((page) =>
					classLeaf(`system-${page}`, page, categoryLabel(page))
				),
				ranges: ['stars', 'planets', 'moons']
			},
			classNode('star', typeLabelPlural('star'), CAT_STARS)
		);

		// Planets: the class pages, then how and how surely an exoplanet was found.
		{
			const node = classNode('planet', typeLabelPlural('planet'), CAT_PLANETS, [
				classLeaf('planet-dwarf', 'dwarf_planet', typeLabelPlural('dwarf_planet'))
			]);
			const valueLeaves = (
				facet: 'planetMethod' | 'planetStatus',
				label: (value: string) => string
			): FilterLeaf[] => {
				const counts = dist(facet);
				const selected = model.filters[facet] ?? [];
				return [...new Set([...Object.keys(counts), ...selected])]
					.map((value): [string, number] => [value, counts[value] ?? 0])
					.filter(([value, count]) => count > 0 || selected.includes(value))
					.sort((a, b) => b[1] - a[1])
					.map(([value, count]) => ({
						id: `${facet}-${value}`,
						kind: 'array',
						facet,
						values: [value],
						label: label(value),
						count
					}));
			};
			const methods = valueLeaves('planetMethod', discoveryMethodLabel);
			if (methods.length)
				node.children = [
					...(node.children ?? []),
					{ id: 'planet-method', label: m.discovery_method(), leaves: methods }
				];
			node.sections = [
				...(node.sections ?? []),
				{
					id: 'status',
					label: m.exoplanet_row_status(),
					leaves: valueLeaves('planetStatus', planetStatusLabel)
				}
			];
			children.push(node);
		}

		// Moons: All / satellite class, drilling by host body. The class split
		// comes from the index (the eight planets vs every minor planet), so it
		// holds even where the host body itself isn't in the catalog.
		{
			const cnt = sumType(['moon']);
			const hostDist = dist('moonHost');
			const classDist = dist('moonClass');
			const hosts = Object.keys(hostDist)
				.map((id) => ({ id, label: bodyName(id), count: hostDist[id] ?? 0 }))
				.filter((h) => h.count > 0 || (model.filters.moonHost ?? []).includes(h.id))
				.sort((a, b) => b.count - a.count)
				.slice(0, 80)
				.map(
					(h): FilterLeaf => ({
						id: `moon-host-${h.id}`,
						kind: 'array',
						facet: 'moonHost',
						values: [h.id],
						label: h.label,
						count: h.count
					})
				);
			const classes = (['planetary', 'minor_planet'] as const)
				.filter((c) => (classDist[c] ?? 0) > 0 || (model.filters.moonClass ?? []).includes(c))
				.map(
					(c): FilterLeaf => ({
						id: `moon-class-${c}`,
						kind: 'array',
						facet: 'moonClass',
						values: [c],
						label: MOON_CLASS_NAME[c](),
						count: classDist[c] ?? 0
					})
				);
			const namedCount = flagCount('named');
			children.push({
				id: 'moon',
				label: typeLabelPlural('moon'),
				count: cnt,
				leaves: [
					allLeaf('moon-all', ['moon'], cnt),
					...classes,
					// Most moons are still a provisional designation (S/2019 S 37).
					{
						id: 'moon-named',
						kind: 'bool',
						facet: 'named',
						label: m.search_prop_named(),
						count: namedCount
					}
				],
				children: hosts.length
					? [{ id: 'moon-hosts', label: m.search_facet_parent(), leaves: hosts }]
					: undefined
			});
		}

		// Asteroids: All / NEO / PHA + SBDB orbit class (asteroid subset).
		{
			const cnt = sumType(['asteroid']);
			const cls = groupLeaves(
				'ast-class',
				orbit.filter((g) => !cometClass(g))
			);
			const sub = cls.length
				? [{ id: 'ast-class', label: groupTypeLabelPlural('orbit_class'), leaves: cls }]
				: [];
			children.push({
				id: 'asteroid',
				label: typeLabelPlural('asteroid'),
				count: cnt,
				leaves: [allLeaf('ast-all', ['asteroid'], cnt), ...flagLeaves('ast')],
				children: sub
			});
		}

		// Comets: All / NEO / PHA + orbit class (comet subset) + fragments.
		{
			const cnt = sumType(['comet']);
			const cls = groupLeaves('com-class', orbit.filter(cometClass));
			const sub: FilterNode[] = [];
			if (cls.length)
				sub.push({
					id: 'com-class',
					label: groupTypeLabelPlural('orbit_class'),
					leaves: cls
				});
			const frag = groupTypeNode('com-frag', 'split_comet');
			if (frag) sub.push(frag);
			children.push({
				id: 'comet',
				label: typeLabelPlural('comet'),
				count: cnt,
				leaves: [allLeaf('com-all', ['comet'], cnt), ...flagLeaves('com')],
				children: sub
			});
		}

		// Spacecraft: All / Probes / Earth satellites / Debris + org/constellation/…
		// Probes & Earth satellites filter on category membership (groups =
		// cat-probes / cat-satellites); those counts populate once the export tags
		// objects with their category, until then the leaves read 0.
		{
			const cnt = sumType(['spacecraft']);
			const leaves: FilterLeaf[] = [allLeaf('sc-all', ['spacecraft'], cnt)];
			const cats = byType.get('category') ?? [];
			for (const [id, slug] of [
				['sc-probes', CAT_PROBES],
				['sc-sats', CAT_SATELLITES]
			] as const) {
				const g = cats.find((c) => c.slug === slug);
				if (g)
					leaves.push({
						id,
						kind: 'array',
						facet: 'groups',
						values: [slug],
						label: groupName(g, locale),
						count: groupDist[slug] ?? 0
					});
			}
			const debris = sumType(['debris']);
			if (debris > 0 || (model.filters.type ?? []).includes('debris'))
				leaves.push({
					id: 'sc-debris',
					kind: 'array',
					facet: 'type',
					values: ['debris'],
					label: m.type_earth_debris(),
					count: debris
				});
			const sub = SPACECRAFT_GROUP_TYPES.map((t) => groupTypeNode(`sc-${t}`, t)).filter(
				(n): n is FilterNode => n != null
			);
			children.push({
				id: 'spacecraft',
				label: typeLabelPlural('spacecraft'),
				count: cnt,
				leaves,
				children: sub
			});
		}

		// Surface features: All + the feature types directly (type is the only filter).
		{
			const cnt = kindDist['feature'] ?? 0;
			const fl = Object.keys(featDist)
				.map((code) => ({ code, label: featureTypeLabel(code), count: featDist[code] ?? 0 }))
				.filter((l) => l.count > 0 || (model.filters.featureType ?? []).includes(l.code))
				.sort((a, b) => b.count - a.count)
				.slice(0, 80)
				.map((l) => ({
					code: l.code,
					leaf: {
						id: `feat-${l.code}`,
						kind: 'array',
						facet: 'featureType',
						values: [l.code],
						label: l.label,
						count: l.count
					} satisfies FilterLeaf
				}));
			// Which body a feature sits on: its own drill, since a type spans
			// bodies (craters are everywhere) and a body spans types. Listed
			// first: "what's on Mars" is the more common way in.
			const bodies = Object.keys(featBodyDist)
				.map((id) => ({ id, label: bodyName(id), count: featBodyDist[id] ?? 0 }))
				.filter((b) => b.count > 0 || (model.filters.featureBody ?? []).includes(b.id))
				.sort((a, b) => b.count - a.count)
				.map(
					(b): FilterLeaf => ({
						id: `feat-body-${b.id}`,
						kind: 'array',
						facet: 'featureBody',
						values: [b.id],
						label: b.label,
						count: b.count
					})
				);
			// Types drill by landform family (8 rows) rather than 57 flat chips;
			// until the family bundle lands, fall back to the flat list.
			const leafBySlug = new Map(fl.map((leaf) => [featureTypeSlugByCode[leaf.code], leaf.leaf]));
			const familyNodes: FilterNode[] = [];
			for (const family of featureFamilies) {
				const leaves = family.types
					.flatMap((slug) => [
						leafBySlug.get(slug),
						...fl.filter((l) => PAGELESS_FEATURE_TYPES[l.code]?.after === slug).map((l) => l.leaf)
					])
					.filter((leaf) => leaf != null);
				if (!leaves.length) continue;
				familyNodes.push({
					id: `feat-fam-${family.key}`,
					label: FAMILY_NAME[family.key]?.() ?? family.key,
					count: leaves.reduce((n, leaf) => n + (leaf.count ?? 0), 0),
					leaves
				});
			}
			const subs: FilterNode[] = [];
			if (bodies.length)
				subs.push({ id: 'feat-bodies', label: m.search_facet_body(), leaves: bodies });
			subs.push(...familyNodes);
			children.push({
				id: 'feature',
				label: m.search_kind_feature(),
				count: cnt,
				children: subs.length ? subs : undefined,
				leaves: [
					{
						id: 'feat-all',
						kind: 'array',
						facet: 'kind',
						values: ['feature'],
						label: m.search_filter_all(),
						count: cnt
					},
					// No families yet (bundle still in flight): keep the flat list.
					...(familyNodes.length ? [] : fl.map((e) => e.leaf))
				]
			});
		}

		// Collections: All, then the types under the classes they browse from.
		{
			const cnt = kindDist['group'] ?? 0;
			const typeShown = (t: string) =>
				(gtypeDist[t] ?? 0) > 0 || (model.filters.groupType ?? []).includes(t);
			const typeLeaf = (t: string): FilterLeaf => ({
				id: `coll-${t}`,
				kind: 'array',
				facet: 'groupType',
				values: [t],
				label: collectionTypeLabel(t),
				count: gtypeDist[t] ?? 0
			});
			children.push({
				id: 'group',
				label: m.search_kind_group(),
				count: cnt,
				leaves: [
					{
						id: 'coll-all',
						kind: 'array',
						facet: 'kind',
						values: ['group'],
						label: m.search_filter_all(),
						count: cnt
					},
					...(typeShown('category') ? [typeLeaf('category')] : [])
				],
				sections: COLLECTION_SECTIONS.map((section) => ({
					id: section.category,
					label: categoryLabel(section.category),
					leaves: section.types.filter(typeShown).map(typeLeaf)
				}))
			});
		}

		return { id: 'root', label: '', children };
	});

	// Applied-range chip label, e.g. "Size: 10–100 km", "Date: ≥ 1990".
	function rangeTokenLabel(facet: RangeFacet, b: RangeBound, locale: string): string {
		const def = rangeDef(facet);
		const dim = messages[def.labelKey]?.() ?? facet;
		const unit =
			def.unit === 'km'
				? m.unit_symbol_kilometre()
				: def.unit === 'ly'
					? m.symbol_light_year()
					: '';
		// Years render ungrouped (no "1,990"); sizes and distances compact;
		// magnitudes as-is.
		const fmt = (v: number) =>
			def.unit === 'km' || def.unit === 'ly'
				? formatCompactNumber(v)
				: v.toLocaleString(locale, { useGrouping: def.unit !== 'year' });
		const val =
			b.min != null && b.max != null
				? `${fmt(b.min)}–${fmt(b.max)}`
				: b.min != null
					? `≥ ${fmt(b.min)}`
					: `≤ ${fmt(b.max as number)}`;
		// Isolate the value as an LTR run so the ≥/≤ sign and digits don't
		// bidi-mirror/reorder inside an RTL chip.
		return `${dim}: ${ltrIsolate(joinParts({ value: val, unit }))}`;
	}

	const tokens = $derived.by((): FilterToken[] => {
		const locale = getLocale();
		const out: FilterToken[] = [];
		for (const v of model.filters.kind ?? [])
			out.push({ key: 'kind', value: v, label: kindLabel(v) });
		for (const v of model.filters.type ?? []) {
			const g = groupBySlug.get(v);
			const cls = CLASS_BY_SLUG.get(v);
			const label = g ? groupName(g, locale) : cls ? starClassLabel(cls) : typeLabelPlural(v);
			out.push({ key: 'type', value: v, label });
		}
		for (const key of ['groups', 'launchVehicle'] as const)
			for (const slug of model.filters[key] ?? []) {
				const g = groupBySlug.get(slug);
				out.push({ key, value: slug, label: g ? groupName(g, locale) : slug });
			}
		for (const id of model.filters.moonHost ?? [])
			out.push({ key: 'moonHost', value: id, label: bodyName(id) });
		for (const c of model.filters.moonClass ?? [])
			out.push({
				key: 'moonClass',
				value: c,
				label: MOON_CLASS_NAME[c as keyof typeof MOON_CLASS_NAME]?.() ?? c
			});
		for (const code of model.filters.featureType ?? [])
			out.push({ key: 'featureType', value: code, label: featureTypeLabel(code) });
		for (const id of model.filters.featureBody ?? [])
			out.push({ key: 'featureBody', value: id, label: bodyName(id) });
		for (const t of model.filters.groupType ?? [])
			out.push({ key: 'groupType', value: t, label: collectionTypeLabel(t) });
		for (const v of model.filters.constellation ?? [])
			out.push({ key: 'constellation', value: v, label: constellationLabel(v) });
		for (const v of model.filters.planetMethod ?? [])
			out.push({ key: 'planetMethod', value: v, label: discoveryMethodLabel(v) });
		for (const v of model.filters.planetStatus ?? [])
			out.push({ key: 'planetStatus', value: v, label: planetStatusLabel(v) });
		for (const { facet } of RANGE_DEFS) {
			const b = model.filters.ranges?.[facet];
			if (hasBound(b))
				out.push({ key: 'ranges', value: facet, label: rangeTokenLabel(facet, b!, locale) });
		}
		if (model.filters.named) out.push({ key: 'named', label: m.search_prop_named() });
		if (model.filters.neo) out.push({ key: 'neo', label: m.search_prop_neo() });
		if (model.filters.pha) out.push({ key: 'pha', label: m.search_prop_pha() });
		return out;
	});

	function pick(hit: SearchHit) {
		onSelect(hit);
		// A dialog stays over its page until the page the pick opens replaces it.
		if (!onClose) {
			collapse();
			model.setQuery('');
		}
		inputEl?.blur();
		// Picking collapses the combobox and blurs the input (focus falls to
		// <body>); announce the choice so screen-reader users aren't left in
		// silence while the drawer opens.
		announce(m.search_selected_announce({ name: rowName(hit) }));
	}

	// Keyboard highlight, tracked by hit id (not index): a new search or a
	// virtualization window shift just drops the stale id instead of landing the
	// highlight on an unrelated row. Hover writes the same state.
	let highlightedId = $state<string | null>(null);
	const highlightedIndex = $derived(model.hits.findIndex((h) => h.id === highlightedId));
	const activeDescendant = $derived(
		expanded && highlightedIndex >= 0 ? optionDomId(highlightedId!) : undefined
	);

	function moveHighlight(delta: 1 | -1) {
		const hits = model.hits;
		if (hits.length === 0) return;
		const cur = highlightedIndex;
		const next =
			cur === -1
				? delta === 1
					? 0
					: hits.length - 1
				: Math.min(Math.max(cur + delta, 0), hits.length - 1);
		highlightedId = hits[next].id;
		if (next >= hits.length - 3) model.ensureNext();
		document.getElementById(optionDomId(highlightedId))?.scrollIntoView({ block: 'nearest' });
	}

	export function collapse() {
		filterOpen = false;
		// A dialog closes whole: collapsed first, its pill would show as it fades.
		if (onClose) onClose();
		else expanded = false;
	}

	// Opened from outside (the button beside an open sidebar): focusing the input
	// is what expands the panel, same as a click on the collapsed pill.
	export function open() {
		expanded = true;
		tick().then(() => inputEl?.focus());
	}

	// Close the filter popover on an outside click. focusout can't be used: a
	// drill that swaps its list (root → leaves) unmounts the just-clicked button,
	// dropping focus to <body> and reading as "left the cluster".
	let filterWrapEl: HTMLElement | undefined = $state();
	let filterTriggerEl: HTMLButtonElement | undefined = $state();
	$effect(() => {
		if (!filterOpen) return;
		const onDown = (e: MouseEvent) => {
			if (filterWrapEl && !filterWrapEl.contains(e.target as Node)) filterOpen = false;
		};
		const t = setTimeout(() => document.addEventListener('mousedown', onDown), 0);
		return () => {
			clearTimeout(t);
			document.removeEventListener('mousedown', onDown);
		};
	});

	function onInputKeyDown(e: KeyboardEvent) {
		if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
			e.preventDefault();
			moveHighlight(e.key === 'ArrowDown' ? 1 : -1);
		} else if (e.key === 'Enter') {
			// An input method confirms its text with Enter.
			if (e.isComposing || e.keyCode === 229) return;
			e.preventDefault();
			const hit = highlightedIndex >= 0 ? model.hits[highlightedIndex] : undefined;
			if (hit) pick(hit);
			else if (!searchSettled) pickTopWhenSettled = true;
			else if (model.hits[0]) pick(model.hits[0]);
		} else if (e.key === 'Escape') {
			model.setQuery('');
			collapse();
			inputEl?.blur();
		}
	}

	// Outside-click on the whole panel: collapse an empty/unfiltered panel, else
	// keep it (sticky once results show, close via minimize/Escape) and just
	// dismiss any open popover. mousedown (not focusout) so an internal list
	// swap that drops focus to <body> can't read as "left the panel".
	let wrapperEl: HTMLElement | undefined = $state();
	$effect(() => {
		if (!expanded) return;
		const onDown = (e: MouseEvent) => {
			if (wrapperEl && wrapperEl.contains(e.target as Node)) return;
			if (model.hasResults) filterOpen = false;
			else collapse();
		};
		const t = setTimeout(() => document.addEventListener('mousedown', onDown), 0);
		return () => {
			clearTimeout(t);
			document.removeEventListener('mousedown', onDown);
		};
	});

	const panelTall = $derived(expanded && model.hasResults);
</script>

{#if enabled}
	<div
		class="w-full {expanded
			? 'fixed inset-0 z-50 flex flex-col rounded-none border-0 bg-popover pt-[var(--safe-top)] pb-[var(--safe-bottom)] ps-[var(--safe-start)] pe-[var(--safe-end)] md:absolute md:inset-auto md:start-0 md:top-0 md:w-[var(--search-panel)] md:rounded-2xl md:border md:border-border md:shadow-xl md:p-0 ' +
				(panelTall ? 'md:h-[calc(100dvh-2rem)]' : 'md:max-h-[80vh]')
			: 'relative md:w-[240px]'}"
		role="search"
		bind:this={wrapperEl}
	>
		<div class={expanded ? `shrink-0 ${model.hasResults ? 'border-b border-border' : ''}` : ''}>
			<div
				class={expanded
					? 'flex h-[46px] items-center gap-2 px-3'
					: 'flex items-center gap-2 rounded-full border border-border bg-popover/90 px-3 py-2 shadow-lg backdrop-blur-md focus-within:ring-2 focus-within:ring-ring/40'}
			>
				{#if !trailing || expanded}
					<SearchIcon class="size-4 shrink-0 text-muted-foreground" />
				{/if}
				<input
					bind:this={inputEl}
					value={model.query}
					oninput={(e) => model.setQuery(e.currentTarget.value)}
					onfocus={() => {
						expanded = true;
						// Retry if the index was last seen unavailable.
						if (catalogTotal === null) loadCatalogCount();
					}}
					onkeydown={onInputKeyDown}
					type="text"
					enterkeyhint="go"
					role="combobox"
					aria-expanded={expanded && model.hasResults}
					aria-controls="search-results-listbox"
					aria-autocomplete="list"
					aria-activedescendant={activeDescendant}
					class="min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
					placeholder={m.search_placeholder()}
					aria-label={m.search_placeholder()}
					autocomplete="off"
					spellcheck="false"
				/>
				{#if model.query}
					<button
						type="button"
						class="rounded-full p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
						onclick={() => {
							model.setQuery('');
							inputEl?.focus();
						}}
						aria-label={m.search_clear_search()}
					>
						<XIcon class="size-4" />
					</button>
				{/if}
				{#if expanded}
					<button
						type="button"
						class="rounded-full p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
						onclick={collapse}
						aria-label={m.search_minimize()}
						title={m.search_minimize()}
					>
						<ChevronUpIcon class="size-4" />
					</button>
				{:else if trailing}
					{@render trailing()}
				{/if}
			</div>

			{#if expanded}
				<!-- count · sort · filter kept directly under the fixed-height input
				     (token chips moved below) so the Filter popover opens at a constant
				     height no matter how many token rows pile up -->
				<div class="flex items-center gap-2 px-3 pt-2 pb-2">
					<span class="min-w-0 flex-1 truncate text-xs tabular-nums text-muted-foreground">
						{#if model.loading && model.hits.length === 0}
							<!-- searching: stand in for the count while the new query's first page loads -->
							<span class="inline-flex items-center gap-1.5 align-middle">
								<Skeleton class="h-3 w-10 rounded" />
								<Skeleton class="h-3 w-16 rounded opacity-70" />
							</span>
						{:else if model.error}
							<!-- The results panel says it; a "0" here would read as no match. -->
						{:else if model.hasResults}
							<span class="font-medium text-foreground"
								>{formatCappedCount(model.total, MAX_TOTAL_HITS)}</span
							>
							{m.search_results_label()}
						{:else if catalogTotal === null}
							{m.search_catalog_unavailable()}
						{:else if catalogTotal !== undefined}
							{m.search_catalog_count({ count: catalogTotal.toLocaleString(getLocale()) })}
						{/if}
					</span>
					{#if model.hasResults}
						<SortMenu {model} />
					{/if}
					<div class="relative shrink-0" bind:this={filterWrapEl}>
						<button
							type="button"
							bind:this={filterTriggerEl}
							aria-haspopup="dialog"
							aria-expanded={filterOpen}
							class="inline-flex h-[30px] items-center gap-1.5 rounded-lg border px-2.5 text-xs whitespace-nowrap text-foreground transition-colors hover:bg-accent {model.activeCount ||
							filterOpen
								? 'border-foreground bg-accent'
								: 'border-border'}"
							onclick={() => {
								filterOpenTo = undefined;
								filterOpen = !filterOpen;
							}}
						>
							<SlidersIcon class="size-3.5" />
							{m.search_filter()}
							{#if model.activeCount > 0}
								<span
									class="grid h-[17px] min-w-[17px] place-items-center rounded-full bg-foreground px-1 text-2xs tabular-nums text-background"
									>{model.activeCount}</span
								>
							{/if}
						</button>
						{#if filterOpen}
							<FilterDrill
								{model}
								root={tree}
								openTo={filterOpenTo}
								onClose={() => {
									filterOpen = false;
									filterTriggerEl?.focus();
								}}
							/>
						{/if}
					</div>
				</div>
			{/if}

			<SearchProof shown={expanded} class="px-3 pb-3" />

			{#if expanded}
				{#if tokens.length > 0}
					<div class="flex flex-wrap gap-1.5 px-3 pb-2.5">
						{#each tokens as t (t.key + (t.value ?? ''))}
							<span
								class="inline-flex h-[26px] items-center gap-1 rounded-full border border-primary/30 bg-primary/10 pe-1.5 ps-0.5 text-xs whitespace-nowrap text-foreground"
							>
								<button
									type="button"
									class="rounded-full px-2 py-0.5 transition-colors hover:bg-primary/15"
									title={m.search_filter()}
									onclick={() => editToken(t)}
								>
									{capitalize(t.label)}
								</button>
								<button
									type="button"
									class="grid size-[17px] place-items-center rounded-full bg-foreground/10 hover:bg-foreground/20"
									aria-label={m.search_remove_filter({ label: capitalize(t.label) })}
									onclick={() => model.removeToken(t)}
								>
									<XIcon class="size-2.5" />
								</button>
							</span>
						{/each}
						<button
							type="button"
							class="h-[26px] px-2 text-xs text-muted-foreground hover:text-foreground"
							onclick={() => model.clearFilters()}>{m.search_clear_all()}</button
						>
					</div>
				{/if}
			{/if}
		</div>

		{#if expanded && model.hasResults}
			<SearchResults
				{model}
				name={rowName}
				secondary={rowSecondary}
				onselect={pick}
				{highlightedId}
				onhighlight={(id) => (highlightedId = id)}
			/>
		{/if}
	</div>
{/if}
