<!--
  The credit list itself: one section per kind of source, in a few groups. The page around it
  draws before this does, so it takes the payload already resolved.
-->
<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import { archiveLabel, archiveRole } from '#lib/credits/archive-labels.ts';
	import { TAXONOMY_SOURCES } from '#lib/credits/taxonomy-sources.ts';
	import { GITHUB_REPO_URL, THIRD_PARTY_NOTICES_URL } from '#lib/constants.ts';
	import {
		REFERENCE_SECTIONS,
		type BodyCredit,
		type Credits,
		type ObserverRef,
		type Reference,
		type ReferenceSection
	} from '#lib/credits/credits-payload.ts';
	import { censusCredits, referenceRows } from '#lib/credits/star-sources.ts';
	import { observerHref, observersBySource } from '#lib/credits/observers.ts';
	import { objectCount } from '#lib/about/object-sources.ts';
	import type { ObjectKind } from '#lib/about/data-payload.ts';
	import { creditSources, creditWorks, type CreditSource } from '#lib/credits/credit-works.ts';
	import { IMAGERY_LAYERS, rowQualifier, type ImageryLayer } from '#lib/credits/imagery-layers.ts';
	import CreditLine from '../attribution/CreditLine.svelte';
	import { patchCredits, structureCredits, tileCredit } from '#lib/credits/tile-credit.ts';
	import PageContents, { type ContentsEntry } from '../nav/PageContents.svelte';
	import {
		isGalaxyCredit,
		isStarCredit,
		type ExtrasolarCredit
	} from '#lib/fetch/extrasolar/files.ts';
	import { getLocale } from '#lib/host.ts';

	interface Props {
		credits: Credits;
		/** The catalogues of the extrasolar export, from its own metadata. */
		stars?: readonly ExtrasolarCredit[];
		/** The objects of `/about/data`, for the count of each source. */
		objects?: readonly ObjectKind[];
	}

	let { credits, stars = [], objects = [] }: Props = $props();

	// The census keys of each catalogue, by its source page.
	const catalogueKeys = $derived.by(() => {
		const out = new Map<string, string[]>();
		for (const key of new Set(objects.flatMap((kind) => kind.sources.map(({ key }) => key))))
			for (const { source } of censusCredits(key, stars))
				out.set(source, [...(out.get(source) ?? []), key]);
		return out;
	});

	// Merged imagery: one section per system, one row per body+layer. A layer
	// qualifier only appears when a body contributes more than one.
	interface ImageryRow {
		key: string;
		name: string;
		qualifier?: string;
		sources: CreditSource[];
		license?: string;
		attribution?: string;
		observers?: ObserverRef[];
	}

	interface ImagerySystem {
		id: string | null;
		name: string | null;
		rows: ImageryRow[];
	}

	const collator = new Intl.Collator();

	/** An entry by its name in the reader's language. */
	function named<N extends string | null>(id: string | null, name: N): string | N {
		return (id && credits.names?.[getLocale()]?.[id]) || name;
	}

	/** A map's own credit, then those of its tile pyramid and of the pyramid's
	 *  patches and of what stands on them, where they hold other works. */
	function withTileCredits(credit: BodyCredit): BodyCredit[] {
		const tiles = tileCredit(credit);
		const works = [...(tiles ? [tiles] : []), ...patchCredits(credit), ...structureCredits(credit)];
		const { body_id, name, layer } = credit;
		return [credit, ...works.map((work) => ({ body_id, name, layer, ...work }))];
	}

	const imagerySystems = $derived.by<ImagerySystem[]>(() => {
		const out: ImagerySystem[] = [];
		for (const group of credits.systems) {
			// Keyed by the export's array names; IMAGERY_LAYERS fixes the row order.
			const lists: Record<ImageryLayer, BodyCredit[] | undefined> = {
				surface: [
					...(group.textures ?? []).flatMap(withTileCredits),
					...(group.alternates ?? []),
					...(group.layers ?? []).flatMap(withTileCredits)
				],
				clouds: group.clouds,
				night: group.night,
				glow: group.glow,
				specular: group.specular,
				topography: group.displacement?.flatMap(withTileCredits),
				rings: group.rings
			};
			const byBody = new Map<string, Array<{ layer: ImageryLayer; credit: BodyCredit }>>();
			for (const layer of IMAGERY_LAYERS)
				for (const credit of lists[layer] ?? [])
					byBody.set(credit.body_id, [...(byBody.get(credit.body_id) ?? []), { layer, credit }]);

			if (byBody.size === 0) continue;
			const rows: ImageryRow[] = [];
			const bodies = [...byBody.values()].sort((a, b) =>
				collator.compare(
					named(a[0].credit.body_id, a[0].credit.name),
					named(b[0].credit.body_id, b[0].credit.name)
				)
			);
			for (const items of bodies) {
				const multi = items.length > 1;
				for (const [i, { layer, credit }] of items.entries()) {
					rows.push({
						// Body + layer isn't unique: one body can credit several sources
						// for the same layer (e.g. Saturn's ring bundles).
						key: `${credit.body_id}-${layer}-${i}`,
						name: named(credit.body_id, credit.name),
						qualifier: rowQualifier(
							multi ? layer : undefined,
							credit.artist_impression,
							credit.layer
						),
						sources: creditSources(creditWorks(credit)),
						license: credit.license,
						attribution: credit.attribution,
						observers: credit.observers
					});
				}
			}
			out.push({ id: group.id, name: named(group.id, group.name), rows });
		}
		return out;
	});

	const catalogueObservers = $derived(observersBySource(credits));

	// The galaxy catalogues have their own section, as in the scene's credits.
	const catalogues = $derived(stars.filter((credit) => credit.kind === 'catalogue'));
	const starCatalogues = $derived(catalogues.filter(isStarCredit));
	const galaxyCatalogues = $derived(catalogues.filter(isGalaxyCredit));

	function sectionRows(section: ReferenceSection): Reference[] {
		return referenceRows(credits, section, stars);
	}

	const references = $derived(
		REFERENCE_SECTIONS.filter((section) => sectionRows(section.key).length > 0)
	);

	const hasModels = $derived(!!credits.models?.length || !!credits.model_contributors?.length);
	const hasImagery = $derived(imagerySystems.length > 0 || !!credits.skybox);

	// Only what draws: an entry for an absent section would link nowhere.
	const contents = $derived<ContentsEntry[]>([
		{ id: 'source', label: m.attribution_section_source() },
		{
			id: 'catalogues',
			label: m.credits_group_catalogues(),
			children: [
				{ id: 'orbits', label: m.attribution_section_orbits() },
				{ id: 'rotation', label: m.attribution_section_rotation() },
				{ id: 'metadata', label: m.attribution_section_metadata() },
				...(starCatalogues.length ? [{ id: 'stars', label: m.attribution_section_stars() }] : []),
				...(galaxyCatalogues.length
					? [{ id: 'galaxies', label: m.attribution_section_galaxies() }]
					: [])
			]
		},
		{
			id: 'media',
			label: m.credits_group_media(),
			children: [
				{ id: 'images', label: m.attribution_section_images() },
				...(hasModels ? [{ id: 'models', label: m.attribution_section_models() }] : []),
				...(hasImagery ? [{ id: 'imagery', label: m.attribution_section_imagery_all() }] : [])
			]
		},
		...(references.length
			? [
					{
						id: 'references',
						label: m.credits_group_references(),
						children: references.map((section) => ({ id: section.key, label: section.label() }))
					}
				]
			: [])
	]);
