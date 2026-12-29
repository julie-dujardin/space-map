<script lang="ts">
	import { getContext, untrack, type Snippet } from 'svelte';
	import LoadError from '../../LoadError.svelte';
	import MapIcon from '@lucide/svelte/icons/map';
	import PanelSkeleton from '../frame/skeleton/PanelSkeleton.svelte';
	import GroupStatCards from '../sections/GroupStatCards.svelte';
	import FeatureStatCards from '../sections/FeatureStatCards.svelte';
	import ObjectStats from '../sections/ObjectStats.svelte';
	import ObjectDescription from '../sections/ObjectDescription.svelte';
	import FeatureProperties from '../sections/FeatureProperties.svelte';
	import ObservatorySections from '../sections/observatory/ObservatorySections.svelte';
	import { observatoryTypeStats } from '../sections/observatory/observatory-stats';
	import ObjectLinks from '../sections/ObjectLinks.svelte';
	import SourcesFooter, { type Source as CitedSource } from '../sections/SourcesFooter.svelte';
	import type { ProviderKey } from '#lib/credits/providers.ts';
	import {
		EARTH_FEATURE_CREDITS,
		FEATURE_LIST_CREDITS,
		featureCredits,
		FINDS_CREDITS
	} from '#lib/credits/feature-sources.ts';
	import { loadTextureCredits, type TextureSource } from '#lib/credits/texture-credits.ts';
	import { EARTH_ID } from '#lib/constants.ts';
	import { OBSERVATORY_TYPE_SLUGS } from '#lib/format/feature-type.ts';
	import { cultureSource } from '../sections/culture-credits';
	import MemberStrip from '../members/MemberStrip.svelte';
	import BodyCrossRefs from './overview/BodyCrossRefs.svelte';
	import SystemDiscovery from '../sections/SystemDiscovery.svelte';
	import BodySections from './overview/BodySections.svelte';
	import GroupOverviewSections from './overview/GroupOverviewSections.svelte';
	import { MASS_INVENTORY_URL } from '#lib/data/solar-system-mass.ts';
	import { classNameFromSlug, isCometClass } from '#lib/charts/orbit-zones.ts';
	import { CAT_COMETS, CAT_DWARF_PLANETS } from '#lib/fetch/groups/registry.ts';
	import { OrbitalSource } from '#lib/fetch/position/format.ts';
	import type { CategoryConfig } from '#lib/state/category-config.ts';
	import type { Focusable } from '#lib/state/focusable.ts';
	import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
	import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
	import type { PositionedBody } from '#lib/types/objects.ts';
	import type { DetailLoad } from '../state/detail-load.svelte';
	import type { MembersState } from '../state/members-state.svelte';
	import type { SurfaceState } from '../state/surface-state.svelte';
	import type { LineupHero } from '../charts/lineup-hero.svelte';
	import type { PlanetarySystemState } from '../charts/planetary-system.svelte';
	import * as m from '#lib/paraglide/messages.js';
	import { formatNumber } from '#lib/format/quantities.ts';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import StatCardRow from '../sections/kit/StatCardRow.svelte';
	import StarSections from '../sections/star/StarSections.svelte';
	import StarConstellations from '../sections/star/StarConstellations.svelte';
	import SystemStars from '../sections/star/SystemStars.svelte';
	import CentralBlackHole from '../sections/galaxy/CentralBlackHole.svelte';
	import Discovery from '../sections/Discovery.svelte';
	import {
		shownCentreTemperature,
		starAliases,
		starIdentifiers,
		starLinks,
		starSections,
		starStats
	} from '../sections/star/star-rows';
	import { systemCitations, systemSections, systemStats } from '../sections/star/system-rows';
	import { centralHoleRow } from '../sections/star/compact-rows';
	import {
		HOME_GALAXY_TILES,
		galaxySections,
		galaxyStats,
		galaxyWorks
	} from '../sections/galaxy/galaxy-rows';
	import { clusterSections, clusterStats } from '../sections/cluster/cluster-rows';
	import { groupSections, groupStats } from '../sections/group/group-rows';
	import Section from '../sections/kit/Section.svelte';
	import PaginatedMemberList from '../members/PaginatedMemberList.svelte';
	import { nebulaCredits, nebulaSections, nebulaStats } from '../sections/nebula/nebula-rows';
	import PlanetSections from '../sections/planet/PlanetSections.svelte';
	import {
		planetAliases,
		planetIdentifiers,
		planetSections,
		planetStats
	} from '../sections/planet/planet-rows';
	import PlanetList from '../members/PlanetList.svelte';
	import SystemPlanets from '../members/SystemPlanets.svelte';
	import {
		depthCredits,
		citationCredits,
		galaxyCredits,
		hostDistanceCredits,
		planetCatalogueCredits,
		planetCredits,
		showsHostDistance,
		starCredits
	} from '#lib/credits/star-sources.ts';
	import {
		ULX_SLUG,
		extrasolarLookup,
		isPlace,
		memberIds,
		type ExtrasolarRecord
	} from '#lib/fetch/extrasolar/lookup.ts';
	import { clusterRow, isCluster } from '#lib/fetch/extrasolar/clusters.ts';
	import { groupRow, isGalaxyGroup } from '#lib/fetch/extrasolar/groups.ts';
	import { familiesOf } from '#lib/fetch/extrasolar/families.ts';
	import { tableOf } from '#lib/fetch/extrasolar/ids.ts';
	import {
		extrasolarAllowed,
		fetchExtrasolarMetadata,
		type ExtrasolarMetadata
	} from '#lib/fetch/extrasolar/files.ts';
	import {
		catalogueCounts,
		centralHoleId,
		galaxyRow,
		hostDistance,
		isGalaxy,
		xRayCandidates,
		xRayMembers,
		type CatalogueCounts,
		type HostDistance
	} from '#lib/fetch/extrasolar/galaxies.ts';
	import { fetchAboutData } from '#lib/about/data-payload.ts';
	import { planetCatalogue, type PlanetSystem } from '#lib/fetch/extrasolar/planets.ts';
	import {
		fetchShapeHeader,
		isNebula,
		linkedNames,
		nebulaRow,
		type ShapeInfo
	} from '#lib/fetch/extrasolar/nebulae.ts';
	import { systemNode } from '#lib/fetch/extrasolar/systems.ts';
	import {
		radiusPaperPoint,
		nodePlanetCount,
		systemHosts,
		type StarSystem
	} from '#lib/state/star-system.ts';
	import type { PlanetAnchor } from '#lib/types/objects.ts';
	import type { StarStructure } from '../state/star-interior.svelte';

	type FocusFeatureEntry = Extract<Focusable, { kind: 'feature' }>['feature'];

	interface Props {
		body: PositionedBody | null;
		feature: FocusFeatureEntry | null;
		isGroupMode: boolean;
		/** The group page's slug, set exactly when this is one. */
		groupSlug: string | null;
		cat: CategoryConfig;
		clock: SimClock;
		load: DetailLoad;
		members: MembersState;
		surface: SurfaceState;
		lineup: LineupHero;
		parentBody: PositionedBody | undefined;
		planetarySystem: PlanetarySystemState;
		/** The map's page for this object, where the panel is open somewhere
		 *  else and the map is a place to go rather than the ground underneath. */
		mapHref?: string;
		/** The overview is the tab in view. Its charts load their data then. */
		active?: boolean;
		/** The object's action row, headed up by the drawer that knows what the
		 *  page can do with it. Absent on a collection. */
		actions?: Snippet;
		/** The records of an extrasolar object, which has no detail bundle. */
		star?: ExtrasolarRecord | null;
		/** A planet of the extrasolar catalogue, which has none either. */
		planet?: PlanetAnchor | null;
		/** The star system of `star`, once it loads. */
		system?: StarSystem | null;
		/** The system categories of `star`, for its cross-refs. */
		systemCategories?: string[];
		/** The interior of `star`, once it loads. */
		starStructure?: StarStructure | null;
	}

	let {
		body,
		feature,
		isGroupMode,
		groupSlug,
		cat,
		clock,
		load,
		members,
		surface,
		lineup,
		parentBody,
		planetarySystem,
		mapHref,
		active = true,
		actions,
		star = null,
		planet = null,
		system = null,
		systemCategories = [],
		starStructure = null
	}: Props = $props();

	const ctx = getContext<ContextManager | undefined>('ctx');

	let data = $derived(load.data);
	let groupDetail = $derived(load.groupDetail);
	let observatory = $derived(feature ? load.observatories?.places[feature.featureId] : undefined);
	/** The type of place that a page of observatories or telescopes lists. */
	let observatoryType = $derived(
		groupSlug && load.observatories ? OBSERVATORY_TYPE_SLUGS[groupSlug] : undefined
	);
	/** The map of Earth in the hero of those pages. */
	let placesMapCredit = $state.raw<TextureSource>();
	$effect(() => {
		if (observatoryType) loadTextureCredits().then((c) => (placesMapCredit = c.get(EARTH_ID)));
	});
	let imagery = $derived(
		observatoryType && placesMapCredit
			? placesMapCredit.works.map(({ organisation, source }) => ({
					key: organisation,
					label: organisation,
					url: source
				}))
			: lineup.overviewCredits.imagery
	);
	let linkIdentifiers = $derived(
		star ? starIdentifiers(star) : planet ? planetIdentifiers(planet.planet) : []
	);
	let links = $derived(star ? starLinks(star) : []);
	let linkAliases = $derived(star ? starAliases(star) : planet ? planetAliases(planet.planet) : []);

	// The System row of a record is that of a node that holds stars, or of a held star.
	let systemRow = $derived(star ? systemNode(star) : null);
	let node = $derived(systemRow?.star ? null : systemRow);
	let systemPlanets = $derived(system && node ? systemHosts(system, node.id) : []);
	// A held star's page has no list of the system, so the other hosts stay on it.
	let listsStars = $derived(system !== null && !systemRow?.star);
	// The names of the system, so that Wikidata's "Part of" does not repeat them.
	let systemRefs = $derived(
		system ? [...system.nodes.keys()].map((id) => ({ name: system.names.get(id) ?? '' })) : []
	);
	// A held star cites its own values and the orbit of its pair, a node its orbit.
	let citedNodes = $derived.by(() => {
		const held = systemRow?.star ? systemRow : null;
		const pair = held && held.parent !== null ? system?.nodes.get(held.parent) : null;
		return [systemRow, pair].filter((n) => !!n);
	});
	// The System rows whose sources the credits name.
	let creditNodes = $derived(system ? [...system.nodes.values()] : citedNodes);

	// A galaxy's home row is its Redshift row, null where the host may not show it.
	let isGalaxyPage = $derived(!!star && isGalaxy(star));
	let galaxy = $derived(star ? galaxyRow(star) : null);
	let cluster = $derived(star && isCluster(star) ? clusterRow(star) : null);
	let galaxyGroup = $derived(star && isGalaxyGroup(star) ? groupRow(star) : null);
	// A galaxy, a cluster or a group of galaxies: its catalogue rows, not a star's.
	let place = $derived(!!star && isPlace(star));
	let listed = $derived(star && place ? memberIds(star) : []);
	// A nebula's home row is its Extended row. Its links name other objects,
	// and its 3D shape says in its own file what it rests on.
	let isNebulaPage = $derived(!!star && isNebula(star));
	let nebula = $derived(star ? nebulaRow(star) : null);
	// "Part of the Milky Way" says nothing, so the Sun's galaxy is no parent here.
	let nebulaParent = $derived.by(() => {
		const parent = isNebulaPage ? (star?.metadata.parent ?? null) : null;
		return exportMeta && parent !== exportMeta.home_galaxy ? parent : null;
	});
	let nebulaNames = $state.raw<ReadonlyMap<number, string>>(new Map());
	let shapeInfo = $state.raw<ShapeInfo | null>(null);
	$effect(() => {
		const linked = nebula
			? [
					nebula.centralStar,
					nebula.pulsar,
					nebula.illuminatingStar,
					nebula.ionisingCluster,
					nebulaParent,
					...nebula.parts
				].filter((id) => id !== null)
			: [];
		nebulaNames = new Map();
		if (linked.length === 0) return;
		let current = true;
		untrack(() => linkedNames(linked)).then((names) => {
			if (current) nebulaNames = names;
		});
		return () => {
			current = false;
		};
	});
	$effect(() => {
		const file = nebula?.shape?.file ?? null;
		shapeInfo = null;
		if (!file) return;
		let current = true;
		untrack(() => fetchShapeHeader(file)).then(
			(info) => {
				if (current) shapeInfo = info;
			},
			(e: unknown) => console.warn(`[nebula] no header of shape ${file}:`, e)
		);
		return () => {
			current = false;
		};
	});

	// A star's system file lists its planets. The export metadata names the
	// catalogues behind a planet and behind the charts of the Planets page, and
	// for a galaxy the one that holds the Sun.
	let hostSystem = $state.raw<PlanetSystem | null>(null);
	let planetCount = $derived(node ? nodePlanetCount(system, hostSystem, node.id) : 0);
	let exportMeta = $state.raw<ExtrasolarMetadata | null>(null);
	let exportMetaFailed = $state(false);
	// A galaxy's central black hole has a section of its own, and its X-ray
	// sources a list apart from its other members. Until the export's tables
	// tell which members can be either, and the records of those that can be
	// an X-ray source load, they wait. A load that fails lists them all as
	// members.
	let centralHole = $derived(isGalaxyPage && exportMeta ? centralHoleId(listed, exportMeta) : null);
	let xRayWaiting = $derived(
		isGalaxyPage && exportMeta ? xRayCandidates(listed, exportMeta) : new Set<number>()
	);
	let xRaySources = $state.raw<readonly number[] | null>(null);
	$effect(() => {
		const [ids, meta] = [listed, exportMeta];
		xRaySources = null;
		if (!meta || xRayWaiting.size === 0) return;
		let current = true;
		untrack(() => xRayMembers(ids, meta)).then(
			(found) => {
				if (current) xRaySources = found;
			},
			(e: unknown) => {
				console.warn('[galaxy] no X-ray sources:', e);
				if (current) xRaySources = [];
			}
		);
		return () => {
			current = false;
		};
	});
	let listsUlx = $derived.by(() => {
		const table = exportMeta?.tables[ULX_SLUG]?.number;
		return !!xRaySources?.some((id) => tableOf(id) === table);
	});
	let placeMembers = $derived.by(() => {
		if (isGalaxyPage && !exportMeta && !exportMetaFailed) return [];
		const xRay = xRaySources ? new Set(xRaySources) : xRayWaiting;
		return listed.filter((id) => id !== centralHole && !xRay.has(id));
	});
	// The galaxy whose distance the panel shows gives the credit of that distance.
	let hostShown = $derived(star && showsHostDistance(star, creditNodes) ? star : null);
	let distanceHost = $state.raw<HostDistance | null>(null);
	$effect(() => {
		const shown = hostShown;
		distanceHost = null;
		if (!shown) return;
		let current = true;
		untrack(() => hostDistance(shown)).then(
			(found) => {
				if (current) distanceHost = found;
			},
			(e: unknown) => console.warn(`[stars] no host galaxy of ${shown.id}:`, e)
		);
		return () => {
			current = false;
		};
	});
	// The section of the hole and the credit of its mass read its record.
	let centralHoleRecord = $state.raw<ExtrasolarRecord | null>(null);
	$effect(() => {
		const id = centralHole;
		centralHoleRecord = null;
		if (id === null) return;
		let current = true;
		untrack(() => extrasolarLookup.live(id)).then(
			(found) => {
				if (current && found.kind === 'live') centralHoleRecord = found.record;
			},
			(e: unknown) => console.warn(`[galaxy] no central black hole ${id}:`, e)
		);
		return () => {
			current = false;
		};
	});
	let exportCredits = $derived(exportMeta?.credits ?? []);
	// The catalogue's stars, systems and planets are those of the Sun's galaxy.
	let isHomeGalaxy = $derived(isGalaxyPage && exportMeta?.home_galaxy === star?.id);
	// Counted as /about/data counts them, from the same report.
	let homeCounts = $state.raw<CatalogueCounts | null>(null);
	$effect(() => {
		homeCounts = null;
		if (!isHomeGalaxy) return;
		let current = true;
		untrack(fetchAboutData).then(
			(report) => {
				if (current) homeCounts = catalogueCounts(report.objects);
			},
			(e: unknown) => console.warn('[galaxy] no counts of the catalogue:', e)
		);
		return () => {
			current = false;
		};
	});
	let starCards = $derived.by(() => {
		if (!star) return [];
		if (isGalaxyPage) return galaxyStats(galaxy, data?.global ?? null, isHomeGalaxy);
		if (isCluster(star)) return clusterStats(cluster);
		if (isGalaxyGroup(star)) return groupStats(galaxyGroup);
		if (isNebulaPage) return nebulaStats(nebula);
		return systemRow ? systemStats(star, systemRow, planetCount, system) : starStats(star);
	});
	// A galaxy's families from its masks. Its rows show those with no page.
	let galaxyKinds = $derived.by(() => {
		const families = exportMeta?.galaxy_families;
		if (!star || !isGalaxyPage || !families) return [];
		const { galaxyFamilies, galaxyFamiliesEstimated } = star.metadata;
		return familiesOf(galaxyFamilies | galaxyFamiliesEstimated, families);
	});
	let starPanelSections = $derived.by(() => {
		if (!star) return [];
		if (isGalaxyPage) {
			const groups = data?.localized?.part_of;
			return galaxySections(galaxy, data?.global ?? null, {
				home: isHomeGalaxy,
				counts: homeCounts,
				partOf: groups,
				kinds: galaxyKinds
			});
		}
		const host = distanceHost?.galaxy.metadata.name ?? null;
		if (isCluster(star)) return clusterSections(cluster, host);
		if (isGalaxyGroup(star)) return groupSections(galaxyGroup);
		if (isNebulaPage) return nebulaSections(nebula, nebulaParent, nebulaNames, shapeInfo, host);
		return systemRow
			? systemSections(star, systemRow, system)
			: starSections(star, { structure: starStructure });
	});
	// Wikidata names a galaxy after every word for it: no row can hold them.
	// Its groups are in the classification.
	let discoveryText = $derived.by(() => {
		const localized = data?.localized ?? null;
		if (!localized || !isGalaxyPage) return localized;
		return { ...localized, named_after: undefined, part_of: undefined };
	});
	$effect(() => {
		const id = star?.id ?? null;
		hostSystem = null;
		if (id === null) return;
		let current = true;
		untrack(() => planetCatalogue.hostSystem(id)).then(
			(system) => {
				if (!current) return;
				hostSystem = system;
			},
			(e: unknown) => console.warn(`[planets] no system for ${id}:`, e)
		);
		return () => {
			current = false;
		};
	});
	$effect(() => {
		const wanted = [!!planet, cat.planets, isGalaxyPage, isNebulaPage].some(Boolean);
		exportMeta = null;
		exportMetaFailed = false;
		if (!wanted) return;
		let current = true;
		untrack(fetchExtrasolarMetadata).then(
			(meta) => {
				if (current) exportMeta = meta;
			},
			(e: unknown) => {
				console.warn('[extrasolar] no export metadata:', e);
				if (current) exportMetaFailed = true;
			}
		);
		return () => {
			current = false;
		};
	});

	// Features sit below the moons strip, above fragments, mission craft and probes.
	let overviewStrips = $derived(
		[
			members.membersStrip,
			surface.featuresStrip,
			members.fragmentsStrip,
			members.targetsStrip,
			members.missionStrip,
			members.probesStrip
		].filter((s) => s !== null)
	);

	// Sample sim time at 2 Hz so speed/altitude in the description update
	// smoothly without re-deriving on every animation frame. The seed read is
	// untracked: tracking clock.jd would re-run the effect (and recreate the
	// interval) every frame while time plays.
	let sampledJd = $state(0);
	$effect(() => {
		sampledJd = untrack(() => clock.jd);
		const id = setInterval(() => (sampledJd = clock.jd), 200);
		return () => clearInterval(id);
	});

	// Bodies whose `data` holds no usable elements — probes carry a=e=i=…=0,
	// page-only stand-ins carry NaN — must not reach the Orbital panel, which
	// would warn (or throw on the epoch) once a frame.
	// The panels quote an orbit about the Sun; `orbitElements` is the drawn curve,
	// which the ephemeris fits about the barycentre of the Solar System.
	// A dated snapshot swaps the elements of the body it holds in place: the
	// version read is what tells.
	let drawerOrbitElements = $derived.by(() => {
		void ctx?.bodies.minorBodyVersion;
		if (!body) return undefined;
		const helio = body.helioElementsAt?.(sampledJd) ?? body.data.helioElements;
		if (helio) return helio;
		if (body.orbitElements) return body.orbitElements;
		if (body.data.pageOnly || body.data.orbitalSource === OrbitalSource.SPICE_PROBE) {
			return undefined;
		}
		return body.data;
	});

	// Earth sats (and every earth-sat group page: launch vehicles, organizations,
	// launch sites, countries, …) draw on CelesTrak SATCAT + GCAT for metadata.
	let earthSatCredit = $derived(
		isGroupMode
			? groupDetail?.global?.applies_to === 'earth_sat'
			: data?.global?.cross_refs?.norad_cat_id != null
	);
	// The Surface Features page (`feature_type_count` marks it) counts them all.
	let shownFeatureCredits = $derived.by((): readonly ProviderKey[] => {
		if (feature) {
			const detail = load.featureDetail?.global;
			return detail ? featureCredits(detail, observatory) : [];
		}
		const group = groupDetail?.global;
		if (group?.feature_type_count != null)
			return [...FEATURE_LIST_CREDITS.iau, ...EARTH_FEATURE_CREDITS];
		const list = group?.source ? FEATURE_LIST_CREDITS[group.source] : [];
		return observatoryType === 'observatory' ? [...list, ...FINDS_CREDITS] : list;
	});
	// The figures of a small-body collection are SBDB's, also where the lineup has
	// too few spheres to claim SBDB itself.
	let smallBodyGroupCredit = $derived(
		groupDetail?.global?.applies_to === 'small_body' || cat.smallBody
	);
	// Its discovery years are Wikidata's for comets, which the MPC's list lacks.
	let cometGroupCredit = $derived(
		smallBodyGroupCredit &&
			(groupSlug === CAT_COMETS ||
				groupDetail?.global?.type === 'split_comet' ||
				isCometClass(classNameFromSlug(groupSlug ?? '') ?? ''))
	);
	// Works a collection page cites outright: the ring catalogue's tables, where
	// they back the mass chart and the tiles rather than one body's panel, the
	// papers every dose on the Radiation page is read off, and the published
	// inventory both Solar System mass charts are drawn from.
	// A culture's or a figure's own text, where it has no article in the
	// reader's language.
	let cultureText = $derived.by(() => {
		const text = groupDetail?.global?.culture_text;
		if (!text || data?.localized?.wikipedia?.extract) return undefined;
		return extrasolarAllowed(text) ? text : undefined;
	});
	let translatedText = $derived(cultureText?.translations?.[getLocale()]);
	let figureCredits = $state.raw<CitedSource[]>([]);
	let workCredits = $derived.by<CitedSource[]>(() => {
		const out: CitedSource[] = [
			...(groupDetail?.global?.ring_sources ?? []),
			...(groupDetail?.global?.radiation_sources ?? []),
			...((feature && load.featureDetail?.global?.works) || [])
		].map((s) => ({
			key: s.url,
			label: s.title,
			url: s.url
		}));
		// Lineup members whose ellipsoid was fitted rather than tabulated.
		out.push(...lineup.overviewCredits.shapeWorks);
		// A star's values come from the catalogues its records name, or from
		// the papers its object entry cites; a planet's from those its file names.
		if (cultureText) {
			const { credit } = cultureText;
			out.push(
				cultureSource(credit, m.source_culture_text_note({ license: credit.license ?? '' }))
			);
			const translators = cultureText.translation_credit;
			if (translatedText && translators) {
				out.push({
					key: translators.source,
					label: [translators.organisation, translators.name].join(', '),
					url: translators.source,
					note: m.source_culture_text_note({ license: translators.license ?? '' })
				});
			}
		}
		// What draws a figure, where its text does not already name it.
		const drawnBy = groupDetail?.global?.figure_credit;
		if (drawnBy && !cultureText) {
			out.push(
				cultureSource(drawnBy, m.source_culture_figures_note({ license: drawnBy.license ?? '' }))
			);
		}
		out.push(...figureCredits);
		if (star && place) {
			const works = isGalaxyPage ? galaxyWorks(galaxy, data?.global ?? null, isHomeGalaxy) : [];
			const hole = centralHoleRecord && centralHoleRow(centralHoleRecord);
			out.push(...galaxyCredits(star, works, hole, listsUlx));
		} else if (star && isNebulaPage) {
			out.push(...nebulaCredits(nebula, star.credits, shapeInfo));
		} else if (star) {
			const measured = systemRow?.star
				? radiusPaperPoint(system, systemRow, star.metadata.radius)
				: null;
			out.push(...starCredits(star, data?.global?.references, creditNodes, measured));

			// The centre temperature of the Interior section rests on the Structure tab's works.
			if (!systemRow && starStructure && shownCentreTemperature(starStructure)) {
				out.push(...starStructure.credits);
			}
			out.push(...citationCredits(systemCitations(star, citedNodes)));
		}
		if (star && (place || isNebulaPage)) out.push(...depthCredits(star));
		out.push(...hostDistanceCredits(distanceHost));
		if (planet) out.push(...planetCredits(planet.planet, exportCredits));
		if (cat.planets) out.push(...planetCatalogueCredits(exportCredits));
		if (cat.solarSystem)
			out.push({
				key: MASS_INVENTORY_URL,
				label: m.mass_budget_source(),
				url: MASS_INVENTORY_URL,
				note: m.source_mass_inventory_role()
			});
		return out;
	});
