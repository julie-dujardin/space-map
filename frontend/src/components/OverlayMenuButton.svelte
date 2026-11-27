<script lang="ts">
	import XIcon from '@lucide/svelte/icons/x';
	import { Dialog } from 'bits-ui';
	import { getContext, hasContext, type Component, type Snippet } from 'svelte';
	import type { MapCover } from '#lib/state/map-cover.svelte.ts';
	import * as Popover from '#lib/components/ui/popover/index.ts';
	import * as m from '#lib/paraglide/messages.js';

	interface Props {
		title: string;
		Icon: Component<{ class?: string }>;
		/** Overrides the map's glass trigger for chrome on a light surface. The
		 *  panel then drops below it; a glass trigger's panel opens over it. */
		triggerClass?: string;
		/** `coverDone` closes the panel where it covers the map: a choice made
		 *  there cannot be seen. */
		children: Snippet<[{ coverDone: () => void }]>;
	}

	let { title, Icon, triggerClass, children }: Props = $props();

	let open = $state(false);
	let isMobile = $state(false);

	$effect(() => {
		const mq = window.matchMedia('(max-width: 767px)');
		isMobile = mq.matches;
		const onChange = (e: MediaQueryListEvent) => (isMobile = e.matches);
		mq.addEventListener('change', onChange);
		return () => mq.removeEventListener('change', onChange);
	});

	// A fullscreen panel can pause the map it covers.
	const mapCover = hasContext('mapCover') ? getContext<MapCover>('mapCover') : null;
	mapCover?.hold(() => {
		const mobile = isMobile;
		const shown = open;
		return mobile && shown;
	});

	function coverDone(): void {
		if (isMobile) open = false;
	}

	const mapGlass = `flex items-center justify-center
		w-10 h-10 md:w-8 md:h-8 rounded-full
		bg-black/40 backdrop-blur-md hover:bg-black/55
		text-white transition-colors cursor-pointer`;

	const buttonClass = $derived(triggerClass ?? mapGlass);
	const cover = $derived(!triggerClass);
	/** The glass trigger's height from `md` up, where the popover is used. */
	const TRIGGER_PX = 32;
</script>

{#if isMobile}
	<!-- bits-ui Dialog gives the fullscreen mobile panel real focus management
	     (trap on open, restore to trigger on close) and makes the covered app inert. -->
	<Dialog.Root bind:open>
		<Dialog.Trigger class={buttonClass} {title} aria-label={title}>
			<Icon class="size-5" />
		</Dialog.Trigger>
		<Dialog.Portal>
			<Dialog.Overlay class="fixed inset-0 z-[69] bg-black/40" />
			<Dialog.Content
				class="fixed inset-0 z-[70] flex flex-col overflow-hidden bg-background pt-[var(--safe-top)] pb-[var(--safe-bottom)] ps-[var(--safe-start)] pe-[var(--safe-end)] outline-none"
			>
				<Dialog.Title class="sr-only">{title}</Dialog.Title>
				<Dialog.Close
					class="absolute top-3 end-3 z-10 inline-flex h-9 w-9 items-center justify-center rounded-md hover:bg-accent transition-colors cursor-pointer"
					aria-label={m.close()}
				>
					<XIcon class="size-5" />
				</Dialog.Close>
				{@render children({ coverDone })}
			</Dialog.Content>
		</Dialog.Portal>
	</Dialog.Root>
{:else}
	<Popover.Root bind:open>
		<Popover.Trigger class={buttonClass} {title} aria-label={title}>
			<Icon class="size-4" />
		</Popover.Trigger>
		<Popover.Content
			side="bottom"
			align="end"
			sideOffset={cover ? -TRIGGER_PX : 8}
			class="relative flex max-h-[80dvh] w-80 flex-col overflow-hidden p-0"
		>
			{#if cover}
				<!-- The panel stands on its own trigger, so it carries the way out. -->
				<Popover.Close
					class="absolute top-2 end-2 z-10 inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-md transition-colors hover:bg-accent"
					aria-label={m.close()}
				>
					<XIcon class="size-4" />
				</Popover.Close>
			{/if}
			{@render children({ coverDone })}
		</Popover.Content>
	</Popover.Root>
{/if}
