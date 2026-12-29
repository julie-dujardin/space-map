<!--
  What is credited, then who for. With one source the whole line is its link;
  with several, each name links to its own.
-->
<script lang="ts">
	import ExternalLinkIcon from '@lucide/svelte/icons/external-link';
	import type { CreditSource } from '#lib/credits/credit-works.ts';

	interface Props {
		label: string;
		sources: readonly CreditSource[];
		license?: string;
		/** Marks a link that leaves the map. */
		icon?: boolean;
	}

	let { label, sources, license, icon = false }: Props = $props();

	const LINK = 'text-foreground hover:underline underline-offset-2';
</script>

{#if sources.length === 1}
	{@const { href, name } = sources[0]}
	<a
		{href}
		target="_blank"
		rel="noopener noreferrer"
		class="{LINK} {icon ? 'inline-flex items-baseline gap-1' : ''}"
	>
		<span
			>{label}{#if name}<span class="text-muted-foreground">&nbsp;— {name}</span>{/if}</span
		>
		{#if icon}<ExternalLinkIcon class="size-3 shrink-0 self-center" />{/if}
	</a>
{:else}
	<span class="text-foreground">{label}</span>
	<span class="text-muted-foreground">
		—
		{#each sources as { href, name }, i (`${href}\u0000${name}`)}{#if i}<span class="mx-1">·</span
				>{/if}<a {href} target="_blank" rel="noopener noreferrer" class={LINK}>{name}</a
			>{/each}</span
	>
{/if}
{#if license}<span class="text-muted-foreground"> · {license}</span>{/if}
