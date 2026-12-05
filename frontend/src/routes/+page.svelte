<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import SeoHead from '#lib/seo/SeoHead.svelte';

	let { data } = $props();

	// The query goes along: `/?q=` is the short link to the map's full search.
	onMount(() => {
		void goto(`/b/399/Earth${page.url.search}`, { replaceState: true });
	});
</script>

<!-- Server-rendered meta for crawlers; the reader goes on to the map. -->
{#if data.seo}
	<SeoHead seo={data.seo} />
{/if}
