<!-- Text with a tooltip, marked by a dotted underline. A span, so it can sit
     inside a link. -->
<script lang="ts">
	import * as Tooltip from '#lib/components/ui/tooltip/index.js';

	interface Props {
		text: string;
		hint: string;
		/** In a link the span takes no focus, so the link stays the one tab stop. */
		inLink?: boolean;
	}

	let { text, hint, inLink = false }: Props = $props();
</script>

<Tooltip.Root>
	<Tooltip.Trigger>
		{#snippet child({ props })}
			<span
				class="cursor-help decoration-dotted underline underline-offset-2"
				{...inLink ? { ...props, tabindex: undefined } : props}
			>
				{text}
			</span>
		{/snippet}
	</Tooltip.Trigger>
	<Tooltip.Content>{hint}</Tooltip.Content>
</Tooltip.Root>
