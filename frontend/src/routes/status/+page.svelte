<script lang="ts">
	import { refreshAll } from '$app/navigation';
	import * as m from '#lib/paraglide/messages.js';
	import LoadError from '../../components/LoadError.svelte';
	import SitePage from '../../components/nav/SitePage.svelte';
	import SitePending from '../../components/nav/SitePending.svelte';
	import StatusReport from '../../components/status/StatusReport.svelte';
	import { streamed } from '#lib/state/streamed.svelte.ts';
	import type { Status } from '#lib/status/status-payload.ts';

	interface Props {
		data: { status: Promise<Status> };
	}

	let { data }: Props = $props();
	const status = streamed<Status>(() => data.status);
</script>

<svelte:head>
	<title>{m.status_page_title()} - {m.page_title()}</title>
</svelte:head>

<SitePage current="status" title={m.status_page_title()}>
	{#if status.value}
		<StatusReport status={status.value} />
	{:else if status.error}
		<LoadError onretry={refreshAll} />
	{:else}
		<SitePending rows={10} />
	{/if}
</SitePage>
