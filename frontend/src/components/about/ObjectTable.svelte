<!--
  The objects table: one row for each kind of object, with its count, its
  size, the share of its items that have text in a chosen language, and its
  sources.
-->
<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import { resolve } from '$app/paths';
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';
	import { getLocale, locales } from '#lib/paraglide/runtime.js';
	import { ltrIsolate } from '#lib/format/bidi.ts';
	import { formatBytes } from '#lib/format/bytes.ts';
	import { categoryLabel } from '#lib/format/group.ts';
	import { LOCALE_NAMES } from '#lib/format/locale-names.ts';
	import { formatPercent, ucfirst } from '#lib/format/quantities.ts';
	import { hasUncountedWorks, namedSources } from '#lib/about/object-sources.ts';
	import {
		CAT_ASTEROIDS,
		CAT_COMETS,
		STAR_FAMILY_SLUG_PREFIX,
		CAT_DEBRIS,
		CAT_DWARF_PLANETS,
		CAT_GALAXIES,
		CAT_MOONS,
		CAT_NEBULAE,
		CAT_PLANETS,
		CAT_PROBES,
		CAT_RING_SYSTEMS,
		CAT_SATELLITES,
		CAT_STARS,
		CAT_STAR_SYSTEMS,
		CAT_SURFACE_FEATURES
	} from '#lib/fetch/groups/registry.ts';
	import { groupHref } from '#lib/state/page-href.ts';
	import type { ObjectKind } from '#lib/about/data-payload.ts';
	import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';

	interface Props {
		kinds: ObjectKind[];
		/** The credits of the star catalogues, which link their names. */
		credits: readonly ExtrasolarCredit[];
	}

	let { kinds, credits }: Props = $props();

	const ANY = 'any';
	const SMALLEST_SHARE = 1e-4;
	let language = $state<string>(getLocale());

	// The category or family page of each kind that has one.
	const CATEGORIES: Record<string, string> = {
		star: CAT_STARS,
		star_system: CAT_STAR_SYSTEMS,
		galaxy: CAT_GALAXIES,
		planet: CAT_PLANETS,
		dwarf_planet: CAT_DWARF_PLANETS,
		moon: CAT_MOONS,
		asteroid: CAT_ASTEROIDS,
		comet: CAT_COMETS,
		ring_system: CAT_RING_SYSTEMS,
		surface_feature: CAT_SURFACE_FEATURES,
		satellite: CAT_SATELLITES,
		probe: CAT_PROBES,
		debris: CAT_DEBRIS,
		nebula: CAT_NEBULAE,
		white_dwarf: `${STAR_FAMILY_SLUG_PREFIX}white-dwarf`,
		neutron_star: `${STAR_FAMILY_SLUG_PREFIX}neutron-star`,
		black_hole: `${STAR_FAMILY_SLUG_PREFIX}black-hole`
	};

	const NAMES: Record<string, () => string> = {
		galaxy: m.about_data_kind_galaxies,
		star_cluster: m.about_data_kind_star_clusters,
		galaxy_group: m.about_data_kind_galaxy_groups,
		star: () => ucfirst(m.search_cat_star()),
		white_dwarf: m.about_data_kind_white_dwarfs,
		neutron_star: m.about_data_kind_neutron_stars,
		black_hole: m.about_data_kind_black_holes,
		barycenter: () => ucfirst(m.search_cat_barycenter())
	};

	// Column widths, shared by the header and every row.
	const NAME = 'min-w-0 flex-1 2xl:w-60 2xl:flex-none';
	const COUNT = 'w-24 shrink-0 text-end';
	const SIZE = 'hidden w-24 shrink-0 text-end sm:block';
	const LOCALIZED = 'w-20 shrink-0 text-end sm:w-24';
	const SOURCES = 'mt-1 w-full min-w-0 2xl:mt-0 2xl:w-auto 2xl:flex-1';

	function kindName(id: string): string {
		const named = NAMES[id];
		if (named) return named();
		const slug = CATEGORIES[id];
		return slug ? categoryLabel(slug) : ucfirst(id.replaceAll('_', ' '));
	}

	function count(n: number): string {
		return n.toLocaleString(getLocale());
	}

	function share(part: number, whole: number): string {
		if (whole === 0) return '—';
		const fraction = part / whole;
		return fraction > 0 && fraction < SMALLEST_SHARE
			? ltrIsolate(`< ${formatPercent(SMALLEST_SHARE)}`)
			: formatPercent(fraction);
	}

	// A part of other kinds counts no text of its own.
	function localizedShare(kind: ObjectKind): string {
		return kind.localized ? share(kind.localized[language] ?? 0, kind.count) : '—';
	}

	function notes(kind: ObjectKind): string[] {
		const out: string[] = [];
		if (kind.part_of?.length) {
			const kinds = kind.part_of.map(kindName);
			const list = new Intl.ListFormat(getLocale(), { type: 'conjunction' }).format(kinds);
			out.push(m.about_data_part_of({ kinds: list }));
		}
		if (kind.systems !== undefined)
			out.push(m.about_data_systems_count({ count: count(kind.systems) }));
		if (kind.position_bytes)
			out.push(m.about_data_positions_size({ size: formatBytes(kind.position_bytes) }));
		return out;
	}
