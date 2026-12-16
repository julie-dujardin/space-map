<!-- An extrasolar object's values, grouped by meaning. -->
<script lang="ts">
	import { getContext } from 'svelte';
	import * as m from '#lib/paraglide/messages.js';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import { tabHref } from '#lib/state/focus-link.ts';
	import { isModifiedClick } from '#lib/modified-click.ts';
	import Section from '../kit/Section.svelte';
	import TemperatureScale from '../kit/TemperatureScale.svelte';
	import StarRowList from './StarRowList.svelte';
	import type { StarSection } from './star-rows';

	interface Props {
		sections: StarSection[];
	}

	let { sections }: Props = $props();

	const appState = getContext<AppState>('appState');
	let structureHref = $derived(tabHref(appState, 'structure'));

	function openStructure(e: MouseEvent) {
		if (isModifiedClick(e)) return;
		e.preventDefault();
		appState.setTab('structure');
	}
</script>

{#each sections as section (section.key)}
	{#snippet rowList()}
		<StarRowList rows={section.rows} />
	{/snippet}
	{#snippet scale()}
		{#if section.temperature}
			<TemperatureScale
				temperatures={section.temperature.temperatures}
				valueTooltip={section.temperature.valueTooltip}
				estimatedNote={section.temperature.estimatedNote}
			/>
		{/if}
	{/snippet}
	{#snippet notes()}
		<dl class="flex flex-col gap-2.5 text-sm">
			{#each section.notes ?? [] as note (note.label)}
				<div class="flex flex-col gap-1">
					<dt class="text-muted-foreground">{note.label}</dt>
					<dd>
						{#if note.items.length === 1}
							<p class="text-xs leading-relaxed">{note.items[0]}</p>
						{:else}
							<ul class="flex list-disc flex-col gap-1 ps-4 text-xs leading-relaxed">
								{#each note.items as item, i (i)}
									<li>{item}</li>
								{/each}
							</ul>
						{/if}
					</dd>
				</div>
			{/each}
		</dl>
	{/snippet}
	<!-- Section leaves space for each snippet it gets, so it gets only the ones with content. -->
	<Section
		title={section.title}
		activateHref={section.structure ? structureHref : undefined}
		onActivate={section.structure ? openStructure : undefined}
		activateLabel={section.structure ? m.structure_see_layers() : undefined}
		children={section.rows.length ? rowList : undefined}
		footer={section.temperature ? scale : section.notes?.length ? notes : undefined}
	/>
{/each}
