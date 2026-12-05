<script lang="ts">
	import { ucfirst } from '#lib/format/quantities.ts';
	import Hinted from './Hinted.svelte';
	import type { Snippet } from 'svelte';

	interface Props {
		label: string;
		/** What the label means — a definition of the quantity, the same for
		 *  every body that has this row. */
		tooltip?: string;
		value?: string;
		/** What this particular number is: its published width, the survey it
		 *  belongs to, what it comes to against Earth. Hangs off the value
		 *  because it changes with the value. */
		valueTooltip?: string;
		/** Keeps the value on one line, such as a catalogue number. The label
		 *  wraps instead. */
		whole?: boolean;
		/** A word after the value on how it was had: assumed, estimated. */
		note?: string;
		/** The colour class of a dot before the value that grades it, as on a
		 *  stat card. */
		dot?: string;
		/** The label is a name, kept as written: "exoplanet.eu". */
		labelIsName?: boolean;
		children?: Snippet;
	}

	let {
		label,
		tooltip,
		value,
		valueTooltip,
		whole = false,
		note,
		dot,
		labelIsName = false,
		children
	}: Props = $props();

	let shownLabel = $derived(labelIsName ? label : ucfirst(label));
</script>

<dt class="text-muted-foreground">
	{#if tooltip}
		<Hinted text={shownLabel} hint={tooltip} />
	{:else}
		{shownLabel}
	{/if}
</dt>
<dd class="text-end [overflow-wrap:anywhere] {whole ? 'min-w-max' : 'min-w-0'}">
	{#if dot}<span class="me-1.5 inline-block size-1.5 rounded-full align-middle {dot}"></span>{/if}
	{#if children}
		{@render children()}
	{:else if valueTooltip && value}
		<Hinted text={value} hint={valueTooltip} />
	{:else}
		{value}
	{/if}
	{#if note}<span class="text-muted-foreground ms-1 text-xs whitespace-nowrap">{note}</span>{/if}
</dd>
