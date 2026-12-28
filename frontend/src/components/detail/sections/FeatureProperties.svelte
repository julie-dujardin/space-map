<script lang="ts">
	import Link from './kit/Link.svelte';
	import { getContext, untrack } from 'svelte';
	import { isIauFeature } from '#lib/fetch/nomenclature/feature-id.ts';
	import type { NomenclatureFeature } from '#lib/fetch/nomenclature/fetch.ts';
	import { localizeFeatures, type FeatureDetailData } from '#lib/fetch/nomenclature/details.ts';
	import type { ObservatoryPlace } from '#lib/fetch/nomenclature/observatories.ts';
	import { EARTH_ID } from '#lib/constants.ts';
	import { formatEarthCoordinates } from '#lib/format/coordinates.ts';
	import { formatDegrees, formatQuantity } from '#lib/format/quantities.ts';
	import { diameterReading, type Reading } from '#lib/format/readings.ts';
	import { formatApprovalDate } from '#lib/format/date.ts';
	import * as m from '#lib/paraglide/messages.js';
	import * as Tooltip from '#lib/components/ui/tooltip/index.js';
	import Section from './kit/Section.svelte';
	import Row from './kit/Row.svelte';
	import EntityLinks from './kit/EntityLinks.svelte';
	import { featureTypeSlug } from '#lib/fetch/groups/registry.ts';
	import {
		featureTypeDescription,
		featureTypeLabel,
		telescopeKindLabel
	} from '#lib/format/feature-type.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import { applyFocus, serializeUrl, urlTypeFromId } from '#lib/state/url.ts';
	import { groupClick, groupHref } from '#lib/state/focus-link.ts';
	import { isModifiedClick } from '#lib/modified-click.ts';

	const appState = getContext<AppState | undefined>('appState');

	interface Props {
		feature: NomenclatureFeature;
		detail: FeatureDetailData | null;
		/** Host body, so the quadrangle row can open its Surface tab. */
		hostId?: string;
		hostName?: string;
		/** The entry of an observatory or a telescope in their index, which has
		 *  sections of its own for its light and its telescopes. */
		observatory?: ObservatoryPlace;
	}

	let { feature, detail, hostId, hostName, observatory }: Props = $props();

	let glb = $derived(detail?.global);
	let wd = $derived(detail?.global?.wikidata);
	let loc = $derived(detail?.localized);
	let parentFeature = $derived(
		glb?.parent_feature ? localizeFeatures([glb.parent_feature], loc) : []
	);
	let contains = $derived(localizeFeatures(glb?.contains ?? [], loc));
	let isGroundPlace = $derived(glb?.source === 'telescopes');
	let satelliteFeatures = $derived(
		observatory ? [] : localizeFeatures(glb?.satellite_features ?? [], loc)
	);
	// Radar and the Sun are what a telescope is for, which its light does not say.
	let showsKind = $derived(
		!observatory?.light?.length || glb?.kind === 'solar' || glb?.kind === 'radar'
	);

	// IAU diameters span small craters in metres to maria of thousands of km.
	let diameter = $derived.by<Reading | null>(() => {
		if (!isIauFeature(feature.featureId) || feature.diameterM <= 0) return null;
		if (feature.diameterM >= 1000)
			return diameterReading(feature.diameterM / 1000, { planet: true });
		return { value: formatQuantity({ value: feature.diameterM, unit: 'metre' }) };
	});
	let coordsText = $derived(
		hostId === EARTH_ID
			? formatEarthCoordinates(feature.lat, feature.lon)
			: `${formatDegrees(feature.lat)}, ${formatDegrees(feature.lon)}`
	);

	// IAU types that run long rather than round: valleys, ridges, rilles,
	// scarps, chains, furrows. The gazetteer's "diameter" is the longest
	// dimension either way, so one row says it, by the name that fits.
	const LINEAR_TYPES = new Set([
		'AR',
		'CA',
		'CM',
		'DO',
		'FE',
		'FM',
		'FO',
		'FT',
		'LI',
		'RI',
		'RU',
		'SC',
		'SE',
		'SU',
		'VA',
		'VI'
	]);
	let sizeRow = $derived.by<(Reading & { label: string }) | null>(() => {
		if (LINEAR_TYPES.has(feature.typeCode)) {
			// A length is not a body size, so it has no comparison.
			const value = wd?.length ? formatQuantity(wd.length) : diameter?.value;
			return value ? { label: m.property_name_length(), value } : null;
		}
		return diameter ? { label: m.diameter(), ...diameter } : null;
	});

	// The type row links to that type's collection page, and is left out for a type
	// that has none. The slug comes from the group index (untracked so resolving it
	// doesn't re-trigger the load).
	let typeSlug = $state<string | undefined>(undefined);
	$effect(() => {
		const code = feature.typeCode;
		untrack(() => {
			featureTypeSlug(code).then((slug) => {
				if (feature.typeCode === code) typeSlug = slug;
			});
		});
	});
	let typeLabel = $derived(featureTypeLabel(typeSlug) ?? feature.typeCode);
	let typeDescription = $derived(featureTypeDescription(typeSlug) ?? null);

	// The quadrangle row targets the host body's Surface tab, zoomed onto that
	// chart. The code rides in `short_name` (see the nomenclature writer).
	let quadTarget = $derived.by(() => {
		const code = loc?.quadrangle?.short_name;
		if (!code || !hostId || !appState) return undefined;
		return {
			code,
			href: serializeUrl(
				applyFocus(appState.view, {
					type: urlTypeFromId(hostId),
					id: hostId,
					name: hostName ?? '',
					tab: 'features',
					quad: code
				})
			)
		};
	});

	// `focusHref`/`focusClick` carry no quadrangle, so this one keeps its own
	// URL and goes through `setFocus`.
	function openQuad(e: MouseEvent) {
		if (isModifiedClick(e) || !appState || !hostId || !quadTarget) return;
		e.preventDefault();
		appState.setFocus({
			type: urlTypeFromId(hostId),
			id: hostId,
			name: hostName ?? '',
			tab: 'features',
			quad: quadTarget.code
		});
	}
