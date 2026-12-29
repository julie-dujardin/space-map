<script lang="ts">
	import { Toaster as Sonner, type ToasterProps as SonnerProps } from 'svelte-sonner';
	import * as m from '#lib/paraglide/messages.js';
	import { getSettings } from '#lib/state/settings.svelte.ts';
	import Loader2Icon from '@lucide/svelte/icons/loader-2';
	import CircleCheckIcon from '@lucide/svelte/icons/circle-check';
	import OctagonXIcon from '@lucide/svelte/icons/octagon-x';
	import InfoIcon from '@lucide/svelte/icons/info';
	import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';

	let { ...restProps }: SonnerProps = $props();
	const settings = getSettings();
</script>

<!-- A modal dialog and the search close on a press that reaches the document. One
     on a toast over them is for the toast. -->
<div
	class="contents"
	role="presentation"
	onpointerdown={(e) => e.stopPropagation()}
	onmousedown={(e) => e.stopPropagation()}
>
	<Sonner
		theme={settings.resolvedTheme}
		class="toaster group"
		style="--normal-bg: var(--color-popover); --normal-text: var(--color-popover-foreground); --normal-border: var(--color-border);"
		toastOptions={{ classes: { description: 'whitespace-pre-line' } }}
		closeButton
		closeButtonAriaLabel={m.close()}
		mobileOffset={0}
		expand
		pauseWhenPageIsHidden
		{...restProps}
	>
		{#snippet loadingIcon()}
			<Loader2Icon class="size-4 animate-spin" />
		{/snippet}
		{#snippet successIcon()}
			<CircleCheckIcon class="size-4" />
		{/snippet}
		{#snippet errorIcon()}
			<OctagonXIcon class="size-4" />
		{/snippet}
		{#snippet infoIcon()}
			<InfoIcon class="size-4" />
		{/snippet}
		{#snippet warningIcon()}
			<TriangleAlertIcon class="size-4" />
		{/snippet}
	</Sonner>
</div>

<style>
	/* `--toast-*` say where the page's controls leave room: see app.css. */
	:global(.toaster[data-sonner-toaster][data-y-position]) {
		top: var(--toast-top);
		inset-inline: auto var(--toast-end);
		width: min(var(--toast-width), calc(100vw - var(--toast-start) - var(--toast-end)));
		z-index: var(--toast-z);
		display: flex;
		flex-direction: column;
		gap: var(--gap);
	}
	/* PhotoSwipe puts the image viewer at 100000, over the menus too. */
	:global(body:has(.pswp) .toaster[data-sonner-toaster][data-y-position]) {
		z-index: 100001;
	}
	/* Sonner places a toast by the heights of those above, and measures them once.
	   The width follows the page's panels, so the toasts stand in the flow. The
	   `!important` is for the offset that Sonner sets inline. */
	:global(.toaster [data-sonner-toast][data-visible='true']) {
		position: relative;
		--offset: 0px !important;
		/* A modal dialog takes the pointer from the body. */
		pointer-events: auto;
	}
	:global(.toaster [data-sonner-toast][data-styled]) {
		width: 100%;
	}
	/* The button is 20px wide: this widens what a finger can hit. */
	:global(.toaster [data-close-button])::after {
		content: '';
		position: absolute;
		inset: -8px;
	}
</style>
