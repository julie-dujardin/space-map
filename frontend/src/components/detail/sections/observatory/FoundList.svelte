<script lang="ts" module>
	export interface FoundEntry {
		key: string;
		/** The object that the link opens. */
		id: string;
		/** The text of the link, and the name of what it opens. */
		label: string;
		name: string;
		year: string | null;
		note?: string;
	}
</script>

<script lang="ts">
	/** What a place found of one kind, each with its year. */
	import { getContext } from 'svelte';
	import ChartPager from '../../charts/ChartPager.svelte';
	import Link from '../kit/Link.svelte';
	import { formatNumber } from '#lib/format/quantities.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusObject } from '#lib/state/focusable.ts';
	import { focusClick, focusHref } from '#lib/state/focus-link.ts';

	interface Props {
		title: string;
		entries: FoundEntry[];
	}
	let { title, entries }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');

	const PAGE_SIZE = 6;
	let pageCount = $derived(Math.ceil(entries.length / PAGE_SIZE));
	let page = $state(0);
	// The list of another place starts at its first page.
	$effect(() => {
		void entries;
		page = 0;
	});
	let visible = $derived(entries.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE));
</script>

<div class="flex flex-col gap-1">
	<div class="flex items-baseline justify-between gap-2">
		<h3 class="flex items-baseline gap-2 text-sm font-medium">
			{title}
			<span class="text-muted-foreground text-xs font-normal tabular-nums"
				>{formatNumber(entries.length)}</span
			>
		</h3>
		<ChartPager {page} {pageCount} onpage={(p) => (page = p)} />
	</div>
	<div class="border-border/60 border-t"></div>
	<ul class="flex flex-col gap-2.5 pt-1 text-sm">
		{#each visible as e (e.key)}
			<li class="flex items-baseline justify-between gap-3">
				<span class="text-muted-foreground min-w-0 truncate">
					<Link
						href={focusHref(appState, e.id, e.name)}
						onclick={focusClick(focusObject, e.id, e.name)}><bdi>{e.label}</bdi></Link
					>
					{#if e.note}<span class="text-xs">· {e.note}</span>{/if}
				</span>
				<span class="tabular-nums">{e.year ?? ''}</span>
			</li>
		{/each}
	</ul>
</div>