</script>

{#snippet typeText(slug: string)}
	<Link href={groupHref(appState, slug, typeLabel)} onclick={groupClick(appState, slug, typeLabel)}
		>{typeLabel}</Link
	>
{/snippet}

<Section title={m.surface_feature()}>
	{#if typeSlug}
		{@const slug = typeSlug}
		<Row label={m.feature_type()}>
			{#if typeDescription}
				<Tooltip.Root>
					<Tooltip.Trigger>
						{#snippet child({ props })}
							<span class="cursor-help decoration-dotted underline underline-offset-2" {...props}>
								{@render typeText(slug)}
							</span>
						{/snippet}
					</Tooltip.Trigger>
					<Tooltip.Content>{typeDescription}</Tooltip.Content>
				</Tooltip.Root>
			{:else}
				{@render typeText(slug)}
			{/if}
		</Row>
	{/if}
	{#if glb?.under_construction}
		<Row label={m.ops_status()} value={m.telescope_under_construction()} />
	{/if}
	{#if glb?.kind && showsKind}
		<Row label={m.telescope_kind()} value={telescopeKindLabel(glb.kind)} />
	{/if}
	{#if loc?.operators?.length}
		<Row label={m.group_label_operators({ count: loc.operators.length })}>
			<EntityLinks entities={loc.operators} />
		</Row>
	{/if}
	<Row label={m.coordinates()} value={coordsText} />
	{#if sizeRow}
		<Row label={sizeRow.label} value={sizeRow.value} valueTooltip={sizeRow.tooltip} />
	{/if}
	{#if wd?.vertical_depth}
		<Row label={m.feature_depth()} value={formatQuantity(wd.vertical_depth)} />
	{/if}
	{#if wd?.width}
		<Row label={m.property_name_width()} value={formatQuantity(wd.width)} />
	{/if}
	{#if wd?.height}
		<Row label={m.feature_height()} value={formatQuantity(wd.height)} />
	{/if}
	{#if wd?.area}
		<Row label={m.feature_area()} value={formatQuantity(wd.area)} />
	{/if}
	{#if wd?.elevation}
		<Row label={m.feature_elevation()} value={formatQuantity(wd.elevation)} />
	{/if}
	{#if glb?.approval_date}
		<Row label={m.feature_named_date()} value={formatApprovalDate(glb.approval_date)} />
	{/if}
	{#if glb?.origin}
		<Row label={m.feature_origin()}>
			<span class="block whitespace-normal text-end">{glb.origin}</span>
		</Row>
	{/if}
	{#if loc?.named_after?.length}
		<Row label={m.property_name_named_after()}>
			<EntityLinks entities={loc.named_after} />
		</Row>
	{/if}
	{#if parentFeature.length}
		<Row label={isGroundPlace ? m.telescope_site() : m.feature_parent_feature()}>
			<EntityLinks entities={parentFeature} />
		</Row>
	{/if}
	{#if loc?.quadrangle}
		<Row label={m.feature_quadrangle()}>
			{#if quadTarget}
				<!-- The Surface tab this opens carries the quadrangle's Wikipedia
				     extract and its source link, so the row stays one plain
				     in-app link. -->
				<span class="text-muted-foreground flex min-w-0 items-center justify-end">
					<Link href={quadTarget.href} onclick={openQuad} dir="auto" class="truncate"
						>{loc.quadrangle.name}</Link
					>
				</span>
			{:else}
				<EntityLinks entities={[loc.quadrangle]} />
			{/if}
		</Row>
	{/if}
	{#if loc?.inside_of?.length}
		<Row label={m.feature_inside_of()}>
			<EntityLinks entities={loc.inside_of} />
		</Row>
	{/if}
	{#if contains.length}
		<Row label={m.feature_contains()}>
			<EntityLinks entities={contains} />
		</Row>
	{/if}
	{#if satelliteFeatures.length}
		<Row label={isGroundPlace ? m.site_telescopes() : m.feature_satellite_features()}>
			<EntityLinks entities={satelliteFeatures} />
		</Row>
	{/if}
</Section>
