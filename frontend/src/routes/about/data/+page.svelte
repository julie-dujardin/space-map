<script lang="ts">
	import { refreshAll } from '$app/navigation';
	import * as m from '#lib/paraglide/messages.js';
	import LoadError from '../../../components/LoadError.svelte';
	import SitePage from '../../../components/nav/SitePage.svelte';
	import SitePending from '../../../components/nav/SitePending.svelte';
	import DataReport from '../../../components/about/DataReport.svelte';
	import { streamed } from '#lib/state/streamed.svelte.ts';
	import type { AboutData } from '#lib/about/data-payload.ts';
	import type { Credits } from '#lib/credits/credits-payload.ts';
	import { fetchStarCatalogueCredits, referenceCount } from '#lib/credits/star-sources.ts';

	interface Props {
		data: { report: Promise<AboutData>; credits: Promise<Credits> };
	}

	let { data }: Props = $props();
	const report = streamed<AboutData>(() => data.report);
	// The star metadata is cached for the whole app, so it is not fetched in the load.
	const counted = $derived(
		Promise.all([data.credits, fetchStarCatalogueCredits()]).then(([credits, stars]) =>
			referenceCount(credits, stars)
		)
	);
	const references = streamed<number>(() => counted);
</script>

<svelte:head>
	<title>{m.about_data_page_title()} - {m.page_title()}</title>
</svelte:head>

<SitePage current="data" title={m.about_data_page_title()}>
	{#if report.value}
		<DataReport data={report.value} references={references.value} />
	{:else if report.error}
		<LoadError onretry={refreshAll} />
	{:else}
		<SitePending rows={12} />
	{/if}
</SitePage>
