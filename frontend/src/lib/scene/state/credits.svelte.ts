import type { OrbitalSource, OrbitArchive } from '#lib/fetch/position/format.ts';
import { orbitArchiveOf, orbitSourceInfo } from './orbit-sources';
import type { OrientationReference, OrientationSource } from '#lib/credits/orientation-sources.ts';
import { creditWorks, type CreditWork } from '#lib/credits/credit-works.ts';
import type { CreditFields, ImageryLayer } from '#lib/credits/imagery-layers.ts';
import {
	siteCredits,
	tileCredit,
	type SiteTiles,
	type TiledMap
} from '#lib/credits/tile-credit.ts';
import type { LayerFields } from '#lib/fetch/surface-maps.ts';
import type { PositionedBody } from '#lib/types/objects.ts';
import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';

/** The scope of an orbit archive that no one system holds. */
export const WHOLE_SCENE = 'whole-scene';

/** A layer of a body, or the close-up photos, heights and buildings of its sites. */
export type CreditedLayer = ImageryLayer | 'site';

/** One credited work behind a body's imagery, recorded as the layer attaches.
 *  `systemId` scopes the bar and the popover to the system in view. */
export interface ImageryCredit extends CreditWork {
	artist_impression?: boolean;
	layer: CreditedLayer;
	bodyId: string;
	systemId: string;
	/** Id of the site it shows, on the `site` layer. */
	site?: string;
	/** The map it is, where an instrument made it for the reader to choose. */
	map?: MapName;
}

type MapName = Pick<LayerFields, 'kind' | 'name'>;
type NamedMap = TiledMap & Partial<MapName>;

/** Rotational-elements attribution, recorded when the scene adopts a body's
 *  orientation — credits whoever published the pole (PCK, DAMIT, a paper's fit). */
export interface OrientationCredit {
	bodyId: string;
	systemId: string;
	source: OrientationSource | undefined;
	reference?: OrientationReference;
}

export interface ModelCredit {
	bodyId: string;
	source: string;
	organisation: string;
	license?: string;
	/** Shape-model provenance, denormalized from `model_source` when the mesh loads. */
	provenance?: 'missions' | 'radar' | 'lightcurve' | 'reconstruction';
	technique?: 'lightcurve_convex' | 'lightcurve_resolved';
	archive?: string;
	archiveUrl?: string;
	mission?: { name: string; id: string };
}

/** Whole-sky cubemap backdrop attribution — a single global asset, no per-body scoping. */
export interface SkyboxCredit {
	source: string;
	organisation: string;
	license?: string;
	attribution?: string;
	description?: string;
}

/** What one star chart of the drawer draws from. */
export interface ChartCredits {
	/** It shows the skybox. */
	sky: boolean;
	credits: readonly ExtrasolarCredit[];
}

/** Attribution state for the credits bar, popover, and page. Each map pairs
 *  with a version counter bumped on first insertion so `$derived` consumers
 *  re-read; registration is idempotent, so revisiting a system doesn't rebump. */
export class CreditsStore {
	imagery = new Map<string, ImageryCredit>();
	imageryVersion = $state(0);
	/** Body id to the bundle id of the map that its surface credits are for. */
	private readonly surfaceMaps = new Map<string, string>();
	/** Body id to the patches that its site credits are for. */
	private readonly sites = new Map<string, SiteTiles['patches']>();
	model = new Map<string, ModelCredit>();
	modelVersion = $state(0);
	orientation = new Map<string, OrientationCredit>();
	orientationVersion = $state(0);
	skybox = $state<SkyboxCredit | null>(null);
	/** False once the starfield has taken the sky, or the layer is off. */
	skyboxDrawn = $state(true);
	/** The catalogues behind the starfield, while its stars draw. */
	stars = $state.raw<readonly ExtrasolarCredit[]>([]);
	/** The catalogues behind the galaxies, while they draw. */
	galaxies = $state.raw<readonly ExtrasolarCredit[]>([]);
	/** The culture and catalogues behind the constellation lines of the map and
	 *  of the star charts in the drawer, while they draw. */
	constellations = $state.raw<readonly ExtrasolarCredit[]>([]);
	/** True while a star chart shows the skybox. */
	skyboxCharted = $state(false);
	private mapFigures: readonly ExtrasolarCredit[] = [];
	private readonly charts = new Map<object, ChartCredits>();
	/** True while model light is a visible share of the glow in view. */
	galaxyModel = $state(false);
	/** Each archive behind the loaded scene and where its bodies are: their
	 *  parents, or `WHOLE_SCENE`. Reassigned so `$derived` bar consumers
	 *  recompute. */
	orbitFeeds = $state.raw(new Map<OrbitArchive, Set<string>>());

