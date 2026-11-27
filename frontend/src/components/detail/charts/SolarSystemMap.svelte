<script lang="ts">
	// The Solar System as a SystemMap, every target leading to its page.
	import { getContext, untrack } from 'svelte';
	import SystemMap from './SystemMap.svelte';
	import { siteMapText } from './system-map-text';
	import { solarSystemModel } from '#lib/systemmap/solar.ts';
	import { localName } from '#lib/format/name.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusObject } from '#lib/state/focusable.ts';
	import { focusClick, focusHref, groupClick, groupHref } from '#lib/state/focus-link.ts';
	import {
		fetchSolarSystemMap,
		type SolarSystemMapFile,
		type SolarSystemMapObject
	} from '#lib/fetch/groups/solar-system-map.ts';

	interface Props {
		ariaLabel: string;
		variant?: 'hero' | 'background';
	}
	let { ariaLabel, variant = 'hero' }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');

	let file = $state<SolarSystemMapFile | null>(null);
	$effect(() => {
		untrack(() =>
			fetchSolarSystemMap()
				.then((f) => (file = f))
				.catch((e) => console.error('Solar system map failed to load', e))
		);
	});

	function focusLink(id: string, name: string, tab?: 'members') {
		return {
			href: focusHref(appState, id, name, tab),
			onclick: focusClick(focusObject, id, name, tab && { tab })
		};
	}

	let model = $derived.by(() => {
		if (!file) return null;
		const name = (o: SolarSystemMapObject) => localName(o);
		const sun = file.objects.find((o) => o.kind === 'star');
		return solarSystemModel(file, {
			text: siteMapText(),
			name,
			primaryLink: sun && focusLink(sun.id, name(sun)),
			links: (o, stack) => {
				// The stack opens the moons tab, or the moon itself where there are
				// too few for a tab (Earth).
				const largest = stack?.satellites.toSorted((a, b) => b.radiusKm - a.radiusKm)[0];
				return {
					link: focusLink(o.id, name(o)),
					satellitesLink: stack?.tab
						? focusLink(o.id, name(o), 'members')
						: largest && focusLink(largest.id, largest.name)
				};
			},
			band: (b) => ({
				label: b.label,
				href: groupHref(appState, b.slug, b.label),
				onclick: groupClick(appState, b.slug, b.label)
			})
		});
	});
</script>

{#if model}
	<SystemMap {model} {ariaLabel} {variant} />
{/if}