</script>

{#snippet groupHeader(id: string, label: string)}
	<h2 {id} class="text-base font-semibold text-foreground mt-10 mb-1 scroll-mt-10">
		{label}
	</h2>
{/snippet}

{#snippet sectionHeader(id: string, label: string)}
	<h3
		{id}
		class="text-xs font-semibold uppercase tracking-wider text-muted-foreground mt-6 mb-2 scroll-mt-10"
	>
		{label}
	</h3>
{/snippet}

{#snippet systemHeader(label: string)}
	<h4 class="text-xs font-semibold text-foreground mt-3 mb-1">{label}</h4>
{/snippet}

{#snippet catalogueSection(id: string, label: string, list: readonly ExtrasolarCredit[])}
	{#if list.length > 0}
		<section>
			{@render sectionHeader(id, label)}
			<ul class="space-y-1">
				{#each list as credit (credit.source)}
					<li>
						{@render link(credit.source, credit.name, credit.organisation)}
						{#if credit.license}<span class="text-muted-foreground"> · {credit.license}</span>{/if}
						{@render counted(catalogueKeys.get(credit.source))}
						{#if credit.citation}
							<div class="text-xs text-muted-foreground mt-0.5">{credit.citation}</div>
						{/if}
						{#if credit.attribution}
							<div class="text-xs text-muted-foreground mt-0.5">{credit.attribution}</div>
						{/if}
						{@render observed(catalogueObservers.get(credit.source))}
					</li>
				{/each}
			</ul>
		</section>
	{/if}
{/snippet}

{#snippet observed(observers: readonly ObserverRef[] | undefined)}
	{#if observers?.length}
		<div class="text-xs text-muted-foreground mt-0.5">
			{observers.every((observer) => observer.partial)
				? m.credits_with_observations_by()
				: m.credits_observed_by()}
			{#each observers as observer, i (observer.primary_id)}
				{@const name = named(observer.primary_id, observer.name)}
				{i ? ', ' : ''}<a
					href={observerHref(observer, name)}
					class="hover:text-foreground underline underline-offset-2"><bdi>{name}</bdi></a
				>{#if observer.instrument}&nbsp;({observer.instrument}){/if}
			{/each}
		</div>
	{/if}
{/snippet}

{#snippet counted(keys: readonly string[] | undefined)}
	{@const n = keys ? objectCount(objects, keys) : null}
	{#if n !== null}<span class="text-muted-foreground tabular-nums">
			· {m.credits_object_count({ count: n.toLocaleString(getLocale()) })}</span
		>{/if}
{/snippet}

{#snippet modelCount(n: number | undefined)}
	{#if n !== undefined}<span class="text-muted-foreground tabular-nums">
			· {m.about_data_models_count({ count: n.toLocaleString(getLocale()) })}</span
		>{/if}
{/snippet}

{#snippet link(href: string, label: string, sub?: string)}
	<a
		{href}
		target="_blank"
		rel="noopener noreferrer"
		class="text-foreground hover:underline underline-offset-2"
	>
		{label}{#if sub}<span class="text-muted-foreground">&nbsp;— {sub}</span>{/if}
	</a>
{/snippet}

<div class="relative text-sm leading-relaxed">
	<PageContents entries={contents} />

	<section>
		{@render groupHeader('source', m.attribution_section_source())}
		<ul class="mt-2 space-y-1">
			<li>{@render link(GITHUB_REPO_URL, m.credits_source_code())}</li>
			<li>{@render link(THIRD_PARTY_NOTICES_URL, m.credits_third_party_licences())}</li>
		</ul>
	</section>

	<section>
		{@render groupHeader('catalogues', m.credits_group_catalogues())}
		<section>
			{@render sectionHeader('orbits', m.attribution_section_orbits())}
			<ul class="space-y-1">
				{#each credits.ephemeris_archives as archive (archive.id)}
					<li>
						{@render link(
							archive.source,
							archiveLabel(archive.id) ?? archive.organisation,
							archiveRole(archive.id) ?? undefined
						)}
						{@render counted([`orbit:${archive.id}`])}
					</li>
				{/each}
			</ul>
		</section>

		<section>
			{@render sectionHeader('rotation', m.attribution_section_rotation())}
			<ul class="space-y-1">
				<li>
					{@render link('https://naif.jpl.nasa.gov/naif/', m.source_spice_pck_name())}
					{@render counted(['pck'])}
				</li>
				<li>
					{@render link('https://www.iau.org/WG100/WG100/Home.aspx', m.source_iau_wgccre_name())}
					{@render counted(['pck'])}
				</li>
			</ul>
		</section>

		<section>
			{@render sectionHeader('metadata', m.attribution_section_metadata())}
			<ul class="space-y-1">
				<li>
					{@render link(
						'https://www.wikidata.org/',
						m.source_wikidata_name(),
						m.source_wikidata_role()
					)}
					{@render counted(['wikidata'])}
				</li>
				<li>
					{@render link(
						'https://www.wikipedia.org/',
						m.source_wikipedia_name(),
						m.source_wikipedia_role()
					)}
					{@render counted(['wikipedia'])}
				</li>
				<li>
					{@render link(
						'https://planetarynames.wr.usgs.gov/',
						m.source_iau_naming_name(),
						m.source_iau_naming_role()
					)}
					{@render counted(['iau-naming'])}
				</li>
				<li>
					{@render link(
						'https://www.minorplanetcenter.net/',
						m.source_mpc_name(),
						m.source_mpc_role()
					)}
					{@render counted(['mpc', 'mpc-observatories'])}
				</li>
				<li>
					{@render link(
						'https://www.openstreetmap.org/copyright',
						m.source_openstreetmap_name(),
						m.source_observatory_positions_role()
					)}
					{@render counted(['openstreetmap'])}
				</li>
				<li>
					{@render link(
						'https://ssd.jpl.nasa.gov/sats/discovery.html',
						m.source_jpl_satellite_discovery_name(),
						m.source_jpl_satellite_discovery_role()
					)}
					{@render counted(['jpl-satellite-discovery'])}
				</li>
				<li>
					{@render link(
						'https://ssd.jpl.nasa.gov/sats/phys_par/',
						m.source_jpl_satellite_physical_name(),
						m.source_jpl_satellite_physical_role()
					)}
					{@render counted(['jpl-satellite-physical'])}
				</li>
				<li>
					{@render link(
						'https://www.johnstonsarchive.net/astro/asteroidmoons.html',
						m.source_johnston_name(),
						m.source_johnston_role()
					)}
					{@render counted(['johnston'])}
				</li>
				<li>
					{@render link(
						'https://ssp.imcce.fr/webservices/ssodnet/',
						m.source_ssodnet_name(),
						m.source_ssodnet_physical_role()
					)}
					{@render counted(['ssodnet'])}
				</li>
				<li>
					{@render link(
						'https://celestrak.org/satcat/',
						m.source_celestrak_name(),
						m.source_celestrak_role()
					)}
					{@render counted(['celestrak'])}
				</li>
				<li>
					{@render link(
						'https://planet4589.org/space/',
						m.source_jonathan_space_report_name(),
						m.source_jonathan_space_report_role()
					)}
					{@render counted(['jonathan'])}
				</li>
				<li>
					{@render link(
						'https://github.com/Askaniy/TrueColorTools',
						m.source_truecolortools_name(),
						m.source_truecolortools_role()
					)}
					{@render counted(['truecolortools'])}
				</li>
				<!-- Spectral classes sit here, not under Interiors: they say what an
				     asteroid is called, and the composition estimate is downstream of that. -->
				{#each Object.entries(TAXONOMY_SOURCES) as [id, source] (id)}
					<li>
						{@render link(source.url, source.label(), source.role())}
						{@render counted([`taxonomy:${id}`])}
					</li>
				{/each}
			</ul>
		</section>

		{@render catalogueSection('stars', m.attribution_section_stars(), starCatalogues)}
		{@render catalogueSection('galaxies', m.attribution_section_galaxies(), galaxyCatalogues)}
	</section>

	<section>
		{@render groupHeader('media', m.credits_group_media())}
		<section>
			{@render sectionHeader('images', m.attribution_section_images())}
			<ul class="space-y-1">
				<li>
					{@render link('https://commons.wikimedia.org/', m.source_wikimedia_commons_name())}
					{@render counted(['commons'])}
				</li>
			</ul>
			<p class="text-xs text-muted-foreground mt-2">{m.credits_images_individual_note()}</p>
		</section>

		{#if hasModels}
			<section>
				{@render sectionHeader('models', m.attribution_section_models())}
				<ul class="space-y-1">
					{#each credits.models ?? [] as cat (cat.url)}
						<li>
							{@render link(cat.url, cat.name)}
							{#if cat.license}<span class="text-muted-foreground"> · {cat.license}</span>{/if}
							{@render modelCount(cat.models)}
						</li>
					{/each}
					{#each credits.model_contributors ?? [] as author (author.name)}
						<li>
							{#if author.url}
								{@render link(author.url, author.name)}
							{:else}
								{author.name}
							{/if}
							{#if author.licenses.length > 0}<span class="text-muted-foreground">
									· {author.licenses.join(', ')}</span
								>{/if}
							{@render modelCount(author.models)}
						</li>
					{/each}
				</ul>
			</section>
		{/if}

		{#if hasImagery}
			<section>
				{@render sectionHeader('imagery', m.attribution_section_imagery_all())}
				{#each imagerySystems as group (group.id ?? '__standalone__')}
					{@render systemHeader(group.name ?? m.credits_other_bodies())}
					<ul class="space-y-1">
						{#each group.rows as r (r.key)}
							<li>
								<CreditLine
									label={r.qualifier ? `${r.name} (${r.qualifier})` : r.name}
									sources={r.sources}
									license={r.license}
								/>
								{#if r.attribution}
									<div class="text-xs text-muted-foreground mt-0.5">{r.attribution}</div>
								{/if}
								{@render observed(r.observers)}
							</li>
						{/each}
					</ul>
				{/each}
				{#if credits.skybox}
					{@render systemHeader(m.attribution_section_skybox())}
					<ul class="space-y-1">
						<li>
							{@render link(credits.skybox.source, credits.skybox.organisation)}
							{#if credits.skybox.license}<span class="text-muted-foreground">
									· {credits.skybox.license}</span
								>{/if}
							{#if credits.skybox.attribution}
								<div class="text-xs text-muted-foreground mt-0.5">{credits.skybox.attribution}</div>
							{/if}
							{@render observed(credits.skybox.observers)}
						</li>
					</ul>
				{/if}
			</section>
		{/if}
	</section>

	{#if references.length > 0}
		<section>
			{@render groupHeader('references', m.credits_group_references())}
			{#each references as section (section.key)}
				<section>
					{@render sectionHeader(section.key, section.label())}
					<ul class="space-y-1">
						{#each sectionRows(section.key) as ref (ref.url)}
							<li>
								{@render link(ref.url, ref.title, ref.contribution)}
								{#if ref.license}<span class="text-muted-foreground"> · {ref.license}</span>{/if}
								{#if ref.attribution}
									<div class="text-xs text-muted-foreground mt-0.5">{ref.attribution}</div>
								{/if}
							</li>
						{/each}
					</ul>
				</section>
			{/each}
		</section>
	{/if}
</div>
