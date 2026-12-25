<script lang="ts">
	import { getContext } from 'svelte';
	import { siGithub } from 'simple-icons';
	import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
	import { attributionChips, type OrbitArchiveLabels } from '#lib/scene/state/attribution.ts';
	import { GITHUB_REPO_URL } from '#lib/constants.ts';
	import { dotted } from '#lib/format/bidi.ts';
	import * as m from '#lib/paraglide/messages.js';
	import * as Popover from '#lib/components/ui/popover/index.ts';
	import AttributionPopover, { type CreditSection } from './AttributionPopover.svelte';

	export interface AttributionChip {
		label: string;
		names: string[];
		/** Keeps its width when the bar is short; a chip is cut otherwise. */
		whole?: boolean;
	}

	interface Props {
		/** Given by a page whose credits are not the scene's: what the bar
		 *  says, and what the popover behind it lists. */
		chips?: AttributionChip[];
		sections?: CreditSection[];
		/** `sky` is white on a scrim, for a bar over imagery that is dark
		 *  whatever the theme; `surface` inks it from the theme instead. */
		tone?: 'sky' | 'surface';
	}

	let { chips: givenChips, sections, tone = 'sky' }: Props = $props();

	const ink = $derived(
		tone === 'surface'
			? {
					bar: 'bg-background/60 text-muted-foreground',
					hover: 'hover:text-foreground',
					dim: 'text-muted-subtle'
				}
			: { bar: 'bg-black/40 text-white/75', hover: 'hover:text-white', dim: 'text-white/50' }
	);

	const ctx = getContext<ContextManager | undefined>('ctx');

	// The translated half of `ORBIT_ARCHIVE_ORGANISATIONS`. NASA's archives
	// collapse to a single "NASA" chip; the shared derivation dedups on the
	// label, so the translation decides.
	const labels: OrbitArchiveLabels = $derived({
		horizons: m.provider_nasa(),
		sbdb: m.provider_nasa(),
		naif: m.provider_nasa(),
		'naif-pds3': m.provider_nasa(),
		'naif-pds4': m.provider_nasa(),
		'm20-map': m.provider_nasa(),
		esa: m.provider_esa(),
		'jaxa-darts': m.provider_jaxa(),
		'gcat-deepcat': m.source_archive_gcat_deep(),
		clpds: m.provider_cnsa(),
		nsdb: m.source_nsdb_name(),
		celestrak: m.source_celestrak_name(),
		spacetrack: m.source_spacetrack_name()
	});

	const shown = $derived.by<AttributionChip[]>(() => {
		if (givenChips) return givenChips;
		if (!ctx) return [];
		const chips = attributionChips(ctx, labels);
		return [
			{ label: m.attribution_orbits(), names: chips.orbits },
			{ label: m.attribution_imagery(), names: chips.imagery },
			{ label: m.attribution_constellations(), names: chips.constellations },
			{
				label: m.attribution_galaxy(),
				names: chips.galaxyModel ? [m.attribution_galaxy_model()] : [],
				whole: true
			},
			{ label: m.attribution_galaxies(), names: chips.galaxies },
			{ label: m.attribution_stars(), names: chips.stars }
		];
	});
	const anyChip = $derived(shown.some((chip) => chip.names.length > 0));
</script>

<div
	class="flex items-center rounded-s-sm text-xs
		leading-tight backdrop-blur-sm whitespace-nowrap {ink.bar}"
>
	<Popover.Root>
		<Popover.Trigger
			class="flex min-w-0 cursor-pointer items-center gap-3 px-1 py-0
				transition-colors {ink.hover}"
			aria-label={m.attribution_title()}
		>
			{#each shown as chip (chip.label)}
				{#if chip.names.length > 0}
					<!-- The chips share what the host's width leaves after the logo. The
					     last, usually the star catalogues, is cut first. -->
					<span
						class={chip.whole ? 'shrink-0' : 'min-w-0 truncate last:min-w-28 last:shrink-[100000]'}
					>
						<span class={ink.dim}>{chip.label}:</span>
						{dotted(chip.names)}
					</span>
				{/if}
			{/each}
		</Popover.Trigger>
		<Popover.Content align="end" side="top" sideOffset={8} class="w-auto">
			<AttributionPopover {sections} />
		</Popover.Content>
	</Popover.Root>
	{#if anyChip}
		<span class="shrink-0 {ink.dim}" aria-hidden="true">·</span>
	{/if}
	<a
		href={GITHUB_REPO_URL}
		target="_blank"
		rel="noopener noreferrer"
		class="flex shrink-0 items-center px-1 py-0 transition-colors {ink.hover}"
		aria-label="GitHub"
	>
		<svg
			xmlns="http://www.w3.org/2000/svg"
			viewBox="0 0 24 24"
			fill="currentColor"
			class="h-3.5 w-3.5"
			aria-hidden="true"
		>
			<path d={siGithub.path} />
		</svg>
	</a>
</div>
