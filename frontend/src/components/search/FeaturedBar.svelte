<script lang="ts">
	import { getContext } from 'svelte';
	import { resolve } from '$app/paths';
	import * as m from '#lib/paraglide/messages.js';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import { focusHref, groupHref } from '#lib/state/focus-link.ts';
	import type { FocusFeature } from '#lib/state/focusable.ts';
	import { isModifiedClick } from '#lib/modified-click.ts';
	import { randomTarget } from '#lib/state/random-target.ts';

	// Curated shortcuts beside the search bar / detail sidebar. Objects fly the
	// camera; groups open the /g view. The random draw leads the row: it is the
	// one shortcut that isn't a place the reader already knows.
	type FeaturedItem =
		| { kind: 'object'; id: string; label: string }
		| { kind: 'group'; slug: string; label: string };

	type Props = {
		onObject: (id: string, name: string) => void;
		onGroup: (slug: string, name: string) => void;
		onFeature: FocusFeature;
		/** Width left in the row after the last chip, px. Negative when it scrolls. */
		onSpareChange: (px: number) => void;
	};

	let { onObject, onGroup, onFeature, onSpareChange }: Props = $props();

	let rowPx = $state(0);
	let chipsPx = $state(0);
	$effect(() => onSpareChange(rowPx - chipsPx));

	const items: FeaturedItem[] = [
		{ kind: 'object', id: 'norad_satcat-25544', label: m.featured_iss() },
		{ kind: 'group', slug: 'class-MBA', label: m.featured_main_belt() },
		{ kind: 'object', id: 'naif-499', label: m.featured_mars() },
		{ kind: 'object', id: 'x-27424668', label: m.featured_proxima() },
		{ kind: 'group', slug: 'const-starlink', label: m.featured_starlink() },
		{ kind: 'object', id: 'probe-121737217', label: m.featured_artemis_2() }
	];

	const appState = getContext<AppState | undefined>('appState');

	function href(item: FeaturedItem): string | undefined {
		return item.kind === 'group'
			? groupHref(appState, item.slug, item.label, { framed: true })
			: focusHref(appState, item.id, item.label);
	}

	function pick(e: MouseEvent, item: FeaturedItem) {
		if (isModifiedClick(e)) return;
		e.preventDefault();
		if (item.kind === 'group') onGroup(item.slug, item.label);
		else onObject(item.id, item.label);
	}

	// The draw takes a couple of fetches, so the pill says it is working and
	// refuses a second click rather than racing two walks.
	let drawing = $state(false);

	async function drawRandom(e: MouseEvent) {
		if (isModifiedClick(e)) return;
		// Left-click resolves the destination in place: /random would reload the
		// whole map to land somewhere this session can reach on its own.
		e.preventDefault();
		if (drawing) return;
		drawing = true;
		try {
			const target = await randomTarget();
			if (!target) return;
			if (target.kind === 'group') onGroup(target.slug, target.name);
			else if (target.kind === 'feature') onFeature(target.bodyId, target.featureId, target.name);
			else onObject(target.id, target.name);
		} finally {
			drawing = false;
		}
	}
</script>

<div
	bind:clientWidth={rowPx}
	class="w-full overflow-x-auto pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
	aria-label={m.featured_label()}
>
	<div bind:offsetWidth={chipsPx} class="flex w-max gap-1.5">
		<a
			href={resolve('/random')}
			class="inline-flex h-7 shrink-0 items-center rounded-full border border-border bg-popover/90 px-2.5 text-xs whitespace-nowrap text-foreground shadow-lg backdrop-blur-md transition-colors hover:bg-accent {drawing
				? 'animate-pulse'
				: ''}"
			aria-busy={drawing}
			onclick={drawRandom}
		>
			{m.featured_random()}
		</a>
		{#each items as item (item.label)}
			<a
				href={href(item)}
				class="inline-flex h-7 shrink-0 items-center rounded-full border border-border bg-popover/90 px-2.5 text-xs whitespace-nowrap text-foreground shadow-lg backdrop-blur-md transition-colors hover:bg-accent"
				onclick={(e) => pick(e, item)}
			>
				{item.label}
			</a>
		{/each}
	</div>
</div>
