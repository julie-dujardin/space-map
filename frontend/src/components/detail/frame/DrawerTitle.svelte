<script lang="ts">
	import { getContext } from 'svelte';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusFeature, FocusObject } from '#lib/state/focusable.ts';
	import { groupHref, targetHref } from '#lib/state/focus-link.ts';
	import type { Crumb } from '#lib/state/breadcrumb.ts';
	import { applyFocus, applyTab, serializeUrl, urlTypeFromId } from '#lib/state/url.ts';

	interface Props {
		crumb: Crumb | null;
		title: string;
		/** Overrides the accessible name when the visible title alone is too little
		 *  context — a promoted tab shows "Images" but must announce whose. */
		ariaLabel?: string;
		/** Set so the drawer/aside can name itself via aria-labelledby. */
		id?: string;
	}
	let { crumb, title, ariaLabel, id }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');
	const focusFeature = getContext<FocusFeature | undefined>('focusFeature');

	function crumbHref(c: Crumb): string | undefined {
		const t = c.target;
		if (t.kind === 'page') return t.href;
		if (!appState) return undefined;
		if (t.kind === 'group') return groupHref(appState, t.slug, t.name);
		if (t.kind === 'feature')
			return targetHref(appState, { id: t.bodyId, feature_id: t.featureId }, t.name);
		const next =
			t.kind === 'focus'
				? applyFocus(appState.view, {
						type: urlTypeFromId(t.id),
						id: t.id,
						name: t.name,
						tab: t.tab,
						keepView: t.keepView
					})
				: t.kind === 'trip'
					? { ...appState.view, trip: { ...appState.view.trip, profile: null } }
					: applyTab(appState.view, t.tab);
		return serializeUrl(next);
	}

	// Plain left-click navigates in-session; modifier-clicks fall through to the
	// href so "open in new tab" works. Mirrors MemberList / Orbital.
	function onCrumbClick(e: MouseEvent, c: Crumb) {
		if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
		if (!appState) return;
		const t = c.target;
		if (t.kind === 'page') return; // the router takes the href
		if (t.kind === 'focus') {
			if (!focusObject) return; // no in-session nav available — let the href win
			e.preventDefault();
			focusObject(t.id, t.name, { moveCamera: t.moveCamera, keepView: t.keepView, tab: t.tab });
		} else if (t.kind === 'feature') {
			if (!focusFeature) return;
			e.preventDefault();
			focusFeature(t.bodyId, t.featureId, t.name);
		} else if (t.kind === 'group') {
			e.preventDefault();
			appState.setGroup(t.slug, t.name);
		} else if (t.kind === 'trip') {
			e.preventDefault();
			// The panel mirrors the trip's terms back out of the URL, so dropping the
			// trajectory here is what puts the list back up.
			appState.setTrip({ ...appState.view.trip, profile: null });
		} else {
			e.preventDefault();
			appState.setTab(t.tab);
		}
	}
</script>

<!-- The label shows whole or not at all, with no measuring: when it does not fit
     beside the title, the title wraps. Lines stack upwards from the top edge, so
     the title takes the visible line and the label is clipped below it. The
     chevron is placed on this box and stays. `clip`, because focus on the link
     would scroll a hidden overflow. -->
<div
	class="relative flex h-5.5 min-w-0 flex-1 flex-wrap-reverse content-end gap-2 overflow-clip {crumb
		? 'ps-7.5'
		: ''}"
>
	{#if crumb}
		{@const c = crumb}
		<a
			href={crumbHref(c)}
			onclick={(e) => onCrumbClick(e, c)}
			aria-label={c.label}
			title={c.label}
			class="group text-muted-foreground hover:text-foreground hover:bg-muted -ms-7.5 h-full rounded-md bg-[color-mix(in_oklab,var(--muted),var(--background))] ps-5.5 pe-2 text-xs leading-5.5 whitespace-nowrap outline-none transition-colors"
		>
			<span
				class="group-focus-visible:ring-ring absolute start-0 top-0 grid size-5.5 place-items-center rounded-md bg-inherit ring-inset group-focus-visible:ring-2"
			>
				<ChevronLeftIcon class="size-3.5 rtl:rotate-180" />
			</span>
			<bdi>{c.label}</bdi>
		</a>
	{/if}
	<h2
		{id}
		aria-label={ariaLabel}
		dir="auto"
		class="h-full max-w-full flex-auto truncate text-sm leading-5.5 font-semibold"
	>
		{title}
	</h2>
</div>
