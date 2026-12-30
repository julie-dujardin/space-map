/**
 * The flat map: one body's surface drawn into a container, in a projection of
 * the host's choosing, with layers it can switch and drawings of its own on
 * top.
 *
 * It is a canvas under an SVG. The canvas carries the pictures, which have to
 * be resampled pixel by pixel to change projection; the SVG carries everything
 * described by coordinates, which stays sharp at any zoom and can be clicked.
 * Both are driven from one viewport, so they never disagree about where a
 * place is.
 */

import { creditWorks, workKey } from '#lib/credits/credit-works.ts';
import { tileCredit } from '#lib/credits/tile-credit.ts';
import type { TilePatch } from '#lib/scene/types.ts';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { host, textureAllowed, type CoreMessages } from '#lib/host.ts';
import { textureFrameForJd } from '#lib/scene/objects/body/textures.ts';
import { mapGain, type Gain } from '#lib/scene/objects/body/texture-tint.ts';
import type { SurfaceChoice } from '#lib/scene/objects/body/surface-choice.ts';
import { watchSurfaceMaps } from '#lib/scene/settings.svelte.ts';
import { dateToJD } from '#lib/time/jd.ts';
import {
	creditOf,
	graticuleLayer,
	layerInfo,
	nomenclatureLayer,
	surfaceMapInfo,
	SVG_NS,
	type Layer,
	type LayerCredit,
	type LayerInfo,
	type RasterLayer,
	type VectorLayer
} from './layers';
import {
	Overlay,
	type BoxOptions,
	type CircleOptions,
	type FlatMarker,
	type FlatShape,
	type MarkerOptions,
	type PolygonOptions,
	type PolylineOptions
} from './overlay';
import {
	createProjection,
	PROJECTION_IDS,
	type Projection,
	type ProjectionId,
	type ProjectionOptions
} from './projection';
import { compositeLayers, drawEquirect, InverseLookup, type RasterImage } from './raster';
import {
	bestTier,
	bundleUrl,
	loadBodySources,
	lowerTier,
	stackedAt,
	tierForWidth,
	TIER_WIDTH,
	type BodySources,
	type BundleKind
} from './sources';
import {
	acquireBitmap,
	acquireRaster,
	releaseBitmap,
	releaseRaster,
	textureKey,
	type DecodeOptions
} from './texture-cache';
import { tileColours } from './relief-picture';
import { finestLevelAt, planWindows, stepOfLevel, type FrameSample } from './tile-plan';
import { LayerTiles } from './tile-windows';
import {
	clampToBand,
	clampView,
	DEFAULT_MAX_ZOOM,
	Viewport,
	type FlatMapLimits,
	type ViewState
} from './view';
import { ControlHost, type Control, type ControlPosition } from '#lib/scene/controls.ts';
import { CooperativeGestures } from '#lib/interaction/cooperative.ts';
import { GestureHandler, gestureStart } from '#lib/interaction/gesture.ts';
import { angularDistance, type LonLat } from './geometry';
import './flat-map.css';

export interface FlatMapOptions {
	/** Body to draw, by export id — `"naif-399"` for Earth, `"naif-499"` for
	 *  Mars. Earth when left out. */
	body?: string;
	projection?: ProjectionId;
	/** Meridian and parallel the map is centred on. The parallel only turns the
	 *  two globe projections; the others are always centred on the equator. */
	centerLon?: number;
	centerLat?: number;
	/** How far from the centre a globe projection reaches, in degrees. */
	clipAngle?: number;
	/** 1 shows the whole world. */
	zoom?: number;
	/** The moment the map is of, which picks the cloud snapshot and the month
	 *  of a seasonal surface. Now when left out. */
	jd?: number;
	/** The type of surface map to draw, one of {@link fetchSurfaceMapTypes}, or
	 *  the id of a map. The default map where the body has none of it. When left
	 *  out, the map follows the page-wide setting; `null` forces the default map.
	 *  See {@link FlatMap.setSurfaceMap}. */
	surfaceMap?: string | null;
	/** Which layers start switched on, by id. The surface always is. */
	layers?: Record<string, boolean>;
	/** Whether the reader may move the map at all. True unless it is said
	 *  otherwise; false switches every gesture off. */
	interactive?: boolean;
	/** Gestures to start on or off one at a time, over whatever `interactive`
	 *  said. Each is a handler on the map afterwards. */
	interactions?: Partial<Record<FlatMapGesture, boolean>>;
	/** The map inside a page the reader scrolls past: the wheel scrolls the page
	 *  unless ctrl (⌘ on a Mac) is held, and one finger drags the page rather
	 *  than the map. A hint says so whenever the plain gesture is tried. */
	cooperativeGestures?: boolean;
	/** How far the reader may take the view. Reader input only — see
	 *  {@link FlatMap.setLimits}. */
	limits?: FlatMapLimits;
}

/** The gestures the flat map hangs a handler off for. */
export type FlatMapGesture = 'dragPan' | 'scrollZoom';

export interface FlatViewState {
	projection: ProjectionId;
	zoom: number;
	centerLon: number;
	centerLat: number;
}

export interface FlatMapEvents {
	/** The first surface picture is on screen. */
	ready: () => void;
	error: (error: Error) => void;
	viewchange: (view: FlatViewState) => void;
	/** A layer was switched, or `credits` changed as other sites came on screen. */
	layerschange: (layers: LayerInfo[]) => void;
	/** Where the reader clicked, or null for a click off the world. */
	click: (at: LonLat | null, event: PointerEvent) => void;
	pointermove: (at: LonLat | null, event: PointerEvent) => void;
}

/** Past this the low tier is mush and the next one is worth its download. */
const TIER_BY_ZOOM: [number, string][] = [
	[6, 'high'],
	[2.5, 'medium']
];

/**
 * Resampling costs per pixel, so the canvas is capped rather than left to
 * follow a large container on a dense screen. Most projections resolve a whole
 * row of it at once and stay well inside a frame at this size; the ones that
 * cannot are drawn coarsely while they move, so the full cost is only ever
 * paid once a gesture ends.
 */
const MAX_RASTER_PIXELS = 2_200_000;

/** Ceiling on how much of a texture is read back for sampling. Beyond this the
 *  decode and the read cost more than the detail is worth. */
const MAX_WORKING_WIDTH = 4096;

/** How long a frame drawn during a gesture may take. A softer map that keeps
 *  up reads better than a sharp one that does not, so a projection whose
 *  resampling costs more than this is drawn at a fraction of its resolution
 *  until the movement stops. Most projections resolve a whole row at once,
 *  come in far under the budget and so stay sharp throughout. */
const MOVING_BUDGET_MS = 11;

/** How far the resolution may be cut to meet that budget. Past this the map is
 *  too soft to read, and a dropped frame is the better trade. */
const MIN_INTERACTION_SCALE = 0.4;

/** And the other end: a frame a little over the budget drops from sixty to
 *  fifty a second, which passes unnoticed, where a map drawn a little softer
 *  does not. So a projection only coarsens once the cut is worth making. */
const WORTH_COARSENING = 0.8;

/** How long after the last movement the map is redrawn in full. */
const SETTLE_MS = 140;

/** The tier that stays under the tiles of a layer. The tiles hold all detail
 *  past it, so a larger tier only costs memory. */
const TILED_BASE_TIER = 'medium';

/** How often a map in movement asks for the tiles of its new frame. */
const MOVING_PLAN_MS = 250;

/** How large the reader can make a pixel of the finest tiles, in CSS pixels. */
const MAX_TILE_STRETCH = 2;

const DEFAULT_BODY = 'naif-399';

/**
 * The body's own picture layers. The order is load-bearing: `drawRaster`
 * composites the first at the bottom, so the surface has to come before what
 * covers it.
 */
