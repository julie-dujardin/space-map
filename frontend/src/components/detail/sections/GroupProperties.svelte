<script lang="ts">
	import { getContext, untrack } from 'svelte';
	import Link from './kit/Link.svelte';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import type { GlobalGroupData, LocalizedGroupData } from '#lib/fetch/groups/details.ts';
	import type { EntityRef } from '#lib/fetch/objects/object-data.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusObject } from '#lib/state/focusable.ts';
	import { formatIsoDate, yearLabel } from '#lib/format/date.ts';
	import { formatNumber, formatUnit } from '#lib/format/quantities.ts';
	import { focusClick, focusHref, groupClick, groupHref } from '#lib/state/focus-link.ts';
	import { fetchEarthMembership } from '#lib/fetch/groups/membership.ts';
	import { featureTypeDescription } from '#lib/format/feature-type.ts';
	import { namingOriginLabel } from '#lib/format/naming-origin.ts';
	import {
		CAT_DEBRIS,
		CAT_ROCKETS,
		CAT_SPACECRAFT,
		featureTypeCode
	} from '#lib/fetch/groups/registry.ts';
	import { SAT_ORBIT_ZONES, CLASS_SLUG_PREFIX, orbitClassLabel } from '#lib/charts/orbit-zones.ts';
	import SeeAllLink from '../members/SeeAllLink.svelte';
	import Section from './kit/Section.svelte';
	import Row from './kit/Row.svelte';
	import EntityLinks from './kit/EntityLinks.svelte';
	import YearHistogramChart from '../charts/YearHistogramChart.svelte';
	import GroupOrbitMap from '../charts/GroupOrbitMap.svelte';
	import ChildGroups from './ChildGroups.svelte';
	import CountPerBodyChart from '../charts/CountPerBodyChart.svelte';
	import PagedBarList from '../charts/PagedBarList.svelte';
	import ValueCharts from './ValueCharts.svelte';

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');

	interface Props {
		global: GlobalGroupData | null;
		localized: LocalizedGroupData | null;
	}

	let { global, localized }: Props = $props();

	let inception = $derived(global?.inception);
	let dissolved = $derived(global?.dissolved);
	let launchHistogram = $derived(global?.launch_histogram);
	// Launch-vehicle variant breakdown (most-launched first), with GCAT specs.
	let variants = $derived(global?.variants ?? []);
	// GCAT variant name → Wikipedia ref, for variants matched to a Wikidata entity.
	let variantRefs = $derived(localized?.variant_refs ?? {});
	// Top individual reusable vehicles (Shuttle orbiters / Falcon cores) by flights.
	let reusableVehicles = $derived(global?.reusable_vehicles ?? []);
	let reusableRefs = $derived(localized?.reusable_vehicle_refs ?? {});
	// Every pad in the range, busiest first. The GCAT places are merged away:
	// which of a range's sites a pad belongs to is an accident of how the
	// catalogue carves the ground up, not something the reader came for.
	// Summed by code because Plesetsk lists four pads under two of its phases.
	let pads = $derived.by(() => {
		const merged = new Map<string, { name: string; n: number; label: string }>();
		for (const site of global?.gcat_sites ?? []) {
			for (const pad of site.pads ?? []) {
				const seen = merged.get(pad.code);
				if (seen) seen.n += pad.launches;
				else
					merged.set(pad.code, {
						name: pad.code,
						n: pad.launches,
						label: pad.label ?? pad.name
					});
			}
		}
		return [...merged.values()].sort((a, b) => b.n - a.n || a.name.localeCompare(b.name));
	});
	// GCAT pad code → Wikipedia ref; most pads have no article.
	let padRefs = $derived(localized?.pad_refs ?? {});
	let discoveryHistogram = $derived(global?.discovery_histogram);
	let listedDiscoveries = $derived(
		(global?.listed_discoveries ?? []).map((d) => ({
			...d,
			name: localized?.body_names?.[d.id] ?? d.name
		}))
	);
	// IAU name approvals per year — a ft- page's own, or every type on the
	// Surface Features meta page.
	let approvalHistogram = $derived(global?.approval_histogram);
	// Meta page: which cultures the IAU drew names from (its `ethnicity` field).
	// Rows arrive as the gazetteer's own English strings, localized here.
	let namingOrigins = $derived.by(() => {
		void getLocale();
		return (global?.naming_origins ?? []).map((o) => ({
			...o,
			name: namingOriginLabel(o.name)
		}));
	});
	let operators = $derived(localized?.operators ?? []);
	let manufacturers = $derived(localized?.manufacturers ?? []);
	let countries = $derived(localized?.country_of_origin ?? []);
	let launchSites = $derived(localized?.launch_sites ?? []);
	let constellations = $derived(localized?.constellations ?? []);
	// Debris comes from breakups and spent rockets as well as from fleets.
	let debrisSources = $derived(global?.slug === CAT_DEBRIS || global?.slug === CAT_SPACECRAFT);
	let isRockets = $derived(global?.slug === CAT_ROCKETS);
	// The buses this group's members fly, and the rockets that launched them. The
	// Rockets page ranks its own in a chart.
	let craftChildGroups = $derived(
		(isRockets ? [] : (localized?.child_groups ?? [])).filter(
			(c) => c.role === 'bus' || c.role === 'launch_vehicle'
		)
	);

	let rocketCharts = $derived([
		{
			title: m.group_most_launched(),
			unit: m.group_variants_launches(),
			entries: localized?.child_groups ?? []
		},
		{
			title: m.group_leo_payload(),
			unit: formatUnit('kilogram'),
			entries: localized?.leo_capacities ?? []
		},
		{
			title: m.group_launches_by_country(),
			unit: m.group_variants_launches(),
			entries: localized?.launch_countries ?? []
		}
	]);

	// Hide the top-launch-sites and orbit-class breakdowns when constellations
	// are shown — each constellation already surfaces its own, so they're redundant.
	let showLaunchSites = $derived(launchSites.length > 0 && constellations.length === 0);

	// Orbit-class breakdown for the focused group: intersect the cached
	// membership map against each class-* slug, drop zones with ≤10 % share.
	let isEarthSatGroup = $derived(global?.applies_to === 'earth_sat');
	let isOrbitClassGroup = $derived(global?.type === 'earth_orbit_class');
	const ORBIT_CLASS_MIN_SHARE = 0.1;
	let orbitClassRefs = $state<EntityRef[]>([]);
	/** The row is an extra: without the membership file there is none. */
	const NO_MEMBERSHIP = () => {};
	$effect(() => {
		if (!global || !isEarthSatGroup || isOrbitClassGroup) {
			orbitClassRefs = [];
			return;
		}
		const slug = global.slug;
		fetchEarthMembership().then((mem) => {
			const focused = new Set(mem[slug] ?? []);
			if (focused.size === 0) {
				orbitClassRefs = [];
				return;
			}
			const minCount = focused.size * ORBIT_CLASS_MIN_SHARE;
			const hits: { name: string; n: number; slug: string }[] = [];
			for (const className of Object.keys(SAT_ORBIT_ZONES)) {
				const members = mem[`${CLASS_SLUG_PREFIX}${className}`];
				if (!members) continue;
				let n = 0;
				for (const id of members) if (focused.has(id)) n++;
				if (n > minCount) {
					hits.push({
						name: orbitClassLabel(className),
						n,
						slug: `${CLASS_SLUG_PREFIX}${className}`
					});
				}
			}
			hits.sort((a, b) => b.n - a.n);
			orbitClassRefs = hits.map((h) => ({
				name: h.name,
				primary_type: 'group',
				primary_id: h.slug
			}));
		}, NO_MEMBERSHIP);
	});

	let hasMission = $derived(
		!!inception ||
			!!dissolved ||
			operators.length > 0 ||
			manufacturers.length > 0 ||
			countries.length > 0
	);

	let groupType = $derived(global?.type);
	let sectionTitle = $derived(
		groupType === 'constellation' ? m.group_section_programme() : m.group_section_about()
	);
	let inceptionLabel = $derived(
		groupType === 'launch_site'
			? m.group_label_opened()
			: groupType === 'constellation'
				? m.group_label_started()
				: m.group_label_founded()
	);
	let dissolvedLabel = $derived(
		groupType === 'launch_site'
			? m.group_label_closed()
			: groupType === 'constellation'
				? m.group_label_retired()
				: m.group_label_dissolved()
	);
	let countryLabel = $derived(
		groupType === 'launch_site' ? m.group_label_country() : m.group_label_country_of_origin()
	);

	// Suppressed when Wikidata's description says the same thing: both come from
	// the type's Wikidata entity for most codes.
	let featureTypeDefinition = $derived(
		global?.source === 'iau' ? featureTypeDescription(global.slug) : undefined
	);
	let showDefinition = $derived(
		!!featureTypeDefinition &&
			normalize(featureTypeDefinition) !== normalize(localized?.description)
	);

	function normalize(s: string | undefined): string {
		return (s ?? '').trim().toLowerCase().replace(/\.$/, '');
	}

	let featureBodies = $derived(global?.feature_bodies ?? []);

	// On an ft- page the per-body rows should land on that body's features *of
	// this type*, so the row's count matches the list it opens.
	let rowFeatureType = $state<string | undefined>(undefined);
	$effect(() => {
		const slug = global?.type === 'feature_type' ? global.slug : undefined;
		if (!slug) {
			rowFeatureType = undefined;
			return;
		}
		let live = true;
		untrack(() => featureTypeCode(slug)).then((code) => {
			if (live) rowFeatureType = code;
		});
		return () => {
			live = false;
		};
	});
