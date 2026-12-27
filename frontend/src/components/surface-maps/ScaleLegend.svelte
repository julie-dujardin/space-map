<!-- What the colours of the surface map in view stand for. -->
<script lang="ts" module>
	/** The reader's last pick for the list of units, for the session. */
	let unitsOpen = $state<boolean>();
</script>

<script lang="ts">
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';
	import InfoIcon from '@lucide/svelte/icons/info';
	import * as Collapsible from '#lib/components/ui/collapsible/index.js';
	import * as Popover from '#lib/components/ui/popover/index.js';
	import { ScrollArea } from '#lib/components/ui/scroll-area/index.js';
	import { isCoarsePointer } from '#lib/device.ts';
	import type { MapScale, NumericScale, WordScale } from '#lib/fetch/surface-maps.ts';
	import { ltrIsolate } from '#lib/format/bidi.ts';
	import { formatNumber, formatUnit, ucfirst } from '#lib/format/quantities.ts';
	import { scaleEndLabel } from '#lib/format/surface-map.ts';
	import { isNumeric, rampRange } from '#lib/scene/objects/surface/colour-ramp.ts';
	import Hinted from '../detail/sections/kit/Hinted.svelte';
	import { scaleTicks } from './scale-ticks';

	interface Props {
		title: string;
		/** What the title means. */
		hint?: string;
		scale: MapScale;
		/** The list of units starts closed. */
		phone: boolean;
	}
	let { title, hint, scale, phone }: Props = $props();

	/** A finger cannot hover, so a button opens the hint. */
	const tapHint = $derived(isCoarsePointer() ? hint : undefined);

	function gradient(ramp: NumericScale | WordScale): string {
		if (!isNumeric(ramp)) return ramp.colours.join(', ');
		const [low, high] = rampRange(ramp);
		return ramp.stops
			.map(([value, colour]) => `${colour} ${((value - low) / (high - low)) * 100}%`)
			.join(', ');
	}

	const labelsOf = (ramp: NumericScale | WordScale): { text: string; at: number }[] =>
		isNumeric(ramp)
			? scaleTicks(ramp).map(({ value, at }) => ({ text: ltrIsolate(formatNumber(value)), at }))
			: ramp.ends.map((end, at) => ({ text: scaleEndLabel(end), at }));

	const unit = $derived(isNumeric(scale) && scale.unit ? formatUnit(scale.unit, true) : '');
</script>

{#snippet heading(inButton: boolean)}
	<span class="truncate pb-0.5 text-white">
		{#if hint && !tapHint}<Hinted text={title} {hint} inLink={inButton} />{:else}{title}{/if}
	</span>
{/snippet}

{#snippet info()}
	{#if tapHint}
		<Popover.Root>
			<Popover.Trigger
				class="pointer-events-auto relative shrink-0 cursor-pointer after:absolute after:-inset-x-2.5 after:-inset-y-4"
				aria-label={tapHint}
			>
				<InfoIcon class="size-3.5" aria-hidden="true" />
			</Popover.Trigger>
			<Popover.Content side="top" collisionPadding={8} class="w-60 text-xs"
				>{tapHint}</Popover.Content
			>
		</Popover.Root>
	{/if}
{/snippet}

<figure
	class="flex w-44 flex-col gap-1 rounded-lg bg-black/40 px-2.5 py-2 text-xs text-white/70 backdrop-blur-md {'classes' in
	scale
		? 'md:w-64'
		: 'md:w-56'}"
>
	{#if 'classes' in scale}
		<Collapsible.Root
			class="group pointer-events-auto"
			bind:open={() => unitsOpen ?? !phone, (next) => (unitsOpen = next)}
		>
			<!-- The trigger fills the row from behind, so the info button can sit
			     beside the title. -->
			<div class="relative isolate flex items-center gap-1.5 max-md:-my-2 max-md:min-h-11">
				<Collapsible.Trigger
					class="flex min-w-0 cursor-pointer text-start after:absolute after:inset-0 after:-z-10"
				>
					{@render heading(true)}
				</Collapsible.Trigger>
				{@render info()}
				<ChevronDownIcon
					class="pointer-events-none ms-auto size-3.5 shrink-0 text-white transition-transform group-data-[state=open]:rotate-180"
					aria-hidden="true"
				/>
			</div>
			<Collapsible.Content>
				<ScrollArea class="mt-1.5 flex flex-col" viewportClasses="max-h-[30dvh] md:max-h-[40dvh]">
					<!-- The publications name their units in English. -->
					<ul class="flex flex-col gap-1.5 pe-3 text-2xs leading-tight" lang="en" dir="ltr">
						{#each scale.classes as { colour, label }, i (i)}
							<li class="flex gap-1.5">
								<span class="mt-px size-2.5 shrink-0 rounded-xs" style:background={colour}></span>
								{ucfirst(label)}
							</li>
						{/each}
					</ul>
				</ScrollArea>
			</Collapsible.Content>
		</Collapsible.Root>
	{:else}
		<figcaption class="flex flex-wrap justify-between gap-x-2">
			<span class="pointer-events-auto flex max-w-full min-w-0 items-center gap-1.5">
				{@render heading(false)}
				{@render info()}
			</span>
			{#if unit}<span class="shrink-0" dir="ltr">{unit}</span>{/if}
		</figcaption>
		<!-- Low to high runs left to right in every language, as the numbers do. -->
		<div dir="ltr">
			<div
				class="h-2 rounded-full"
				style:background="linear-gradient(to right, {gradient(scale)})"
				aria-hidden="true"
			></div>
			<div class="relative mt-1 h-3.5 tabular-nums">
				{#each labelsOf(scale) as { text, at } (at)}
					<span
						class="absolute whitespace-nowrap text-2xs"
						style:left="{at * 100}%"
						style:translate="{at * -100}%">{text}</span
					>
				{/each}
			</div>
		</div>
	{/if}
</figure>
