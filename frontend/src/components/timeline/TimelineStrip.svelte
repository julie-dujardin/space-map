<!--
  The strip along the bottom of the map: a run of moments and stretches on the
  simulation clock, as cards over a scrubbable axis.

  It draws and it reports; what a pick means belongs to whoever owns the run —
  a trip frames the leg it names, a spacecraft only moves time. The clock is
  read here rather than passed in as a number, since the handle follows it at
  frame rate.
-->
<script lang="ts">
	import { untrack, type Snippet } from 'svelte';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import PlayIcon from '@lucide/svelte/icons/play';
	import SquareIcon from '@lucide/svelte/icons/square';
	import XIcon from '@lucide/svelte/icons/x';
	import * as m from '#lib/paraglide/messages.js';
	import * as Tooltip from '#lib/components/ui/tooltip/index.js';
	import { ScrollArea } from '#lib/components/ui/scroll-area/index.js';
	import { formatJulianDate } from '#lib/format/date.ts';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { getSettings } from '#lib/state/settings.svelte.ts';
	import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
	import { axisTicks, entryIndexAt, type AxisTick, type TimelineSpan } from '#lib/timeline/axis.ts';
	import { calendarDateFormat, formatDecimalTime } from '#lib/time/calendars/index.ts';
	import type { StripItem } from '#lib/timeline/strip.ts';

	interface Props {
		items: readonly StripItem[];
		/** What this is a timeline of, drawn at the top left. */
		title: Snippet;
		clock: SimClock;
		/** Card `index` was pressed. */
		onPick: (index: number) => void;
		/** The axis was scrubbed to `jd`. */
		onScrub: (jd: number) => void;
		/** A drag along the axis ended at `jd`, or at null when the browser called
		 *  it off. Given by a run that has nothing between its items: the arrow
		 *  keys then move from item to item. */
		onScrubEnd?: (jd: number | null) => void;
		playing: boolean;
		onTogglePlay: () => void;
		/** What playing this particular run is called — flying a trip and flying a
		 *  mission are not the same act. */
		playLabel: string;
		/** Move `delta` items along from where the clock stands. `held`, with
		 *  `onScrubEnd` only: a key is down, and an item is to be shown and not
		 *  opened. Its release steps by 0. */
		onStep: (delta: number, held?: boolean) => void;
		/** Which item is the subject, when the host knows it. Several stops can
		 *  share a timestamp, and the clock alone cannot tell them apart. */
		activeId?: string;
		/** Stretches the map has nothing to draw at; greyed out on the axis. */
		gaps?: readonly TimelineSpan[];
		/** Where the strip sits; the map page's slot above the time bar unless
		 *  the host says otherwise. */
		positionClass?: string;
		/** Puts a button at the end of the header that takes the strip away. */
		onClose?: () => void;
		closeLabel?: string;
		/** The host's notes on the subject, in a column before the cards. */
		aside?: Snippet;
		/** Drawn straight onto a surface the host provides, at any width: no card
		 *  of its own, and the notes above the cards rather than beside them. */
		bare?: boolean;
		/** How the date the clock is on reads. A calendar date unless the host
		 *  says otherwise. */
		formatClock?: (jd: number) => string;
	}

	let {
		items,
		title,
		clock,
		onPick,
		onScrub,
		onScrubEnd,
		playing,
		onTogglePlay,
		playLabel,
		onStep,
		activeId,
		gaps = [],
		onClose,
		closeLabel,
		aside,
		bare = false,
		formatClock = formatJulianDate,
		positionClass = 'fixed bottom-[calc(var(--safe-bottom)_+_4.75rem)] end-[calc(var(--safe-end)_+_4.5rem)] start-[calc(var(--safe-start)_+_var(--detail-panel)_+_1rem)]'
	}: Props = $props();

	let startJd = $derived(items[0]?.startJd ?? 0);
	let endJd = $derived(items[items.length - 1]?.endJd ?? 0);
	let spanDays = $derived(endJd - startJd);
	let activeIndex = $derived.by(() => {
		const named = activeId === undefined ? -1 : items.findIndex((item) => item.id === activeId);
		return named >= 0 ? named : entryIndexAt(items, clock.askedJd);
	});
	let clockLabel = $derived(formatClock(clock.askedJd));
	/** What the axis says of itself: the item where its keys move by items, as
	 *  several can share a date. */
	const slider = $derived.by(() => {
		if (!onScrubEnd)
			return {
				min: 0,
				max: Math.round(spanDays),
				now: Math.round(clockFraction * spanDays),
				text: clockLabel
			};
		const now = activeIndex + 1;
		const label = items[activeIndex]?.label;
		return {
			min: 1,
			max: items.length,
			now,
			text: [`${now}/${items.length}`, label, clockLabel].filter(Boolean).join(', ')
		};
	});
	const calendar = $derived(getSettings().resolvedCalendar);
	const decimalTime = $derived(getSettings().resolvedDecimalTime);
	let ticks = $derived(spanDays > 0 ? axisTicks(startJd, endJd, 7, calendar, decimalTime) : []);

	const phases = $derived(items.filter((item) => item.isPhase));
	/** Moment marks, one per bucket across the track: a mark is under two
	 *  pixels wide, so thousands of them stack into the same ink as a few
	 *  hundred and only cost layout. */
	const MOMENT_BUCKETS = 400;
	const moments = $derived.by(() => {
		const seen = new Set<number>();
		const out: Array<{ id: string; at: number; note?: string }> = [];
		for (const item of items) {
			if (item.isPhase) continue;
			const at = fraction(item.startJd);
			const bucket = Math.round(at * MOMENT_BUCKETS);
			if (seen.has(bucket)) continue;
			seen.add(bucket);
			out.push({ id: item.id, at, note: item.note });
		}
		return out;
	});

	/** Where `jd` sits along the track, clamped: the clock is free to be years
	 *  off either end, and the handle should sit at the end it ran past. */
	function fraction(jd: number): number {
		if (!(spanDays > 0)) return 0;
		return Math.min(1, Math.max(0, (jd - startJd) / spanDays));
	}

	let clockFraction = $derived(fraction(clock.askedJd));

	let trackEl: HTMLButtonElement | undefined = $state();
	let cardsEl: HTMLOListElement | undefined = $state();
	let viewportEl = $state<HTMLElement | null>(null);
	let scrollX = $state(0);
	let viewportW = $state(0);

	/** A card's width and the gap after it, pixels — `min-w-[8rem]` and
	 *  `gap-2`. A run long enough to be windowed always overflows, so every
	 *  card sits at exactly this pitch and the window is arithmetic. */
	const CARD_PX = 128;
	const GAP_PX = 8;
	const PITCH_PX = CARD_PX + GAP_PX;
	/** Cards drawn past each edge, so a flick lands on something. */
	const OVERSCAN = 6;
	/** A traverse runs to thousands of stops; past this the row is windowed
	 *  rather than built whole. Below it every card is drawn, which is what
	 *  lets a short run stretch its cards across the strip. */
	const WINDOW_FROM = 40;

	const windowed = $derived(items.length > WINDOW_FROM);

	$effect(() => {
		const el = viewportEl;
		if (!el) return;
		const read = () => {
			// RTL scrolls to negative offsets; the window counts from the start
			// edge either way.
			scrollX = Math.abs(el.scrollLeft);
			viewportW = el.clientWidth;
		};
		read();
		el.addEventListener('scroll', read, { passive: true });
		const observer = new ResizeObserver(read);
		observer.observe(el);
		return () => {
			el.removeEventListener('scroll', read);
			observer.disconnect();
		};
	});

	/** The stretch of cards actually built, inclusive. */
	const range = $derived.by(() => {
		if (!windowed) return { first: 0, last: items.length - 1 };
		return {
			first: Math.max(0, Math.floor(scrollX / PITCH_PX) - OVERSCAN),
			last: Math.min(items.length - 1, Math.ceil((scrollX + viewportW) / PITCH_PX) + OVERSCAN)
		};
	});
	const visible = $derived(windowed ? items.slice(range.first, range.last + 1) : items);

	// A record of twenty events is wider than the strip, so the row scrolls and
	// the card the clock is on is kept in view. A short run never overflows and
	// nothing scrolls. The scroll position is not a dependency: this follows
	// the clock, and reading it would fight the reader's own scrolling.
	$effect(() => {
		const index = activeIndex;
		const el = viewportEl;
		if (index < 0 || !el) return;
		if (!windowed) {
			cardsEl?.children[index]?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
			return;
		}
		const from = untrack(() => scrollX);
		const left = index * PITCH_PX;
		let to = from;
		if (left < from) to = left;
		else if (left + CARD_PX > from + el.clientWidth) to = left + CARD_PX - el.clientWidth;
		if (to !== from) el.scrollLeft = getComputedStyle(el).direction === 'rtl' ? -to : to;
	});

	function jdAt(f: number): number {
		return startJd + spanDays * Math.min(1, Math.max(0, f));
	}

	function fractionFromClientX(clientX: number): number {
		if (!trackEl) return 0;
		const rect = trackEl.getBoundingClientRect();
		let f = (clientX - rect.left) / rect.width;
		if (getComputedStyle(trackEl).direction === 'rtl') f = 1 - f;
		return f;
	}

	/** The drag along the axis, and the pointer that makes it. */
	let drag: { pointerId: number; from: number; jd: number } | null = null;

	function startScrub(e: PointerEvent): void {
		// macOS opens a menu on Ctrl and a click, and keeps the release.
		if (drag || e.button !== 0 || e.ctrlKey) return;
		e.preventDefault();
		trackEl?.setPointerCapture(e.pointerId);
		drag = { pointerId: e.pointerId, from: clock.askedJd, jd: clock.askedJd };
		steppedBy = null;
		moveScrub(e);
	}

	function moveScrub(e: PointerEvent): void {
		if (e.pointerId !== drag?.pointerId) return;
		drag.jd = jdAt(fractionFromClientX(e.clientX));
		onScrub(drag.jd);
	}

	function endScrub(e: PointerEvent): void {
		if (e.pointerId !== drag?.pointerId) return;
		const { from, jd } = drag;
		drag = null;
		const cancelled = e.type !== 'pointerup';
		if (onScrubEnd) onScrubEnd(cancelled ? null : jd);
		else if (cancelled) onScrub(from);
	}

	// A track taken away mid-drag gets no more events of the pointer.
	$effect(() => {
		void trackEl;
		return () => {
			if (!drag) return;
			drag = null;
			onScrubEnd?.(null);
		};
	});

	/** The key that moved the run to an item that is not open yet. */
	let steppedBy: string | null = null;

	function openStepped(e: KeyboardEvent): void {
		// macOS sends no release of a key while Cmd is down.
		if (steppedBy === null || (e.code !== steppedBy && e.key !== 'Meta')) return;
		steppedBy = null;
		onStep(0);
	}

	/** The strip lost the keys, so no release comes. */
	function dropStepped(): void {
		if (steppedBy === null) return;
		steppedBy = null;
		onScrubEnd?.(null);
	}

	function onTrackKey(e: KeyboardEvent): void {
		// The browser's own shortcuts: back, for one.
		if (drag || e.altKey || e.ctrlKey || e.metaKey) return;
		const hold = (delta: number) => {
			steppedBy = e.code;
			onStep(delta, true);
		};
		const nudge = (way: 1 | -1) => {
			if (onScrubEnd) hold(way * (e.shiftKey ? 10 : 1));
			else onScrub(jdAt(clockFraction + way * (e.shiftKey ? 0.1 : 0.02)));
		};
		const jump = (way: 1 | -1) => {
			if (onScrubEnd) hold(way * Infinity);
			else onScrub(way < 0 ? startJd : endJd);
		};
		if (e.key === 'ArrowRight' || e.key === 'ArrowUp') nudge(1);
		else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') nudge(-1);
		else if (e.key === 'Home') jump(-1);
		else if (e.key === 'End') jump(1);
		else return;
		e.preventDefault();
	}

	/**
	 * Ticks sit on calendar boundaries, so each says only what its boundary is:
	 * the bare year on New Year, the month on the first of it. Formatted
	 * straight off Intl rather than the app's date helpers, which answer with a
	 * whole date — unreadable at this size.
	 */
	/** Another calendar's years carry their era ("1447 AH") and its months
	 *  their own names, so those come from the calendar's formatter. */
	const calendarTickFormats = $derived.by(() => {
		if (calendar === 'gregory') return null;
		const locale = getLocale();
		return {
			year: calendarDateFormat(locale, calendar, { year: 'numeric' }),
			month: calendarDateFormat(locale, calendar, { month: 'short' }),
			day: calendarDateFormat(locale, calendar, { month: 'short', day: 'numeric' })
		};
	});

	function tickLabel(tick: AxisTick): string {
		const date = tick.date;
		if (decimalTime && tick.unit === 'hour') return formatDecimalTime(date);
		if (calendarTickFormats && tick.unit !== 'hour') {
			return calendarTickFormats[tick.unit].format(date);
		}
		switch (tick.unit) {
			case 'year':
				// Not through Intl: a year is a label here, not a quantity, and
				// grouping it reads as "2,035".
				return String(date.getFullYear());
			case 'month':
				return date.toLocaleString(getLocale(), { month: 'short' });
			case 'day':
				return date.toLocaleString(getLocale(), { month: 'short', day: 'numeric' });
			case 'hour':
				return date.toLocaleString(getLocale(), {
					hour: '2-digit',
					minute: '2-digit',
					hour12: getSettings().resolvedHour12
				});
		}
	}
