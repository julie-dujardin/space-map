<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import StatCardRow from './kit/StatCardRow.svelte';
	import type { Stat } from './kit/StatCard.svelte';
	import { observatoryStats } from './observatory/observatory-stats';
	import type { ObservatoryIndex } from '#lib/fetch/nomenclature/observatories.ts';
	import { activityFeed } from '#lib/state/activity.svelte.ts';
	import { isIauFeature } from '#lib/fetch/nomenclature/feature-id.ts';
	import type { NomenclatureFeature } from '#lib/fetch/nomenclature/fetch.ts';
	import type { FeatureDetailData } from '#lib/fetch/nomenclature/details.ts';
	import { formatQuantity } from '#lib/format/quantities.ts';
	import { diameterReading } from '#lib/format/readings.ts';

	interface Props {
		feature: NomenclatureFeature;
		detail: FeatureDetailData | null;
		observatories: ObservatoryIndex | null;
	}
	let { feature, detail, observatories }: Props = $props();

	// How big, how deep or tall, when it was named — coordinates place the
	// feature rather than describe it, so they stay a property row below.
	// Wikidata length is skipped when it only restates the IAU diameter, and
	// area is skipped entirely: its few values are unreliable.
	let stats = $derived.by<Stat[]>(() => {
		if (detail?.global?.source === 'telescopes') {
			const id = String(feature.featureId);
			const feed = observatories?.places[id]?.signals ? activityFeed() : null;
			return observatoryStats(id, detail.global, observatories, feed);
		}
		const out: Stat[] = [];
		const diameterM = isIauFeature(feature.featureId) ? feature.diameterM : 0;
		if (diameterM > 0)
			out.push({
				label: m.diameter(),
				// The gazetteer spans metre-wide landing stones to 11 000 km rift
				// systems. Past a kilometre, metres say nothing.
				...(diameterM >= 1000
					? diameterReading(diameterM / 1000, { planet: true })
					: { value: formatQuantity({ value: diameterM, unit: 'metre' }) })
			});

		const wd = detail?.global?.wikidata;
		const depth = wd?.vertical_depth;
		// The elevation of a place on Earth is a row, not a height.
		const height = wd?.height ?? (isIauFeature(feature.featureId) ? wd?.elevation : undefined);
		const length = wd?.length;
		if (depth) out.push({ label: m.feature_depth(), value: formatQuantity(depth) });
		else if (height) out.push({ label: m.feature_height(), value: formatQuantity(height) });
		else if (length && !restatesDiameter(length.value, length.unit, diameterM))
			out.push({ label: m.property_name_length(), value: formatQuantity(length) });

		const approval = detail?.global?.approval_date;
		if (approval) {
			// Pre-digital IAU rows are year-only, stamped 1 January; 49 of the 57
			// type pages inherit such a date. Only the year is real.
			const year = approval.slice(0, 4);
			if (/^\d{4}$/.test(year)) out.push({ label: m.feature_named_date(), value: year });
		}
		return out;
	});

	function restatesDiameter(value: number, unit: string, diameterM: number): boolean {
		if (!diameterM) return false;
		const metres = unit === 'kilometre' ? value * 1000 : unit === 'metre' ? value : null;
		if (metres == null) return false;
		return Math.abs(metres - diameterM) / diameterM < 0.1;
	}
</script>

<StatCardRow {stats} />