	/** Credit the map that a body draws, in place of the one before it.
	 *  Undefined for bare ground. */
	setSurface(bodyId: string, systemId: string, map: (NamedMap & { id: string }) | undefined): void {
		if (this.surfaceMaps.get(bodyId) === map?.id) return;
		this.dropImagery('surface', bodyId);
		if (!map) {
			this.surfaceMaps.delete(bodyId);
			return;
		}
		this.surfaceMaps.set(bodyId, map.id);
		this.addTiledImagery('surface', bodyId, systemId, map);
	}

	/** A layer keeps one credit per body, so whichever path attaches it first,
	 *  per-system or standalone, wins. */
	registerImagery(
		layer: Exclude<ImageryLayer, 'surface'>,
		bodyId: string,
		systemId: string,
		meta: TiledMap
	): void {
		if (layer === 'topography') this.addTiledImagery(layer, bodyId, systemId, meta);
		else this.addImagery(layer, bodyId, systemId, meta, layer === 'rings');
	}

	/** Whether a body has sites on screen. */
	hasSites(bodyId: string): boolean {
		return this.sites.has(bodyId);
	}

	/** Credit the sites of a body that are on screen, in place of those before.
	 *  The scene calls this every frame, so a repeat must not notify. */
	setSites(bodyId: string, systemId: string, drawn: readonly SiteTiles[]): void {
		const patches = drawn.flatMap((tiles) => tiles.patches);
		const last = this.sites.get(bodyId) ?? [];
		if (last.length === patches.length && patches.every((patch, i) => patch === last[i])) return;
		if (patches.length) this.sites.set(bodyId, patches);
		else this.sites.delete(bodyId);
		this.dropImagery('site', bodyId);
		for (const { pyramid, patches } of drawn) {
			for (const patch of patches) {
				for (const work of siteCredits({ pyramid, patches: [patch] })) {
					this.addImagery('site', bodyId, systemId, work, true, patch.id);
				}
			}
		}
	}

	/** Credit a map and the other work that its tile pyramid holds. */
	private addTiledImagery(
		layer: ImageryLayer,
		bodyId: string,
		systemId: string,
		meta: NamedMap
	): void {
		this.addImagery(layer, bodyId, systemId, meta, false);
		const tiles = tileCredit(meta);
		if (tiles) this.addImagery(layer, bodyId, systemId, tiles, true);
	}

	/** The layer of a body is no longer drawn. */
	dropImagery(layer: CreditedLayer, bodyId: string): void {
		for (const [key, credit] of this.imagery) {
			if (credit.layer !== layer || credit.bodyId !== bodyId) continue;
			this.imagery.delete(key);
			this.imageryVersion++;
		}
	}

