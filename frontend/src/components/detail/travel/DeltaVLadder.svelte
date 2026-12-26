<!--
  The Δv ladder: a stacked bar of a route's burns, widths proportional to Δv.
  Coasts carry no Δv so never appear — this is a budget, not a timeline.
  Segments get a gap and their own labelled figure below, so identity never
  rests on colour alone.
-->
<script lang="ts">
	import type { LegKind, RouteLeg } from '#lib/math/travel/index.ts';
	import { formatDv } from '#lib/travel/format.ts';
	import { legLabel } from './leg-labels';

	const VIOLET = 'light-dark(#5a3fb8, #7d63d9)';
	const PALE_VIOLET = 'light-dark(#a893e8, #bbaaee)';
	const GREEN = 'light-dark(#1baf7a, #199e70)';
	const CRIMSON = 'light-dark(#991451, #a6255c)';

	/** Categorical slots validated on both surfaces for CVD separation between
	 *  the burns that can touch. Null for a leg that never carries Δv. */
	const LEG_COLOR: Record<LegKind, string | null> = {
		ascent: 'light-dark(#2a78d6, #3987e5)',
		injection: 'light-dark(#eb6834, #d95926)',
		cruise: null,
		assist: 'light-dark(#7141b0, #7f51c1)',
		capture: GREEN,
		// The insertion at a craft, which has no well: a trip has one or the other.
		rendezvous: GREEN,
		'turn-out': CRIMSON,
		'turn-in': CRIMSON,
		'aero-pass': null,
		aerobrake: null,
		lower: 'light-dark(#886108, #8b5014)',
		raise: 'light-dark(#bc4c9c, #cd5cac)',
		descent: 'light-dark(#eda100, #c98500)',
		// One drive, one hue: boost and brake are the same burn flipped, told apart
		// by lightness, which survives colour blindness. So are the three stretches
		// of a spiral.
		boost: VIOLET,
		brake: PALE_VIOLET,
		'powered-cruise': 'light-dark(#6f4fd0, #8f78e0)',
		'spiral-out': 'light-dark(#4a3a91, #6350b5)',
		'spiral-in': PALE_VIOLET
	};

	interface Props {
		legs: RouteLeg[];
		/** Drop the legend where the caller already lists the steps. */
		showLegend?: boolean;
	}
	let { legs, showLegend = true }: Props = $props();

	let burns = $derived(legs.filter((leg) => leg.dvKms > 0));
	let total = $derived(burns.reduce((sum, leg) => sum + leg.dvKms, 0));
</script>

<div class="flex flex-col gap-2">
	<div class="flex h-2.5 w-full gap-0.5 overflow-hidden">
		{#each burns as leg (leg.kind)}
			<div
				class="h-full first:rounded-s-sm last:rounded-e-sm"
				style="width: {total > 0 ? (leg.dvKms / total) * 100 : 0}%; background: {LEG_COLOR[
					leg.kind
				]}"
			></div>
		{/each}
	</div>

	{#if showLegend}
		<dl class="grid grid-cols-[auto_1fr_auto] items-baseline gap-x-2 gap-y-1 text-xs">
			{#each burns as leg (leg.kind)}
				<span
					class="size-2 shrink-0 self-center rounded-[2px]"
					style="background: {LEG_COLOR[leg.kind]}"
				></span>
				<dt class="text-muted-foreground min-w-0 truncate">{legLabel(leg.kind)}</dt>
				<dd class="tabular-nums">{formatDv(leg.dvKms)}</dd>
			{/each}
		</dl>
	{/if}
</div>