const RASTER_LAYERS: readonly {
	kind: BundleKind;
	label: (messages: CoreMessages) => string;
	visible: boolean;
	opacity: number;
	blend: 'normal' | 'add';
}[] = [
	{
		kind: 'surface',
		label: (m) => m.layer_surface(),
		visible: true,
		opacity: 1,
		blend: 'normal'
	},
	{ kind: 'clouds', label: (m) => m.layer_clouds(), visible: true, opacity: 1, blend: 'normal' },
	{
		kind: 'night',
		label: (m) => m.layer_night(),
		// Lights only ever add to what is under them; drawn as a normal layer they
		// would black out the daylit surface. Off until the reader asks for them.
		visible: false,
		opacity: 0.85,
		blend: 'add'
	}
];

function noMapError(bodyId: string): Error {
	return new Error(
		`spacemap: no map texture for ${bodyId}: it has none, it did not load, or its default map may not be served here`
	);
}

function isRaster(layer: Layer): layer is RasterLayer {
	return layer.kind === 'raster';
}

/** A choice of surface map, with the one to go back to if it fails. */
interface MapChoice {
	type: SurfaceChoice;
	before?: MapChoice;
	failed?: boolean;
}

/** The listener each `once` wrapper stands in for, so `off` can find it. */
const onceTarget = new WeakMap<object, unknown>();

export class FlatMap {
	private container: HTMLElement | null = null;
	private readonly root = document.createElement('div');
	private readonly canvas = document.createElement('canvas');
	private readonly svg = document.createElementNS(SVG_NS, 'svg');
	private readonly layerGroup = document.createElementNS(SVG_NS, 'g');
	private readonly shapeGroup = document.createElementNS(SVG_NS, 'g');
	private readonly markerLayer = document.createElement('div');
	private readonly ctx: CanvasRenderingContext2D | null;

	/** @internal The drawings, which the map's own add/clear methods drive. */
	readonly overlay: Overlay;

	private bodyId: string;
	private choice: MapChoice;
	private sources: BodySources = {};
	private layerList: Layer[] = [];
	private projection: Projection;
	private projectionId: ProjectionId;
	private projectionOptions: ProjectionOptions;
	private view: ViewState;
	private limits: FlatMapLimits;
	/** True when the host gave no `maxZoom`. The map then sets its own limit. */
	private ownMaxZoom: boolean;
	/** The reader has moved the view since the last programmatic one, so the
	 *  limits apply to it. A {@link setView} lands where it was told. */
	private limitsArmed = false;
	private jd: number;
	private cooperative: CooperativeGestures | null = null;
	/** The body's mean radius, so a circle can be drawn in kilometres. */
	bodyRadiusKm: number | null = null;

	/** The pictures this map draws, by URL, with the key of its claim on the
	 *  shared store. Other maps of the same body claim the same pictures. */
	private readonly bitmaps = new Map<string, { key: string; bitmap: ImageBitmap }>();
	private readonly rasters = new Map<string, { key: string; raster: RasterImage }>();
	private readonly pending = new Map<string, Promise<void>>();
	/** Pictures the export does not have. Remembered, or every pan would ask
	 *  for them again and report the same failure. */
	private readonly missing = new Map<string, Error>();
	/** The tile windows of each picture layer that has a pyramid. */
	private readonly tiles = new Map<Layer, LayerTiles>();
	private readonly gains = new WeakMap<Layer, Gain | undefined>();
	/** The patches on screen when the credit line was last told. */
	private sites: readonly TilePatch[] = [];
	/** `performance.now()` of the last tile plan. */
	private plannedAt = 0;
	/** Bumped whenever the map takes another body or another surface, so work
	 *  started for the last one can tell that it is no longer wanted. */
	private generation = 0;
	/** Teardowns for controls mounted inside the map's box. */
	private controls: ControlHost<FlatMap> | null = null;
	/** @internal The credit line, which no host may take back off. */
	attribution: Control<FlatMap> | null = null;

	/** Dragging the map about — a globe turns, a rectangle slides. */
	readonly dragPan: GestureHandler;
	/** The wheel and the pinch. */
	readonly scrollZoom: GestureHandler;
	/** The wheel and one finger belong to the page, not the map. */
	readonly cooperativeGestures: GestureHandler;

	private lookup: InverseLookup | null = null;
	private lookupKey = '';
	private buffer: ImageData | null = null;
	private frame = 0;
	private resizeObserver: ResizeObserver | null = null;
	private unwatch: (() => void) | null = null;
	/** The last pick of a map, which the next one waits for. */
	private following: Promise<void> = Promise.resolve();
	private readonly listeners = new Map<keyof FlatMapEvents, Set<(...args: never[]) => void>>();
	private announcedReady = false;
	private disposed = false;
	/** Set while a gesture is in flight, to draw coarsely until it stops. */
	private moving = false;
	/** The width of a settled frame, in device pixels. */
	private sharpWidth = 0;
	/** Running cost of one drawn pixel, which sets the resolution of a moving
	 *  frame. Zero until the first draw has been timed. */
	private msPerPixel = 0;
	private settleTimer = 0;
	/** Which layers have been asked for, by id — the host's opening choice and
	 *  every change since. Kept apart from the layers themselves, which are
	 *  rebuilt per body: what the reader switched on should outlast a body that
	 *  happens not to have it. */
	private readonly chosenVisibility = new Map<string, boolean>();
	/** Layers the host added itself. Kept aside from the body's own, so
	 *  changing body rebuilds one set without discarding the other. */
	private readonly customLayers: Layer[] = [];

	constructor(options: FlatMapOptions = {}) {
		this.bodyId = options.body ?? DEFAULT_BODY;
		this.choice = { type: options.surfaceMap };
		this.projectionId = options.projection ?? 'equirectangular';
		this.projectionOptions = {
			centerLon: options.centerLon ?? 0,
			centerLat: options.centerLat,
			clipAngle: options.clipAngle
		};
		this.projection = createProjection(this.projectionId, this.projectionOptions);
		this.limits = { maxZoom: DEFAULT_MAX_ZOOM, ...options.limits };
		this.ownMaxZoom = options.limits?.maxZoom === undefined;
		this.view = { zoom: options.zoom ?? 1, centerX: 0, centerY: 0 };
		this.jd = options.jd ?? dateToJD(new Date());
		this.dragPan = new GestureHandler(
			gestureStart(options.interactions?.dragPan, options.interactive),
			(enabled) => this.root.classList.toggle('sm-flat--interactive', enabled)
		);
		this.scrollZoom = new GestureHandler(
			gestureStart(options.interactions?.scrollZoom, options.interactive)
		);
		this.cooperativeGestures = new GestureHandler(options.cooperativeGestures ?? false, (enabled) =>
			this.applyCooperative(enabled)
		);

		this.root.className = 'sm-flat';
		this.canvas.className = 'sm-flat__raster';
		this.svg.setAttribute('class', 'sm-flat__vector');
		this.markerLayer.className = 'sm-flat__markers';
		this.svg.append(this.layerGroup, this.shapeGroup);
		this.root.append(this.canvas, this.svg, this.markerLayer);
		this.ctx = this.canvas.getContext('2d');
		this.overlay = new Overlay(this.shapeGroup, this.markerLayer, () => this.render());
		this.root.classList.toggle('sm-flat--interactive', this.dragPan.isEnabled());
		this.applyCooperative(this.cooperativeGestures.isEnabled());
		for (const [id, visible] of Object.entries(options.layers ?? {})) {
			this.chosenVisibility.set(id, visible);
		}
	}

	// -- lifecycle ------------------------------------------------------------

