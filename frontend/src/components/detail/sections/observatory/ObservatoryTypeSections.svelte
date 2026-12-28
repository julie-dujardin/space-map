<script lang="ts">
	/** The pages of the types "Observatory" and "Telescope": where they stand,
	 *  what they found, how large they are and what they observe. */
	import { getContext } from 'svelte';
	import PagedBarList from '../../charts/PagedBarList.svelte';
	import Link from '../kit/Link.svelte';
	import TelescopeSizes from './TelescopeSizes.svelte';
	import { allTelescopesPlot, COLLECTOR_COLOURS } from '#lib/charts/telescope-plot.ts';
	import { EARTH_ID } from '#lib/constants.ts';
	import { FT_OBSERVATORY } from '#lib/fetch/groups/registry.ts';
	import type { TelescopeKind } from '#lib/fetch/nomenclature/details.ts';
	import type {
		ObservatoryIndex,
		ObservatoryPlace
	} from '#lib/fetch/nomenclature/observatories.ts';
	import { telescopeKindLabel } from '#lib/format/feature-type.ts';
	import { formatNumber } from '#lib/format/quantities.ts';
	import * as m from '#lib/paraglide/messages.js';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusFeature } from '#lib/state/focusable.ts';
	import { targetClick, targetHref } from '#lib/state/focus-link.ts';

	interface Props {
		slug: string;
		index: ObservatoryIndex;
	}
	let { slug, index }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusFeature = getContext<FocusFeature | undefined>('focusFeature');

	/** The sites by what they found of one kind. A telescope at a site is
	 *  counted there. */
	function most(count: (place: ObservatoryPlace) => number | undefined) {
		return Object.entries(index.places)
			.filter(([, place]) => !place.parent)
			.map(([id, place]) => ({ id, name: place.name, n: count(place) ?? 0 }))
			.filter((e) => e.n > 0)
			.sort((a, b) => b.n - a.n);
	}
	let isObservatory = $derived(slug === FT_OBSERVATORY);
	let asteroids = $derived(isObservatory ? most((p) => p.asteroids?.n) : []);
	let exoplanets = $derived(isObservatory ? most((p) => p.exoplanets?.length) : []);

	let plot = $derived(allTelescopesPlot(index));
	let telescopes = $derived(
		Object.values(index.places).filter((place) => place.type === 'telescope')
	);
	let kinds = $derived.by(() => {
		const counts = new Map<TelescopeKind, number>();
		for (const { kind } of telescopes) if (kind) counts.set(kind, (counts.get(kind) ?? 0) + 1);
		return [...counts]
			.map(([kind, n]) => ({ name: telescopeKindLabel(kind), n }))
			.sort((a, b) => b.n - a.n);
	});
</script>

{#snippet placeLabel(e: { id: string; name: string })}
	{@const target = { id: EARTH_ID, feature_id: e.id }}
	<Link
		href={targetHref(appState, target, e.name)}
		onclick={targetClick({ appState, focusObject: undefined, focusFeature }, target, e.name)}
		dir="auto"
		class="truncate">{e.name}</Link
	>
{/snippet}

<PagedBarList
	entries={asteroids}
	title={m.observatory_most_asteroids()}
	pageSize={5}
	label={placeLabel}
/>
<PagedBarList
	entries={exoplanets}
	title={m.observatory_most_exoplanets()}
	pageSize={5}
	label={placeLabel}
/>
<TelescopeSizes
	title={m.telescope_plot_sizes()}
	{plot}
	legend={[
		{ label: m.telescope_plot_legend_mirrors(), colour: COLLECTOR_COLOURS.mirror },
		{ label: m.telescope_plot_legend_dishes(), colour: COLLECTOR_COLOURS.dish }
	]}
	meta={m.group_chart_counted({
		counted: formatNumber(plot.data.lit),
		total: formatNumber(telescopes.length)
	})}
/>
<PagedBarList entries={kinds} title={m.observatory_telescope_kinds()} unit={m.site_telescopes()}>
	{#snippet label(e)}<span class="truncate">{e.name}</span>{/snippet}
</PagedBarList>
