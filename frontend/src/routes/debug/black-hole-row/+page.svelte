<!-- Scratch: the classification rows of a held black hole, candidate and confirmed. -->
<script lang="ts">
	import * as Tooltip from '#lib/components/ui/tooltip/index.js';
	import Section from '../../../components/detail/sections/kit/Section.svelte';
	import StarRowList from '../../../components/detail/sections/star/StarRowList.svelte';
	import { systemSections } from '../../../components/detail/sections/star/system-rows';
	import { A, heldValues, systemNodeOf } from '#lib/fetch/extrasolar/__fixtures__/system-node.ts';
	import { resolvedSystemRecord } from '#lib/fetch/extrasolar/__fixtures__/record.ts';

	const base = resolvedSystemRecord(A, null);
	const record = { ...base, metadata: { ...base.metadata, class: 'black hole', radius: null } };
	const sections = (classBasis: string) =>
		systemSections(
			record,
			systemNodeOf(A, {
				stars: 1,
				distance: 480,
				ra: 262.17,
				dec: -0.58,
				star: heldValues({
					teff: null,
					spectralType: null,
					mass: 9.62,
					classBasis
				})
			}),
			null
		).filter((s) => s.key === 'classification' || s.key === 'interior');
</script>

<Tooltip.Provider>
	<main class="bg-background text-foreground mx-auto flex max-w-sm flex-col gap-6 p-4 text-sm">
		{#each ['candidate', 'confirmed'] as basis (basis)}
			{#each sections(basis) as section (section.key)}
				{#snippet rowList()}
					<StarRowList rows={section.rows} />
				{/snippet}
				<Section title={section.title} children={rowList} />
			{/each}
		{/each}
	</main>
</Tooltip.Provider>
