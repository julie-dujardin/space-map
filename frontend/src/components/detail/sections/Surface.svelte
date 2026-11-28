<script lang="ts">
	/**
	 * What it is like on the outside: how big it is, how it looks, how hot it
	 * is, what holds you down and how much radiation it delivers — everything
	 * measured at a surface, a cloud deck or a photosphere rather than deep
	 * inside.
	 *
	 * The temperature bar drops `core` readings: those are modelled central
	 * temperatures and belong to Interior, and a scale holding both would be
	 * useless anyway — the Sun's core runs 15.5 million K against a 5772 K
	 * photosphere.
	 */
	import * as m from '#lib/paraglide/messages.js';
	import { NO_SURFACE_BODY_IDS } from '#lib/constants.ts';
	import { isNaturalBodyType } from '#lib/types/objects.ts';
	import type { GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
	import {
		formatMeasuredQuantity,
		formatNumber,
		formatQuantity,
		formatReadingSpan,
		formatUnit,
		joinParts,
		powerOfTen
	} from '#lib/format/quantities.ts';
	import { diameterReading, gravityReading, luminosityReading } from '#lib/format/readings.ts';
	import { cancerRiskPerYear, formatDoseRate, timeToLethalDose } from '#lib/format/radiation.ts';
	import { gravityLabel } from '#lib/format/gravity.ts';
	import { meanRadiusKm } from '#lib/fetch/objects/physical.ts';
	import { diameterKmFromH, BRIGHT_ALBEDO, DARK_ALBEDO } from '#lib/math/h-magnitude.ts';
	import Section from './kit/Section.svelte';
	import Row from './kit/Row.svelte';
	import TemperatureScale from './kit/TemperatureScale.svelte';
	import { nominalNote } from './kit/body-rows';

	interface Props {
		global: GlobalObjectData | null;
	}

	let { global }: Props = $props();

	let wd = $derived(global?.wikidata);
	let sbdb = $derived(global?.sbdb);
	let radii = $derived(global?.radii);
	// Body rows are for bodies only — a craft's dimensions belong to the
	// Spacecraft section.
	let natural = $derived(isNaturalBodyType(global?.type));
	let planet = $derived(global?.type !== 'star');
	let self = $derived(global?.id);

	// {a, b} are the equatorial radii (X, Y) and c is along the spin axis. The
	// section gives diameters. A triaxial body (Pan, Phobos) keeps both
	// equatorial axes and reads against their mean.
	let diameterRows = $derived.by(() => {
		if (!radii) return null;
		const { a, b, c } = radii;
		const size = (km: number, text?: string) => diameterReading(km, { text, planet, self });
		if (a === b && b === c) return [{ label: m.diameter(), ...size(2 * a) }];
		const text =
			a === b
				? undefined
				: joinParts({
						value: `${formatNumber(2 * a)} × ${formatNumber(2 * b)}`,
						unit: formatUnit('kilometre')
					});
		return [
			{ label: m.equatorial_diameter(), ...size(a + b, text) },
			{ label: m.polar_diameter(), ...size(2 * c) }
		];
	});

	// Triaxial bodies use Knud Thomsen's approximation (p=1.6075, ~1% error).
	// Only spheroids get one — planets and dwarf planets — and the giants drop
	// out too (their radius bounds a gas envelope, not a surface).
	let surfaceAreaKm2 = $derived.by(() => {
		if (global?.type !== 'planet' && global?.type !== 'dwarf_planet') return null;
		if (NO_SURFACE_BODY_IDS.has(global.id)) return null;
		if (radii) {
			const { a, b, c } = radii;
			const p = 1.6075;
			const mean = (Math.pow(a * b, p) + Math.pow(a * c, p) + Math.pow(b * c, p)) / 3;
			return 4 * Math.PI * Math.pow(mean, 1 / p);
		}
		const radiusKm = meanRadiusKm(global);
		if (radiusKm == null) return null;
		return 4 * Math.PI * radiusKm * radiusKm;
	});

	// H-magnitude size estimate when no measured size exists (assumed albedo
	// matches the ingested DAMIT model scale); a measured albedo pins it.
	let estimatedDiameterKm = $derived.by(() => {
		if (!sbdb || sbdb.H == null) return null;
		if (radii || sbdb.diameter || sbdb.extent || wd?.length || wd?.width) return null;
		if (sbdb.albedo) return { nominal: diameterKmFromH(sbdb.H, sbdb.albedo), range: null };
		return {
			nominal: diameterKmFromH(sbdb.H),
			range: [diameterKmFromH(sbdb.H, BRIGHT_ALBEDO), diameterKmFromH(sbdb.H, DARK_ALBEDO)]
		};
	});

	// Physically-derived surface colour + how it was obtained, for the swatch +
	// TrueColorTools credit.
	const COLOUR_METHOD = {
		spectrum: m.colour_method_spectrum,
		photometry: m.colour_method_photometry,
		taxonomy: m.colour_method_taxonomy,
		albedo: m.colour_method_albedo
	};
	// Small bodies carry it under `sbdb`; moons top-level, when textureless
	let colourSource = $derived(
		sbdb ?? (global && !global.map_texture_available ? global : undefined)
	);
	let colour = $derived(colourSource?.color);
	let colourMethod = $derived(
		colourSource?.color_method ? COLOUR_METHOD[colourSource.color_method]() : null
	);

	let outsideTemperatures = $derived.by(() => {
		const temperatures = global?.temperatures;
		if (!temperatures) return null;
		const readings = temperatures.readings.filter((r) => r.part !== 'core');
		return readings.length ? { ...temperatures, readings } : null;
	});

	let radiation = $derived(global?.radiation);

	// Published beats computed, and only one of the two is ever present.
	let dose = $derived(
		radiation?.surface_dose?.sv_per_day.value ?? radiation?.modelled_surface_dose?.sv_per_day
	);

	// A rate this large is an acute injury and a percentage of it is unreadable
	// — Europa's works out at two million percent of a lethal dose per day. The
	// environment's own `kind` decides which sentence applies, not the size of
	// the number, because the two are different quantities and not two ends of
	// one scale.
	let doseNote = $derived.by(() => {
		if (dose == null) return undefined;
		return radiation?.kind === 'trapped'
			? m.radiation_lethal_in({ duration: timeToLethalDose(dose) })
			: m.radiation_cancer_risk({ percent: cancerRiskPerYear(dose) });
	});

	// Where the figure came from, appended to the reading above: a measurement,
	// somebody's transport code, or ours.
	let doseProvenance = $derived.by(() => {
		if (radiation?.modelled_surface_dose) return m.radiation_from_model();
		if (radiation?.surface_dose?.sv_per_day.modelled) return m.radiation_modelled();
		return undefined;
	});

	// Its own derived: Svelte's transform drops load-bearing parens around an
	// inline `natural && (a || b || …)` group.
	let hasBodyRows = $derived(
		!!(
			diameterRows ||
			sbdb?.diameter ||
			sbdb?.extent ||
			wd?.length ||
			wd?.width ||
			estimatedDiameterKm ||
			wd?.surface_gravity ||
			wd?.population
		)
	);

	let luminosity = $derived(global?.luminosity_w);

	let hasContent = $derived(
		luminosity != null ||
			sbdb?.albedo ||
			outsideTemperatures != null ||
			wd?.absolute_magnitude != null ||
			sbdb?.H != null ||
			wd?.apparent_magnitude != null ||
			sbdb?.spec_B ||
			sbdb?.spec_T ||
			colour ||
			dose != null ||
			(natural && hasBodyRows)
	);
</script>

{#if hasContent}
	<Section title={m.surface()}>
		{#if natural}
			{#if diameterRows}
				{#each diameterRows as row (row.label)}
					<Row
						label={row.label}
						value={row.value}
						valueTooltip={row.tooltip}
						note={nominalNote(global?.radii_nominal)}
					/>
				{/each}
			{:else if sbdb?.diameter}
				{@const reading = diameterReading(sbdb.diameter, { planet, self })}
				<Row label={m.diameter()} value={reading.value} valueTooltip={reading.tooltip} />
			{:else}
				{#if wd?.length}
					<Row label={m.property_name_length()} value={formatQuantity(wd.length)} />
				{/if}
				{#if wd?.width}
					<Row label={m.property_name_width()} value={formatQuantity(wd.width)} />
				{/if}
				{#if sbdb?.extent}
					<Row label={m.extent()} value={sbdb.extent} tooltip={m.tooltip_extent()} />
				{/if}
			{/if}
			{#if estimatedDiameterKm}
				{@const km = (value: number) => ({
					value: formatNumber(value),
					unit: formatUnit('kilometre', true)
				})}
				{@const range = estimatedDiameterKm.range}
				{@const reading = diameterReading(estimatedDiameterKm.nominal, {
					text: range
						? formatReadingSpan(km(estimatedDiameterKm.nominal), km(range[0]), km(range[1]))
						: joinParts(km(estimatedDiameterKm.nominal)),
					planet,
					self
				})}
				<Row
					label={m.diameter()}
					value={reading.value}
					valueTooltip={[m.tooltip_diameter_estimated(), reading.tooltip]
						.filter(Boolean)
						.join(' — ')}
				/>
			{/if}
			{#if surfaceAreaKm2 != null}
				<Row
					label={m.surface_area()}
					value={formatQuantity({ value: surfaceAreaKm2, unit: 'square_kilometre' }, true)}
				/>
			{/if}
			{#if wd?.surface_gravity}
				{@const reading = gravityReading(wd.surface_gravity, global?.atmosphere?.pressure?.level)}
				<!-- Gees, like the stat card: what standing there feels like. -->
				<Row
					label={gravityLabel(global)}
					tooltip={reading.definition}
					value={reading.value}
					valueTooltip={reading.tooltip}
				/>
			{/if}
			{#if wd?.population}
				<Row label={m.property_name_population()} value={formatNumber(wd.population)} />
			{/if}
		{/if}
		{#if luminosity != null}
			{@const reading = luminosityReading(luminosity, {
				text: formatMeasuredQuantity({
					value: luminosity,
					unit: m.symbol_watt(),
					maxSignificantDigits: 3,
					power: powerOfTen(luminosity, 3)
				})
			})}
			<Row
				label={m.star_stat_luminosity()}
				tooltip={m.tooltip_luminosity()}
				value={reading.value}
				valueTooltip={reading.tooltip}
			/>
		{/if}
		{#if dose != null}
			<Row
				label={m.radiation()}
				tooltip={m.tooltip_radiation()}
				value={formatDoseRate(dose)}
				valueTooltip={[doseNote, doseProvenance].filter(Boolean).join(' ')}
			/>
		{/if}
		{#if radiation?.orbit_dose}
			<Row
				label={m.radiation_in_orbit()}
				tooltip={m.tooltip_radiation_in_orbit()}
				value={formatDoseRate(radiation.orbit_dose.sv_per_day.value)}
				valueTooltip={m.radiation_cancer_risk({
					percent: cancerRiskPerYear(radiation.orbit_dose.sv_per_day.value)
				})}
			/>
		{/if}
		{#if sbdb?.albedo}
			<Row label={m.albedo()} value={formatNumber(sbdb.albedo)} tooltip={m.tooltip_albedo()} />
		{/if}
		{#if wd?.absolute_magnitude != null}
			<Row
				label={m.property_name_absolute_magnitude()}
				value={formatNumber(wd.absolute_magnitude)}
				tooltip={m.tooltip_absolute_magnitude()}
			/>
		{:else if sbdb?.H != null}
			<Row
				label={m.property_name_absolute_magnitude()}
				value={formatNumber(sbdb.H)}
				tooltip={m.tooltip_absolute_magnitude_h()}
			/>
		{/if}
		{#if wd?.apparent_magnitude != null}
			<Row
				label={m.property_name_apparent_magnitude()}
				value={formatNumber(wd.apparent_magnitude)}
				tooltip={m.tooltip_apparent_magnitude()}
			/>
		{/if}
		{#if sbdb?.spec_B}
			<Row
				label={m.spectral_type_smassii()}
				value={sbdb.spec_B}
				tooltip={m.tooltip_spectral_type_smassii()}
			/>
		{/if}
		{#if sbdb?.spec_T}
			<Row
				label={m.spectral_type_tholen()}
				value={sbdb.spec_T}
				tooltip={m.tooltip_spectral_type_tholen()}
			/>
		{/if}
		{#if colour}
			<Row label={m.surface_colour()} tooltip={m.tooltip_surface_colour()}>
				<span class="inline-flex items-center gap-1.5">
					{#if colourMethod}<span class="text-muted-foreground">{colourMethod}</span>{/if}
					<span
						class="size-3.5 rounded-full border border-border"
						style="background-color: {colour}"
					></span>
				</span>
			</Row>
		{/if}
		{#snippet footer()}
			{#if outsideTemperatures}
				<TemperatureScale temperatures={outsideTemperatures} />
			{/if}
		{/snippet}
	</Section>
{/if}