</script>

<GroupOrbitMap {global} />

{#if showDefinition}
	<div class="flex flex-col gap-1">
		<h3 class="text-sm font-medium">{m.group_iau_definition()}</h3>
		<div class="border-border/60 border-t"></div>
		<p class="text-muted-foreground pt-1 text-sm">{featureTypeDefinition}</p>
	</div>
{/if}

{#if featureBodies.length > 0}
	<CountPerBodyChart
		entries={featureBodies}
		title={m.group_features_per_body()}
		names={localized?.body_names}
		tab="features"
		featureType={rowFeatureType}
	/>
{/if}

{#if launchHistogram}
	<div class="flex flex-col gap-1">
		<h3 class="text-sm font-medium">{m.group_launch_activity()}</h3>
		<div class="border-border/60 border-t"></div>
		<div class="pt-1">
			<YearHistogramChart
				histogram={launchHistogram}
				failures={global?.failure_histogram}
				kind="launch"
			/>
		</div>
	</div>
{/if}

{#snippet wikipediaLabel(name: string, ref: EntityRef | undefined)}
	{#if ref?.wikipedia}
		<Link href={ref.wikipedia} external class="align-bottom">{name}</Link>
	{:else}
		{name}
	{/if}
{/snippet}

<PagedBarList entries={pads} title={m.group_pads()} unit={m.group_variants_launches()}>
	{#snippet label(p)}
		<!-- The code keeps its width; the site's name gives up its own end. -->
		<span class="flex min-w-0 items-baseline gap-1" title={p.label}>
			<span class="shrink-0">{@render wikipediaLabel(p.name, padRefs[p.name])}</span>
			<span class="text-muted-foreground text-xs">·</span>
			<span dir="auto" class="text-muted-foreground truncate text-xs">{p.label}</span>
		</span>
	{/snippet}
</PagedBarList>

<PagedBarList entries={variants} title={m.group_variants()} unit={m.group_variants_launches()}>
	{#snippet label(v)}
		<span class="min-w-0 truncate">
			{@render wikipediaLabel(v.name, variantRefs[v.name])}
			{#if v.leo_capacity_kg}
				<span class="text-muted-foreground text-xs"
					>· {m.group_variant_payload_leo({ kg: formatNumber(v.leo_capacity_kg) })}</span
				>
			{/if}
		</span>
	{/snippet}
</PagedBarList>

<PagedBarList
	entries={reusableVehicles}
	title={m.group_reusable_vehicles()}
	unit={m.group_reusable_flights()}
>
	{#snippet label(v)}
		<span dir="auto" class="min-w-0 truncate">
			{@render wikipediaLabel(v.name, reusableRefs[v.name])}
		</span>
	{/snippet}
</PagedBarList>

{#if namingOrigins.length > 0}
	<CountPerBodyChart entries={namingOrigins} title={m.group_naming_origins()} />
{/if}

{#if approvalHistogram}
	<div class="flex flex-col gap-1">
		<h3 class="text-sm font-medium">{m.group_naming_activity()}</h3>
		<div class="border-border/60 border-t"></div>
		<div class="pt-1">
			<YearHistogramChart histogram={approvalHistogram} kind="naming" />
		</div>
	</div>
{/if}

{#if global?.value_charts}
	<ValueCharts
		charts={global.value_charts}
		memberCount={global.member_count}
		refs={localized?.value_chart_refs}
	/>
{/if}

{#if discoveryHistogram || listedDiscoveries.length > 0}
	<div class="flex flex-col gap-1">
		<h3 class="text-sm font-medium">{m.group_discovery_activity()}</h3>
		<div class="border-border/60 border-t"></div>
		{#if discoveryHistogram}
			<div class="pt-1">
				<YearHistogramChart histogram={discoveryHistogram} kind="discovery" />
			</div>
		{/if}
		{#if listedDiscoveries.length > 0}
			<dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 pt-1 text-sm">
				{#each listedDiscoveries as d (d.id)}
					<dt>
						<Link
							href={focusHref(appState, d.id, d.name)}
							onclick={focusClick(focusObject, d.id, d.name)}>{d.name}</Link
						>
					</dt>
					<dd class="text-muted-foreground text-end tabular-nums">{yearLabel(d.year)}</dd>
				{/each}
			</dl>
		{/if}
	</div>
{/if}

{#if hasMission}
	<Section title={sectionTitle}>
		{#if inception}
			<Row label={inceptionLabel} value={formatIsoDate(inception)} />
		{/if}
		{#if dissolved}
			<Row label={dissolvedLabel} value={formatIsoDate(dissolved)} />
		{/if}
		{#if operators.length > 0}
			<Row label={m.group_label_operators({ count: operators.length })}>
				<EntityLinks entities={operators} />
			</Row>
		{/if}
		{#if manufacturers.length > 0}
			<Row label={m.group_label_manufacturers({ count: manufacturers.length })}>
				<EntityLinks entities={manufacturers} />
			</Row>
		{/if}
		{#if countries.length > 0}
			<Row label={countryLabel}>
				<EntityLinks entities={countries} />
			</Row>
		{/if}
	</Section>
{/if}

{#if craftChildGroups.length}
	<ChildGroups
		childGroups={craftChildGroups}
		seeAll={global?.slug === CAT_SPACECRAFT ? CAT_ROCKETS : undefined}
	/>
{/if}

{#if orbitClassRefs.length > 0 && constellations.length === 0}
	<div class="flex flex-col gap-1">
		<h3 class="text-sm font-medium">{m.group_orbit_classes()}</h3>
		<div class="border-border/60 border-t"></div>
		<div class="pt-1">
			<EntityLinks entities={orbitClassRefs} />
		</div>
	</div>
{/if}

<!-- Launch sites and constellations link the same way: to the group page when
     the row is one of ours, else out to Wikipedia. -->
{#snippet groupOrWikipediaLabel(e: {
	name: string;
	primary_type?: string;
	primary_id?: string;
	wikipedia?: string;
})}
	{#if appState && e.primary_type === 'group' && e.primary_id}
		{@const slug = e.primary_id}
		{@const name = e.name}
		<Link
			href={groupHref(appState, slug, name)}
			onclick={groupClick(appState, slug, name)}
			class="inline-flex min-w-0 items-center gap-1 truncate"
			><span dir="auto" class="truncate">{e.name}</span></Link
		>
	{:else if e.wikipedia}
		<Link href={e.wikipedia} external icon={false} dir="auto" class="truncate">{e.name}</Link>
	{:else}
		<span dir="auto" class="truncate">{e.name}</span>
	{/if}
{/snippet}

{#if isRockets}
	{#each rocketCharts as chart (chart.title)}
		<PagedBarList entries={chart.entries} title={chart.title} unit={chart.unit}>
			{#snippet label(e)}
				{@render groupOrWikipediaLabel(e)}
			{/snippet}
		</PagedBarList>
	{/each}
{/if}

{#if showLaunchSites}
	<PagedBarList
		entries={launchSites}
		title={m.group_top_launch_sites()}
		unit={isRockets ? m.group_variants_launches() : m.satellites_label()}
	>
		{#snippet label(site)}
			{@render groupOrWikipediaLabel(site)}
		{/snippet}
	</PagedBarList>
{/if}

<PagedBarList
	entries={constellations}
	title={global?.slug === CAT_SPACECRAFT
		? m.group_top_debris_sources()
		: debrisSources
			? m.group_top_sources()
			: m.group_top_constellations()}
	unit={debrisSources ? undefined : m.satellites_label()}
>
	{#snippet label(c)}
		{@render groupOrWikipediaLabel(c)}
	{/snippet}
	{#snippet action()}
		{#if global?.slug === CAT_SPACECRAFT}
			<SeeAllLink slug={CAT_DEBRIS} heading={m.group_top_debris_sources()} />
		{/if}
	{/snippet}
</PagedBarList>