	/** @internal Put the map's own box inside `container`. {@link createFlatMap}
	 *  does this; a host never has to. */
	mount(container: HTMLElement): void {
		this.container = container;
		container.append(this.root);
		this.controls = new ControlHost(this, this.root);
		this.cooperative = new CooperativeGestures(this.root, this.cooperativeGestures.isEnabled());
		this.resizeObserver = new ResizeObserver(() => this.renderMoving());
		this.resizeObserver.observe(this.root);
		this.unwatch = watchSurfaceMaps(() => {
			this.followChoice().catch((cause) => this.changeFailed(cause));
		});
		this.attachInteraction();
	}

	/** Hang a control in one of the map's corners; top-right unless the control
	 *  or the caller names another. Adding the same control twice does nothing. */
	addControl(control: Control<FlatMap>, position?: ControlPosition): this {
		if (!this.controls) throw new Error('spacemap: the map is not mounted');
		this.controls.add(control, position);
		return this;
	}

	/** Take a control back off. The credit line is not one a host may remove —
	 *  the imagery terms the pictures are published under require it. */
	removeControl(control: Control<FlatMap>): this {
		if (control === this.attribution)
			throw new Error('spacemap: the attribution control cannot be removed');
		this.controls?.remove(control);
		return this;
	}

	/** Take the map back out of its container. It is finished afterwards; open
	 *  another with {@link createFlatMap}. */
	remove(): void {
		this.unmount();
	}

	/** @internal What {@link remove} does; the app drives the map's DOM itself. */
	unmount(): void {
		this.disposed = true;
		this.controls?.clear();
		this.controls = null;
		this.cooperative?.dispose();
		this.cooperative = null;
		this.resizeObserver?.disconnect();
		this.resizeObserver = null;
		this.unwatch?.();
		this.unwatch = null;
		cancelAnimationFrame(this.frame);
		clearTimeout(this.settleTimer);
		for (const layer of this.layerList) if (!isRaster(layer)) layer.dispose?.();
		this.overlay.clear();
		this.dropTextures();
		this.dropTiles();
		this.root.remove();
		this.container = null;
	}

	/** @internal Find the body's pictures and get the first one on screen.
	 *  Resolves once there is something to look at, or rejects when the body has
	 *  no map. */
	async load(): Promise<void> {
		await this.adopt(this.bodyId);
	}

	/**
	 * Take a body on: find out what it has, and only then show it.
	 *
	 * Nothing of the body already on screen is let go until the new one is known
	 * to have a map at all, so asking for a body that has none leaves the map as
	 * it was and rejects, rather than emptying it first.
	 */
	private adopt(bodyId: string): Promise<void> {
		return this.inTurn(async () => {
			const sources = await loadBodySources(bodyId, this.choice.type);
			if (this.disposed) return null;
			if (!sources.surface) {
				const error = noMapError(bodyId);
				this.emit('error', error);
				throw error;
			}
			if (bodyId !== this.bodyId) this.release();
			return { shown: this.show(bodyId, sources) };
		});
	}

	private changeFailed(cause: unknown): void {
		this.emit('error', new Error('spacemap: could not change map', { cause }));
	}

	/** Draw the map of `made`, or else of the choice at its turn. Only `made`
	 *  makes a failed surface picture a rejection. */
	private followChoice(made?: MapChoice): Promise<void> {
		return this.inTurn(async () => {
			const { bodyId } = this;
			const sources = await loadBodySources(bodyId, (made ?? this.choice).type);
			if (this.disposed) return null;
			if (!sources.surface) throw noMapError(bodyId);
			let shown: Promise<void>;
			if (sources.surface.id === this.sources.surface?.id) {
				this.missing.delete(this.surfaceUrl());
				shown = this.loadVisible();
			} else {
				this.release();
				shown = this.show(bodyId, sources);
			}
			return { shown: made ? this.surfaceDrawn(shown) : shown };
		});
	}

	/** Wait for `shown`, and reject if the surface picture failed. A map that has
	 *  since given way to another one cannot fail. */
	private async surfaceDrawn(shown: Promise<void>): Promise<void> {
		const { generation } = this;
		await shown;
		const failure = this.missing.get(this.surfaceUrl());
		if (failure && generation === this.generation) throw failure;
	}

	private surfaceUrl(): string {
		const surface = this.layerList.filter(isRaster).find((layer) => layer.id === 'surface');
		return surface ? surface.url(this.jd, this.tier(surface)) : '';
	}

	/** Run `pick` after the picks before it, and wait for its pictures. The next
	 *  pick waits for this one, and not for its pictures. */
	private async inTurn(pick: () => Promise<{ shown: Promise<void> } | null>): Promise<void> {
		const taken = this.following.then(pick);
		this.following = taken.then(
			() => {},
			() => {}
		);
		await (
			await taken
		)?.shown;
	}

	private async show(bodyId: string, sources: BodySources): Promise<void> {
		this.bodyId = bodyId;
		this.sources = sources;
		this.bodyRadiusKm = sources.radiusKm ?? null;
		this.overlay.setBodyRadiusKm(this.bodyRadiusKm);
		this.buildLayers();
		await this.loadVisible();
		if (this.disposed) return;
		this.render();
	}

	/** Let go of the pictures and the layers on screen, before others come. The
	 *  generation moves with them, so a fetch still in flight for them drops what
	 *  it decodes instead of holding it for nothing. */
	private release(): void {
		this.generation++;
		this.dropTextures();
		this.dropTiles();
		this.missing.clear();
		this.pending.clear();
		for (const layer of this.layerList) {
			if (!isRaster(layer) && !this.customLayers.includes(layer)) layer.dispose?.();
		}
	}

	private buildLayers(): void {
		const { messages } = host();
		const layers: Layer[] = [];
		this.dropTiles();
		for (const spec of RASTER_LAYERS) {
			const bundle = this.sources[spec.kind];
			if (!bundle) continue;
			const layer: RasterLayer = {
				kind: 'raster',
				id: spec.kind,
				label: spec.label(messages),
				visible: spec.visible,
				opacity: spec.opacity,
				blend: spec.blend,
				credit: creditOf(bundle),
				tiers: bundle.tiers,
				url: (jd, tier) => bundleUrl(bundle, tier, jd),
				cover: (jd) => stackedAt(bundle, jd),
				relief: bundle.relief,
				ground: spec.kind === 'surface' && !bundle.relief ? this.sources.color : undefined,
				surfaceMap: surfaceMapInfo(bundle)
			};
			layers.push(layer);
			if (!bundle.tiles) continue;
			const tiles = new LayerTiles(
				bundle.tiles,
				() => {
					// The whole-body pictures now need a larger tier, and the credit of
					// the tiles goes.
					if (tiles.dead) {
						void this.loadVisible();
						this.emit('layerschange', this.layers);
					}
					this.noteSites();
					this.render();
				},
				() => this.moves(),
				bundle.relief && tileColours(bundle.relief, bundle.tiles)
			);
			this.tiles.set(layer, tiles);
		}
		layers.push(graticuleLayer(messages.layer_graticule()));
		layers.push(nomenclatureLayer(this.bodyId, messages.layer_nomenclature()));
		layers.push(...this.customLayers);

		for (const layer of layers) {
			const wanted = this.chosenVisibility.get(layer.id);
			if (wanted !== undefined) layer.visible = wanted;
		}
		this.layerList = layers;
		this.emit('layerschange', this.layers);
	}

	// -- layers ---------------------------------------------------------------

	/** Every layer of the body on screen, in drawing order, with the label and
	 *  the credit each carries. */
	get layers(): LayerInfo[] {
		return this.layerList.map(layerInfo);
	}

	/** The layer ids alone, so a switcher can be built the same way on either
	 *  map. Which ids there are depends on the body: not every one has clouds
	 *  or a night side. */
	getLayers(): string[] {
		return this.layerList.map((layer) => layer.id);
	}

