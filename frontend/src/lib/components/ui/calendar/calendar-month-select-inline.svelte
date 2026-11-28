<script lang="ts">
	import { DateFormatter, type DateValue } from '@internationalized/date';
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';
	import { cn } from '#lib/utils.js';
	import { ScrollArea } from '#lib/components/ui/scroll-area/index.ts';
	import { centreInList } from './centre-in-list';
	import { calendarDateFormat } from '#lib/time/calendars/index.ts';
	import { pickerDateToUtcNoon } from '#lib/time/calendars/picker.ts';
	import { tick } from 'svelte';

	type MonthFormat = Intl.DateTimeFormatOptions['month'] | ((month: number) => string);

	interface Props {
		months?: number[];
		monthFormat?: MonthFormat;
		locale: string;
		/** The calendar the names are in; the months themselves are the
		 *  placeholder's calendar's. */
		calendar?: string;
		placeholder: DateValue | undefined;
		monthIndex: number;
		onSelect: (newPlaceholder: DateValue) => void;
		class?: string;
	}

	let {
		months: monthsProp,
		monthFormat = 'long',
		locale,
		calendar = 'gregory',
		placeholder,
		monthIndex,
		onSelect,
		class: className
	}: Props = $props();

	let open = $state(false);
	let triggerRef = $state<HTMLButtonElement | null>(null);
	let menuRef = $state<HTMLDivElement | null>(null);
	let listRef = $state<HTMLElement | null>(null);

	// A Hebrew leap year has thirteen months, a Republican year twelve and its
	// complementary days: the year on show says how many.
	let months = $derived(
		monthsProp ??
			Array.from(
				{ length: placeholder ? placeholder.calendar.getMonthsInYear(placeholder) : 12 },
				(_, i) => i + 1
			)
	);
	let nameFormat = $derived(
		typeof monthFormat === 'function'
			? null
			: calendarDateFormat(locale, calendar, { month: monthFormat, timeZone: 'UTC' })
	);

	function formatMonth(monthValue: number): string {
		if (typeof monthFormat === 'function') return monthFormat(monthValue);
		if (placeholder && nameFormat) {
			return nameFormat.format(pickerDateToUtcNoon(placeholder.set({ month: monthValue, day: 1 })));
		}
		const dt = new Date(2000, monthValue - 1, 1);
		return new DateFormatter(locale, { month: monthFormat }).format(dt);
	}

	let items = $derived(months.map((value) => ({ value, label: formatMonth(value) })));
	let selectedValue = $derived(placeholder ? placeholder.month : 1);
	let selectedLabel = $derived(items.find((i) => i.value === selectedValue)?.label ?? '');

	function pick(value: number) {
		if (!placeholder) {
			open = false;
			return;
		}
		const next = placeholder.set({ month: value }).subtract({ months: monthIndex });
		onSelect(next);
		open = false;
		triggerRef?.focus();
	}

	function handleDocClick(e: MouseEvent) {
		if (!open) return;
		const t = e.target as Node | null;
		if (!t) return;
		if (triggerRef?.contains(t) || menuRef?.contains(t)) return;
		open = false;
	}

	function handleKey(e: KeyboardEvent) {
		if (e.key === 'Escape' && open) {
			open = false;
			triggerRef?.focus();
		}
	}

	$effect(() => {
		if (!open) return;
		document.addEventListener('mousedown', handleDocClick);
		document.addEventListener('keydown', handleKey);
		(async () => {
			await tick();
			const sel = listRef?.querySelector<HTMLElement>('[aria-selected="true"]');
			if (listRef && sel) centreInList(listRef, sel);
		})();
		return () => {
			document.removeEventListener('mousedown', handleDocClick);
			document.removeEventListener('keydown', handleKey);
		};
	});
</script>

<span class={cn('relative inline-flex', className)}>
	<button
		bind:this={triggerRef}
		type="button"
		onclick={() => (open = !open)}
		aria-haspopup="listbox"
		aria-expanded={open}
		class="border-input bg-background hover:bg-accent flex h-(--cell-size) items-center gap-1 rounded-md border ps-2 pe-1 text-sm font-medium shadow-xs transition-colors cursor-pointer"
	>
		<span>{selectedLabel}</span>
		<ChevronDownIcon class="size-3.5 text-muted-foreground" />
	</button>

	{#if open}
		<div
			bind:this={menuRef}
			class="absolute top-full start-0 z-20 mt-1 flex max-h-60 min-w-full flex-col rounded-md border bg-popover text-popover-foreground shadow-md"
		>
			<ScrollArea
				bind:viewportRef={listRef}
				class="flex min-h-0 flex-1 flex-col rounded-md"
				viewportClasses="min-h-0 flex-1"
			>
				<div role="listbox" class="py-1">
					{#each items as item (item.value)}
						<button
							type="button"
							role="option"
							aria-selected={item.value === selectedValue}
							onclick={() => pick(item.value)}
							class="block w-full whitespace-nowrap text-start px-3 py-1.5 text-sm cursor-pointer transition-colors
								{item.value === selectedValue
								? 'bg-accent text-accent-foreground'
								: 'hover:bg-accent hover:text-accent-foreground'}"
						>
							{item.label}
						</button>
					{/each}
				</div>
			</ScrollArea>
		</div>
	{/if}
</span>
