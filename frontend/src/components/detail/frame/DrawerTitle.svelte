<script lang="ts">
	import { getContext } from 'svelte';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusObject } from '#lib/state/focusable.ts';
	import type { Crumb } from '#lib/state/breadcrumb.ts';
	import { applyFocus, applyGroup, applyTab, serializeUrl, urlTypeFromId } from '#lib/state/url.ts';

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

	function crumbHref(c: Crumb): string | undefined {
		const t = c.target;
		if (t.kind === 'page') return t.href;
		if (!appState) return undefined;
		const next =
			t.kind === 'focus'
				? applyFocus(appState.view, {
						type: urlTypeFromId(t.id),
						id: t.id,
						name: t.name,
						tab: t.tab,
						keepView: t.keepView
					})
				: t.kind === 'group'
					? applyGroup(appState.view, t.slug, t.name)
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

<div class="@container flex min-w-0 flex-1 items-center gap-2">
	{#if crumb}
		{@const c = crumb}
		<a
			href={crumbHref(c)}
			onclick={(e) => onCrumbClick(e, c)}
			aria-label={c.label}
			title={c.label}
			class="text-muted-foreground hover:bg-muted hover:text-foreground bg-muted/50 flex min-w-0 items-center gap-0.5 rounded-md py-0.5 pe-2 ps-1 text-xs transition-colors"
		>
			<ChevronLeftIcon class="size-3.5 shrink-0 rtl:rotate-180" />
			<span dir="auto" class="max-w-[14ch] truncate">{c.label}</span>
		</a>
	{/if}
	<!-- The hidden copy is the heading's minimum width: two fifths of the row, or
	     the whole title when that is shorter. The crumb truncates into the rest.
	     Generated content, so the text of the heading is the title once. -->
	<h2
		{id}
		aria-label={ariaLabel}
		dir="auto"
		data-title={title}
		class="grid flex-1 grid-cols-[minmax(min-content,1fr)] text-sm font-semibold before:invisible before:col-start-1 before:row-start-1 before:max-w-[40cqi] before:overflow-hidden before:whitespace-nowrap before:content-[attr(data-title)]"
	>
		<span dir="auto" class="col-start-1 row-start-1 w-0 min-w-full truncate">{title}</span>
	</h2>
</div>
