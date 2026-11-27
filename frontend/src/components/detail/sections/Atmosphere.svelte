<script lang="ts">
	import { getContext } from 'svelte';
	import * as m from '#lib/paraglide/messages.js';
	import * as Tooltip from '#lib/components/ui/tooltip/index.js';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
	import { atmosphereNote, atmosphereTypeName } from '#lib/charts/atmosphere-layers.ts';
	import { structureLink } from '#lib/charts/structure-link.ts';
	import { tabHref } from '#lib/state/focus-link.ts';
	import { isModifiedClick } from '#lib/modified-click.ts';
	import { formatPressure, pressureLevelLabel, formatEarthRatio } from '#lib/format/pressure.ts';
	import { ucfirst } from '#lib/format/quantities.ts';
	import { ltrIsolate } from '#lib/format/bidi.ts';
	import Section from './kit/Section.svelte';
	import Row from './kit/Row.svelte';
	import AtmosphereComposition from './kit/AtmosphereComposition.svelte';

	interface Props {
		global: GlobalObjectData | null;
	}

	let { global }: Props = $props();

	const appState = getContext<AppState>('appState');

	let atmosphere = $derived(global?.atmosphere);
	let pressure = $derived(atmosphere?.pressure);
	let note = $derived(atmosphereNote(atmosphere?.note));

	let link = $derived(structureLink(global));
	let structureHref = $derived(link ? tabHref(appState, 'structure') : undefined);
	let linkLabel = $derived(link?.layers ? m.structure_see_layers() : m.structure_see_more());

	function openStructure(e: MouseEvent) {
		if (isModifiedClick(e)) return;
		e.preventDefault();
		appState.setTab('structure');
	}

	// Sixteen orders of magnitude of pressure mean nothing on their own; Earth
	// is the ruler everyone carries. Null on Earth itself, where it would read
	// "100% of Earth".
	let earthRatio = $derived(pressure ? formatEarthRatio(pressure.pa) : null);
</script>

{#if atmosphere}
	<Section
		title={m.atmosphere()}
		activateHref={structureHref}
		onActivate={openStructure}
		activateLabel={linkLabel}
	>
		{#snippet header()}
			<AtmosphereComposition composition={atmosphere.composition} />
		{/snippet}

		<Row
			label={m.atmosphere_classification()}
			value={ucfirst(atmosphereTypeName(atmosphere.type))}
		/>
		{#if note}
			<dd class="text-muted-foreground col-span-2 -mt-1.5 text-xs leading-snug">{note}</dd>
		{/if}
		{#if pressure}
			{@const reading = ltrIsolate(
				`${pressure.qualifier === 'upper_limit' ? '<' : '≈'} ${formatPressure(pressure.pa)}`
			)}
			<Row label={pressureLevelLabel(pressure.level)}>
				{#if earthRatio}
					<Tooltip.Root>
						<Tooltip.Trigger>
							{#snippet child({ props })}
								<span
									class="cursor-help tabular-nums underline decoration-dotted underline-offset-2"
									{...props}>{reading}</span
								>
							{/snippet}
						</Tooltip.Trigger>
						<Tooltip.Content>{earthRatio}</Tooltip.Content>
					</Tooltip.Root>
				{:else}
					<span class="tabular-nums">{reading}</span>
				{/if}
			</Row>
		{/if}
	</Section>
{/if}
