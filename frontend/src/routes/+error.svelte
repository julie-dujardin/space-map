<script lang="ts">
	import { page } from '$app/state';
	import * as m from '#lib/paraglide/messages.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import ReloadButton from '../components/ReloadButton.svelte';
	import SitePage from '../components/nav/SitePage.svelte';

	// The message of the error is for the log, not for the reader.
	const isNotFound = $derived(page.status === 404);
	const title = $derived(isNotFound ? m.error_page_404_title() : m.error_page_title());
</script>

<svelte:head>
	<title>{title} - {m.page_title()}</title>
	<meta name="robots" content="noindex" />
</svelte:head>

<!-- No `current`: the row lists no page for an error. -->
<SitePage {title}>
	<p class="-mt-6 text-xs text-muted-subtle tabular-nums">{page.status}</p>
	<p class="mt-6 max-w-prose text-sm leading-relaxed text-muted-foreground">
		{isNotFound ? m.error_page_404_body() : m.error_page_body()}
	</p>
	<div class="mt-8 flex flex-wrap items-center gap-3">
		{#if page.status >= 500}
			<ReloadButton />
		{/if}
		<Button href="/" size="lg" variant={isNotFound ? 'default' : 'outline'} class="px-4">
			{m.error_page_open_map()}
		</Button>
		<Button href="/about" size="lg" variant="outline" class="px-4">{m.nav_about()}</Button>
	</div>
</SitePage>
