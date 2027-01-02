/** The sphere-lineup hero and its imagery/metadata credits, factored out of
 *  DetailDrawer. Picks which collection page gets a lineup, builds it, and
 *  tracks the texture credits the NC-licensed surface maps require. */

import {
	buildLineup,
	craftGeometryFromMember,
	geometryFromMember,
	oneCraftPerModel,
	renderableCount,
	starGeometryFromMember
} from './lineup';
import { STRIP_CAPACITY } from '../members/MemberStrip.svelte';
import type { LineupBody } from './BodyLineup.svelte';
import { rowQualifier } from '#lib/credits/imagery-layers.ts';
import { catalogueSizeCredit } from '#lib/credits/size-sources.ts';
import { loadTextureCredits, type TextureSource } from '#lib/credits/texture-credits.ts';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { isExtrasolarObjectId, planetOfObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { drawnPlanetIds } from '#lib/scene/exoplanets/drawn.ts';
import { lineupModelCredits } from './lineup-model-credits.svelte';
import { lineupDrawsShapeModel } from '#lib/scene/objects/body/shape-model-policy.ts';
import type { NotableMemberEntry } from '#lib/fetch/objects/object-data.ts';
import type { CategoryConfig } from '#lib/state/category-config.ts';
import { ROCKETS, rocketBodies, rocketsCompareHref, rocketsOf } from '#lib/compare/rockets.ts';
import type { Source as CitedSource } from '../sections/SourcesFooter.svelte';
import * as m from '#lib/paraglide/messages.js';

// Stars span too much for one scale: a page holds five, none more than this
// many times smaller than its largest, so each stays a disc.
const STAR_PAGE = 5;
const STAR_BAND_RATIO = 20;

// Rockets and cubesats share a row, so a page holds what one scale can draw.
const CRAFT_PAGE = 4;
const CRAFT_BAND_RATIO = 20;
// Rockets alone stand narrow, so more of them share a scale.
const ROCKET_PAGE = 8;

// A small-body zone earns a sphere lineup once enough members carry a measured
// diameter; below the floor it falls back to the plain member-strip page.
const SMALL_BODY_LINEUP_FLOOR = 3;

// Only a PCK pole is the IAU's to credit; an asteroid lineup's poles come from
// DAMIT lightcurve inversions instead, and a centaur's ellipsoid from the paper
// that fitted it. A placeholder PCK shape is the PCK's too. A lineup draws no
// mass, so a member's mass earns no credit here. Named, not inlined — boolean
// groups inside `$derived` lose their parens through the .svelte.ts transform.
const hasPckPole = (mm: NotableMemberEntry) => !!mm.pole && !mm.pole.source;
const hasPckRadii = (mm: NotableMemberEntry) => !!mm.radii && (mm.radii.source ?? 'pck') === 'pck';
const hasLightcurvePole = (mm: NotableMemberEntry) => mm.pole?.source === 'lightcurve';
const hasPckGeometry = (mm: NotableMemberEntry) => hasPckRadii(mm) || hasPckPole(mm);

/** The distinct works and moon catalogues behind the lineup's sizes. One
 *  paper usually shapes several members of a small-body lineup. */
function sizeWorks(members: NotableMemberEntry[] | undefined): CitedSource[] {
	const byKey = new Map<string, CitedSource>();
	for (const mm of members ?? []) {
		const ref = mm.radii?.reference;
		const credit = ref
			? { key: ref.url, label: ref.title, url: ref.url }
			: mm.radii?.source && catalogueSizeCredit(mm.radii.source);
		if (credit) byKey.set(credit.key, credit);
	}
	return [...byKey.values()];
}

export interface LineupHeroDeps {
	isGroupMode: () => boolean;
	cat: () => CategoryConfig;
	isPlanetBody: () => boolean;
	satellitesGroup: () => string | undefined;
	moonCount: () => number;
	fallbackName: () => string;
	/** Whether this page collects stars: Stars, or a star family. */
	starLineup: () => boolean;
	/** Whether this page asked for a sphere lineup — see `CategoryConfig`. */
	sphereLineup: () => boolean;
	/** Whether this page collects satellites. */
	satelliteFleet: () => boolean;
	/** Whether the page is about something other than its members: a launch site,
	 *  a country or an organisation keeps its own picture. */
	ownPicture: () => boolean;
	/** The launch-vehicle group this page is, if it is one: its hero is the
	 *  family's own rockets, which are bundles rather than members. */
	launchVehicle: () => string | undefined;
	notableMembers: () => NotableMemberEntry[] | undefined;
	/** The Solar System's planets, on the Planets page. */
	solarMembers: () => NotableMemberEntry[] | undefined;
	/** The Spacecraft page's lineup: its craft and its rocket bundles. */
	craftMembers: () => NotableMemberEntry[] | undefined;
	craftRockets: () => string[] | undefined;
	/** The probes this page lists — a body's visitors, or a collection's. */
	probes: () => NotableMemberEntry[] | undefined;
	probeNames: () => Record<string, string> | undefined;
	memberNames: () => Record<string, string> | undefined;
	memberDescriptions: () => Record<string, string> | undefined;
	moonDescriptions: () => Record<string, string> | undefined;
}

export interface LineupHeroSpec {
	bodies: LineupBody[];
	ariaLabel: string;
	perPage?: number;
	/** See BodyLineup. Set only on a row too wide for one scale. */
	bandRatio?: number;
	/** False keeps the row from offering its way out to `/compare`. */
	compare?: false;
	/** See BodyLineup. */
	align?: 'center' | 'bottom';
}

type ImageryCredit = { key: string; label: string; url: string };

export class LineupHero {
	#credits = $state<Map<string, TextureSource> | null>(null);
	// A launch-vehicle family's rockets, once their bundles have answered.
	#rockets = $state<LineupBody[]>([]);
	// The planets of other stars that draw, once their records have answered.
	#drawnPlanets = $state<ReadonlySet<string>>(new Set());

	// A planet's moons get a lineup hero in its Moons tab; ≥2 renderable keeps it
	// a real lineup, not a lone sphere. Mirrors DetailDrawer's showMembersTab.
	readonly isMoonLineup: boolean;
	readonly hero: LineupHeroSpec | null;
	// The Solar System tab's hero on the Planets page: the eight planets.
	readonly solarLineup: LineupHeroSpec | null;
	// The Exoplanets tab's hero on the Planets page: its listed exoplanets.
	readonly exoplanetsLineup: LineupHeroSpec | null;
	// The probes tab's own hero: the craft that went there, to scale against each
	// other. Independent of `hero` — an asteroid collection draws both.
	readonly probeLineup: LineupHeroSpec | null;
	// The members tab's own hero: this page's members, drawn to scale, paginated
	// in step with the list under them. Null when too few of them resolve.
	readonly membersLineup: LineupHeroSpec | null;
	readonly imagery: ImageryCredit[];
	// The probe lineup's mesh credits, which the probes tab carries; several
	// bundles are CC BY-SA and cannot be drawn uncredited.
	readonly craftImagery: ImageryCredit[];
	readonly pck: boolean;
	readonly lightcurvePole: boolean;
	readonly wikidata: boolean;
	readonly sbdb: boolean;
	// The papers and moon catalogues behind the sizes that no kernel holds.
	readonly shapeWorks: CitedSource[];
	// The moon-lineup hero moves its credits to the members tab where the spheres
	// render, so the overview footer drops them.
	readonly overviewCredits: {
		pck: boolean;
		lightcurvePole: boolean;
		wikidata: boolean;
		sbdb: boolean;
		shapeWorks: CitedSource[];
		imagery: ImageryCredit[];
	};

	constructor(d: LineupHeroDeps) {
		// A planet of another star is a member only where it draws.
		const notable = $derived(
			d
				.notableMembers()
				?.filter((mm) => !mm.id || !planetOfObjectId(mm.id) || this.#drawnPlanets.has(mm.id))
		);
		// The same row on the overview and on the members tab.
		const starRow = $derived.by<LineupHeroSpec | null>(() => {
			if (!d.starLineup()) return null;
			const bodies = buildLineup(notable ?? [], starGeometryFromMember, {
				names: d.memberNames(),
				descriptions: d.memberDescriptions()
			});
			if (bodies.length < 2) return null;
			return {
				bodies,
				ariaLabel: d.fallbackName(),
				perPage: STAR_PAGE,
				bandRatio: STAR_BAND_RATIO,
				compare: tilesBase() === '' ? false : undefined
			};
		});
		// The best-known craft and rockets, whichever kind they are.
		const spacecraftRow = $derived.by<LineupHeroSpec | null>(() => {
			if (!d.cat().spacecraft) return null;
			const craft = buildLineup(d.craftMembers() ?? [], craftGeometryFromMember, {
				names: d.memberNames(),
				descriptions: d.memberDescriptions()
			});
			return {
				bodies: [...this.#rockets, ...craft],
				ariaLabel: d.fallbackName(),
				perPage: CRAFT_PAGE,
				bandRatio: CRAFT_BAND_RATIO,
				compare: false
			};
		});
		const smallBodyBodies = $derived(
			buildLineup(notable ?? [], geometryFromMember, {
				names: d.memberNames(),
				descriptions: d.memberDescriptions()
			})
		);
		const craftRow = $derived.by(() => {
			const craft = buildLineup(notable ?? [], craftGeometryFromMember, {
				names: d.memberNames(),
				descriptions: d.memberDescriptions()
			});
			return d.satelliteFleet() ? oneCraftPerModel(craft) : craft;
		});
		// A collection of spacecraft: its members resolve to craft models, which
		// only a spacecraft has. Group mode only — a body's own member list can
		// hold satellites without the page being about them, as a launch site's
		// does — and never the Solar System, whose hero is its minimap and whose
		// credits track the sphere row down in the members tab.
		const craftMembers = $derived(
			d.isGroupMode() && !d.cat().solarSystem && !d.ownPicture() ? craftRow : []
		);

		// Opt-in: a page must ask for spheres rather than getting them from having
		// enough renderable members — ring systems has eight renderable bodies, but
		// a row of spheres would picture the planets, not the rings.
		const isSmallBodyLineup = $derived(
			d.isGroupMode() && d.sphereLineup() && renderableCount(notable) >= SMALL_BODY_LINEUP_FLOOR
		);

		this.isMoonLineup = $derived(
			d.isPlanetBody() &&
				!d.satellitesGroup() &&
				d.moonCount() > STRIP_CAPACITY &&
				renderableCount(notable) >= 2
		);

		// Picks the collection page's lineup, or null to keep an image hero.
		this.hero = $derived.by<LineupHeroSpec | null>(() => {
			// Before the members: a family that has flown nothing yet still has
			// its rocket to show.
			if (spacecraftRow) return spacecraftRow;
			if (this.#rockets.length > 0)
				return {
					bodies: this.#rockets,
					ariaLabel: d.fallbackName(),
					perPage: ROCKET_PAGE,
					align: 'bottom'
				};
			if (starRow) return starRow;
			const members = notable;
			if (!members || members.length === 0) return null;
			const names = d.memberNames();
			const cat = d.cat();
			// The planets' lineup is the Solar System tab's.
			if (cat.planets) return null;
			if (cat.moons)
				return {
					bodies: buildLineup(members, geometryFromMember, {
						names,
						descriptions: d.memberDescriptions()
					}),
					ariaLabel: m.type_moon(),
					perPage: 5
				};
			if (cat.dwarfPlanets)
				return {
					bodies: buildLineup(members, geometryFromMember, {
						names,
						descriptions: d.memberDescriptions()
					}),
					ariaLabel: m.type_dwarf_planet(),
					perPage: 5
				};
			if (isSmallBodyLineup)
				return { bodies: smallBodyBodies, ariaLabel: d.fallbackName(), perPage: 8 };
			// One craft is still worth drawing: a mission page with two of them, or a
			// body a single mesh-bearing probe ever reached, is a picture of the
			// page. Sizes only start comparing at two, and that is a bonus here.
			if (craftMembers.length > 0)
				return { bodies: craftMembers, ariaLabel: d.fallbackName(), perPage: 3 };
			if (this.isMoonLineup)
				return {
					bodies: buildLineup(members, geometryFromMember, {
						names,
						descriptions: d.moonDescriptions()
					}),
					ariaLabel: m.type_moon(),
					perPage: 5
				};
			return null;
		});

		// Planets omit hover descriptions by design.
		this.solarLineup = $derived.by<LineupHeroSpec | null>(() => {
			const members = d.solarMembers();
			if (!d.cat().planets || !members?.length) return null;
			return {
				bodies: buildLineup(members, geometryFromMember, { names: d.memberNames() }),
				ariaLabel: m.type_planet()
			};
		});

		this.exoplanetsLineup = $derived.by<LineupHeroSpec | null>(() => {
			const members = notable;
			if (!d.cat().planets || !members?.length) return null;
			const bodies = buildLineup(
				members.filter((mm) => mm.id && isExtrasolarObjectId(mm.id)),
				geometryFromMember,
				{ names: d.memberNames(), descriptions: d.memberDescriptions() }
			);
			return bodies.length >= 2 ? { bodies, ariaLabel: m.tab_exoplanets(), perPage: 8 } : null;
		});

		this.probeLineup = $derived.by<LineupHeroSpec | null>(() => {
			const bodies = buildLineup(d.probes() ?? [], craftGeometryFromMember, {
				names: d.probeNames()
			});
			if (bodies.length === 0) return null;
			return { bodies, ariaLabel: m.probes_section(), perPage: 3 };
		});

		// Spheres where the members are bodies, meshes where they are craft. Two
		// spheres are the least that compares; one craft already pictures the page.
		this.membersLineup = $derived.by<LineupHeroSpec | null>(() => {
			const members = notable;
			if (!members || members.length === 0) return null;
			if (d.starLineup()) return starRow;
			if (spacecraftRow) return spacecraftRow;
			const spheres = buildLineup(members, geometryFromMember, {
				names: d.memberNames(),
				descriptions: d.memberDescriptions()
			});
			if (spheres.length >= 2) return { bodies: spheres, ariaLabel: d.fallbackName(), perPage: 8 };
			if (craftRow.length > 0) return { bodies: craftRow, ariaLabel: d.fallbackName(), perPage: 3 };
			return null;
		});

		// All lineups of the page owe the same credits, so the drawer credits their union.
		const lineupBodies = $derived([
			...(this.hero?.bodies ?? []),
			...(this.solarLineup?.bodies ?? []),
			...(this.exoplanetsLineup?.bodies ?? []),
			...(this.membersLineup?.bodies ?? [])
		]);

		// Imagery credits for the on-screen bodies, deduped by author. Covers both
		// surface-map textures and meshes — a mesh draped with a map credits both.
		const imageryFor = (bodies: LineupBody[] | null | undefined): ImageryCredit[] => {
			if (!bodies) return [];
			const textures = this.#credits;
			const out: ImageryCredit[] = [];
			const seen = new Set<string>();
			const add = (c: ImageryCredit | undefined) => {
				if (!c || seen.has(c.key)) return;
				seen.add(c.key);
				out.push(c);
			};
			for (const b of bodies) {
				const tex = b.texture === false ? undefined : textures?.get(b.id);
				if (tex) {
					const note = rowQualifier(undefined, tex.artistImpression);
					for (const { organisation, source } of tex.works) {
						const label = note ? `${organisation} (${note})` : organisation;
						add({ key: label, label, url: source });
					}
				}
				// Off the GLB the row loaded, so a mesh that never drew is not credited.
				const drawsMesh = b.model && (b.craft || lineupDrawsShapeModel(b));
				const mesh = drawsMesh ? lineupModelCredits.get(b.model!) : undefined;
				if (mesh) add({ key: mesh.name, label: mesh.name, url: mesh.url });
			}
			return out;
		};
		this.imagery = $derived(imageryFor(lineupBodies));
		this.craftImagery = $derived(imageryFor(this.probeLineup?.bodies));

		// The metadata sources of the lineup members: radii and pole from the
		// PCK; a size from a paper, a catalogue or Wikidata; small-body diameter,
		// albedo and spectral data from SBDB.
		// The Solar System tab draws its own members, not the notable ones.
		const creditMembers = $derived([
			...(notable ?? []),
			...(this.solarLineup ? (d.solarMembers() ?? []) : [])
		]);
		const pckClaim = $derived(this.isMoonLineup || creditMembers.some(hasPckGeometry));
		const hasLineup = $derived(lineupBodies.length > 0);
		this.pck = $derived(hasLineup && pckClaim);
		this.lightcurvePole = $derived(hasLineup && creditMembers.some(hasLightcurvePole));
		this.wikidata = $derived(
			hasLineup && creditMembers.some((mm) => mm.radii?.source === 'wikidata')
		);
		this.sbdb = $derived(hasLineup && isSmallBodyLineup);
		this.shapeWorks = $derived(hasLineup ? sizeWorks(creditMembers) : []);

		// The overview footer credits only a lineup that the overview draws.
		const lineupOnTab = $derived(
			!!this.membersLineup || !!this.solarLineup || !!this.exoplanetsLineup
		);
		const lineupOffOverview = $derived(this.isMoonLineup || (!this.hero && lineupOnTab));
		this.overviewCredits = $derived(
			lineupOffOverview
				? {
						pck: false,
						lightcurvePole: false,
						wikidata: false,
						sbdb: false,
						shapeWorks: [],
						imagery: []
					}
				: {
						pck: this.pck,
						lightcurvePole: this.lightcurvePole,
						wikidata: this.wikidata,
						sbdb: this.sbdb,
						shapeWorks: this.shapeWorks,
						imagery: this.imagery
					}
		);

		// Each rocket links to the whole rocket lineup, opened on itself.
		$effect(() => {
			const group = d.launchVehicle();
			const picked = d.craftRockets();
			let rockets = group ? rocketsOf(group) : null;
			if (d.cat().rockets) rockets = ROCKETS;
			if (picked) rockets = ROCKETS.filter((r) => picked.includes(r.slug));
			this.#rockets = [];
			if (!rockets) return;
			let stale = false;
			rocketBodies(rockets, rocketsCompareHref).then((bodies) => {
				if (!stale) this.#rockets = bodies;
			});
			return () => {
				stale = true;
			};
		});

		$effect(() => {
			const planets = d.notableMembers()?.some((mm) => mm.id && planetOfObjectId(mm.id));
			if (!planets) return;
			let stale = false;
			drawnPlanetIds().then((ids) => {
				if (!stale) this.#drawnPlanets = ids;
			});
			return () => {
				stale = true;
			};
		});

		// Load surface-imagery credits lazily, once a lineup is actually shown.
		$effect(() => {
			if (lineupBodies.length === 0) return;
			loadTextureCredits().then((c) => (this.#credits = c));
		});
	}
}
