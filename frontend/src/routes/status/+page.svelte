<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import SitePage from '../../components/nav/SitePage.svelte';
	import SitePending from '../../components/nav/SitePending.svelte';
	import StatusReport from '../../components/status/StatusReport.svelte';
	import type { Status } from '#lib/status/status-payload.ts';

	interface Props {
		data: { status: Promise<Status> };
	}

	let { data }: Props = $props();
</script>

<svelte:head>
	<title>{m.status_page_title()} - {m.page_title()}</title>
</svelte:head>

<SitePage current="status" title={m.status_page_title()}>
	{#await data.status}
		<SitePending rows={10} />
	{:then status}
		<StatusReport {status} />
	{/await}
</SitePage>
