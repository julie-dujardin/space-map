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

<Sonner
	theme={settings.resolvedTheme}
	class="toaster group"
	style="--normal-bg: var(--color-popover); --normal-text: var(--color-popover-foreground); --normal-border: var(--color-border);"
	toastOptions={{ classes: { description: 'whitespace-pre-line' } }}
	closeButton
	closeButtonAriaLabel={m.close()}
	mobileOffset={0}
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

<style>
	/* `--toast-*` say where the page's controls leave room: see app.css. */
	:global(.toaster[data-sonner-toaster][data-y-position]) {
		top: var(--toast-top);
		inset-inline: auto var(--toast-end);
		width: min(var(--width), calc(100vw - var(--toast-start) - var(--toast-end)));
		/* Over a phone's sheets and search, under its fullscreen menus. */
		z-index: 58;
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
	@media (width >= 48rem) {
		/* Under the menus, which open as popovers over the same corner. */
		:global(.toaster[data-sonner-toaster][data-y-position]) {
			z-index: 40;
		}
	}
</style>
