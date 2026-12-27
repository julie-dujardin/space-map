<script module lang="ts">
	/** One credited source: a link, what it is, and who it is from. */
	export interface CreditRow {
		href: string;
		label: string;
		sub?: string;
		license?: string;
	}
	export interface CreditSection {
		title: string;
		rows: CreditRow[];
	}
</script>

<script lang="ts">
	import { getContext } from 'svelte';
	import ExternalLinkIcon from '@lucide/svelte/icons/external-link';
	import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
	import type { ImageryCredit, ModelCredit } from '#lib/scene/state/credits.svelte.ts';
	import { IMAGERY_LAYERS, rowQualifier, type ImageryLayer } from '#lib/credits/imagery-layers.ts';
	import { orientationCredits } from '#lib/credits/orientation-sources.ts';
	import { archiveLabel, archiveUrl } from '#lib/credits/archive-labels.ts';
	import {
		creditedOrbitArchives,
		focusedModelCredit,
		scopedCredits
	} from '#lib/scene/state/attribution.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusObject } from '#lib/state/focusable.ts';
	import { applyFocus, serializeUrl, urlTypeFromId } from '#lib/state/url.ts';
	import { GITHUB_REPO_URL } from '#lib/constants.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { ScrollArea } from '#lib/components/ui/scroll-area/index.js';

	interface Props {
		/** Given by a page whose credits are not the scene's: these sections
		 *  replace the ones read off the map's context. */
		sections?: CreditSection[];
	}

	let { sections }: Props = $props();

	const ctx = getContext<ContextManager>('ctx');
	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');

	// One row per contributing archive — the citation /credits and the Orbital
	// section quote it by.
	const orbitEntries = $derived.by(() => {
		const rows: Array<{ archive: string; name: string; url: string }> = [];
		for (const archive of creditedOrbitArchives(ctx)) {
			const name = archiveLabel(archive);
			const url = archiveUrl(archive);
			if (name && url) rows.push({ archive, name, url });
		}
		return rows;
	});

	const collator = new Intl.Collator();

	// Merged imagery rows: skybox + every per-body imagery layer. A body
	// contributing more than one layer gets a qualifier per row.
	interface ImageryRow {
		key: string;
		label: string;
		qualifier?: string;
		source: string;
		organisation: string;
		license?: string;
	}

	const imageryRows = $derived.by<ImageryRow[]>(() => {
		void ctx.credits.imageryVersion;

		const byBody = new Map<string, ImageryCredit[]>();
		for (const layer of IMAGERY_LAYERS)
			for (const c of scopedCredits(ctx, ctx.credits.imageryOf(layer)))
				byBody.set(c.bodyId, [...(byBody.get(c.bodyId) ?? []), c]);

		const rows: ImageryRow[] = [];
		if (ctx.credits.skybox && (ctx.credits.skyboxDrawn || ctx.credits.skyboxCharted)) {
			rows.push({
				key: 'skybox',
				label: m.attribution_section_skybox(),
				source: ctx.credits.skybox.source,
				organisation: ctx.credits.skybox.organisation,
				license: ctx.credits.skybox.license
			});
		}
		const bodies = [...byBody.keys()].sort((a, b) => collator.compare(bodyName(a), bodyName(b)));
		for (const bodyId of bodies) {
			const items = byBody.get(bodyId)!;
			// One line per layer even when several works contributed; the popover
			// is a glance, /credits carries per-source detail.
			const byLayer = new Map<ImageryLayer, ImageryCredit[]>();
			for (const it of items) byLayer.set(it.layer, [...(byLayer.get(it.layer) ?? []), it]);
			const multi = byLayer.size > 1;
			for (const [layer, group] of byLayer) {
				const orgs = [...new Set(group.map((g) => g.organisation))];
				const licenses = new Set(group.map((g) => g.license));
				rows.push({
					key: `${bodyId}-${layer}`,
					label: bodyName(bodyId),
					qualifier: rowQualifier(
						multi ? layer : undefined,
						group.some((g) => g.artist_impression),
						group[0].map
					),
					source: group[0].source,
					organisation: orgs.join(' & '),
					// Only meaningful when every work shares it.
					license: licenses.size === 1 ? group[0].license : undefined
				});
			}
		}
		return rows;
	});

	// Models are body-scoped: only the focused probe's model is in the scene.
	const focusedModel = $derived(focusedModelCredit(ctx));

	// Rotation credits, deduped across the session, same mapper as the detail
	// sidebar. Papers go on /credits only.
	const rotationRows = $derived.by(() => {
		void ctx.credits.orientationVersion;
		const rows = new Map<string, { key: string; label: string; url: string }>();
		for (const credit of ctx.credits.orientation.values())
			for (const entry of orientationCredits(credit.source, credit.reference))
				if (!entry.paper && !rows.has(entry.key))
					rows.set(entry.key, { key: entry.key, label: entry.long, url: entry.url });
		return [...rows.values()];
	});

	function bodyName(id: string): string {
		return ctx.getBody(id)?.data.name ?? id;
	}

	// The mesh is what the scene draws, so its shape provenance is credited
	// here rather than in the detail sidebar.
	function provenanceLabel(credit: ModelCredit): string | null {
		if (credit.provenance === 'radar') return m.model_provenance_radar();
		if (credit.provenance === 'missions') return m.model_provenance_missions();
		if (credit.provenance !== 'lightcurve') return null;
		return credit.technique === 'lightcurve_resolved'
			? m.model_provenance_lightcurve_resolved()
			: m.model_provenance_lightcurve();
	}

	/** The observing spacecraft by its label, which is in the reader's
	 *  language; the credit has its global name for a craft not in the scene. */
	function missionName(mission: { id: string; name: string }): string {
		return ctx.getBody(mission.id)?.data.name ?? mission.name;
	}

	// Deep-link to the observing spacecraft's page; the mesh isn't worth flying to.
	function missionHref(mission: { id: string; name: string }): string | undefined {
		if (!appState) return undefined;
		const { id } = mission;
		return serializeUrl(
			applyFocus(appState.view, { type: urlTypeFromId(id), id, name: missionName(mission) })
		);
	}

	function openMission(e: MouseEvent, id: string, name: string) {
		if (!focusObject) return;
		if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
		e.preventDefault();
		focusObject(id, name, { moveCamera: false });
	}
