<script lang="ts">
	import { getContext, onDestroy, untrack } from 'svelte';
	import LoadError from '../../LoadError.svelte';
	import MemberRow, { memberFigures } from './MemberRow.svelte';
	import {
		entryDiameterKm,
		entryYear,
		memberDiameter,
		memberSite,
		type MemberFigures
	} from './member-link';
	import { targetClick, targetHref } from '#lib/state/focus-link.ts';

	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { Skeleton } from '#lib/components/ui/skeleton/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { extrasolarLookup } from '#lib/fetch/extrasolar/lookup.ts';
	import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
	import { yearLabel } from '#lib/format/date.ts';
	import { recordName } from '#lib/format/star.ts';
	import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
	import { memberEntryKey, type NotableMemberEntry } from '#lib/fetch/objects/object-data.ts';
	import type { PickedThumbnail } from '#lib/fetch/objects/images.ts';
	import {
		endKeyHold,
		isSearchEnabled,
		localizedDescription,
		localizedName,
		searchBodyFeatures,
		searchChildMembers,
		searchGroupMembers,
		type GroupMemberPage,
		type SearchHit
	} from '#lib/search/client.ts';
	import { inceptionYear } from '#lib/search/format.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import { PAGED_LISTS, type PagedList } from '#lib/state/view.ts';
	import type { FocusFeature, FocusObject } from '#lib/state/focusable.ts';

	/** A group's members (by slug), a body's moons / surface features (by id), a
	 *  list that the page holds whole in `fallback`, or extrasolar IDs whose
	 *  names each page reads from the catalogue; shown a page at a time. */
	type MemberSource =
		| { kind: 'list'; key: string }
		| { kind: 'ids'; key: string; ids: readonly number[] }
		| { kind: 'group'; slug: string }
		| { kind: 'parent'; parentId: string }
		| { kind: 'features'; bodyId: string; quad?: string; featureType?: string };

	interface Props {
		source: MemberSource;
		totalCount: number;
		localizedNames?: Record<string, string>;
		localizedDescriptions?: Record<string, string>;
		/** Baked top members shown instantly, before/without the search backend. */
		fallback: NotableMemberEntry[];
		/** Feature rows report hover/focus so the surface hero can mark them. */
		onHoverFeature?: (featureId: FeatureId | null) => void;
		/** The URL state that keeps this list's depth. */
		list?: PagedList;
	}
	let {
		source,
		totalCount,
		localizedNames,
		localizedDescriptions,
		fallback,
		onHoverFeature,
		list = 'members'
	}: Props = $props();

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
		/** Group slug; set → the row routes to /g/<slug> instead of focusing, on
		 *  the feature where there is one. */
		group?: string;
		/** With `group`: the row opens this figure of a culture. */
		figure?: string;
		/** Set → the row opens that feature on its host body. */
		feature_id?: FeatureId;
		name: string;
		/** The name its URL carries, where that differs from `name`: an ID row
		 *  whose record has no Metadata name has none. */
		urlName?: string;
		/** Shown under the name. */
		detail?: string;
		thumbnail?: PickedThumbnail;
		diameter_km?: number;
		year?: string;
		/** Place among the IDs of the source, for a row of one. */
		at?: number;
	}

	// Primitive identity of the source, so the load effect tracks only a change
	// of group/body — not the fresh object literal the parent passes each render.
	let sourceKey = $derived.by(() => {
		if (source.kind === 'list') return `l:${source.key}`;
		if (source.kind === 'ids') return `i:${source.key}`;
		if (source.kind === 'group') return `g:${source.slug}`;
		return source.kind === 'features'
			? `f:${source.bodyId}:${source.quad ?? ''}:${source.featureType ?? ''}`
			: `p:${source.parentId}`;
	});
	let isList = $derived(source.kind === 'list');
	let isIds = $derived(source.kind === 'ids');

	interface Page {
		rows: Row[];
		total: number;
		/** Places of the IDs whose lookup failed and may yet succeed. */
		unread?: number[];
	}

	async function fetchPage(
		src: Exclude<MemberSource, { kind: 'list' }>,
		offset: number,
		limit: number,
		locale: string
	): Promise<Page> {
		if (src.kind === 'ids') {
			const end = Math.min(offset + limit, src.ids.length);
			const places = Array.from({ length: Math.max(0, end - offset) }, (_, i) => offset + i);
			return { ...(await readIds(src.ids, places)), total: src.ids.length };
		}
		let page: GroupMemberPage;
		if (src.kind === 'group') page = await searchGroupMembers(src.slug, offset, limit, locale);
		else if (src.kind === 'features')
			page = await searchBodyFeatures(src.bodyId, offset, limit, locale, src.quad, src.featureType);
		else page = await searchChildMembers(src.parentId, offset, limit, locale);
		return { rows: page.hits.map((h) => hitRow(h, locale)), total: page.estimatedTotalHits };
	}

	/** The rows of the IDs at `places`. An ID that the host may not show, or that
	 *  the export lacks or cannot give, has no row. */
	async function readIds(ids: readonly number[], places: readonly number[]) {
		const found = await extrasolarLookup.many(
			places.map((at) => ids[at]),
			{ data: false }
		);
		const rows: Row[] = [];
		const unread: number[] = [];
		for (const [i, result] of found.entries()) {
			const at = places[i];
			if (result === null) unread.push(at);
			if (result?.kind !== 'live') continue;
			const { record } = result;
			rows.push({
				id: extrasolarObjectId(ids[at]),
				name: recordName(record),
				urlName: record.metadata.name ?? '',
				at
			});
		}
		return { rows, unread };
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
					detail: memberSite(e, localizedDescriptions),
					thumbnail: e.thumbnail,
					diameter_km: entryDiameterKm(e),
					year: entryYear(e)
				};
			});
	}

	function hitRow(hit: SearchHit, locale: string): Row {
		const key = hit.id;
		const name = localizedNames?.[key] ?? localizedName(hit, locale);
		// A constellation member routes to its group page; an object focuses its mesh.
		if (hit.kind === 'group') {
			const { feature } = hit;
			if (!feature) return { group: hit.slug, name, thumbnail: hit.thumbnail };
			return {
				id: feature.body_id,
				feature_id: feature.feature_id,
				group: hit.slug,
				name: localizedName(feature, locale),
				thumbnail: hit.thumbnail
			};
		}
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
				group: hit.group,
				name,
				detail: hit.group ? localizedDescription(hit, locale) : undefined,
				thumbnail: hit.thumbnail,
				diameter_km: hit.diameter_km
			};
		}
		return {
			id: hit.id,
			name,
			thumbnail: hit.thumbnail,
			diameter_km: hit.diameter_km,
			year: hit.inception == null ? undefined : yearLabel(inceptionYear(hit.inception))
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
	/** The last page asked for did not load. The list waits for a retry. */
	let failed = $state(false);
	/** Places of the IDs that the rows lack until a retry. */
	let unread = $state.raw<number[]>([]);
	let searchBacked = $state(false);
	/** Where the next page of IDs starts. */
	let next = $state(0);
	/** Bumped at each reseed. A request from an older one is superseded, even
	 *  where the source key is the same again. */
	let generation = 0;

	// (Re)seed on source change; the reset+load run untracked so writes to
	// loading/rows/searchBacked don't loop this effect — only sourceKey should trigger it.
	$effect(() => {
		void sourceKey;
		const seed = fallbackRows();
		const seedTotal = totalCount;
		untrack(() => {
			generation++;
			total = seedTotal;
			searchBacked = false;
			// The old source's request no longer owns the flags.
			loading = false;
			failed = false;
			unread = [];
			if (isList) {
				rows = seed.slice(0, deepLinkedPages() * PAGE_SIZE);
				return;
			}
			next = 0;
			if (isIds) {
				rows = [];
				void loadInitial();
				return;
			}
			rows = seed;
			// A fully-baked list (small group exported whole) needs no search backend.
			if (seed.length < seedTotal && isSearchEnabled()) void loadInitial();
		});
	});

	// A page that lands after the list is gone is dropped unread.
	let destroyed = false;
	onDestroy(() => {
		destroyed = true;
	});

	/** The depth the URL asks for. */
	function deepLinkedPages(): number {
		return Math.max(1, appState?.view[PAGED_LISTS[list]] ?? 1);
	}

	async function loadInitial() {
		const src = untrack(() => source);
		if (src.kind === 'list') return;
		const gen = generation;
		loading = true;
		const locale = getLocale();
		// One request, not N round-trips.
		const limit = Math.min(deepLinkedPages() * PAGE_SIZE, HARD_CAP);
		let page: Page;
		try {
			page = await fetchPage(src, 0, limit, locale);
		} catch (e) {
			pageFailed(gen, e);
			return;
		}
		// A reseed may have superseded this request: its flag and rows are the
		// newer request's. Search holds only some of the stars, so a page can
		// bake more of them than search has.
		if (gen !== generation) return;
		if (!destroyed && page.total > rows.length) {
			rows = page.rows;
			total = page.total;
			next = limit;
			unread = page.unread ?? [];
			searchBacked = true;
		}
		loading = false;
	}

	function pageFailed(gen: number, error: unknown) {
		if (gen !== generation || destroyed) return;
		console.warn(`[members] a page of ${sourceKey} did not load:`, error);
		loading = false;
		failed = true;
	}

	/** Asks for what did not load again; the rows that did stay. */
	function retry() {
		endKeyHold();
		if (unread.length > 0) {
			void loadUnread();
			return;
		}
		failed = false;
		void (searchBacked ? loadMore() : loadInitial());
	}

	/** The lookup holds the last few results only, so a page of a deep link is
	 *  not read again whole. */
	async function loadUnread() {
		const src = source;
		if (src.kind !== 'ids') return;
		const gen = generation;
		loading = true;
		const page = await readIds(src.ids, unread);
		if (gen !== generation) return;
		rows = [...rows, ...page.rows].sort((a, b) => (a.at ?? 0) - (b.at ?? 0));
		unread = page.unread;
		loading = false;
	}

	async function loadMore() {
		if (loading || failed) return;
		const gen = generation;
		const src = source;
		if (src.kind === 'list') {
			rows = fallbackRows().slice(0, rows.length + PAGE_SIZE);
			appState?.setMemberPage(Math.ceil(rows.length / PAGE_SIZE), list);
			return;
		}
		loading = true;
		const locale = getLocale();
		// An ID page can drop IDs, so it pages on the IDs read, not the rows shown.
		const offset = src.kind === 'ids' ? next : rows.length;
		let page: Page;
		try {
			page = await fetchPage(src, offset, PAGE_SIZE, locale);
		} catch (e) {
			pageFailed(gen, e);
			return;
		}
		if (gen !== generation) return;
		if (!destroyed) {
			rows = [...rows, ...page.rows];
			total = page.total;
			next = offset + PAGE_SIZE;
			unread = [...unread, ...(page.unread ?? [])];
			// Mirror depth into the URL so a share/reload lands here.
			appState?.setMemberPage(
				Math.ceil((src.kind === 'ids' ? next : rows.length) / PAGE_SIZE),
				list
			);
		}
		loading = false;
	}

	let hasMore = $derived.by(() => {
		if (isList) return rows.length < total;
		if (isIds) return next < total;
		return searchBacked && rows.length < Math.min(total, HARD_CAP);
	});

	// Auto-load when the sentinel nears the viewport, clipped to whatever scroll
	// container wraps the list. Reads `rows.length` to re-observe after each
	// append, so a sentinel that stays visible keeps pulling pages.
	let sentinel = $state<HTMLElement>();
	$effect(() => {
		const el = sentinel;
		if (!el || rows.length === 0 || isIds) return;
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
				detail={row.detail}
				thumbnail={row.thumbnail}
				href={targetHref(appState, row, row.urlName ?? row.name)}
				onclick={row.id || row.group ? targetClick(nav, row, row.urlName ?? row.name) : undefined}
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
	{#if failed || (unread.length > 0 && !loading)}
		<LoadError
			title={m.members_load_error()}
			body={m.search_error_hint()}
			onretry={retry}
			class="px-1 py-6"
		/>
	{/if}
	{#if hasMore && isIds && !loading}
		<!-- An overview lists IDs: a button, so its footer stays in reach. -->
		<Button variant="ghost" size="sm" class="self-start" onclick={loadMore}>
			{m.members_load_more()}
		</Button>
	{/if}
	{#if hasMore || loading}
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