</script>

<!-- `text-foreground`: a host on a dark stage hands down its own text colour. -->
<div
	class="text-foreground {bare
		? 'flex flex-col gap-4'
		: 'border-border/60 bg-background/90 z-10 hidden gap-3 rounded-xl border p-3 shadow-lg backdrop-blur md:flex'} {positionClass}"
>
	{#if aside && bare}
		{@render aside()}
	{:else if aside}
		<!-- Out of flow: the cards set the strip's height, whatever the column holds. -->
		<div class="border-border relative w-56 shrink-0 border-e">
			<ScrollArea class="absolute inset-0 pe-3">
				{@render aside()}
			</ScrollArea>
		</div>
	{/if}
	<div
		class="flex min-w-0 flex-1 flex-col gap-2.5 {bare && aside
			? 'border-border border-t pt-4'
			: ''}"
	>
		<div class="flex items-center justify-between gap-3">
			<h2 class="min-w-0 truncate text-sm font-medium">{@render title()}</h2>
			<div class="flex shrink-0 items-center gap-1">
				<span class="text-muted-foreground me-1 text-xs tabular-nums">
					{clockLabel}
				</span>
				<button
					type="button"
					class="hover:bg-muted inline-flex size-9 items-center justify-center rounded-md transition-colors md:size-7"
					onclick={() => onStep(-1)}
					aria-label={m.timeline_prev()}
					title={m.timeline_prev()}
				>
					<ChevronLeftIcon class="size-5 md:size-4 rtl:rotate-180" />
				</button>
				<button
					type="button"
					class="hover:bg-muted inline-flex size-9 items-center justify-center rounded-md transition-colors md:size-7"
					onclick={onTogglePlay}
					aria-label={playing ? m.timeline_stop() : playLabel}
					title={playing ? m.timeline_stop() : playLabel}
				>
					{#if playing}
						<SquareIcon class="size-3.5 fill-current" />
					{:else}
						<PlayIcon class="size-5 md:size-4 rtl:rotate-180" />
					{/if}
				</button>
				<button
					type="button"
					class="hover:bg-muted inline-flex size-9 items-center justify-center rounded-md transition-colors md:size-7"
					onclick={() => onStep(1)}
					aria-label={m.timeline_next()}
					title={m.timeline_next()}
				>
					<ChevronRightIcon class="size-5 md:size-4 rtl:rotate-180" />
				</button>
				{#if onClose}
					<button
						type="button"
						class="hover:bg-muted ms-1 inline-flex size-9 items-center justify-center rounded-md transition-colors md:size-7"
						onclick={onClose}
						aria-label={closeLabel}
						title={closeLabel}
					>
						<XIcon class="size-4" />
					</button>
				{/if}
			</div>
		</div>

		{#snippet card(item: StripItem, index: number, props: Record<string, unknown>)}
			{@const active = index === activeIndex}
			<svelte:element
				this={item.href ? 'a' : 'button'}
				href={item.href}
				type={item.href ? undefined : 'button'}
				{...props}
				onclick={() => onPick(index)}
				aria-current={active ? 'true' : undefined}
				class="flex min-w-0 flex-1 flex-col items-start gap-0.5 rounded-lg border px-2.5 py-2 text-start transition-colors
					{active ? 'border-border bg-muted' : 'hover:bg-muted/50 border-transparent'}"
			>
				{#if item.image}
					<!-- `w-0 min-w-full`: the row is sized to its content, so a loaded
					     image's natural width would widen every card and grow the whole
					     strip. The height is the 3:1 box at the card's minimum width
					     rather than an aspect ratio, so a record of one card stretched
					     across the viewer stays as tall as a record of fifty. -->
					<img
						src={item.image}
						alt=""
						loading="lazy"
						class="mb-1 h-[calc(8rem/3)] w-0 min-w-full rounded object-cover"
					/>
				{/if}
				<span class="flex w-full min-w-0 items-center gap-1.5">
					<!-- A phase is a stretch of the bar below and wears its colour; a
					     moment is a point on it and has none of its own. -->
					{#if item.isPhase && item.color}
						<span class="size-1.5 shrink-0 rounded-full" style="background: {item.color}"></span>
					{/if}
					<span dir="auto" class="min-w-0 truncate text-sm {active ? 'font-medium' : ''}">
						{item.label}
					</span>
				</span>
				<span class="text-muted-foreground w-full truncate text-xs tabular-nums">
					{item.when}
				</span>
				{#if item.detail}
					<!-- Wraps: cut, a figure can lose its first digits in RTL text. A
					     windowed row keeps one height as its cards come and go. -->
					<span class="text-muted-subtle w-full text-xs tabular-nums {windowed ? 'truncate' : ''}">
						{item.detail}
					</span>
				{/if}
			</svelte:element>
		{/snippet}

		<!-- A windowed row draws only cards the reader can reach, so the card is
		     fixed at its own width; an unwindowed one lets a short run stretch
		     across the strip. The tooltip is built only where there is a hint to
		     show: one per card costs more than every card it annotates. -->
		{#snippet cell(item: StripItem, index: number)}
			<li class="flex {windowed ? 'w-32 shrink-0' : 'min-w-[8rem] flex-1'}">
				{#if item.note}
					<Tooltip.Root>
						<Tooltip.Trigger>
							{#snippet child({ props })}
								{@render card(item, index, props)}
							{/snippet}
						</Tooltip.Trigger>
						<Tooltip.Content>{item.note}</Tooltip.Content>
					</Tooltip.Root>
				{:else}
					{@render card(item, index, {})}
				{/if}
			</li>
		{/snippet}

		<!-- A record of twenty events is wider than the strip. `min-w-full` keeps a
		     short run filling it, `w-max` lets a long one run past and scroll. The
		     spacers stand in for the cards outside the window, so the row keeps its
		     full width and the scrollbar its meaning. -->
		<ScrollArea orientation="horizontal" scrollbarXClasses="h-1.5" bind:viewportRef={viewportEl}>
			<ol bind:this={cardsEl} class="flex w-max min-w-full items-stretch gap-2 pb-1.5">
				{#if windowed && range.first > 0}
					<li
						aria-hidden="true"
						class="shrink-0"
						style="width: {range.first * PITCH_PX - GAP_PX}px"
					></li>
				{/if}
				{#each visible as item, offset (item.id)}
					{@render cell(item, range.first + offset)}
				{/each}
				{#if windowed && range.last < items.length - 1}
					<li
						aria-hidden="true"
						class="shrink-0"
						style="width: {(items.length - 1 - range.last) * PITCH_PX - GAP_PX}px"
					></li>
				{/if}
			</ol>
		</ScrollArea>

		{#if spanDays > 0}
			<div class="relative h-9 px-1">
				<button
					type="button"
					bind:this={trackEl}
					role="slider"
					aria-label={m.timeline_scrub()}
					aria-valuemin={slider.min}
					aria-valuemax={slider.max}
					aria-valuenow={slider.now}
					aria-valuetext={slider.text}
					onpointerdown={startScrub}
					onpointermove={moveScrub}
					onpointerup={endScrub}
					onlostpointercapture={endScrub}
					onkeydown={onTrackKey}
					onkeyup={openStepped}
					onblur={dropStepped}
					class="focus-visible:ring-ring absolute inset-x-0 top-0 h-4 cursor-pointer touch-none rounded-full focus-visible:ring-2 focus-visible:outline-none"
				>
					<span class="bg-border absolute inset-x-0 top-1/2 h-1 -translate-y-1/2 rounded-full"
					></span>
					<!-- Gaps: where the run says something happened and the map has no
					     craft to show it — hatched, over the phases, under the marks. -->
					{#each gaps as gap, i (i)}
						{@const from = fraction(gap.startJd)}
						{@const to = fraction(gap.endJd)}
						{#if to > from}
							<span
								class="timeline-gap absolute top-1/2 z-[1] h-2.5 -translate-y-1/2 rounded-sm"
								title={m.timeline_gap()}
								style="inset-inline-start: {from * 100}%; width: {(to - from) * 100}%"
							></span>
						{/if}
					{/each}
					<!-- Phases: the stretches of the run, each the colour its arc is drawn
					     in. Laid down twice, so the part already past reads solid against
					     the part still ahead. -->
					{#each phases as item (item.id)}
						{@const from = fraction(item.startJd)}
						{@const to = fraction(item.endJd)}
						{@const color = item.color ?? 'currentColor'}
						<span
							class="absolute top-1/2 h-1.5 -translate-y-1/2 rounded-full opacity-30"
							style="inset-inline-start: {from * 100}%; width: {(to - from) *
								100}%; background: {color}"
						></span>
						{#if clockFraction > from}
							<span
								class="absolute top-1/2 h-1.5 -translate-y-1/2 rounded-full"
								style="inset-inline-start: {from * 100}%; width: {(Math.min(clockFraction, to) -
									from) *
									100}%; background: {color}"
							></span>
						{/if}
					{/each}
					<!-- Moments: what happens at a point rather than over one. The rings
					     are a layer of their own under every mark: drawn per mark, each
					     would cut into the one before it wherever marks overlap. -->
					{#each moments as moment (moment.id)}
						<span
							class="bg-background absolute top-1/2 z-[2] size-2 -translate-x-1/2 -translate-y-1/2 rounded-full"
							style="inset-inline-start: {moment.at * 100}%"
						></span>
					{/each}
					{#each moments as moment (moment.id)}
						<span
							class="bg-muted-foreground absolute top-1/2 z-[2] size-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full {moment.note
								? 'opacity-40'
								: ''}"
							style="inset-inline-start: {moment.at * 100}%"
						></span>
					{/each}
					<span
						class="bg-foreground ring-background absolute top-1/2 z-[3] size-3 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2"
						style="inset-inline-start: {clockFraction * 100}%"
					></span>
				</button>
				{#each ticks as tick (tick.jd)}
					<span
						class="text-muted-subtle absolute top-4 -translate-x-1/2 text-2xs whitespace-nowrap tabular-nums"
						style="inset-inline-start: {fraction(tick.jd) * 100}%"
					>
						{tickLabel(tick)}
					</span>
				{/each}
			</div>
		{/if}
	</div>
</div>

<style>
	/* Hatched so it reads as "nothing here" next to the solid phase colours,
	   and stays legible over any of them. */
	.timeline-gap {
		background: repeating-linear-gradient(
			-45deg,
			color-mix(in oklch, var(--muted-foreground) 45%, transparent) 0 2px,
			color-mix(in oklch, var(--background) 70%, transparent) 2px 5px
		);
	}
</style>