</script>

{#snippet sectionHeader(label: string)}
	<h3 class="text-2xs font-semibold uppercase tracking-wider text-muted-foreground">
		{label}
	</h3>
{/snippet}

{#snippet link(href: string, label: string, sub?: string)}
	<a
		{href}
		target="_blank"
		rel="noopener noreferrer"
		class="text-foreground hover:underline underline-offset-2 inline-flex items-baseline gap-1"
	>
		<span>
			{label}{#if sub}<span class="text-muted-foreground"> — {sub}</span>{/if}
		</span>
		<ExternalLinkIcon class="size-3 shrink-0 self-center" />
	</a>
{/snippet}

<ScrollArea class="max-h-[70dvh] w-72 text-xs" viewportClasses="max-h-[70dvh]">
	<div class="flex flex-col gap-3">
		<h2 class="text-sm font-semibold">{m.attribution_title()}</h2>

		{#if sections}
			{#each sections as section (section.title)}
				<section class="space-y-1">
					{@render sectionHeader(section.title)}
					<ul class="space-y-0.5">
						<!-- One author page can stand behind several bodies, so the link
					     alone is not a key. -->
						{#each section.rows as row (`${row.href}\u0000${row.label}`)}
							<li>
								{@render link(row.href, row.label, row.sub)}
								{#if row.license}<span class="text-muted-foreground"> · {row.license}</span>{/if}
							</li>
						{/each}
					</ul>
				</section>
			{/each}
		{:else}
			{#if orbitEntries.length > 0}
				<section class="space-y-1">
					{@render sectionHeader(m.attribution_section_orbits())}
					<ul class="space-y-0.5">
						{#each orbitEntries as e (e.archive)}
							<li>{@render link(e.url, e.name)}</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if rotationRows.length > 0}
				<section class="space-y-1">
					{@render sectionHeader(m.attribution_section_rotation())}
					<ul class="space-y-0.5">
						{#each rotationRows as row (row.key)}
							<li>{@render link(row.url, row.label)}</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if imageryRows.length > 0}
				<section class="space-y-1">
					{@render sectionHeader(m.attribution_section_imagery_all())}
					<ul class="space-y-0.5">
						{#each imageryRows as r (r.key)}
							<li>
								{@render link(
									r.source,
									r.qualifier ? `${r.label} (${r.qualifier})` : r.label,
									r.organisation
								)}
								{#if r.license}<span class="text-muted-foreground"> · {r.license}</span>{/if}
							</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if ctx.credits.galaxies.length > 0}
				<section class="space-y-1">
					{@render sectionHeader(m.attribution_section_galaxies())}
					<ul class="space-y-0.5">
						<!-- Works can share a terms page. -->
						{#each ctx.credits.galaxies as credit (`${credit.name} ${credit.source}`)}
							<li>
								{@render link(credit.source, credit.name, credit.organisation)}
								{#if credit.license}<span class="text-muted-foreground">
										· {credit.license}</span
									>{/if}
							</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if ctx.credits.stars.length > 0}
				<section class="space-y-1">
					{@render sectionHeader(m.attribution_section_stars())}
					<ul class="space-y-0.5">
						{#each ctx.credits.stars as credit (credit.source)}
							<li>
								{@render link(credit.source, credit.name, credit.organisation)}
								{#if credit.license}<span class="text-muted-foreground">
										· {credit.license}</span
									>{/if}
							</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if ctx.credits.constellations.length > 0}
				<section class="space-y-1">
					{@render sectionHeader(m.attribution_constellations())}
					<ul class="space-y-0.5">
						{#each ctx.credits.constellations as credit (credit.source)}
							<li>
								{@render link(credit.source, credit.name, credit.organisation)}
								{#if credit.authors}<span class="text-muted-foreground">
										· {credit.authors.join(', ')}</span
									>{/if}
								{#if credit.license}<span class="text-muted-foreground">
										· {credit.license}</span
									>{/if}
							</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if ctx.credits.galaxyModel}
				<section class="space-y-1">
					{@render sectionHeader(m.attribution_galaxy())}
					<p class="text-muted-foreground">
						{m.attribution_galaxy_model_text()}
						<a href="/credits" class="hover:text-foreground underline underline-offset-2"
							>{m.attribution_galaxy_model_sources()}</a
						>
					</p>
				</section>
			{/if}

			{#if focusedModel}
				<section class="space-y-1">
					{@render sectionHeader(m.attribution_section_models())}
					<ul class="space-y-0.5">
						<li>
							{@render link(
								focusedModel.source,
								bodyName(focusedModel.bodyId),
								focusedModel.organisation
							)}
							{#if focusedModel.license}<span class="text-muted-foreground">
									· {focusedModel.license}</span
								>{/if}
						</li>
						{#if provenanceLabel(focusedModel)}
							<li class="text-muted-foreground">
								{provenanceLabel(focusedModel)}
								{#if focusedModel.mission}
									· <a
										href={missionHref(focusedModel.mission)}
										onclick={(e) =>
											openMission(e, focusedModel.mission!.id, missionName(focusedModel.mission!))}
										class="text-foreground hover:underline underline-offset-2"
										>{missionName(focusedModel.mission)}</a
									>
								{/if}
								{#if focusedModel.archive}
									· {#if focusedModel.archiveUrl}{@render link(
											focusedModel.archiveUrl,
											focusedModel.archive
										)}{:else}{focusedModel.archive}{/if}
								{/if}
							</li>
						{/if}
					</ul>
				</section>
			{/if}

			<section class="space-y-1">
				{@render sectionHeader(m.attribution_section_metadata())}
				<ul class="space-y-0.5">
					<li>{@render link('https://www.wikidata.org/', m.source_wikidata_name())}</li>
					<li>{@render link('https://www.wikipedia.org/', m.source_wikipedia_name())}</li>
					<li>
						{@render link('https://planetarynames.wr.usgs.gov/', m.source_iau_naming_name())}
					</li>
				</ul>
			</section>

			<section class="space-y-1">
				{@render sectionHeader(m.attribution_section_images())}
				<ul class="space-y-0.5">
					<li>
						{@render link('https://commons.wikimedia.org/', m.source_wikimedia_commons_name())}
					</li>
				</ul>
			</section>
		{/if}

		<section class="space-y-1">
			{@render sectionHeader(m.attribution_section_source())}
			<ul class="space-y-0.5">
				<li>{@render link(GITHUB_REPO_URL, m.credits_source_code())}</li>
			</ul>
		</section>

		<a
			href="/credits"
			class="text-muted-foreground hover:text-foreground hover:underline underline-offset-2 pt-1"
		>
			{m.credits_see_all()} <span class="inline-block rtl:rotate-180">→</span>
		</a>
	</div>
</ScrollArea>