</script>

<!-- Under a row the name of a source is as small as the notes there. -->
{#snippet sources(kind: ObjectKind)}
	{@const style = 'text-xs text-muted-foreground 2xl:text-sm 2xl:text-foreground'}
	<div class="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
		{#each namedSources(kind.sources, credits) as { source, links } (source.key)}
			<span>
				{#each links as link, i (link.label)}
					{#if i > 0}<span class="mx-1 text-muted-subtle">·</span>{/if}
					{#if link.url}
						<a
							href={link.url}
							target="_blank"
							rel="noopener noreferrer"
							class="{style} hover:underline underline-offset-2">{link.label}</a
						>
					{:else}
						<a href={resolve('/credits')} class="{style} hover:underline underline-offset-2"
							>{link.label}</a
						>
					{/if}
				{/each}
				<span class="text-xs text-muted-subtle tabular-nums">
					{share(source.objects, kind.count)}
				</span>
			</span>
		{/each}
		{#if hasUncountedWorks(kind)}
			<a href={resolve('/credits')} class="{style} hover:underline underline-offset-2">
				{m.about_data_works()}
			</a>
		{:else if kind.works}
			<a href={resolve('/credits')} class="{style} hover:underline underline-offset-2">
				{m.about_data_works_count({ count: count(kind.works) })}
			</a>
		{/if}
	</div>
{/snippet}

<div class="mt-4 flex justify-end">
	<label class="flex items-center gap-2 text-xs text-muted-foreground">
		{m.settings_language()}
		<span class="relative">
			<select
				bind:value={language}
				class="cursor-pointer appearance-none rounded-md border border-input bg-background py-1 ps-2 pe-6 text-xs text-foreground transition-colors hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
			>
				{#each locales as locale (locale)}
					<option value={locale}>{LOCALE_NAMES[locale] ?? locale}</option>
				{/each}
				<option value={ANY}>{m.about_data_any_language()}</option>
			</select>
			<ChevronDownIcon
				class="pointer-events-none absolute end-1.5 top-1/2 size-3 -translate-y-1/2 opacity-50"
			/>
		</span>
	</label>
</div>

<!-- The header stays in view down the length of the table. -->
<div
	class="sticky top-0 z-10 mt-1 flex items-baseline gap-4 border-b border-border bg-bg pt-2 pb-1.5 text-xs font-semibold uppercase tracking-wider text-muted-subtle"
>
	<div class={NAME}>{m.about_data_column_kind()}</div>
	<div class={COUNT}>{m.about_data_column_count()}</div>
	<div class={SIZE}>{m.about_data_column_size()}</div>
	<div class={LOCALIZED}>{m.about_data_column_localized()}</div>
	<div class="hidden min-w-0 flex-1 2xl:block">{m.status_column_source()}</div>
</div>

<!-- The size a narrow screen has no column for goes under the name. -->
{#each kinds as kind (kind.id)}
	{@const name = kindName(kind.id)}
	{@const slug = CATEGORIES[kind.id]}
	<div class="flex flex-wrap items-baseline gap-x-4 border-b border-border py-2.5">
		<div class="{NAME} wrap-anywhere">
			{#if slug}
				<a href={groupHref(slug, name)} class="font-medium hover:underline underline-offset-2"
					>{name}</a
				>
			{:else}
				<span class="font-medium">{name}</span>
			{/if}
			{#if kind.size_bytes}
				<div class="text-xs text-muted-subtle tabular-nums sm:hidden">
					{m.about_data_size_stated({ size: formatBytes(kind.size_bytes) })}
				</div>
			{/if}
			{#each notes(kind) as note (note)}
				<div class="text-xs text-muted-subtle">{note}</div>
			{/each}
		</div>
		<div class="{COUNT} tabular-nums">{count(kind.count)}</div>
		<div class="{SIZE} text-muted-foreground tabular-nums">
			{kind.size_bytes ? formatBytes(kind.size_bytes) : '—'}
		</div>
		<div class="{LOCALIZED} text-muted-foreground tabular-nums">
			{localizedShare(kind)}
		</div>
		<div class={SOURCES}>{@render sources(kind)}</div>
	</div>
{/each}
