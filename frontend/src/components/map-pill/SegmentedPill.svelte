<!--
  Map chrome rather than a panel setting, because what it changes is the
  picture. On its face rather than behind a menu, because it is which of two
  pictures you are looking at, not a setting you set once.
-->
<script lang="ts" generics="T">
	import CheckIcon from '@lucide/svelte/icons/check';
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';
	import * as Popover from '#lib/components/ui/popover/index.js';
	import * as m from '#lib/paraglide/messages.js';
	import type { PillMenuGroup, PillOption } from './pill-option';

	interface Props {
		/** Names the group, and leads the segments inside the same pill. */
		label: string;
		/** A word or two standing in for `label` on a phone, where the full phrase
		 *  is wider than the control it names. Omitted, the phone shows none. */
		shortLabel?: string;
		/** `shortLabel` stays on the narrowest phones too, in place of the icons:
		 *  the options mean nothing without it. */
		alwaysLabelled?: boolean;
		options: PillOption<T>[];
		value: T;
		onSelect: (value: T) => void;
	}
	let { label, shortLabel, alwaysLabelled = false, options, value, onSelect }: Props = $props();

	/** The option whose menu is open. */
	let open = $state.raw<T | null>(null);

	/** Where the pill is too wide, the segments with a short form give way, or
	 *  the label where there are none. */
	const segmentsYield = $derived(options.some((option) => option.shortLabel));
	const labelFit = $derived(segmentsYield ? 'shrink-0 whitespace-nowrap' : 'truncate');

	const segment = (option: PillOption<T>, active: boolean): string =>
		`flex ${option.shortLabel ? 'min-w-0' : 'shrink-0'} cursor-pointer items-center gap-1.5 rounded-full px-3 py-1.5 text-xs transition-colors ${
			active ? 'bg-white font-medium text-black' : 'text-white/70 hover:text-white'
		}`;
</script>

{#snippet face(option: PillOption<T>)}
	<option.Icon class="size-3.5 shrink-0 {alwaysLabelled ? 'max-[359px]:hidden' : ''}" />
	{#if option.shortLabel}
		<span class="truncate md:hidden">{option.shortLabel}</span>
		<span class="hidden truncate md:inline">{option.label}</span>
	{:else}
		{option.label}
	{/if}
{/snippet}

{#snippet choices(groups: PillMenuGroup<T>[])}
	{#each groups as group, i (i)}
		{#if group.label}
			<div class="text-muted-foreground px-2 pt-1.5 pb-0.5 text-2xs font-semibold">
				{group.label}
			</div>
		{/if}
		{#each group.items as item (item.value)}
			<button
				type="button"
				aria-pressed={item.selected}
				onclick={() => {
					onSelect(item.value);
					open = null;
				}}
				class="hover:bg-muted flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-start text-sm transition-colors max-md:min-h-11 {item.selected
					? 'bg-muted'
					: ''}"
			>
				<span class="flex-1">{item.label}</span>
				{#if item.selected}<CheckIcon class="size-3.5 shrink-0" aria-hidden="true" />{/if}
			</button>
		{/each}
	{/each}
{/snippet}

<!-- Below md the label shrinks to `shortLabel`, and off the narrowest phones
     goes unless `alwaysLabelled`: most options carry themselves, a clipped
     phrase doesn't. -->
<div
	class="pointer-events-auto inline-flex max-w-full items-center rounded-full bg-black/40 backdrop-blur-md"
>
	{#if shortLabel}
		<span
			class="{labelFit} ps-3.5 pe-3 text-xs text-white/60 md:hidden {alwaysLabelled
				? 'inline'
				: 'hidden min-[360px]:inline'}"
			aria-hidden="true"
		>
			{shortLabel}
		</span>
	{/if}
	<span class="hidden {labelFit} ps-3.5 pe-3 text-xs text-white/60 md:inline" aria-hidden="true">
		{label}
	</span>
	<span
		class="h-4 w-px shrink-0 bg-white/15 md:inline-block {!shortLabel
			? 'hidden'
			: alwaysLabelled
				? 'inline-block'
				: 'hidden min-[360px]:inline-block'}"
	></span>
	<!-- Named by the group rather than by the visible label, so a screen reader
	     hears it once. No glass of its own: it is already on the pill's. -->
	<div
		class="inline-flex items-center gap-0.5 rounded-full p-0.5 {segmentsYield ? 'min-w-0' : ''}"
		role="group"
		aria-label={label}
	>
		<!-- By place: the value of a segment with a menu changes with the pick. -->
		{#each options as option, i (i)}
			{@const active = option.value === value}
			{#if option.menu}
				<Popover.Root
					bind:open={() => open === option.value, (next) => (open = next ? option.value : null)}
				>
					<Popover.Trigger title={option.description} class={segment(option, active)}>
						{@render face(option)}
						<!-- A menu button has no pressed state of its own. -->
						{#if active}<span class="sr-only">, {m.surface_maps_shown()}</span>{/if}
						<ChevronDownIcon
							class="size-3.5 shrink-0 transition-transform {open === option.value
								? 'rotate-180'
								: ''}"
							aria-hidden="true"
						/>
					</Popover.Trigger>
					<Popover.Content
						align="end"
						sideOffset={6}
						class="flex w-auto min-w-44 flex-col gap-0 p-1"
					>
						{@render choices(option.menu)}
					</Popover.Content>
				</Popover.Root>
			{:else}
				<button
					type="button"
					aria-pressed={active}
					title={option.description}
					onclick={() => onSelect(option.value)}
					class={segment(option, active)}
				>
					{@render face(option)}
				</button>
			{/if}
		{/each}
	</div>
</div>
