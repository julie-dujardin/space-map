<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import { withoutRefs } from '#lib/format/entity-refs.ts';
	import type {
		EntityRef,
		GlobalObjectData,
		LocalizedObjectData
	} from '#lib/fetch/objects/object-data.ts';
	import { formatIsoDate } from '#lib/format/date.ts';
	import { discoveryRecord } from '#lib/format/discovery-record.ts';
	import Section from './kit/Section.svelte';
	import Row from './kit/Row.svelte';
	import EntityLinks from './kit/EntityLinks.svelte';

	interface Props {
		global: GlobalObjectData | null;
		localized: LocalizedObjectData | null;
		/** What another part of the panel names, so that "Part of" leaves it out. */
		shown?: readonly EntityRef[];
	}

	let { global, localized, shown = [] }: Props = $props();

	let isSpacecraft = $derived(global?.type === 'spacecraft' || global?.type === 'debris');

	let johnston = $derived(global?.johnston);
	let { discovered, firstObserved, discoverers, severalDiscoverers, site } = $derived(
		discoveryRecord(global, localized)
	);
	let asteroidFamily = $derived(localized?.asteroid_family);
	let partOf = $derived(
		withoutRefs(localized?.part_of, asteroidFamily ? [asteroidFamily, ...shown] : shown)
	);
	let namedAfter = $derived(localized?.named_after);

	// The archive dates the announcement as well as the discovery, days to
	// years apart. Both answer "when was this found", so the announcement is
	// only worth a row where no discovery date is known.
	let announced = $derived(discovered || firstObserved ? undefined : johnston?.announced);

	let hasFields = $derived(
		!!(
			discovered ||
			firstObserved ||
			discoverers ||
			site ||
			asteroidFamily ||
			partOf.length > 0 ||
			namedAfter ||
			johnston?.discovery_method ||
			announced
		)
	);
	let hasContent = $derived(!isSpacecraft && hasFields);
</script>

{#snippet credit(by: string | EntityRef[])}
	{#if typeof by === 'string'}{by}{:else}<EntityLinks entities={by} />{/if}
{/snippet}

{#if hasContent}
	<Section title={m.discovery()}>
		{#if discovered}
			<Row label={m.exoplanet_row_discovery_date()} value={formatIsoDate(discovered)} />
		{:else if firstObserved}
			<Row label={m.first_observed()} value={formatIsoDate(firstObserved)} />
		{/if}
		{#if discoverers}
			<Row label={severalDiscoverers ? m.discoverers() : m.discoverer()}>
				{@render credit(discoverers)}
			</Row>
		{/if}
		{#if site}
			<Row label={m.discovery_site()}>
				{@render credit(site)}
			</Row>
		{/if}
		{#if johnston?.discovery_method}
			<Row
				label={m.discovery_method()}
				value={johnston.discovery_method}
				tooltip={m.tooltip_discovery_method()}
			/>
		{/if}
		{#if announced}
			<Row label={m.discovery_announcement()} value={formatIsoDate(announced)} />
		{/if}
		{#if namedAfter && namedAfter.length > 0}
			<Row label={m.property_name_named_after()}>
				<EntityLinks entities={namedAfter} />
			</Row>
		{/if}
		{#if asteroidFamily}
			<Row label={m.property_name_asteroid_family()}>
				<EntityLinks entities={[asteroidFamily]} />
			</Row>
		{/if}
		{#if partOf.length > 0}
			<Row label={m.property_name_part_of()}>
				<EntityLinks entities={partOf} />
			</Row>
		{/if}
	</Section>
{/if}
