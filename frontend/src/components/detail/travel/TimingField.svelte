<!--
  When the trip goes, as one control: the closed field states the answer in
  full — "Leave now", "Depart Dec 15, 2026", "Arrive by Dec 15, 2026" — and
  opens on the three modes with a calendar under the two that need one.

  One control rather than a mode beside a date pill: the mode named the date's
  meaning and the pill repeated it, and a date that only some modes carry made
  the line change width as the mode changed.
-->
<script lang="ts">
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';
	import { onMount } from 'svelte';
	import { type DateValue } from '@internationalized/date';
	import * as Popover from '#lib/components/ui/popover/index.ts';
	import * as Tabs from '#lib/components/ui/tabs/index.ts';
	import { Calendar } from '#lib/components/ui/calendar/index.ts';
	import { loadPickerRange, pickerRange } from '#lib/time/picker-range.svelte.ts';
	import { formatJulianDate } from '#lib/format/date.ts';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import * as m from '#lib/paraglide/messages.js';
	import type { TimeMode } from '#lib/travel/trip.ts';
	import { jdToCalendarDate, pickerBounds } from '../../time/clock-pickers';
	import { dateToJD, jdToDate } from '#lib/time/jd.ts';
	import { getSettings } from '#lib/state/settings.svelte.ts';
	import { localeWithCalendar } from '#lib/time/calendars/index.ts';
	import { fromPickerDate } from '#lib/time/calendars/picker.ts';

	interface Props {
		mode: TimeMode;
		/** The chosen date. The caller seeds it, so the calendar is never empty. */
		jd: number;
		onModeChange: (mode: TimeMode) => void;
		onDateChange: (jd: number) => void;
	}
	let { mode, jd, onModeChange, onDateChange }: Props = $props();

	onMount(loadPickerRange);

	let open = $state(false);
	// The grid is the reader's calendar's, as the label above it is.
	const calendar = $derived(getSettings().resolvedCalendar);
	const bounds = $derived(pickerBounds(pickerRange(), calendar));
	let value = $derived<DateValue | undefined>(jdToCalendarDate(jd, calendar));
	let placeholder = $state<DateValue | undefined>(undefined);

	const TABS: { value: TimeMode; label: string }[] = [
		{ value: 'now', label: m.travel_time_now() },
		{ value: 'depart', label: m.travel_time_depart() },
		{ value: 'arrive', label: m.travel_time_arrive() }
	];

	// The whole sentence, so the trip's timing reads off the closed field.
	let label = $derived(
		mode === 'now'
			? m.travel_time_now()
			: mode === 'depart'
				? m.travel_time_depart_date({ date: formatJulianDate(jd) })
				: m.travel_time_arrive_date({ date: formatJulianDate(jd) })
	);

	function chooseMode(next: TimeMode) {
		onModeChange(next);
		// "Now" has nothing left to ask; the other two have a date to pick.
		if (next === 'now') open = false;
	}

	function pick(next: DateValue | undefined) {
		if (!next) return;
		// Keep the time of day the trip already carries; only the date is picked.
		const { year, month, day } = fromPickerDate(next);
		const d = jdToDate(jd);
		d.setFullYear(year, month - 1, day);
		onDateChange(dateToJD(d));
		open = false;
	}
</script>

<Popover.Root bind:open>
	<!-- Muted, like the braking choice at the other end of the line: both are terms
	     of the trip that state themselves and stay out of the trajectories' way. -->
	<Popover.Trigger
		class="text-muted-foreground hover:text-foreground data-[state=open]:text-foreground flex shrink-0 items-center gap-1 text-xs transition-colors"
		aria-label={m.travel_when()}
	>
		{label}
		<ChevronDownIcon
			class="text-muted-foreground size-3.5 shrink-0 transition-transform {open
				? 'rotate-180'
				: ''}"
			aria-hidden="true"
		/>
	</Popover.Trigger>
	<!-- Full width on a phone: the calendar is the widest thing the app asks a
	     reader to touch, and a popover sized to its trigger leaves the day cells
	     too small to hit. -->
	<Popover.Content
		class="w-[calc(100vw-1rem)] max-w-[calc(100vw-1rem)] p-2 sm:w-auto sm:max-w-none"
		align="start"
		sideOffset={6}
		collisionPadding={8}
	>
		<!-- Manual activation: arrowing onto "Now" would otherwise pick it and
		     close the popover. -->
		<Tabs.Root
			value={mode}
			onValueChange={(v) => chooseMode(v as TimeMode)}
			activationMode="manual"
		>
			<Tabs.List class="w-full" aria-label={m.travel_when()}>
				{#each TABS as tab (tab.value)}
					<!-- Tabs ignore a click on the active tab; "Now" must still close. -->
					<Tabs.Trigger
						value={tab.value}
						class="text-xs"
						onclick={() => {
							if (tab.value === mode) chooseMode(tab.value);
						}}>{tab.label}</Tabs.Trigger
					>
				{/each}
			</Tabs.List>
		</Tabs.Root>

		{#if mode !== 'now'}
			<!-- The columns share the width rather than each taking a fixed cell: the
			     popover is as wide as the tab row above, which is wider than seven
			     cells, and the slack would otherwise pool at one edge. Each day keeps
			     its own size and centres in the column it was given. -->
			<Calendar
				class="w-full px-0 pt-2 pb-0 [&_td]:w-[calc(100%/7)] [&_th]:w-[calc(100%/7)] [&_[data-bits-day]]:mx-auto"
				type="single"
				{value}
				bind:placeholder
				onValueChange={pick}
				captionLayout={calendar === 'gregory' ? 'dropdown' : 'dropdown-inline'}
				locale={localeWithCalendar(getLocale(), calendar)}
				{calendar}
				minValue={bounds?.min}
				maxValue={bounds?.max}
				years={calendar === 'gregory' ? undefined : bounds?.years}
				yearSearchLabel={m.time_find_year()}
			/>
		{/if}
	</Popover.Content>
</Popover.Root>