	isLayerVisible(id: string): boolean {
		return this.layerList.find((layer) => layer.id === id)?.visible ?? false;
	}

	/** Credits for everything currently drawn — what the embed has to show. */
	get credits(): LayerCredit[] {
		const seen = new Set<string>();
		const out: LayerCredit[] = [];
		const add = (credit: LayerCredit): void => {
			for (const work of creditWorks(credit)) {
				const { organisation, source, attribution } = work;
				if (seen.has(workKey(work))) continue;
				seen.add(workKey(work));
				out.push({ organisation, source, attribution });
			}
		};
		for (const layer of this.layerList) {
			if (!layer.visible || !layer.credit) continue;
			add(layer.credit);
			const tiles = this.tilesOf(layer);
			if (!tiles) continue;
			const map = { ...layer.credit, tiles: tiles.block };
			const pyramid = tileCredit(map);
			if (pyramid) add(pyramid);
			for (const patch of tiles.patches()) add(patch);
		}
		return out;
	}

	setLayerVisible(id: string, visible: boolean): void {
		this.chosenVisibility.set(id, visible);
		const layer = this.layerList.find((l) => l.id === id);
		if (!layer || layer.visible === visible) return;
		layer.visible = visible;
		this.emit('layerschange', this.layers);
		void this.loadVisible();
		this.render();
	}

	setLayerOpacity(id: string, opacity: number): void {
		const layer = this.layerList.find((l) => l.id === id);
		if (!layer || !isRaster(layer)) return;
		layer.opacity = Math.min(1, Math.max(0, opacity));
		this.render();
	}

	/** A picture of the host's own, wrapped round the body the same way the
	 *  export's are: longitude across, latitude down, −180° at the left edge. */
	addRasterLayer(spec: {
		id: string;
		label?: string;
		url: string;
		opacity?: number;
		blend?: 'normal' | 'add';
		visible?: boolean;
		credit?: LayerCredit;
	}): void {
		const layer: Layer = {
			kind: 'raster',
			id: spec.id,
			label: spec.label ?? spec.id,
			visible: spec.visible ?? true,
			opacity: spec.opacity ?? 1,
			blend: spec.blend ?? 'normal',
			credit: spec.credit,
			tiers: ['low'],
			url: () => spec.url
		};
		this.customLayers.push(layer);
		this.layerList.push(layer);
		this.emit('layerschange', this.layers);
		void this.loadVisible();
	}

	/** A layer the host draws itself, given the view to draw for. Where a
	 *  vector terrain map or a coverage grid goes. */
	addVectorLayer(spec: {
		id: string;
		label?: string;
		visible?: boolean;
		credit?: LayerCredit;
		render: VectorLayer['render'];
		prepare?: VectorLayer['prepare'];
	}): void {
		const layer: Layer = {
			kind: 'vector',
			id: spec.id,
			label: spec.label ?? spec.id,
			visible: spec.visible ?? true,
			credit: spec.credit,
			render: spec.render,
			prepare: spec.prepare
		};
		this.customLayers.push(layer);
		this.layerList.push(layer);
		this.emit('layerschange', this.layers);
		void this.loadVisible();
	}

	// -- view -----------------------------------------------------------------

	get projectionName(): ProjectionId {
		return this.projectionId;
	}

	static get projections(): readonly ProjectionId[] {
		return PROJECTION_IDS;
	}

	setProjection(id: ProjectionId, options: ProjectionOptions = {}): void {
		this.limitsArmed = false;
		this.projectionId = id;
		this.projectionOptions = { ...this.projectionOptions, ...options };
		this.projection = createProjection(id, this.projectionOptions);
		// The centre is in plane units, which the new projection measures
		// differently; the safe reading of "same view" is the whole world.
		this.view = { ...this.view, centerX: 0, centerY: 0 };
		this.render();
		this.emit('viewchange', this.viewState);
	}

	/** Where the map is, as a place rather than as plane coordinates — the
	 *  middle of the frame. A globe is turned to face it and a rectangle is slid
	 *  to it, so what {@link setView} is given is what this reads back. */
	get viewState(): FlatViewState {
		const viewport = this.viewport();
		const middle = viewport.unproject(viewport.width / 2, viewport.height / 2);
		return {
			projection: this.projectionId,
			zoom: this.view.zoom,
			centerLon: middle?.[0] ?? this.projectionOptions.centerLon ?? 0,
			centerLat: middle?.[1] ?? this.projectionOptions.centerLat ?? 0
		};
	}

	setView(view: Partial<FlatViewState>): void {
		if (view.projection && view.projection !== this.projectionId) {
			this.setProjection(view.projection);
		}
		this.limitsArmed = false;
		if (view.zoom !== undefined) this.view = { ...this.view, zoom: view.zoom };
		if (view.centerLon !== undefined || view.centerLat !== undefined) {
			const current = this.viewState;
			const lon = view.centerLon ?? current.centerLon;
			const lat = view.centerLat ?? current.centerLat;
			if (this.projection.azimuthal) {
				// A globe has no middle to slide to: it is turned instead, which is
				// the same thing said in the projection's own terms.
				this.projectionOptions = { ...this.projectionOptions, centerLon: lon, centerLat: lat };
				this.projection = createProjection(this.projectionId, this.projectionOptions);
			} else {
				const plane = this.projection.forward(lon, lat);
				if (plane) this.view = { ...this.view, centerX: plane[0], centerY: plane[1] };
			}
		}
		void this.loadVisible();
		this.render();
		this.emit('viewchange', this.viewState);
	}

	/**
	 * Replace the reader's limits, whole. What the new set leaves out is
	 * unrestricted again, except `maxZoom`, which goes back to the map's own:
	 * 16, or more where the surface has tiles.
	 *
	 * Limits gate reader input only: {@link setView} lands where it was told,
	 * and the reader's next gesture brings the view back inside.
	 */
	setLimits(limits: FlatMapLimits): this {
		this.limits = { maxZoom: DEFAULT_MAX_ZOOM, ...limits };
		this.ownMaxZoom = limits.maxZoom === undefined;
		this.render();
		return this;
	}

	/** The limits as they stand. Where the host gave no `maxZoom`, it is the
	 *  map's own for the place in the middle of the frame. */
	getLimits(): FlatMapLimits {
		return this.ownMaxZoom
			? { ...this.limits, maxZoom: this.pictureMaxZoom() }
			: { ...this.limits };
	}

	/** The moment the map is of. Moves the clouds and, on Earth, the season. */
	setTime(jd: number): void {
		this.jd = jd;
		void this.loadVisible();
		this.render();
	}

	async setBody(bodyId: string): Promise<void> {
		if (bodyId === this.bodyId) return;
		this.limitsArmed = false;
		await this.adopt(bodyId);
	}

	/**
	 * Draw the surface map of `type`, one of {@link fetchSurfaceMapTypes}, or the
	 * map with that id. `null` is the default map. Resolves once it is drawn, or
	 * once a later choice replaces it. Rejects when the data or the picture does
	 * not load, and the map goes back to the choice before. `null` also rejects
	 * where this page may not draw the default map, as for Uranus without
	 * `includeNonCommercial`.
	 *
	 * The choice stays for the bodies that come after. A body with no map of the
	 * type draws its default map: {@link surfaceMap} then says `null`. Clouds and
	 * night lights are layers of the default map alone.
	 */
	async setSurfaceMap(type: string | null): Promise<void> {
		const made: MapChoice = { type, before: this.choice };
		this.choice = made;
		try {
			await this.followChoice(made);
			made.before = undefined;
		} catch (cause) {
			made.failed = true;
			if (this.choice === made) {
				// A choice before this one can have failed since.
				while (this.choice.failed && this.choice.before) this.choice = this.choice.before;
				await this.followChoice().catch(() => {});
			}
			throw cause;
		}
	}

