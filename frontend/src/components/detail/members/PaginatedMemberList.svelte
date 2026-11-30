<script lang="ts">
	import { getContext, onDestroy, untrack } from 'svelte';
	import MemberRow, { memberFigures } from './MemberRow.svelte';
	import { entryDiameterKm, memberDiameter, yearOf, type MemberFigures } from './member-link';
	import { targetClick, targetHref } from '#lib/state/focus-link.ts';

	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { Skeleton } from '#lib/components/ui/skeleton/index.js';
	import { memberEntryKey, type NotableMemberEntry } from '#lib/fetch/objects/object-data.ts';
	import type { PickedThumbnail } from '#lib/fetch/objects/images.ts';
	import {
		isSearchEnabled,
		localizedName,
		searchBodyFeatures,
		searchChildMembers,
		searchGroupMembers,
		type GroupMemberPage,
		type MemberHit
	} from '#lib/search/client.ts';
	import { inceptionYear } from '#lib/search/format.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusFeature, FocusObject } from '#lib/state/focusable.ts';

	/** A group's members (by slug), a body's moons / surface features (by id), or
	 *  a list that the page holds whole in `fallback`, shown a page at a time. */
	type MemberSource =
		| { kind: 'list'; key: string }
		| { kind: 'group'; slug: string }
		| { kind: 'parent'; parentId: string }
		| { kind: 'features'; bodyId: string; quad?: string; featureType?: string };

	interface Props {
		source: MemberSource;
		totalCount: number;
		localizedNames?: Record<string, string>;
		/** Baked top members shown instantly, before/without the search backend. */
		fallback: NotableMemberEntry[];
		/** Feature rows report hover/focus so the surface hero can mark them. */
		onHoverFeature?: (featureId: number | null) => void;
	}
	let { source, totalCount, localizedNames, fallback, onHoverFeature }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');
	const focusFeature = getContext<FocusFeature | undefined>('focusFeature');
	const nav = { appState, focusObject, focusFeature };

	const PAGE_SIZE = 30;
	// Meili caps results at maxTotalHits (1000); never page past it.
	const HARD_CAP = 1000;

	// Varied bar widths so the load-more placeholder reads as rows, not a grid.
	const SKELETON_ROWS = [70, 55, 64];

	interface Row {
		/** Object id (focus a mesh) — or `group` instead for a constellation row.
		 *  On a feature row it holds the host body. */
		id?: string;
		/** Group slug; set → the row routes to /g/<slug> instead of focusing. */
		group?: string;
		/** With `group`: the row opens this figure of a culture. */
		figure?: string;
		/** IAU feature id; set → the row opens that feature on its host body. */
		feature_id?: number;
		name: string;
		thumbnail?: PickedThumbnail;
		diameter_km?: number;
		year?: string;
	}

	// Primitive identity of the source, so the load effect tracks only a change
	// of group/body — not the fresh object literal the parent passes each render.
	let sourceKey = $derived.by(() => {
		if (source.kind === 'list') return `l:${source.key}`;
		if (source.kind === 'group') return `g:${source.slug}`;
		return source.kind === 'features'
			? `f:${source.bodyId}:${source.quad ?? ''}:${source.featureType ?? ''}`
			: `p:${source.parentId}`;
	});
	let isList = $derived(source.kind === 'list');

	function fetchPage(
		src: Exclude<MemberSource, { kind: 'list' }>,
		offset: number,
		limit: number,
		locale: string
	): Promise<GroupMemberPage> {
		if (src.kind === 'group') return searchGroupMembers(src.slug, offset, limit, locale);
		if (src.kind === 'features')
			return searchBodyFeatures(src.bodyId, offset, limit, locale, src.quad, src.featureType);
		return searchChildMembers(src.parentId, offset, limit, locale);
	}

	function fallbackRows(): Row[] {
		return fallback
			.filter((e) => isList || e.id || e.group)
			.map((e) => {
				const key = memberEntryKey(e);
				return {
					id: e.id,
					group: e.group,
					figure: e.figure,
					feature_id: e.feature_id,
					name: localizedNames?.[key] ?? e.name,
					thumbnail: e.thumbnail,
					diameter_km: entryDiameterKm(e),
					year: yearOf(e.first_obs)
				};
			});
	}

	function hitRow(hit: MemberHit, locale: string): Row {
		const key = hit.id;
		const name = localizedNames?.[key] ?? localizedName(hit, locale);
		// A constellation member routes to its group page; an object focuses its mesh.
		if (hit.kind === 'group') return { group: hit.slug, name, thumbnail: hit.thumbnail };
		if (hit.kind === 'planet') {
			return {
				id: hit.id,
				name,
				thumbnail: hit.thumbnail,
				diameter_km: hit.diameter_km,
				year: hit.discovery_year?.toString()
			};
		}
		// A feature member opens on its host body.
		if (hit.kind === 'feature') {
			return {
				id: hit.body_id,
				feature_id: hit.feature_id,
				name,
				thumbnail: hit.thumbnail,
				diameter_km: hit.diameter_km
			};
		}
		return {
			id: hit.id,
			name,
			thumbnail: hit.thumbnail,
			diameter_km: hit.diameter_km,
			year: hit.inception == null ? undefined : String(inceptionYear(hit.inception))
		};
	}

	let rows = $state<Row[]>([]);

	let figures = $derived(
		rows.map(
			(r): MemberFigures => ({
				// A feature row's id is its host body's.
				diameter:
					r.diameter_km == null
						? undefined
						: memberDiameter(r.diameter_km, r.feature_id == null ? r.id : undefined),
				year: r.year
			})
		)
	);

	/** Column labels for the stacked right-hand values, in render order. A
	 *  group's rows can mix launches and discoveries (Starlink vs an asteroid
	 *  family), so only a body's own moons get the specific "Discovery". */
	let valueLabels = $derived.by(() => {
		void getLocale();
		const out: string[] = [];
		if (figures.some((f) => f.diameter)) out.push(m.diameter());
		if (figures.some((f) => f.year)) {
			out.push(source.kind === 'parent' ? m.discovery() : m.search_sort_date());
		}
		return out;
	});

	// Refined by estimatedTotalHits once a search page lands; the $effect seeds it.
	let total = $state(0);
	let loading = $state(false);
	let searchBacked = $state(false);

	// (Re)seed on source change; the reset+load run untracked so writes to
	// loading/rows/searchBacked don't loop this effect — only sourceKey should trigger it.
	$effect(() => {
		const key = sourceKey;
		const seed = fallbackRows();
		const seedTotal = totalCount;
		untrack(() => {
			total = seedTotal;
			searchBacked = false;
			// Restore deep-linked depth (?mp=N); untracked so our setMemberPage
			// writes don't re-trigger this reload.
			const targetPages = Math.max(1, appState?.view.memberPage ?? 1);
			if (isList) {
				rows = seed.slice(0, targetPages * PAGE_SIZE);
				return;
			}
			rows = seed;
			// A fully-baked list (small group exported whole) needs no search backend.
			if (seed.length < seedTotal && isSearchEnabled()) void loadInitial(key, targetPages);
		});
	});

	// A page that lands after the list is gone is dropped unread.
	let destroyed = false;
	onDestroy(() => {
		destroyed = true;
	});

	async function loadInitial(key: string, targetPages: number) {
		const src = untrack(() => source);
		if (src.kind === 'list') return;
		loading = true;
		const locale = getLocale();
		// One request, not N round-trips.
		const limit = Math.min(targetPages * PAGE_SIZE, HARD_CAP);
		let page: GroupMemberPage;
		try {
			page = await fetchPage(src, 0, limit, locale);
		} catch {
			loading = false;
			return;
		}
		// A newer source may have superseded this request. Search holds only some
		// of the stars, so a page can bake more of them than search has.
		if (!destroyed && key === sourceKey && page.estimatedTotalHits > rows.length) {
			rows = page.hits.map((h) => hitRow(h, locale));
			total = page.estimatedTotalHits;
			searchBacked = true;
		}
		loading = false;
	}

	async function loadMore() {
		if (loading) return;
		const key = sourceKey;
		const src = source;
		if (src.kind === 'list') {
			rows = fallbackRows().slice(0, rows.length + PAGE_SIZE);
			appState?.setMemberPage(Math.ceil(rows.length / PAGE_SIZE));
			return;
		}
		loading = true;
		const locale = getLocale();
		let page: GroupMemberPage;
		try {
			page = await fetchPage(src, rows.length, PAGE_SIZE, locale);
		} catch {
			loading = false;
			return;
		}
		if (!destroyed && key === sourceKey) {
			rows = [...rows, ...page.hits.map((h) => hitRow(h, locale))];
			total = page.estimatedTotalHits;
			// Mirror depth into the URL so a share/reload lands here.
			appState?.setMemberPage(Math.ceil(rows.length / PAGE_SIZE));
		}
		loading = false;
	}

	let hasMore = $derived(
		isList ? rows.length < total : searchBacked && rows.length < Math.min(total, HARD_CAP)
	);

	// Auto-load when the sentinel nears the viewport, clipped to whatever scroll
	// container wraps the list. Reads `rows.length` to re-observe after each
	// append, so a sentinel that stays visible keeps pulling pages.
	let sentinel = $state<HTMLElement>();
	$effect(() => {
		const el = sentinel;
		if (!el || rows.length === 0) return;
		const io = new IntersectionObserver(
			(entries) => {
				if (entries[0].isIntersecting && hasMore && !loading) loadMore();
			},
			{ rootMargin: '400px' }
		);
		io.observe(el);
		return () => io.disconnect();
	});
