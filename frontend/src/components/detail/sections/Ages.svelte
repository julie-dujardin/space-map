<script lang="ts">
	/**
	 * The ages that papers give of the body. A row names what its age dates:
	 * a formation age, a core formation time and a surface age are different
	 * facts.
	 */
	import * as m from '#lib/paraglide/messages.js';
	import type { GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
	import { ucfirst } from '#lib/format/quantities.ts';
	import Section from './kit/Section.svelte';
	import Row from './kit/Row.svelte';
	import { ageRows } from './kit/body-rows';

	interface Props {
		global: GlobalObjectData | null;
	}

	let { global }: Props = $props();

	let rows = $derived(ageRows(global?.ages));
</script>

{#if rows.length}
	<Section title={ucfirst(m.body_age())}>
		{#each rows as row (row.label)}
			<Row
				label={row.label}
				tooltip={row.tooltip}
				value={row.value}
				valueTooltip={row.valueTooltip}
			/>
		{/each}
	</Section>
{/if}