	/** The type of the surface map on screen, or its id where it has none. `null`
	 *  for the default map of the body. */
	get surfaceMap(): string | null {
		const { surface } = this.sources;
		return surface?.chosen ? (surface.map_type ?? surface.id) : null;
	}

	/** Screen pixel for the visible copy of a place. */
	project(lon: number, lat: number): [number, number] | null {
		const viewport = this.viewport();
		const screen = viewport.project(lon, lat);
		return screen ? [screen[0] + viewport.shiftInFrame(screen[0]), screen[1]] : null;
	}

	/** The place under a pixel of the map's box, or null off the world. */
	unproject(px: number, py: number): LonLat | null {
		const found = this.viewport().unproject(px, py);
		return found ? { lon: found[0], lat: found[1] } : null;
	}

	// -- drawing --------------------------------------------------------------

	addPolyline(options: PolylineOptions): FlatShape {
		const shape = this.overlay.addPolyline(options);
		this.render();
		return shape;
	}

	addPolygon(options: PolygonOptions): FlatShape {
		const shape = this.overlay.addPolygon(options);
		this.render();
		return shape;
	}

	addBox(options: BoxOptions): FlatShape {
		const shape = this.overlay.addBox(options);
		this.render();
		return shape;
	}

	addCircle(options: CircleOptions): FlatShape {
		const shape = this.overlay.addCircle(options);
		this.render();
		return shape;
	}

	addMarker(options: MarkerOptions): FlatMarker {
		const marker = this.overlay.addMarker(options);
		this.render();
		return marker;
	}

	/** Remove every drawing the host has added, leaving the layers alone. */
	clearDrawings(): void {
		this.overlay.clear();
		this.render();
	}

	// -- events ---------------------------------------------------------------

	/** Listen for `event`. The returned function stops listening, which is the
	 *  same thing {@link off} does. */
	on<K extends keyof FlatMapEvents>(event: K, listener: FlatMapEvents[K]): () => void {
		let set = this.listeners.get(event);
		if (!set) {
			set = new Set();
			this.listeners.set(event, set);
		}
		set.add(listener as (...args: never[]) => void);
		return () => set.delete(listener as (...args: never[]) => void);
	}

	/** Listen for the next `event` only. */
	once<K extends keyof FlatMapEvents>(event: K, listener: FlatMapEvents[K]): () => void {
		const wrapped = ((...args: Parameters<FlatMapEvents[K]>) => {
			off();
			(listener as (...a: Parameters<FlatMapEvents[K]>) => void)(...args);
		}) as FlatMapEvents[K];
		onceTarget.set(wrapped, listener);
		const off = this.on(event, wrapped);
		return off;
	}

	off<K extends keyof FlatMapEvents>(event: K, listener: FlatMapEvents[K]): void {
		const set = this.listeners.get(event);
		if (!set) return;
		set.delete(listener as (...args: never[]) => void);
		// A `once` listener is held as its wrapper, which the host never sees.
		for (const held of set) if (onceTarget.get(held) === listener) set.delete(held);
	}

	private emit<K extends keyof FlatMapEvents>(
		event: K,
		...args: Parameters<FlatMapEvents[K]>
	): void {
		const set = this.listeners.get(event);
		if (!set) return;
		for (const listener of [...set]) (listener as (...a: unknown[]) => void)(...args);
	}

	// -- pictures -------------------------------------------------------------

	private tier(layer: RasterLayer): string {
		let wanted = TIER_BY_ZOOM.find(([zoom]) => this.view.zoom >= zoom)?.[1] ?? 'low';
		if (this.tilesOf(layer)) wanted = lowerTier(wanted, TILED_BASE_TIER);
		return bestTier(layer.tiers, lowerTier(wanted, tierForWidth(this.usableSourceWidth())));
	}

	/**
	 * How many pixels across the world this view can show.
	 *
	 * An equirectangular map draws the picture at the width of the world. Every
	 * other projection samples a readable copy, which has a maximum width. A
	 * finer tier than this shows nothing more. It only costs a larger decode,
	 * which is hundreds of megabytes for a 16k picture.
	 */
	private usableSourceWidth(): number {
		return this.projectionId === 'equirectangular'
			? this.deviceWidth() * this.view.zoom
			: this.workingWidth();
	}

	/** The width of a settled frame, in device pixels. A gesture makes the
	 *  canvas coarse, but the picture copy stays at this width. */
	private deviceWidth(): number {
		return this.sharpWidth || Math.max(1, this.root.clientWidth);
	}

	/** The width of the readable copy. It holds about two times the detail the
	 *  view shows. The power of two lets a zoom gesture reuse one copy. */
	private workingWidth(): number {
		const wanted = this.deviceWidth() * 2 * this.view.zoom;
		return Math.min(MAX_WORKING_WIDTH, 2 ** Math.ceil(Math.log2(Math.max(256, wanted))));
	}

	/** The width a picture is decoded at. The resampler reads no more than its
	 *  working width, and no tier holds more than its own. An equirectangular
	 *  map draws the picture whole. */
	private decodeWidth(tier: string): number | null {
		if (this.projectionId === 'equirectangular') return null;
		return Math.min(this.workingWidth(), TIER_WIDTH[tier] ?? MAX_WORKING_WIDTH);
	}

	/** The pictures the view needs, each with the tier it is taken from. */
	private picturesInUse(): ({ url: string; tier: string } & DecodeOptions)[] {
		return this.layerList
			.filter((l): l is RasterLayer => isRaster(l) && l.visible)
			.map((layer) => {
				const tier = this.tier(layer);
				const cover = !!layer.cover?.(this.jd);
				return { url: layer.url(this.jd, tier), tier, cover, relief: layer.relief };
			});
	}

	/** Fetch and decode whatever the current view needs but has not got. */
	private async loadVisible(): Promise<void> {
		const wanted = this.picturesInUse();
		const prepares = this.layerList
			.filter((l): l is VectorLayer => !isRaster(l) && l.visible && Boolean(l.prepare))
			.map((layer) =>
				layer.prepare!().then(
					() => this.render(),
					() => {
						/* a layer that will not load simply does not draw */
					}
				)
			);
		const fetches = wanted
			.filter(
				({ url, tier, cover }) =>
					this.bitmaps.get(url)?.key !== textureKey(url, this.decodeWidth(tier), cover)
			)
			.filter(({ url }) => !this.missing.has(url))
			.map((picture) => {
				const loading = this.pending.get(picture.url) ?? this.loadPicture(picture);
				this.pending.set(picture.url, loading);
				return loading;
			});
		await Promise.all([...prepares, ...fetches]);
		// Read again, because the view can move while the pictures load.
		this.dropUnused(new Set(this.picturesInUse().map(({ url }) => url)));
	}

	private async loadPicture({
		url,
		tier,
		cover,
		relief
	}: { url: string; tier: string } & DecodeOptions): Promise<void> {
		const { generation } = this;
		try {
			const held = await acquireBitmap(url, this.decodeWidth(tier), { cover, relief });
			if (!held) return;
			if (this.disposed || generation !== this.generation) {
				releaseBitmap(held.key);
				return;
			}
			this.hold(this.bitmaps, url, held, releaseBitmap);
			this.render();
		} catch (cause) {
			if (generation !== this.generation) return;
			const error = new Error(`spacemap: could not load ${url}`, { cause });
			this.missing.set(url, error);
			this.emit('error', error);
		} finally {
			// Since then the same URL can be on its way again.
			if (generation === this.generation) this.pending.delete(url);
		}
	}

