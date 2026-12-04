<!--
  The map's credit bar, fed what the comparison row draws: the surface maps and
  relief on its spheres, the meshes standing in for a shape or a craft, and the
  catalogues behind its stars and its galaxies, clusters and groups.
  Follows the page, so a body two pages away is not credited until it is drawn.
-->
<script lang="ts">
	import { onMount } from 'svelte';
	import * as m from '#lib/paraglide/messages.js';
	import { compareCatalogueCredits } from '#lib/credits/star-sources.ts';
	import { loadLayerCredits, type TextureSource } from '#lib/credits/texture-credits.ts';
	import { rowQualifier, type ImageryLayer } from '#lib/credits/imagery-layers.ts';
	import { lineupModelCredits } from '../detail/charts/lineup-model-credits.svelte';
	import { lineupDrawsShapeModel } from '#lib/scene/objects/body/shape-model-policy.ts';
	import {
		fetchExtrasolarMetadata,
		type ExtrasolarCredit,
		type ExtrasolarMetadata
	} from '#lib/fetch/extrasolar/files.ts';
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
					href: credit.source,
					label: note ? `${b.name} (${note})` : b.name,
					sub: credit.organisation,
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
				rows.push({ href: credit.url, label: b.name, sub: credit.name, license: credit.license });
		}
		return rows;
	});

	const catalogues = $derived(
		compareCatalogueCredits(
			meta,
			bodies.map((b) => b.id)
		)
	);
	const catalogueRows = (credits: ExtrasolarCredit[]): CreditRow[] =>
		credits.map((c) => ({
			href: c.source,
			label: c.name,
			sub: c.organisation,
			license: c.license
		}));
	const starRows = $derived(catalogueRows(catalogues.stars));
	const galaxyRows = $derived(catalogueRows(catalogues.galaxies));
	const licensed = (rows: CreditRow[]) =>
		[...new Set(rows.filter((r) => r.license).map((r) => r.sub!))].sort();

	const chips = $derived<AttributionChip[]>([
		{
			label: m.attribution_imagery(),
			names: [...new Set([...imageryRows, ...modelRows].map((r) => r.sub!))].sort()
		},
		{ label: m.attribution_stars(), names: licensed(starRows) },
		{ label: m.attribution_galaxies(), names: licensed(galaxyRows) }
	]);

	const sections = $derived.by<CreditSection[]>(() => {
		const out: CreditSection[] = [];
		if (imageryRows.length)
			out.push({ title: m.attribution_section_imagery_all(), rows: imageryRows });
		if (modelRows.length) out.push({ title: m.attribution_section_models(), rows: modelRows });
		if (starRows.length) out.push({ title: m.attribution_section_stars(), rows: starRows });
		if (galaxyRows.length) out.push({ title: m.attribution_section_galaxies(), rows: galaxyRows });
		return out;
	});
</script>

<AttributionBar {chips} {sections} tone={sky ? 'sky' : 'surface'} />