	/** `bySource` adds to the works the layer already has: one ring bundle
	 *  cites more than one (Saturn). Without it the first to register wins. */
	private addImagery(
		layer: CreditedLayer,
		bodyId: string,
		systemId: string,
		meta: CreditFields & Partial<MapName>,
		bySource: boolean,
		site?: string
	): void {
		const own = [layer, bodyId, site ?? ''].join('\u0000');
		if (!bySource && this.imagery.has(own)) return;
		const { kind, name, artist_impression } = meta;
		for (const [i, work] of creditWorks(meta).entries()) {
			const { source, organisation, license, attribution } = work;
			const key = bySource || i ? [own, source, organisation].join('\u0000') : own;
			if (this.imagery.has(key)) continue;
			this.imagery.set(key, {
				layer,
				bodyId,
				systemId,
				source,
				organisation,
				license,
				attribution,
				artist_impression,
				site,
				map: kind && name ? { kind, name } : undefined
			});
			this.imageryVersion++;
		}
	}

	/** Credits of one layer, in insertion order. */
	imageryOf(layer: CreditedLayer): ImageryCredit[] {
		return [...this.imagery.values()].filter((c) => c.layer === layer);
	}

	setStars(credits: readonly ExtrasolarCredit[]): void {
		this.stars = credits;
	}

	setGalaxies(credits: readonly ExtrasolarCredit[]): void {
		this.galaxies = credits;
	}

	/** The constellation layer calls this every frame, so a repeat must not notify. */
	setConstellations(credits: readonly ExtrasolarCredit[]): void {
		if (this.mapFigures === credits) return;
		this.mapFigures = credits;
		this.mergeFigures();
	}

	/** What the star chart `key` draws from; null when it draws no more. */
	setChart(key: object, drawn: ChartCredits | null): void {
		if (drawn) this.charts.set(key, drawn);
		else if (!this.charts.delete(key)) return;
		this.skyboxCharted = [...this.charts.values()].some(({ sky }) => sky);
		this.mergeFigures();
	}

	private mergeFigures(): void {
		const bySource = new Map(this.mapFigures.map((credit) => [credit.source, credit]));
		for (const { credits } of this.charts.values()) {
			for (const credit of credits)
				if (!bySource.has(credit.source)) bySource.set(credit.source, credit);
		}
		// With no chart the list is the map's own, so a repeat stays a repeat.
		this.constellations = this.charts.size ? [...bySource.values()] : this.mapFigures;
	}

	/** The starfield calls this every frame, so a repeat must not notify. */
	setGalaxyModel(on: boolean): void {
		if (this.galaxyModel !== on) this.galaxyModel = on;
	}

	registerOrientation(credit: OrientationCredit): void {
		if (this.orientation.has(credit.bodyId)) return;
		this.orientation.set(credit.bodyId, credit);
		this.orientationVersion++;
	}

	registerModel(credit: ModelCredit): void {
		if (this.model.has(credit.bodyId)) return;
		this.model.set(credit.bodyId, credit);
		this.modelVersion++;
	}

	recordOrbitSources(bodies: PositionedBody[]): void {
		let added = false;
		for (const { data } of bodies) {
			const archive = orbitArchiveOf(data);
			if (!archive) continue;
			const scoped = orbitSourceInfo(data.orbitalSource)?.scoped;
			if (this.addOrbitFeed(archive, scoped ? data.parentId : WHOLE_SCENE)) added = true;
		}
		if (added) this.orbitFeeds = new Map(this.orbitFeeds);
	}

	/** A minor chunk carries one provider byte for the whole file, and no parent
	 *  to scope it by: crediting it everywhere beats dropping the citation. */
	recordOrbitSource(source: OrbitalSource): void {
		const archive = orbitSourceInfo(source)?.archive;
		if (archive && this.addOrbitFeed(archive, WHOLE_SCENE)) {
			this.orbitFeeds = new Map(this.orbitFeeds);
		}
	}

	private addOrbitFeed(archive: OrbitArchive, scope: string): boolean {
		const scopes = this.orbitFeeds.get(archive) ?? new Set();
		if (scopes.has(scope)) return false;
		this.orbitFeeds.set(archive, scopes.add(scope));
		return true;
	}
}