	/** Release the pictures of a tier the view has left behind. */
	private dropUnused(wanted: Set<string>): void {
		for (const [url, held] of this.bitmaps) {
			if (wanted.has(url)) continue;
			releaseBitmap(held.key);
			this.bitmaps.delete(url);
		}
		for (const [url, held] of this.rasters) {
			if (wanted.has(url)) continue;
			releaseRaster(held.key);
			this.rasters.delete(url);
		}
	}

	/** Hold a picture for a URL and release the one held before. A map draws
	 *  one size of a picture at a time. */
	private hold<T extends { key: string }>(
		held: Map<string, T>,
		url: string,
		next: T,
		release: (key: string) => void
	): void {
		const previous = held.get(url);
		if (previous?.key === next.key) return;
		if (previous) release(previous.key);
		held.set(url, next);
	}

	/** The readable copy the resampler samples, from the shared store. */
	private rasterFor(url: string, workingWidth: number): RasterImage | null {
		const held = this.rasters.get(url);
		if (held?.key === textureKey(url, workingWidth)) return held.raster;
		const bitmap = this.bitmaps.get(url)?.bitmap;
		if (!bitmap) return null;
		const made = acquireRaster(url, workingWidth, bitmap);
		if (!made) return null;
		this.hold(this.rasters, url, made, releaseRaster);
		return made.raster;
	}

	/** Release every claim this map holds on the shared pictures. */
	private dropTextures(): void {
		for (const held of this.bitmaps.values()) releaseBitmap(held.key);
		for (const held of this.rasters.values()) releaseRaster(held.key);
		this.bitmaps.clear();
		this.rasters.clear();
	}

	// -- tiles ----------------------------------------------------------------

	/** The tiles of a layer, where this host draws them and the pyramid holds
	 *  more than the picture under it. */
	private tilesOf(layer: Layer): LayerTiles | undefined {
		const tiles = this.tiles.get(layer);
		if (!tiles || !isRaster(layer) || tiles.dead || tilesBase() === '') return undefined;
		if (!textureAllowed(tiles.block.distribution)) return undefined;
		const finest = Math.max(
			tiles.block.max_level,
			...(tiles.block.patches ?? []).map((patch) => patch.max_level)
		);
		return finest >= this.firstTileLevel(layer, tiles) ? tiles : undefined;
	}

	/** The first level that holds more than the picture under the tiles. An
	 *  equirectangular map draws that picture whole, and the others sample a
	 *  copy of a limited width. */
	private firstTileLevel(layer: RasterLayer, tiles: LayerTiles): number {
		const whole = TIER_WIDTH[bestTier(layer.tiers, TILED_BASE_TIER)] ?? MAX_WORKING_WIDTH;
		const width =
			this.projectionId === 'equirectangular' ? whole : Math.min(whole, MAX_WORKING_WIDTH);
		return Math.floor(Math.log2(width / (2 * tiles.block.tile_size))) + 1;
	}

	/** What the tile plan reads of a frame. `density` is the number of drawn
	 *  pixels for each pixel of `viewport`. Undefined when the middle of the
	 *  frame is off the world. */
	private frameSample(viewport: Viewport, density: number): FrameSample | undefined {
		const { width, height, projection } = viewport;
		const at = (px: number, py: number) => viewport.unproject(px, py);
		const middle = at(width / 2, height / 2);
		const beside = at(width / 2 + 1, height / 2);
		const below = at(width / 2, height / 2 + 1);
		if (!middle || !beside || !below) return undefined;
		const from = { lon: middle[0], lat: middle[1] };
		const step = Math.min(
			angularDistance(from, { lon: beside[0], lat: beside[1] }),
			angularDistance(from, { lon: below[0], lat: below[1] })
		);
		const shows = (lat: number): boolean => {
			const pole = projection.azimuthal ? viewport.project(0, lat) : null;
			return !!pole && pole[0] >= 0 && pole[0] <= width && pole[1] >= 0 && pole[1] <= height;
		};
		return {
			place: (fx, fy) => at(fx * width, fy * height),
			step: (step * Math.PI) / 180 / density,
			north: shows(90),
			south: shows(-90)
		};
	}

	/** Ask for the tile windows of the frame, layer by layer. */
	private planTiles(viewport: Viewport, density: number): void {
		const kind = this.projectionId === 'equirectangular' ? 'canvas' : 'pixels';
		let frame: FrameSample | undefined;
		for (const [layer, tiles] of this.tiles) {
			const drawn = isRaster(layer) && layer.visible && layer.opacity > 0 && this.tilesOf(layer);
			frame ??= drawn ? this.frameSample(viewport, density) : undefined;
			const first = drawn && frame ? this.firstTileLevel(layer, tiles) : 0;
			const specs = drawn && frame ? planWindows(tiles.block, frame, first, this.moves()) : [];
			tiles.plan(specs, kind, textureFrameForJd(this.jd, tiles.block.frames));
		}
		this.noteSites();
	}

	/** Tell the credit line when other sites come on screen. */
	private noteSites(): void {
		const sites = [...this.tiles.values()].flatMap((tiles) => tiles.patches());
		const last = this.sites;
		if (sites.length === last.length && sites.every((site) => last.includes(site))) return;
		this.sites = sites;
		this.emit('layerschange', this.layers);
	}

	/** Whether the reader can move the map. */
	private moves(): boolean {
		return this.dragPan.isEnabled() || this.scrollZoom.isEnabled();
	}

	private dropTiles(): void {
		for (const tiles of this.tiles.values()) tiles.clear();
		this.tiles.clear();
	}

	/**
	 * How far in the reader can go when the host gives no limit. Where tiles
	 * serve, it is the zoom that draws the finest tiles under the middle of the
	 * frame at `MAX_TILE_STRETCH`.
	 */
	private pictureMaxZoom(): number {
		let zoom = DEFAULT_MAX_ZOOM;
		const { clientWidth, clientHeight } = this.root;
		if (!clientWidth || !clientHeight) return zoom;
		const viewport = new Viewport(this.projection, clientWidth, clientHeight, this.view);
		const frame = this.frameSample(viewport, 1);
		const middle = frame?.place(0.5, 0.5);
		if (!frame || !middle) return zoom;
		for (const layer of this.layerList) {
			const tiles = layer.visible ? this.tilesOf(layer) : undefined;
			if (!tiles) continue;
			const level = finestLevelAt(tiles.block, middle[0], middle[1]);
			const finest = stepOfLevel(level, tiles.block.tile_size) / MAX_TILE_STRETCH;
			zoom = Math.max(zoom, (this.view.zoom * frame.step) / finest);
		}
		return zoom;
	}

	/** The limits that hold the view. Where tiles serve, the map's own zoom
	 *  limit changes from place to place. It then only stops the way in, and
	 *  does not pull back a view that is past it. */
	private heldLimits(): FlatMapLimits {
		if (!this.ownMaxZoom) return this.limits;
		const tiled = this.layerList.some((layer) => layer.visible && this.tilesOf(layer));
		return tiled ? { ...this.limits, maxZoom: undefined } : this.limits;
	}

	/**
	 * @internal The angle that one pixel of the finest tiles covers at a place,
	 * in degrees. Null where the surface draws no tiles.
	 */
	tileStepDeg(lon: number, lat: number): number | null {
		const surface = this.layerList.find((layer) => layer.id === 'surface');
		const tiles = surface && this.tilesOf(surface);
		if (!tiles) return null;
		const level = finestLevelAt(tiles.block, lon, lat);
		return (stepOfLevel(level, tiles.block.tile_size) * 180) / Math.PI;
	}

	// -- rendering ------------------------------------------------------------

