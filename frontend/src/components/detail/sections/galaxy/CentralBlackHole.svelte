<!-- The central black hole of a galaxy: a link to its page, with its mass. -->
<script lang="ts">
	import { getContext } from 'svelte';
	import * as m from '#lib/paraglide/messages.js';
	import MemberRow from '../../members/MemberRow.svelte';
	import Section from '../kit/Section.svelte';
	import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
	import type { ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
	import { starPageName } from '#lib/fetch/extrasolar/star-name.ts';
	import { targetClick, targetHref } from '#lib/state/focus-link.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusFeature, FocusObject } from '#lib/state/focusable.ts';
	import { CARD_FIGURES, solarMassValue } from './place-rows';
	import { centralHoleRow } from '../star/compact-rows';
	import { float32Value } from '../star/star-rows';

	interface Props {
		/** The record of the hole. */
		hole: ExtrasolarRecord;
	}

	let { hole }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');
	const focusFeature = getContext<FocusFeature | undefined>('focusFeature');

	let name = $state.raw<string | null>(null);
	$effect(() => {
		const current = hole;
		name = null;
		let live = true;
		starPageName(current).then(
			(found) => {
				if (live && found) name = found;
			},
			(e: unknown) => console.warn(`[galaxy] no name of central black hole ${current.id}:`, e)
		);
		return () => {
			live = false;
		};
	});

	let mass = $derived.by(() => {
		const row = centralHoleRow(hole);
		const value = row && float32Value(row.number('mass'));
		return value ? solarMassValue(value, null, null, CARD_FIGURES).value : null;
	});
	let target = $derived({ id: extrasolarObjectId(hole.id) });
</script>

{#snippet list()}
	{#if name}
		<ul class="flex flex-col">
			<MemberRow
				{name}
				valuesClass="tabular-nums"
				href={targetHref(appState, target, name)}
				onclick={targetClick({ appState, focusObject, focusFeature }, target, name)}
			>
				{#if mass}<span>{mass}</span>{/if}
			</MemberRow>
		</ul>
	{/if}
{/snippet}

{#if name}
	<Section title={m.galaxy_section_central_black_hole()} header={list} />
{/if}
