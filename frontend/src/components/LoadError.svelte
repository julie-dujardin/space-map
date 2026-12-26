<!-- What stands in the place of content that did not load: what is missing, and
     a way to ask for it again. -->
<script lang="ts">
	import type { ClassValue } from 'svelte/elements';
	import * as m from '#lib/paraglide/messages.js';
	import { Button } from '#lib/components/ui/button/index.js';

	interface Props {
		title?: string;
		body?: string;
		onretry: () => void;
		/** Spacing around the block, for the place it stands in. */
		class?: ClassValue;
	}

	let {
		title = m.detail_error_title(),
		body = m.detail_error_body(),
		onretry,
		class: spacing = 'px-4 py-16'
	}: Props = $props();
</script>

<div role="alert" class={['flex flex-col items-center gap-3 text-center', spacing]}>
	<div class="flex max-w-xs flex-col gap-1">
		<p class="text-sm font-medium text-foreground">{title}</p>
		<p class="text-xs text-muted-foreground">{body}</p>
	</div>
	<Button variant="secondary" size="sm" onclick={onretry}>{m.retry()}</Button>
</div>
