<script lang="ts">
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';
	import PaletteIcon from '@lucide/svelte/icons/palette';
	import * as Alert from '#lib/components/ui/alert/index.js';
	import * as Collapsible from '#lib/components/ui/collapsible/index.js';
	import { extrasolarIdOf, planetOfObjectId } from '#lib/fetch/extrasolar/ids.ts';
	import { extrasolarLookup } from '#lib/fetch/extrasolar/lookup.ts';
	import { planetCatalogue } from '#lib/fetch/extrasolar/planets.ts';
	import { systemNode } from '#lib/fetch/extrasolar/systems.ts';
	import { impressionFacts, impressionText } from '#lib/format/impression-facts.ts';
	import { placementText } from '#lib/format/placement.ts';
	import * as m from '#lib/paraglide/messages.js';
	import type { Impression } from '#lib/scene/notice.ts';

	/** The warning while what is in view is an artist's impression: a sphere's
	 *  surface, with what its record measures, or the placement of a pair on
	 *  its orbit, with what of it is assumed. */
	interface Props {
		impression: Impression;
		/** Show the title alone until a tap opens the text. For a phone, where
		 *  the full text covers the body. */
		collapsible?: boolean;
	}

	let { impression, collapsible = false }: Props = $props();

	/** Null until the record is read. */
	let text = $state<string | null>(null);
	let open = $state(false);

	/** The text of `impression`, from its record. None for a pair whose
	 *  orbit is gone. */
	async function describe({ topic, id }: Impression): Promise<string | null> {
		if (topic === 'orbital-placement') {
			const node = extrasolarIdOf(id);
			const found = node === null ? null : await extrasolarLookup.live(node);
			const orbit = found?.kind === 'live' ? systemNode(found.record)?.orbit : null;
			return orbit ? placementText(orbit) : null;
		}
		const at = planetOfObjectId(id);
		if (!at) return impressionText([]);
		const found = await planetCatalogue.planet(at.host, at.n);
		const host = found?.system.hosts.find((h) => h.id === found.planet.host);
		return impressionText(found ? impressionFacts(found.planet, host) : []);
	}

	$effect(() => {
		let live = true;
		text = null;
		describe(impression).then(
			(found) => {
				if (live) text = found;
			},
			() => {
				if (live) text = impression.topic === 'artist-impression' ? impressionText([]) : null;
			}
		);
		return () => {
			live = false;
		};
	});
</script>

{#if text && collapsible}
	<Collapsible.Root bind:open>
		<Alert.Root
			class="bg-card/95 p-0 text-start shadow-lg backdrop-blur {open ? '' : 'w-fit max-w-full'}"
		>
			<Collapsible.Trigger
				class="flex w-full min-w-0 items-center gap-2 rounded-lg px-2.5 py-2 text-start outline-none focus-visible:ring-2 focus-visible:ring-ring"
			>
				<PaletteIcon class="size-4 shrink-0" />
				<span class="min-w-0 flex-1 truncate font-medium">{m.artist_impression_title()}</span>
				<ChevronDownIcon
					class="size-4 shrink-0 text-muted-foreground transition-transform duration-200 {open
						? 'rotate-180'
						: ''}"
				/>
			</Collapsible.Trigger>
			<Collapsible.Content class="px-2.5 pb-2 ps-8.5">
				<Alert.Description>{text}</Alert.Description>
			</Collapsible.Content>
		</Alert.Root>
	</Collapsible.Root>
{:else if text}
	<Alert.Root class="bg-card/95 text-start shadow-lg backdrop-blur">
		<PaletteIcon />
		<Alert.Title>{m.artist_impression_title()}</Alert.Title>
		<Alert.Description>{text}</Alert.Description>
	</Alert.Root>
{/if}