	private viewport(width?: number, height?: number): Viewport {
		const w = width ?? this.root.clientWidth ?? 1;
		const h = height ?? this.root.clientHeight ?? 1;
		const limits = this.limitsArmed ? this.heldLimits() : {};
		this.view = clampView(this.view, this.projection, w, h, limits);
		return new Viewport(this.projection, Math.max(1, w), Math.max(1, h), this.view);
	}

	/** Draw on the next frame. Repeated calls in one frame draw once. */
	render(): void {
		if (this.disposed) return;
		cancelAnimationFrame(this.frame);
		this.frame = requestAnimationFrame(() => this.draw());
	}

	/** Draw coarsely now and sharply when the movement stops. */
	private renderMoving(): void {
		this.moving = true;
		clearTimeout(this.settleTimer);
		this.settleTimer = window.setTimeout(() => {
			this.moving = false;
			this.render();
		}, SETTLE_MS);
		this.render();
	}

	private draw(): void {
		const cssWidth = this.root.clientWidth;
		const cssHeight = this.root.clientHeight;
		if (!this.ctx || cssWidth === 0 || cssHeight === 0) return;

		// The canvas is capped: resampling costs a fixed amount per pixel, so a
		// large container on a dense screen would otherwise drop frames.
		const dpr = Math.min(window.devicePixelRatio || 1, 2);
		const budget = Math.sqrt(MAX_RASTER_PIXELS / (cssWidth * cssHeight * dpr * dpr));
		const sharp = dpr * Math.min(1, budget);
		const sharpWidth = Math.max(1, Math.round(cssWidth * sharp));
		if (sharpWidth !== this.sharpWidth) {
			// A box of a new size can need a different tier.
			this.sharpWidth = sharpWidth;
			void this.loadVisible();
		}
		const full = cssWidth * sharp * cssHeight * sharp;
		const ratio = sharp * (this.moving ? this.interactionScale(full) : 1);
		const width = Math.max(1, Math.round(cssWidth * ratio));
		const height = Math.max(1, Math.round(cssHeight * ratio));
		if (this.canvas.width !== width || this.canvas.height !== height) {
			this.canvas.width = width;
			this.canvas.height = height;
			this.buffer = null;
			this.lookup = null;
		}

		const cssViewport = this.viewport(cssWidth, cssHeight);
		const deviceViewport = new Viewport(this.projection, width, height, this.view);
		// A map in movement is drawn coarse, but its tiles are those of the sharp frame.
		const now = performance.now();
		if (!this.moving || now - this.plannedAt > MOVING_PLAN_MS) {
			this.plannedAt = now;
			this.planTiles(cssViewport, sharp);
		}
		this.clipToDisc(cssViewport);
		this.drawRaster(deviceViewport, width, height);
		this.drawVector(cssViewport);

		if (!this.announcedReady && this.bitmaps.size > 0) {
			this.announcedReady = true;
			this.emit('ready');
		}
	}

	/**
	 * What one pixel of the last few resampled frames cost, in milliseconds.
	 * Kept as a running mean so one slow frame — the browser busy elsewhere —
	 * does not decide the resolution on its own.
	 */
	private record(ms: number, pixels: number): void {
		if (pixels <= 0) return;
		const cost = ms / pixels;
		this.msPerPixel = this.msPerPixel === 0 ? cost : this.msPerPixel * 0.7 + cost * 0.3;
	}

	/**
	 * The fraction of full resolution a moving frame is drawn at, from what the
	 * projection has been measured to cost rather than from a list of which ones
	 * are slow. A projection that fits the budget is left alone.
	 *
	 * `full` is the pixel count the frame would have at full resolution, not the
	 * count the last frame happened to be drawn at — measuring against a canvas
	 * that is already coarse would let the scale chase its own tail.
	 */
	private interactionScale(full: number): number {
		if (this.msPerPixel <= 0 || full <= 0) return 1;
		const scale = Math.sqrt(MOVING_BUDGET_MS / this.msPerPixel / full);
		if (scale > WORTH_COARSENING) return 1;
		return Math.max(MIN_INTERACTION_SCALE, scale);
	}

	/** The rim of a globe is cut by the compositor rather than left to the
	 *  raster, whose staircase would show whenever it is drawn coarsely. */
	private clipToDisc(viewport: Viewport): void {
		const { projection } = viewport;
		if (!projection.azimuthal) {
			this.canvas.style.clipPath = '';
			return;
		}
		const [cx, cy] = viewport.toScreen(0, 0);
		const radius = projection.extent.maxX * viewport.scale;
		this.canvas.style.clipPath = `circle(${radius}px at ${cx}px ${cy}px)`;
	}

	/** The hue that the first picture of `layer` calls for. Its other tiers and
	 *  its tiles take the same one. */
	private gainOf(layer: RasterLayer): Gain | undefined {
		if (!layer.ground) return undefined;
		if (!this.gains.has(layer)) {
			const picture = this.bitmaps.get(layer.url(this.jd, this.tier(layer)))?.bitmap;
			if (!picture) return undefined;
			this.gains.set(layer, mapGain(picture, layer.ground));
		}
		return this.gains.get(layer);
	}

	private drawRaster(viewport: Viewport, width: number, height: number): void {
		const ctx = this.ctx!;
		ctx.clearRect(0, 0, width, height);
		const layers = this.layerList.filter((l): l is RasterLayer => isRaster(l) && l.visible);
		if (layers.length === 0) return;

		if (this.projectionId === 'equirectangular') {
			// The texture is already in this space, so the browser's own scaler
			// does the whole job — sharper than resampling, and much faster.
			const drawable = layers
				.map((layer) => ({
					image: this.bitmaps.get(layer.url(this.jd, this.tier(layer)))?.bitmap,
					opacity: layer.opacity,
					blend: layer.blend,
					gain: this.gainOf(layer),
					detail: this.tilesOf(layer)?.canvases()
				}))
				.filter((l): l is typeof l & { image: ImageBitmap } => Boolean(l.image));
			if (drawable.length) drawEquirect(ctx, viewport, drawable);
			return;
		}

		const workingWidth = this.workingWidth();

		// The pictures are read back first and left out of the timing below. A
		// readback is a texture's own one-off cost, tens of milliseconds of it,
		// and nothing to do with how many pixels this frame covers.
		const stack = layers
			.map((layer) => ({
				image: this.rasterFor(layer.url(this.jd, this.tier(layer)), workingWidth),
				opacity: layer.opacity,
				blend: layer.blend,
				gain: this.gainOf(layer),
				detail: this.tilesOf(layer)?.rasters()
			}))
			.filter((l): l is typeof l & { image: RasterImage } => Boolean(l.image));
		if (stack.length === 0) return;

		if (!this.buffer || this.buffer.width !== width || this.buffer.height !== height) {
			this.buffer = ctx.createImageData(width, height);
		}
		const key = `${this.projectionId}|${JSON.stringify(this.projectionOptions)}|${
			this.view.zoom
		}|${this.view.centerX}|${this.view.centerY}|${width}x${height}`;
		const resampling = !this.lookup || this.lookupKey !== key;
		const started = performance.now();
		if (resampling) {
			this.lookup = new InverseLookup(viewport, width, height);
			this.lookupKey = key;
		}
		compositeLayers(this.lookup!, stack, this.buffer);
		ctx.putImageData(this.buffer, 0, 0);
		// Only a frame that resampled is worth timing: it is the shape every
		// frame of a gesture has, and the one the budget is set against. A frame
		// that reused the lookup did a fraction of the work and would talk the
		// resolution back up.
		if (resampling) this.record(performance.now() - started, width * height);
	}

