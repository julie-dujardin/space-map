<script lang="ts">
	import { getContext, type Snippet } from 'svelte';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import { groupClick, groupHref } from '#lib/state/focus-link.ts';
	import { fetchGroupDetail } from '#lib/fetch/groups/details.ts';
	import { pickImageUrl } from '#lib/fetch/objects/images.ts';
	import { heroImage } from '#lib/fetch/objects/galleries.ts';
	import type { DrawerTab } from '#lib/state/view.ts';
	import CrossRefCard from './CrossRefCard.svelte';

	interface Props {
		/** Group slug this tile links to. */
		slug: string;
		/** Group name — the tile text and nav target. */
		name: string;
		/** Small uppercase label (the group's type). */
		label: string;
		/** Custom background, rendered instead of the group's lead image. */
		background?: Snippet;
		/** The tab the group opens on; the overview without it. */
		tab?: Exclude<DrawerTab, 'overview'>;
		/** Extra classes, e.g. `col-span-2` to span a 2-col grid row. */
		class?: string;
	}
	let { slug, name, label, background, tab, class: className }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');

	// Group lead image, fetched lazily (also warms the linked page's bundle).
	// Skipped when a custom background is supplied.
	let hero = $derived.by(async () => {
		if (background) return undefined;
		const detail = await fetchGroupDetail(slug);
		const img = heroImage(detail.global);
		return img ? pickImageUrl(img, 300) : undefined;
	});
	let href = $derived(groupHref(appState, slug, name, { tab }));
	let open = $derived(groupClick(appState, slug, name, { tab }));
</script>

<CrossRefCard
	{href}
	onclick={open}
	title={name}
	{hero}
	{background}
	display={name}
	{label}
	class={className}
/>
