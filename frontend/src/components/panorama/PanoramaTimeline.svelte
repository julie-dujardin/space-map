<!--
  The traverse as a strip of cards with a picture each, along the bottom of the
  viewer. Picking a card opens that panorama; playing walks the traverse.
-->
<script lang="ts">
	import type { Snippet } from 'svelte';
	import * as m from '#lib/paraglide/messages.js';
	import TimelineStrip from '../timeline/TimelineStrip.svelte';
	import type { PanoramaEntry } from '#lib/fetch/objects/object-data.ts';
	import { panoramaPreviewUrl } from '#lib/fetch/panoramas.ts';
	import { formatIsoDate } from '#lib/format/date.ts';
	import { entryJd } from '#lib/panorama/minimap.ts';
	import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
	import { nearestEntryIndex, stepEntryIndex } from '#lib/timeline/axis.ts';
	import type { StripItem } from '#lib/timeline/strip.ts';
	import { TripPlayback } from '#lib/travel/playback.svelte.ts';

	interface Props {
		entries: readonly PanoramaEntry[];
		clock: SimClock;
		/** The card of each panorama is a link there. */
		href: (entry: PanoramaEntry) => string;
		/** Opens a panorama the reader did not click: a step or playback. Resolves
		 *  when it is on screen, or when a later one took its place. */
		onPick: (entry: PanoramaEntry) => Promise<void>;
		onClose?: () => void;
		positionClass: string;
		/** The panorama on screen. Stops taken at the same moment by two cameras
		 *  share a timestamp, so the clock cannot name it. */
		activeId?: string;
		/** What the panorama on screen is, in a column before the cards. */
		aside?: Snippet;
		/** Drawn onto the host's own surface, with no card. */
		bare?: boolean;
	}

	let { entries, clock, href, onPick, onClose, positionClass, activeId, aside, bare }: Props =
		$props();

	type Item = StripItem & { entry: PanoramaEntry };

	// What a card says is read off the entry when that card is drawn, not when
	// the strip opens: a traverse runs to thousands of stops, and formatting a
	// date for every one of them is most of the wait before the map expands.
	//
	// No `detail`: only some stops are titled, and the row is as tall as its
	// tallest card, so a title line would resize the strip — and the minimap
	// sized from it — as the reader scrolls through the traverse.
	const items = $derived<Item[]>(
		entries.map((entry) => {
			const jd = entryJd(entry);
			let when: string | undefined;
			return {
				id: entry.id,
				entry,
				isPhase: false,
				startJd: jd,
				endJd: jd,
				// A view with no sol goes by its title, not its product id.
				get label() {
					return entry.sol !== undefined
						? m.panorama_sol({ sol: entry.sol })
						: (entry.title ?? entry.id);
				},
				get when() {
					return (when ??= formatIsoDate(entry.time));
				},
				get image() {
					return panoramaPreviewUrl(entry);
				},
				get href() {
					return href(entry);
				}
			};
		})
	);

	const player = new TripPlayback<Item>({
		get clock() {
			return clock;
		},
		entries: () => items,
		focus: request
	});
	$effect(() => () => player.dispose());

	/** The stop a drag or a held key is on. */
	let moved = $state<string>();
	/** The stop whose panorama is on its way. */
	let asked = $state<string>();
	const openId = $derived(asked ?? activeId);
	/** The card in view. */
	const shownId = $derived(moved ?? openId);

	/** The stop nearest to `jd`: the open one where another shares its
	 *  timestamp. */
	function itemNear(jd: number): Item | undefined {
		const nearest = items[nearestEntryIndex(items, jd)];
		return items.find((item) => item.id === openId && item.startJd === nearest?.startJd) ?? nearest;
	}

	function scrub(jd: number): void {
		player.stop();
		clock.setJD(jd);
		moved = itemNear(jd)?.id;
	}

	function endScrub(jd: number | null): void {
		player.stop();
		open(jd === null ? items.find((item) => item.id === openId) : itemNear(jd));
	}

	function request(item: Item): void {
		asked = item.id;
		void onPick(item.entry).finally(() => {
			if (asked === item.id) asked = undefined;
		});
	}

	/** Rest on a stop, and open its panorama unless it is open already. */
	function open(item: Item | undefined): void {
		moved = undefined;
		if (!item) return;
		clock.setJD(item.startJd);
		if (item.id !== openId) request(item);
	}

	// Stepping walks from the card in view, not from the clock: two cameras
	// shooting at once share a timestamp, and a step off the clock would land
	// back on the first of them.
	function step(delta: number, held = false): void {
		player.stop();
		const at = shownId === undefined ? -1 : items.findIndex((item) => item.id === shownId);
		const index =
			at >= 0
				? Math.min(items.length - 1, Math.max(0, at + delta))
				: stepEntryIndex(items, clock.jd, delta);
		const item = items[index];
		if (!held || !item) return open(item);
		clock.setJD(item.startJd);
		moved = item.id;
	}
</script>

{#snippet title()}
	{m.probe_timeline()}
{/snippet}

<TimelineStrip
	{items}
	{title}
	{clock}
	{positionClass}
	{onClose}
	activeId={shownId}
	{aside}
	{bare}
	closeLabel={m.panorama_map_collapse()}
	onPick={() => player.stop()}
	onScrub={scrub}
	onScrubEnd={endScrub}
	playing={player.playing}
	onTogglePlay={() => player.toggle()}
	playLabel={m.panorama_traverse_play()}
	onStep={step}
/>