	private drawVector(viewport: Viewport): void {
		this.svg.setAttribute('viewBox', `0 0 ${viewport.width} ${viewport.height}`);
		this.layerGroup.replaceChildren();
		for (const layer of this.layerList) {
			if (isRaster(layer) || !layer.visible) continue;
			const group = document.createElementNS(SVG_NS, 'g');
			group.setAttribute('data-layer', layer.id);
			layer.render(viewport, group);
			this.layerGroup.append(group);
		}
		this.overlay.redraw(viewport);
	}

	// -- interaction ----------------------------------------------------------

	/** One finger drags the page, so the browser needs it back. */
	private applyCooperative(enabled: boolean): void {
		this.root.classList.toggle('sm-flat--cooperative', enabled);
		this.cooperative?.setEnabled(enabled);
	}

	private attachInteraction(): void {
		let dragging = false;
		let lastX = 0;
		let lastY = 0;
		let moved = false;
		/** The gesture is the page's: a tap on it still reports a click, but the
		 *  map does not move under it. */
		let blocked = false;
		/** Where each finger is, so a pinch can measure the gap between two. */
		const touches = new Map<number, { x: number; y: number }>();
		/** The one pointer the drag follows: with two fingers down, reading both
		 *  would jump the map by the gap between them on every move. */
		let pointer = -1;
		/** The gap between two fingers as it was last read, or 0 when fewer than
		 *  two are down. */
		let span = 0;
		/** The point between two fingers as it was last read, so the pair drags
		 *  the map by however far it travels. */
		let centre: { gap: number; x: number; y: number } | null = null;

		/** The gap between the first two fingers, and the point between them. */
		const pinch = (): { gap: number; x: number; y: number } | null => {
			const [a, b] = [...touches.values()];
			if (!b) return null;
			const box = this.root.getBoundingClientRect();
			return {
				gap: Math.hypot(a.x - b.x, a.y - b.y),
				x: (a.x + b.x) / 2 - box.left,
				y: (a.y + b.y) / 2 - box.top
			};
		};

		const localPoint = (event: PointerEvent | WheelEvent): [number, number] => {
			const box = this.root.getBoundingClientRect();
			return [event.clientX - box.left, event.clientY - box.top];
		};

		this.root.addEventListener('pointerdown', (event) => {
			if (event.pointerType === 'touch')
				touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
			centre = pinch();
			span = centre?.gap ?? 0;
			if (event.button !== 0) return;
			pointer = event.pointerId;
			dragging = true;
			moved = false;
			// The hint waits for the drag itself, so a tap does not raise it.
			blocked = event.pointerType === 'touch' && this.cooperative!.isEnabled() && touches.size < 2;
			this.root.setPointerCapture(event.pointerId);
			lastX = event.clientX;
			lastY = event.clientY;
			if (!blocked && this.dragPan.isEnabled()) this.root.classList.add('sm-flat--dragging');
		});

		this.root.addEventListener('pointermove', (event) => {
			const [px, py] = localPoint(event);
			if (touches.has(event.pointerId))
				touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
			// Two fingers are one gesture: the point between them drags the map and
			// the gap between them zooms it. Neither finger drags on its own, which
			// would slide the map by however unevenly the hand opened.
			const spread = pinch();
			if (spread) {
				moved = true;
				if (centre && this.dragPan.isEnabled()) this.drag(spread.x - centre.x, spread.y - centre.y);
				if (span > 0 && this.scrollZoom.isEnabled())
					this.zoomBy(spread.gap / span, spread.x, spread.y);
				span = spread.gap;
				centre = spread;
				return;
			}
			if (!dragging) {
				this.emit('pointermove', this.unproject(px, py), event);
				return;
			}
			if (event.pointerId !== pointer) return;
			const dx = event.clientX - lastX;
			const dy = event.clientY - lastY;
			lastX = event.clientX;
			lastY = event.clientY;
			if (Math.abs(dx) > 1 || Math.abs(dy) > 1) moved = true;
			if (blocked) {
				if (moved) this.cooperative!.allowsTouchDrag(touches.size);
				return;
			}
			if (this.dragPan.isEnabled()) this.drag(dx, dy);
		});

		const end = (event: PointerEvent) => {
			touches.delete(event.pointerId);
			span = 0;
			centre = null;
			// A pinch that loses a finger becomes a drag by the one left, which
			// picks up where that finger is rather than where the other one was.
			const [rest] = [...touches.entries()];
			if (rest && dragging) {
				pointer = rest[0];
				lastX = rest[1].x;
				lastY = rest[1].y;
				// One finger is the page's again, whatever gesture it is left over
				// from; the pinch cleared the block and it has to come back.
				blocked = this.cooperative!.isEnabled() && touches.size < 2;
				return;
			}
			if (!dragging || event.pointerId !== pointer) return;
			dragging = false;
			this.root.releasePointerCapture?.(event.pointerId);
			this.root.classList.remove('sm-flat--dragging');
			if (!moved) {
				const [px, py] = localPoint(event);
				this.emit('click', this.unproject(px, py), event);
			}
		};
		this.root.addEventListener('pointerup', end);
		this.root.addEventListener('pointercancel', end);

		this.root.addEventListener(
			'wheel',
			(event) => {
				if (!this.scrollZoom.isEnabled()) return;
				// Not cancelled when the page is to keep it, or the page cannot scroll.
				if (!this.cooperative!.allowsWheel(event)) return;
				event.preventDefault();
				const [px, py] = localPoint(event);
				this.zoomBy(Math.exp(-event.deltaY / 400), px, py);
			},
			{ passive: false }
		);
	}

	/**
	 * A drag turns a globe and slides a rectangle. Both keep the place under
	 * the pointer roughly under it, which is what makes the gesture feel like
	 * moving the map rather than moving a camera.
	 */
	private drag(dx: number, dy: number): void {
		this.limitsArmed = true;
		const viewport = this.viewport();
		if (this.projection.azimuthal) {
			const perRadian = viewport.scale;
			const degrees = (v: number) => (v / perRadian) * (180 / Math.PI);
			// A globe is turned rather than slid, so its centre lives in the
			// projection and the band has to be applied to it here.
			const [centerLon, centerLat] = clampToBand(
				(this.projectionOptions.centerLon ?? 0) - degrees(dx),
				Math.max(-90, Math.min(90, (this.projectionOptions.centerLat ?? 0) + degrees(dy))),
				this.limits
			);
			this.projectionOptions = { ...this.projectionOptions, centerLon, centerLat };
			this.projection = createProjection(this.projectionId, this.projectionOptions);
		} else {
			this.view = {
				...this.view,
				centerX: this.view.centerX - dx / viewport.scale,
				centerY: this.view.centerY + dy / viewport.scale
			};
		}
		this.renderMoving();
		this.emit('viewchange', this.viewState);
	}

	/** Zoom about a point, so what is under the pointer stays under it. */
	private zoomBy(factor: number, px: number, py: number): void {
		this.limitsArmed = true;
		const before = this.viewport();
		const anchor = before.fromScreen(px, py);
		// The map's own limit stops the way in only. A view past it can still go out.
		const furthest = this.ownMaxZoom
			? Math.max(this.pictureMaxZoom(), this.view.zoom)
			: (this.limits.maxZoom ?? Number.POSITIVE_INFINITY);
		const zoom = Math.min(furthest, Math.max(1, this.limits.minZoom ?? 1, this.view.zoom * factor));
		if (zoom === this.view.zoom) return;
		this.view = { ...this.view, zoom };
		const after = this.viewport();
		if (!this.projection.azimuthal) {
			const moved = after.fromScreen(px, py);
			this.view = {
				...this.view,
				centerX: this.view.centerX + anchor[0] - moved[0],
				centerY: this.view.centerY + anchor[1] - moved[1]
			};
		}
		void this.loadVisible();
		this.renderMoving();
		this.emit('viewchange', this.viewState);
	}
}
