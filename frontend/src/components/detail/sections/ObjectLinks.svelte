<script lang="ts">
	import Link from './kit/Link.svelte';
	import * as m from '#lib/paraglide/messages.js';
	import type { GlobalObjectData, LocalizedObjectData } from '#lib/fetch/objects/object-data.ts';
	import Row from './kit/Row.svelte';

	export interface LinkIdentifier {
		label: string;
		value: string;
		href?: string;
		/** The label is a catalogue's name, kept as written. */
		labelIsName?: boolean;
	}

	interface Props {
		global: GlobalObjectData | null;
		localized: LocalizedObjectData | null;
		extraIdentifiers?: LinkIdentifier[];
		extraAliases?: string[];
		extraLinks?: LinkRef[];
	}

	let {
		global,
		localized,
		extraIdentifiers = [],
		extraAliases = [],
		extraLinks = []
	}: Props = $props();

	let wikipediaUrl = $derived(localized?.wikipedia?.url);
	let nasaScienceUrl = $derived(global?.nasa_science_url);
	let websites = $derived(global?.wikidata?.website ?? []);
	let blogs = $derived(global?.wikidata?.blog ?? []);
	// SBDB lookup key; falls back to the SPK-ID for bodies with no MPC designation.
	let mpcDesignation = $derived(global?.cross_refs?.mpc_designation ?? global?.cross_refs?.spkid);
	// An unnumbered asteroid or comet is filed at the MPC under its provisional
	// designation; a moon's "S/…" one is not.
	let mpcFilesProvisional = $derived(
		!global?.cross_refs?.mpc_designation &&
			(global?.type.startsWith('asteroid') || global?.type === 'comet')
	);
	let naifId = $derived(global?.cross_refs?.naif_id);
	let noradCatId = $derived(global?.cross_refs?.norad_cat_id);
	let johnstonPage = $derived(global?.johnston?.page);

	const mpcUrl = (designation: string) =>
		`https://www.minorplanetcenter.net/db_search/show_object?object_id=${encodeURIComponent(designation)}`;

	// Each ID is this object's key in someone else's dataset, and links to its
	// entry there where the issuer has a page for it. The export's own key, a
	// probe's synthetic id, and the duplicate `sbdb_primary_designation` are
	// left out. Name-like designations first, then catalogue numbers in issuer
	// order.
	let identifiers = $derived.by(() => {
		const x = global?.cross_refs;
		const out: LinkIdentifier[] = [...extraIdentifiers];
		if (x?.mpc_designation)
			out.push({
				label: m.id_mpc(),
				value: String(x.mpc_designation),
				href: mpcUrl(x.mpc_designation)
			});
		if (global?.provisional_designation)
			out.push({
				label: m.id_provisional(),
				value: global.provisional_designation,
				href: mpcFilesProvisional ? mpcUrl(global.provisional_designation) : undefined
			});
		if (x?.iau_feature_id != null)
			out.push({
				label: m.id_iau_feature(),
				value: String(x.iau_feature_id),
				href: `https://planetarynames.wr.usgs.gov/Feature/${x.iau_feature_id}`
			});
		if (x?.naif_id != null) out.push({ label: m.id_naif(), value: String(x.naif_id) });
		if (x?.spkid != null) out.push({ label: m.id_spk(), value: String(x.spkid) });
		if (x?.norad_cat_id != null) out.push({ label: m.id_norad(), value: String(x.norad_cat_id) });
		// The NSSDC assigns COSPAR IDs.
		if (x?.cospar_id)
			out.push({
				label: m.id_cospar(),
				value: x.cospar_id,
				href: `https://nssdc.gsfc.nasa.gov/nmc/spacecraft/display.action?id=${encodeURIComponent(x.cospar_id)}`
			});
		if (x?.wikidata_qid)
			out.push({
				label: m.id_wikidata(),
				value: x.wikidata_qid,
				href: `https://www.wikidata.org/wiki/${x.wikidata_qid}`
			});
		return out;
	});

	// A name that an identifier row shows already is no alias.
	let aliases = $derived.by(() => {
		const shown = new Set(identifiers.map((x) => x.value));
		const all = new Set([...(localized?.aliases ?? []), ...extraAliases]);
		return [...all].filter((alias) => !shown.has(alias));
	});

	interface LinkRef {
		href: string;
		label: string;
	}

	let links = $derived.by(() => {
		const result: LinkRef[] = [...extraLinks];
		if (wikipediaUrl) result.push({ href: wikipediaUrl, label: m.source_wikipedia_name() });
		if (nasaScienceUrl) result.push({ href: nasaScienceUrl, label: m.nasa_science() });
		for (const url of websites)
			result.push({ href: url, label: new URL(url).hostname.replace(/^www\./, '') });
		for (const url of blogs) result.push({ href: url, label: m.property_name_blog() });
		if (johnstonPage) result.push({ href: johnstonPage, label: m.source_johnston_name() });
		if (naifId)
			result.push({
				href: `https://ssd.jpl.nasa.gov/api/horizons.api?format=text&COMMAND='${naifId}'`,
				label: m.jpl_horizons()
			});
		if (mpcDesignation)
			result.push({
				href: `https://ssd.jpl.nasa.gov/tools/sbdb_lookup.html#/?sstr=${encodeURIComponent(String(mpcDesignation))}`,
				label: m.jpl_sbdb()
			});
		if (noradCatId) {
			result.push({
				href: `https://celestrak.org/NORAD/elements/graph-orbit-data.php?CATNR=${noradCatId}`,
				label: m.celestrak_orbit_data()
			});
			result.push({
				href: `https://www.n2yo.com/satellite/?s=${noradCatId}`,
				label: m.n2yo_satellite_tracker()
			});
		}
		return result;
	});
</script>

{#if links.length || aliases.length || identifiers.length}
	<div class="flex flex-col gap-1">
		<h3 class="text-sm font-medium">{m.links()}</h3>
		<div class="border-border/60 border-t"></div>
		<div class="flex flex-col gap-2.5 text-sm">
			{#if identifiers.length}
				<dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2.5">
					<!-- A star that took another's IDs in a merge can list two of one catalogue. -->
					{#each identifiers as id, i (`${id.label}-${i}`)}
						<Row label={id.label} labelIsName={id.labelIsName} whole>
							{#if id.href}
								<Link href={id.href} external class="tabular-nums select-all">{id.value}</Link>
							{:else}
								<span class="tabular-nums select-all">{id.value}</span>
							{/if}
						</Row>
					{/each}
				</dl>
			{/if}
			{#if aliases.length}
				<p class="text-muted-foreground">
					{m.also_known_as({ aliases: aliases.join(', ') })}
				</p>
			{/if}
			{#each links as link (link.href)}
				<Link href={link.href} external class="w-fit">{link.label}</Link>
			{/each}
		</div>
	</div>
{/if}