</script>

{#if load.loadError}
	<LoadError onretry={load.retry} />
{:else if load.loading}
	<PanelSkeleton />
{:else}
	<div class="flex flex-col gap-4">
		{#if actions}
			{@render actions()}
		{/if}
		{#if mapHref}
			<a
				href={mapHref}
				class="flex h-11 items-center justify-center gap-2 rounded-xl bg-foreground text-sm font-medium text-background transition-colors hover:bg-foreground/90"
			>
				<MapIcon class="size-4" />
				{m.open_in_map()}
			</a>
		{/if}
		{#if observatoryType && load.observatories}
			<StatCardRow stats={observatoryTypeStats(observatoryType, load.observatories)} size="lg" />
		{:else if isGroupMode && groupDetail?.global}
			<GroupStatCards global={groupDetail.global} localized={groupDetail.localized} />
		{:else if feature}
			<FeatureStatCards {feature} detail={load.featureDetail} observatories={load.observatories} />
		{:else if star}
			<div class="flex flex-col gap-2">
				{#each starCards as stats, i (i)}
					<StatCardRow {stats} />
				{/each}
			</div>
		{:else if planet}
			<div class="flex flex-col gap-2">
				{#each planetStats(planet.planet) as stats, i (i)}
					<StatCardRow {stats} />
				{/each}
			</div>
		{:else if body}
			<ObjectStats
				global={data?.global ?? null}
				{body}
				orbitElements={drawerOrbitElements}
				{parentBody}
				jd={sampledJd}
			/>
		{/if}
		<ObjectDescription
			extract={data?.localized?.wikipedia?.extract ?? translatedText ?? cultureText?.text}
			wikipediaUrl={data?.localized?.wikipedia?.url}
			lang={cultureText && !translatedText ? 'en' : undefined}
		/>
		{#if !isGroupMode}
			<BodyCrossRefs
				{body}
				{feature}
				featureType={surface.featureType}
				{data}
				{members}
				orbitElements={drawerOrbitElements}
				{planetarySystem}
				{star}
				planet={planet?.planet ?? null}
				{systemCategories}
				galaxyTiles={isHomeGalaxy ? HOME_GALAXY_TILES : []}
			/>
		{/if}
		<!-- When this system's moons were found; sits under its cross-refs, which
		     are the parts of the system this counts. -->
		{#if planetarySystem.discoveryHistogram}
			<SystemDiscovery histogram={planetarySystem.discoveryHistogram} />
		{/if}
		{#if star && system && listsStars}
			<SystemStars {system} {node} star={star.id} />
		{/if}
		{#if centralHoleRecord}
			<CentralBlackHole hole={centralHoleRecord} />
		{/if}
		{#if system && node}
			<SystemPlanets hosts={systemPlanets} pageId={node.id} />
		{:else if star && hostSystem}
			<PlanetList system={hostSystem} hostId={star.id} others={!listsStars} />
		{/if}
		{#each overviewStrips as strip (strip.heading)}
			<MemberStrip
				members={strip.members}
				localizedNames={strip.localizedNames}
				localizedDescriptions={strip.localizedDescriptions}
				totalCount={strip.totalCount}
				heading={strip.heading}
				seeAllHref={strip.seeAllHref}
				onSeeAll={strip.onSeeAll}
				alwaysSeeAll={strip.alwaysSeeAll ?? false}
				focusMovesCamera={strip.focusMovesCamera ?? true}
			/>
		{/each}
		{#if feature}
			{#if observatory && load.observatories}
				<ObservatorySections
					id={String(feature.featureId)}
					place={observatory}
					index={load.observatories}
				/>
			{/if}
			<FeatureProperties
				{feature}
				detail={load.featureDetail}
				hostId={body?.data.id}
				hostName={body?.data.name ?? undefined}
				{observatory}
			/>
		{:else if star}
			<StarSections sections={starPanelSections} />
			{#if placeMembers.length > 0}
				<Section title={m.group_stat_members()} titleMeta={formatNumber(placeMembers.length)}>
					<PaginatedMemberList
						source={{ kind: 'ids', key: String(star.id), ids: placeMembers }}
						totalCount={placeMembers.length}
						fallback={[]}
					/>
				</Section>
			{/if}
			{#if xRaySources && xRaySources.length > 0}
				<Section
					title={m.galaxy_section_x_ray_sources()}
					titleMeta={formatNumber(xRaySources.length)}
				>
					<PaginatedMemberList
						source={{ kind: 'ids', key: `${star.id}:x-ray`, ids: xRaySources }}
						totalCount={xRaySources.length}
						fallback={[]}
						list="x-ray"
					/>
				</Section>
			{/if}
			<Discovery global={data?.global ?? null} localized={discoveryText} shown={systemRefs} />
			<StarConstellations id={star.id} onCredits={(credits) => (figureCredits = credits)} />
		{:else if planet}
			<PlanetSections
				sections={planetSections(planet, {
					dates: data?.global?.wikidata?.discovery_date,
					discoverers: data?.localized?.discoverers,
					sites: data?.localized?.discovery_site
				})}
			/>
		{:else if body}
			<BodySections {body} {data} orbitElements={drawerOrbitElements} {parentBody} jd={sampledJd} />
		{:else if groupSlug !== null}
			<GroupOverviewSections
				slug={groupSlug}
				{cat}
				{groupDetail}
				{members}
				observatories={load.observatories}
				{active}
				onFigureCredits={(credits) => (figureCredits = credits)}
			/>
		{/if}
		<ObjectLinks
			global={data?.global ?? null}
			localized={data?.localized ?? null}
			extraIdentifiers={linkIdentifiers}
			extraAliases={linkAliases}
			extraLinks={links}
		/>
		<SourcesFooter
			global={data?.global ?? null}
			works={workCredits}
			earthSat={earthSatCredit}
			featureCredits={shownFeatureCredits}
			wikipediaLicensed={!!data?.localized?.wikipedia?.extract}
			pck={lineup.overviewCredits.pck}
			lightcurvePole={lineup.overviewCredits.lightcurvePole}
			sbdb={lineup.overviewCredits.sbdb || smallBodyGroupCredit}
			mpc={(smallBodyGroupCredit && !cometGroupCredit) || groupSlug === CAT_DWARF_PLANETS}
			wikidata={lineup.overviewCredits.wikidata || cometGroupCredit}
			{imagery}
		/>
	</div>
{/if}
