<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import Link from './kit/Link.svelte';
	import { PROVIDERS, type ProviderKey } from '#lib/credits/providers.ts';
	import { archiveLabel, archiveRole, archiveUrl } from '#lib/credits/archive-labels.ts';
	import {
		measuredShapeCredit,
		orientationCredits,
		type OrientationCreditEntry,
		type OrientationReference,
		type OrientationSource
	} from '#lib/credits/orientation-sources.ts';
	import { massCredit } from '#lib/credits/mass-sources.ts';
	import { catalogueSizeCredit } from '#lib/credits/size-sources.ts';
	import { TAXONOMY_SOURCES } from '#lib/credits/taxonomy-sources.ts';
	import { EARTH_ID } from '#lib/constants.ts';
	import type { FeatureSource } from '#lib/fetch/nomenclature/details.ts';
	import type { CitedWork, GlobalObjectData } from '#lib/fetch/objects/object-data.ts';

	export interface Source {
		key: string;
		label: string;
		/** Absent for a work that the export gives no link for. */
		url?: string;
		/** A few words on what this one contributed. Providers carry their own;
		 *  a cited work ships one next to its title. */
		note?: string;
	}

	interface Props {
		global: GlobalObjectData | null;
		/** True for earth satellites and earth-satellite group pages — credits CelesTrak SATCAT + GCAT. */
		earthSat?: boolean;
		/** Who lists the surface features that the page shows. */
		featureSources?: readonly FeatureSource[];
		/** Show the CC BY-SA notice when the description text is drawn from Wikipedia. */
		wikipediaLicensed?: boolean;
		/** Collection-page lineup draws radii/pole from SPICE PCK → credit IAU WGCCRE + NAIF. */
		pck?: boolean;
		/** Collection-page lineup tilts at least one member on a DAMIT lightcurve
		 *  pole rather than a PCK one → credit DAMIT for the spin. */
		lightcurvePole?: boolean;
		/** Collection-page lineup draws diameter/albedo/spectral type from the Small-Body Database. */
		sbdb?: boolean;
		/** The collection takes its discovery years from the Minor Planet Center. */
		mpc?: boolean;
		/** The collection takes a lineup radius or its discovery years from Wikidata. */
		wikidata?: boolean;
		/** Distinct surface-imagery credits for the lineup spheres (deduped by author). */
		imagery?: Source[];
		/** Exact citations the panel earns, already resolved to titles and links:
		 *  the ring catalogue's own tables, the mass inventory behind the Solar
		 *  System charts. Everything else on this list is inferred from a field
		 *  being present. */
		works?: Source[];
		/** Catalogues already resolved, deduped by key against the inferred
		 *  credits: the sources of the masses a chart draws. */
		catalogues?: Source[];
	}

	// The sizes that name the work they come from.
	const CITED_SIZES: ReadonlySet<string> = new Set(['literature', 'occultation', 'photometry']);

	let {
		global,
		earthSat = false,
		featureSources = [],
		wikipediaLicensed = false,
		pck = false,
		lightcurvePole = false,
		sbdb = false,
		mpc = false,
		wikidata = false,
		imagery = [],
		works = [],
		catalogues = []
	}: Props = $props();

	// Per-object metadata has no per-field provenance, so we credit each source
	// from a clean signal that makes its contribution near-certain. Deduped by
	// key, so a source feeding several fields (or both orbit + SATCAT) shows once,
	// with the note of each, as /credits does.
	let sources = $derived.by(() => {
		const out: Source[] = [];
		const credited = (key: string) => out.find((source) => source.key === key);
		const addNote = (source: Source, note: string | undefined) => {
			const notes = source.note?.split('; ') ?? [];
			if (note && !notes.includes(note)) source.note = [...notes, note].join('; ');
		};
		const add = (key: string, label: string, url: string | null | undefined, note?: string) => {
			if (!url) return;
			// A label that already ends in a qualifier — "NASA SPICE kernels
			// (NAIF)" — would stack a second parenthetical, so it goes bare.
			const shown = label.endsWith(')') ? undefined : note;
			const source = credited(key);
			if (source) addNote(source, shown);
			else out.push({ key, label, url, note: shown });
		};
		const addProvider = (key: ProviderKey) => {
			const provider = PROVIDERS[key];
			add(key, provider.name(), provider.url, provider.role());
		};
		// A cited work keeps its note: the parenthetical its title ends in is the
		// journal, which says nothing about what this body took from the paper.
		const addWork = (work: Omit<CitedWork, 'url'> & { url?: string }) => {
			const key = work.url ?? work.title;
			const cited = credited(key);
			if (cited) addNote(cited, work.note);
			else out.push({ key, label: work.title, url: work.url, note: work.note });
		};
		// A spin pole comes from the PCK (planets, moons, the handful of visited
		// asteroids), from DAMIT's lightcurve inversion, or — for the small bodies
		// no kernel covers — from the paper the record names. Shared with the
		// scene's attribution popover, which credits the same elements.
		const creditArgs = (c: OrientationCreditEntry) => [c.key, c.short, c.url, c.role] as const;
		const addPole = (source: OrientationSource | undefined, reference?: OrientationReference) => {
			for (const credit of orientationCredits(source, reference)) add(...creditArgs(credit));
		};
		// The lineup's radii/mass come from the same kernels as a PCK pole.
		const addPck = () => addPole(undefined);

		const eph = global?.ephemeris_source;
		if (eph) add(eph, archiveLabel(eph) ?? eph, archiveUrl(eph), archiveRole(eph) ?? undefined);
		// On the ground, a traverse places the craft; its works stand beside the
		// archive, which can be one of them.
		for (const source of global?.position_sources ?? []) {
			if (source.url !== archiveUrl(eph)) addWork(source);
		}

		// Also on a page with no QID of its own: a lineup radius from P2120 or
		// P2386, the discovery years of comets, and craft figures from an item that
		// the bundle does not name.
		if (global?.cross_refs?.wikidata_qid || wikidata || global?.wikidata) addProvider('wikidata');

		// Collection-page lineup geometry/metadata, derived from the members shown.
		if (sbdb) addProvider('sbdb');
		if (pck) addPck();
		for (const source of catalogues) add(source.key, source.label, source.url, source.note);

		// The surface-colour swatch, whichever tier produced it — a measured
		// spectrum, colour indices, a taxonomic chroma or a bare albedo grey all
		// come out of the same TrueColorTools run.
		if (global?.color || global?.sbdb?.color) addProvider('truecolortools');

		// A moon's discovery year is JPL's: for most moons no Wikidata item
		// confirms it. A planet's is Wikidata's.
		if (global?.type === 'moon' && global.discovery_year != null)
			addProvider('jpl-satellite-discovery');

		// Component sizes, system mass, the binary class and the discovery
		// record of an asteroid moon are Johnston's compilation of the
		// literature.
		if (global?.johnston) addProvider('johnston');

		if (mpc || global?.cross_refs?.mpc_designation || global?.mpc_discovery) addProvider('mpc');

		// Rotational elements. The orientation table merges four disjoint sets,
		// so the pole is credited to whichever published it — most asteroids on
		// the map spin on a DAMIT lightcurve pole the IAU never tabulated.
		const orientation = global?.orientation;
		if (orientation) addPole(orientation.source, orientation.reference);
		if (lightcurvePole) addPole('lightcurve');

		// The size rows credit `radii_source`, not the pole: a fitted ellipsoid
		// often comes from another work. The Wikidata credit above covers a Wikidata
		// size.
		const radiiSource = global?.radii_source;
		if (global?.radii) {
			const catalogue = radiiSource && catalogueSizeCredit(radiiSource);
			if (radiiSource && CITED_SIZES.has(radiiSource)) {
				if (global.radii_reference) add(...creditArgs(measuredShapeCredit(global.radii_reference)));
			} else if (catalogue) add(catalogue.key, catalogue.label, catalogue.url, catalogue.note);
			else if (radiiSource !== 'wikidata') addPck();
		}

		// The mass row credits `mass_source`, which is often not the size's.
		const mass = global && massCredit(global);
		if (mass?.paper) addWork({ title: mass.label, url: mass.url, note: mass.note });
		else if (mass) add(mass.key, mass.label, mass.url, mass.note);
		for (const volume of global?.mean_density_volume_references ?? [])
			addWork({ ...volume, note: m.property_name_density() });

		// Named works the panel cites outright, like the blocks below rather
		// than the inferred credits above — their note survives a parenthesised
		// title (a year, a journal) the same way.
		for (const source of works)
			addWork({ title: source.label, url: source.url, note: source.note });

		// Atmospheric facts carry their own per-value citations, so these are
		// exact rather than inferred like the rest of this list.
		for (const source of global?.atmosphere?.sources ?? []) addWork(source);

		// Likewise the measured temperatures. Estimated ones ship no sources —
		// there is no work to credit for a number we computed here.
		for (const source of global?.temperatures?.sources ?? []) addWork(source);
		if (global?.luminosity_reference) addWork(global.luminosity_reference);

		// The interior ships the works behind what its panel draws, so a body
		// whose composition is a spectral-class estimate credits the meteorite
		// chemistry, not a gravity field it never had.
		for (const source of global?.interior?.sources ?? []) addWork(source);

		// And what the interior is still doing — volcanism, the tide behind it,
		// and the field. Deduped against the interior's list by url, so Juno's
		// Love number is credited once for constraining Io's interior and the
		// tide that heats it.
		for (const source of global?.activity?.sources ?? []) addWork(source);

		for (const age of global?.ages ?? [])
			for (const work of age.references) addWork({ ...work, note: m.body_age() });

		// Where the class itself came from. Ids, not citations — see
		// `#lib/credits/taxonomy-sources.ts`.
		for (const id of global?.interior?.taxonomy_sources ?? []) {
			const source = TAXONOMY_SOURCES[id];
			if (source) add(id, source.label(), source.url, source.role());
			else console.warn(`Missing taxonomy source: ${id}`);
		}

		// The IAU names nothing on Earth, whose features are launch sites.
		const labelled: FeatureSource = global?.id === EARTH_ID ? 'gcat' : 'iau';
		for (const source of [...featureSources, ...(global?.has_nomenclature ? [labelled] : [])])
			addProvider(source === 'iau' ? 'iau-naming' : 'jonathan');

		if (earthSat) {
			addProvider('celestrak');
			addProvider('jonathan');
		}

		return out;
	});

	// CK-refit stream, or the estimated two-vector/nadir pointing fallback.
	let orientationLabel = $derived(
		global?.attitude
			? m.attitude_source_spice_ck()
			: global?.pointing
				? m.attitude_source_estimated()
				: null
	);
