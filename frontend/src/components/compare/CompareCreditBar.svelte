<!--
  The map's credit bar, fed what the comparison row draws: the surface maps and
  relief on its spheres, the meshes standing in for a shape or a craft, and the
  catalogues behind its stars.
  Follows the page, so a body two pages away is not credited until it is drawn.
-->
<script lang="ts">
	import { onMount } from 'svelte';
	import * as m from '#lib/paraglide/messages.js';
	import { compareCatalogueCredits } from '#lib/credits/star-sources.ts';
	import { loadLayerCredits, type TextureSource } from '#lib/credits/texture-credits.ts';
	import { creditSources } from '#lib/credits/credit-works.ts';
	import { rowQualifier, type ImageryLayer } from '#lib/credits/imagery-layers.ts';
	import { lineupModelCredits } from '../detail/charts/lineup-model-credits.svelte';
	import { lineupDrawsShapeModel } from '#lib/scene/objects/body/shape-model-policy.ts';
	import { fetchExtrasolarMetadata, type ExtrasolarMetadata } from '#lib/fetch/extrasolar/files.ts';
	import type { LineupBody } from '../detail/charts/BodyLineup.svelte';
	import AttributionBar, { type AttributionChip } from '../attribution/AttributionBar.svelte';
	import type { CreditRow, CreditSection } from '../attribution/AttributionPopover.svelte';

	interface Props {
		/** What the row is drawing right now, asides included. */
		bodies: LineupBody[];
		/** Whether the stage is dark in either theme. */
		sky: boolean;
	}

	let { bodies, sky }: Props = $props();

	let textures = $state<Map<string, TextureSource> | null>(null);
	let relief = $state<Map<string, TextureSource> | null>(null);
	let meta = $state.raw<ExtrasolarMetadata | null>(null);

	onMount(() => {
		loadLayerCredits('textures').then((c) => (textures = c));
		loadLayerCredits('displacement').then((c) => (relief = c));
		fetchExtrasolarMetadata().then(
			(loaded) => (meta = loaded),
			(e: unknown) => console.warn('[credits] extrasolar metadata did not load:', e)
		);
	});

	const imageryRows = $derived.by<CreditRow[]>(() => {
		const rows: CreditRow[] = [];
		for (const b of bodies) {
			if (b.craft) continue;
			const layers: Array<{ layer: ImageryLayer; credit: TextureSource }> = [];
			const surface = b.texture === false ? undefined : textures?.get(b.id);
			if (surface) layers.push({ layer: 'surface', credit: surface });
			const topography = b.displacement ? relief?.get(b.id) : undefined;
			if (topography) layers.push({ layer: 'topography', credit: topography });
			for (const { layer, credit } of layers) {
				const note = rowQualifier(layers.length > 1 ? layer : undefined, credit.artistImpression);
				rows.push({
					label: note ? `${b.name} (${note})` : b.name,
					sources: creditSources(credit.works),
					license: credit.license
				});
			}
		}
		return rows;
	});

	const modelRows = $derived.by<CreditRow[]>(() => {
		const rows: CreditRow[] = [];
		for (const b of bodies) {
			// The row records the credit of each mesh it drew, off the GLB itself.
			const drawsMesh = b.model && (b.craft || lineupDrawsShapeModel(b));
			const credit = drawsMesh ? lineupModelCredits.get(b.model!) : undefined;
			if (credit)
				rows.push({
					label: b.name,
					sources: [{ href: credit.url, name: credit.name }],
					license: credit.license
				});
		}
		return rows;
	});

	const starRows = $derived<CreditRow[]>(
		compareCatalogueCredits(
			meta,
			bodies.map((b) => b.id)
		).map((c) => ({
			label: c.name,
			sources: [{ href: c.source, name: c.organisation }],
			license: c.license
		}))
	);

	const names = (rows: CreditRow[]): string[] =>
		[...new Set(rows.flatMap((r) => r.sources.map((s) => s.name!)))].sort();

	const chips = $derived<AttributionChip[]>([
		{
			label: m.attribution_imagery(),
			names: names([...imageryRows, ...modelRows])
		},
		{
			label: m.attribution_stars(),
			names: names(starRows.filter((r) => r.license))
		}
	]);

	const sections = $derived.by<CreditSection[]>(() => {
		const out: CreditSection[] = [];
		if (imageryRows.length)
			out.push({ title: m.attribution_section_imagery_all(), rows: imageryRows });
		if (modelRows.length) out.push({ title: m.attribution_section_models(), rows: modelRows });
		if (starRows.length) out.push({ title: m.attribution_section_stars(), rows: starRows });
		return out;
	});
</script>

<AttributionBar {chips} {sections} tone={sky ? 'sky' : 'surface'} />