</script>

<div class="flex flex-col gap-1">
	<!-- Names what the right-hand column holds: "876 km" against a crater is
	     otherwise anyone's guess. Only the metrics the rows actually carry. -->
	{#if valueLabels.length > 0}
		<div
			class="text-muted-foreground flex justify-end px-1 text-2xs tracking-wide uppercase"
			aria-hidden="true"
		>
			{valueLabels.join(' · ')}
		</div>
	{/if}
	<ul class="flex flex-col">
		<!-- A list can hold two figures of one name, each with no page. -->
		{#each rows as row, i (isList ? i : memberEntryKey(row))}
			<MemberRow
				name={row.name}
				thumbnail={row.thumbnail}
				href={targetHref(appState, row, row.name)}
				onclick={row.id || row.group ? targetClick(nav, row, row.name) : undefined}
				onmouseenter={() => onHoverFeature?.(row.feature_id ?? null)}
				onmouseleave={() => onHoverFeature?.(null)}
				onfocus={() => onHoverFeature?.(row.feature_id ?? null)}
				onblur={() => onHoverFeature?.(null)}
				valuesClass="tabular-nums"
			>
				{@render memberFigures(figures[i], valueLabels.length > 0)}
			</MemberRow>
		{/each}
	</ul>
	{#if hasMore}
		<!-- bottom sentinel: scrolling near it pulls the next page -->
		<div bind:this={sentinel}>
			{#if loading}
				<ul class="flex flex-col" aria-hidden="true">
					{#each SKELETON_ROWS as w, i (i)}
						<li class="flex items-center gap-3 px-1 py-2">
							<Skeleton class="size-10 shrink-0 rounded-md" style="animation-delay: {i * 80}ms" />
							<Skeleton
								class="h-4 min-w-0 flex-1 rounded"
								style="max-width: {w}%; animation-delay: {i * 80}ms"
							/>
							<Skeleton
								class="h-3 w-8 shrink-0 rounded opacity-70"
								style="animation-delay: {i * 80}ms"
							/>
						</li>
					{/each}
				</ul>
			{/if}
		</div>
	{/if}
</div>
