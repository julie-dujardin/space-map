<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import SitePage from '../../../components/nav/SitePage.svelte';
	import SitePending from '../../../components/nav/SitePending.svelte';
	import DataReport from '../../../components/about/DataReport.svelte';
	import { streamed } from '#lib/state/streamed.svelte.ts';
	import type { AboutData } from '#lib/about/data-payload.ts';
	import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';
	import type { Credits } from '#lib/credits/credits-payload.ts';
	import { fetchStarCatalogueCredits, referenceCount } from '#lib/credits/star-sources.ts';

	interface Props {
		data: { report: Promise<AboutData>; credits: Promise<Credits> };
	}

	let { data }: Props = $props();
	// The star metadata is cached for the whole app, so it is not fetched in the load.
	const catalogues = fetchStarCatalogueCredits();
	const counted = $derived(
		Promise.all([data.credits, catalogues]).then(([credits, stars]) =>
			referenceCount(credits, stars)
		)
	);
	const references = streamed<number>(() => counted);
	const stars = streamed<ExtrasolarCredit[]>(() => catalogues);
</script>

<svelte:head>
	<title>{m.about_data_page_title()} - {m.page_title()}</title>
</svelte:head>

<SitePage current="data" title={m.about_data_page_title()}>
	{#await data.report}
		<SitePending rows={12} />
	{:then report}
		<DataReport data={report} references={references.value} credits={stars.value ?? []} />
	{/await}
</SitePage>