</script>

{#if wikipediaLicensed}
	<p class="text-xs text-muted-foreground">
		{m.wikipedia_license_notice()}
		<Link href="https://creativecommons.org/licenses/by-sa/4.0/" external icon={false} rel="license"
			>CC BY-SA 4.0</Link
		>.
	</p>
{/if}
{#if orientationLabel}
	<p class="text-xs text-muted-foreground">{orientationLabel}</p>
{/if}
{#if sources.length}
	<!-- One line per credit. The title gives up its tail to the ellipsis — it is
	     in the tooltip, and this is a panel, not a bibliography — so the note,
	     which says why the work is here, always fits. -->
	<div class="text-xs/5 text-muted-foreground">
		<span>{m.metadata_sources_prefix()}</span>
		{#each sources as source (source.key)}
			<div class="flex">
				<Link
					href={source.url}
					external
					icon={false}
					title={source.label}
					dir="auto"
					class="truncate">{source.label}</Link
				>
				{#if source.note}<span class="text-muted-subtle ms-1 shrink-0">({source.note})</span>{/if}
			</div>
		{/each}
	</div>
{/if}
{#if imagery.length}
	<p class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
		<span>{m.attribution_imagery()}:</span>
		{#each imagery as source (source.key)}
			<Link href={source.url} external icon={false}>{source.label}</Link>
		{/each}
	</p>
{/if}
