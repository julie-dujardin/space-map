<script lang="ts">
	import { refreshAll } from '$app/navigation';
	import * as m from '#lib/paraglide/messages.js';
	import LoadError from '../../components/LoadError.svelte';
	import SitePage from '../../components/nav/SitePage.svelte';
	import SitePending from '../../components/nav/SitePending.svelte';
	import CreditList from '../../components/credits/CreditList.svelte';
	import { streamed } from '#lib/state/streamed.svelte.ts';
	import type { Credits } from '#lib/credits/credits-payload.ts';
	import type { ObjectKind } from '#lib/about/data-payload.ts';
	import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';
	import { fetchStarCatalogueCredits } from '#lib/credits/star-sources.ts';
	import { fetchDeepSkyCredits } from '#lib/fetch/extrasolar/skycultures.ts';
	import { fetchNestCredits } from '#lib/scene/dust/nest.ts';
	import { eachSourceOnce, fetchGlowCredits } from '#lib/scene/glow/credits.ts';

	interface Props {
		data: { credits: Promise<Credits>; objects: Promise<ObjectKind[]> };
	}

	let { data }: Props = $props();
	const credits = streamed<Credits>(() => data.credits);
	// The star catalogues, the sky cultures, the dust and the glow credit themselves in their exports' metadata.
	const starCredits = $derived.by(() => {
		// A fetcher gives no credit where its file does not load, so each load of
		// the page asks again.
		void data.credits;
		return Promise.all([
			fetchStarCatalogueCredits(),
			fetchDeepSkyCredits(),
			fetchNestCredits(),
			fetchGlowCredits()
		]).then((lists) => eachSourceOnce(lists.flat()));
	});
	const stars = streamed<ExtrasolarCredit[]>(() => starCredits);
	const objects = streamed<ObjectKind[]>(() => data.objects);
</script>

<svelte:head>
	<title>{m.credits_page_title()} - {m.page_title()}</title>
</svelte:head>

<SitePage current="credits" title={m.credits_page_title()}>
	{#if credits.value}
		<CreditList credits={credits.value} stars={stars.value ?? []} objects={objects.value ?? []} />
	{:else if credits.error}
		<LoadError onretry={refreshAll} />
	{:else}
		<SitePending lead={false} rows={12} />
	{/if}
</SitePage>
