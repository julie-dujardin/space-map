/**
 * The map for pages outside spacemap.co, as one script.
 *
 * There are five of them. {@link createMap} puts the Solar System in a
 * container — bodies and spacecraft in three dimensions, over time.
 * {@link createFlatMap} puts one body's surface there instead, drawn flat in a
 * projection of the host's choosing, with layers it can switch and drawings of
 * its own on top. {@link createPanorama} stands the reader on that surface,
 * inside a rover's panorama, with arrows along its traverse.
 * {@link createSystemMap} is the diagram to pick a body from: the Solar
 * System, a planetary system or a zone of small bodies along a distance axis.
 * {@link createStarChart} draws one figure of a sky culture over the sky
 * behind it, with the names of its stars.
 * The classes, the host seam and the clock's date helpers are exported for
 * hosts that drive them directly.
 *
 * Distances are kilometres and angles are degrees throughout.
 */

import { configureHost, host, type CoreMessages, type HostOverrides } from '#lib/host.ts';
import type { Control } from '#lib/scene/controls.ts';
import { SpaceMap, type SpaceMapOptions, type MapEvents } from '#lib/scene/space-map.svelte.ts';
import { atmosphereBootSettled } from '#lib/scene/perf/atmosphere-calibration.ts';
import { defaultSceneSettings } from '#lib/scene/settings.svelte.ts';
import { dateToJD, jdToDate } from '#lib/time/jd.ts';
import { FlatMap, type FlatMapEvents, type FlatMapOptions } from '#lib/flatmap/flat-map.ts';
import {
	PanoramaView,
	type PanoramaViewEvents,
	type PanoramaViewOptions
} from '#lib/panorama/view.ts';
import {
	SystemMap,
	type SystemMapEvents,
	type SystemMapOptions
} from '#lib/systemmap/system-map.ts';
import {
	StarChart,
	type StarChartEvents,
	type StarChartOptions
} from '#lib/star-chart/star-chart.ts';
import { StarChartError } from '#lib/fetch/extrasolar/figures.ts';
import { AttributionControl } from './controls/attribution.svelte';
import { FlatAttributionControl } from './controls/flat-attribution';
import { PanoramaAttributionControl } from './controls/panorama-attribution';
import { StarChartAttributionControl } from './controls/star-chart-attribution';

/** What both maps take: where to put it, where its data comes from, and what
 *  language to read it in. */
interface CommonOptions {
	/** The element to build the map in, or a selector that finds one. */
	container: HTMLElement | string;
	/** Root of the data export; the production CDN when omitted. Page-wide,
	 *  like everything on the host: the last map created sets it, and data
	 *  already fetched keeps the origin it came from. */
	dataUrl?: string;
	/** Root of the image export. Its own origin in production, since the data
	 *  origin does not serve pictures; a mirror that serves both sets this to
	 *  the same place as `dataUrl`. */
	imagesUrl?: string;
	/** Root of the live tracking feed, for a mirror that writes its own. */
	liveUrl?: string;
	/** Root of the tile host, for a mirror that serves the surface tile
	 *  pyramids and the stars. The production CDN serves neither: without it
	 *  a body draws its whole-globe maps alone, and the map has no stars. */
	tilesUrl?: string;
	/** BCP-47 tag that picks localized names; English when omitted. */
	locale?: string;
	/** Replaces the English wording the map renders itself, one key at a time. */
	messages?: Partial<CoreMessages>;
	/** Draw the works whose licence forbids commercial reuse. Off by default:
	 *  only the page knows whether it is a commercial one. It covers the Uranus
	 *  map, the Huygens descent panorama of Titan, the models of a few craft
	 *  (Buran, Vostok, Lunokhod), the stars from Gaia, and the sky cultures and
	 *  star names of the star charts. Without it, Uranus has its fallback
	 *  colour, Huygens is a place with no panorama, the craft are markers, the
	 *  map has no Gaia stars, and no star chart draws. A page that asks for it
	 *  accepts the terms of each work. The credit line that names each author is
	 *  one of those terms. Some maps are for spacemap.co alone, and this does
	 *  not reach them. */
	includeNonCommercial?: boolean;
}

export interface MapOptions extends CommonOptions, SpaceMapOptions {
	/** Controls to hang on the map, each in the corner it asks for. The credit
	 *  line is always there and is not one of them. */
	controls?: Control<SpaceMap>[];
	/** Listeners attached before the first load, so the boot's `progress`,
	 *  `loading` and `error` events are observable while it runs. Later ones go
	 *  through {@link SpaceMap.on}. */
	events?: { [K in keyof MapEvents]?: MapEvents[K] };
}

export interface FlatMapCreateOptions extends CommonOptions, FlatMapOptions {
	controls?: Control<FlatMap>[];
	/** Listeners attached before the first load, so a slow or failed load is
	 *  observable while it runs. Later ones go through {@link FlatMap.on}. */
	events?: { [K in keyof FlatMapEvents]?: FlatMapEvents[K] };
}

export interface PanoramaCreateOptions extends CommonOptions, PanoramaViewOptions {
	/** Controls to hang on the view, each in the corner it asks for. The credit
	 *  line is always there and is not one of them. */
	controls?: Control<PanoramaView>[];
	/** Listeners attached before the first load, so a slow or failed load is
	 *  observable while it runs. Later ones go through {@link PanoramaView.on}. */
	events?: { [K in keyof PanoramaViewEvents]?: PanoramaViewEvents[K] };
}

export interface SystemMapCreateOptions extends CommonOptions, SystemMapOptions {
	/** Listeners attached before the first load, so a failed one is observable
	 *  while it runs. Later ones go through {@link SystemMap.on}. */
	events?: { [K in keyof SystemMapEvents]?: SystemMapEvents[K] };
}

/** Mount a map and resolve once it is worth looking at: the opening body
 *  placed, and the one-off quality benchmark done — that measures the GPU, so
 *  it must not run while the reader is already moving the camera. The small
 *  bodies go on streaming in behind the map this returns.
 *
 *  Rejects when WebGL is unavailable, or when the data fails before there is
 *  anything to look at; a failure past that point arrives as an `error` event. */
export async function createMap(options: MapOptions): Promise<SpaceMap> {
	const {
		container,
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial,
		controls,
		events,
		...rest
	} = options;
	const element = resolveContainer(container);
	applyHost({
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial
	});

	const map = new SpaceMap(rest);
	map.mount(element);
	if (map.webglError) {
		map.unmount();
		throw new Error('spacemap: WebGL is not available');
	}
	for (const [event, listener] of Object.entries(events ?? {})) {
		map.on(event as keyof MapEvents, listener as MapEvents[keyof MapEvents]);
	}
	map.attribution = new AttributionControl();
	map.addControl(map.attribution);
	for (const control of controls ?? []) map.addControl(control);
	await map.open();
	map.applyInitialView();
	await atmosphereBootSettled();
	return map;
}

/** Mount a flat map of one body's surface and resolve once its first picture
 *  is loaded. Rejects when the body has no map texture or the data does not
 *  load. */
export async function createFlatMap(options: FlatMapCreateOptions): Promise<FlatMap> {
	const {
		container,
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial,
		controls,
		events,
		...rest
	} = options;
	const element = resolveContainer(container);
	applyHost({
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial
	});

	const map = new FlatMap(rest);
	map.mount(element);
	for (const [event, listener] of Object.entries(events ?? {})) {
		map.on(event as keyof FlatMapEvents, listener as FlatMapEvents[keyof FlatMapEvents]);
	}
	map.attribution = new FlatAttributionControl();
	map.addControl(map.attribution);
	for (const control of controls ?? []) map.addControl(control);
	await map.load();
	return map;
}

/** Stand inside a panorama and resolve once the first one is on screen. The
 *  three-dimensional part is all there is: the picture, the arrows to the
 *  neighbours on the traverse, and the credit line. What a page shows around
 *  it — the panorama's date and place, a list to pick from, a map of the
 *  traverse — is its own to build from {@link PanoramaView.getPanoramas},
 *  {@link PanoramaView.getNeighbours} and the `load` and `viewchange` events.
 *
 *  Rejects when the body has no panoramas, or the one asked for is not among
 *  them; a failure past that point arrives as an `error` event. */
export async function createPanorama(options: PanoramaCreateOptions): Promise<PanoramaView> {
	const {
		container,
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial,
		controls,
		events,
		...rest
	} = options;
	const element = resolveContainer(container);
	applyHost({
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial
	});

	const view = new PanoramaView(rest);
	view.mount(element);
	for (const [event, listener] of Object.entries(events ?? {})) {
		view.on(
			event as keyof PanoramaViewEvents,
			listener as PanoramaViewEvents[keyof PanoramaViewEvents]
		);
	}
	view.attribution = new PanoramaAttributionControl();
	view.addControl(view.attribution);
	for (const control of controls ?? []) view.addControl(control);
	await view.load();
	return view;
}

/** Mount a system map and resolve once its first view is drawn. It is as wide
 *  as its container and three times as wide as it is tall. A click reports
 *  what was picked and goes nowhere: following it is {@link SystemMap.setView},
 *  which the page calls or does not.
 *
 *  Rejects when the data does not load, or the opening view is a `system`
 *  named for a body with no moons. */
export async function createSystemMap(options: SystemMapCreateOptions): Promise<SystemMap> {
	const {
		container,
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial,
		events,
		...rest
	} = options;
	const element = resolveContainer(container);
	applyHost({
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial
	});

	const map = new SystemMap(rest);
	map.mount(element);
	for (const [event, listener] of Object.entries(events ?? {})) {
		map.on(event as keyof SystemMapEvents, listener as SystemMapEvents[keyof SystemMapEvents]);
	}
	try {
		await map.load();
	} catch (error) {
		map.remove();
		throw error;
	}
	return map;
}

export interface StarChartCreateOptions extends CommonOptions, StarChartOptions {
	/** Controls to hang on the chart, each in the corner it asks for. The credit
	 *  line is always there and is not one of them. */
	controls?: Control<StarChart>[];
	/** Listeners attached before the first paint. Later ones go through
	 *  {@link StarChart.on}. */
	events?: { [K in keyof StarChartEvents]?: StarChartEvents[K] };
}

/** Mount a star chart of one figure and resolve once it is painted. It needs
 *  no Solar System map. Its data is licensed for non-commercial use only, so
 *  it draws only with `includeNonCommercial`. A click on a name reports the
 *  star and goes nowhere.
 *
 *  A chart sets only the host settings that it names, page-wide as a map's.
 *  The others stay as the maps on the page set them.
 *
 *  Rejects with a {@link StarChartError} when the figure has no chart here,
 *  and when its data does not load. */
export async function createStarChart(options: StarChartCreateOptions): Promise<StarChart> {
	const {
		container,
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial,
		controls,
		events,
		...rest
	} = options;
	const element = resolveContainer(container);
	const named = hostOverrides({
		dataUrl,
		imagesUrl,
		liveUrl,
		tilesUrl,
		locale,
		messages,
		includeNonCommercial
	});
	const { messages: shown, ...kept } = host();
	configureHost({ ...kept, ...named, messages: { ...shown, ...named.messages } });

	const chart = new StarChart(rest);
	chart.mount(element);
	for (const [event, listener] of Object.entries(events ?? {})) {
		chart.on(event as keyof StarChartEvents, listener as StarChartEvents[keyof StarChartEvents]);
	}
	chart.attribution = new StarChartAttributionControl();
	chart.addControl(chart.attribution);
	for (const control of controls ?? []) chart.addControl(control);
	try {
		await chart.load();
	} catch (error) {
		chart.remove();
		throw error;
	}
	return chart;
}

function resolveContainer(container: HTMLElement | string): HTMLElement {
	if (typeof container !== 'string') return container;
	const element = document.querySelector(container);
	if (!(element instanceof HTMLElement))
		throw new Error(`spacemap: no element matches ${container}`);
	return element;
}

type HostOptions = Pick<
	CommonOptions,
	'dataUrl' | 'imagesUrl' | 'liveUrl' | 'tilesUrl' | 'locale' | 'messages' | 'includeNonCommercial'
>;

/** What a map leaves out goes back to its default, so a second map on the page
 *  does not inherit the first one's origins. */
function applyHost(options: HostOptions) {
	configureHost(hostOverrides(options));
}

/** The host settings that `options` names. */
function hostOverrides(options: HostOptions): HostOverrides {
	const overrides: HostOverrides = {};
	// The trailing slash is trimmed by configureHost, for every host alike.
	if (options.dataUrl !== undefined) overrides.dataUrl = options.dataUrl;
	if (options.imagesUrl !== undefined) overrides.imagesUrl = options.imagesUrl;
	if (options.liveUrl !== undefined) overrides.liveUrl = options.liveUrl;
	if (options.tilesUrl !== undefined) overrides.tilesUrl = options.tilesUrl;
	if (options.locale !== undefined) overrides.locale = () => options.locale as string;
	if (options.messages !== undefined) overrides.messages = options.messages;
	// The site-only tier is never reachable from here — it is not the SDK's to grant.
	if (options.includeNonCommercial) overrides.textures = 'non-commercial';
	return overrides;
}

export {
	AttributionControl,
	configureHost,
	dateToJD,
	defaultSceneSettings,
	FlatAttributionControl,
	FlatMap,
	jdToDate,
	PanoramaAttributionControl,
	PanoramaView,
	SpaceMap,
	StarChart,
	StarChartAttributionControl,
	StarChartError,
	SystemMap
};

// -- the Solar System map -----------------------------------------------------
export type {
	CameraAngles,
	CameraLimits,
	CameraOptions,
	CameraState,
	CameraTarget,
	ClockState,
	ClosestApproach,
	FeatureRef,
	FeatureSelect,
	FeatureTarget,
	FocusChange,
	JumpTarget,
	MapEvents,
	MapGesture,
	SpaceMapOptions
} from '#lib/scene/space-map.svelte.ts';
export { GestureHandler } from '#lib/interaction/gesture.ts';
export { MAP_LAYERS } from '#lib/scene/layers.ts';
export type { MapLayerId } from '#lib/scene/layers.ts';
export type { Body, BodyType, OrbitClass } from '#lib/scene/body-view.ts';
export type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
export type { SimClock } from '#lib/scene/state/clock.svelte.ts';
export type { Control, ControlPosition } from '#lib/scene/controls.ts';
export type { PageSky, SceneSettings } from '#lib/scene/settings.svelte.ts';
export type {
	Anchor,
	InertialAnchor,
	OffsetKm,
	SurfaceAnchor
} from '#lib/scene/extensions/anchor.ts';
export type { Marker, MarkerOptions } from '#lib/scene/extensions/marker.ts';
export type { CameraHold, CameraPose } from '#lib/scene/extensions/camera.ts';
export type { Polyline, PolylineOptions } from '#lib/scene/extensions/polyline.ts';
export type { Polygon, PolygonOptions } from '#lib/scene/extensions/polygon.ts';
export type { Circle, CircleOptions } from '#lib/scene/extensions/circle.ts';
export type { Label, LabelOptions } from '#lib/scene/extensions/label.ts';
export type { Icon, IconOptions } from '#lib/scene/extensions/icon.ts';
export type {
	SurfaceCircleOptions,
	SurfacePolygonOptions,
	SurfacePolylineOptions,
	SurfaceShape,
	SurfaceShapeOptions
} from '#lib/scene/extensions/surface.ts';
export type { Shape, ShapeStyle } from '#lib/scene/extensions/style.ts';
export type {
	MapObject,
	MapObjectModel,
	MapObjectOptions,
	MapObjects
} from '#lib/scene/extensions/objects.ts';
export { elements, fixed, kmToAu, samples, tle } from '#lib/scene/extensions/trajectory.ts';
export type {
	ElementsOptions,
	SamplesOptions,
	TrajectorySample
} from '#lib/scene/extensions/trajectory.ts';
export type { OrbitalElements } from '#lib/types/objects.ts';
export type { BodyAppearance } from '#lib/scene/objects/body/appearance.ts';
export { circlePoints, planeBasis } from '#lib/scene/extensions/geometry.ts';
export type { CirclePointsOptions } from '#lib/scene/extensions/geometry.ts';
// The map's measures without a map, at a date of the page's choosing.
export { distanceKm, offsetKm, subsolarPoint, sunlight } from '#lib/scene/extensions/ephemeris.ts';
export type {
	CoverageEdge,
	ArtistImpressionNotice,
	CoveragePauseNotice,
	Notice,
	NoticeTopic,
	OrbitalPlacementNotice,
	OutOfRangeNotice,
	UncoveredBodies
} from '#lib/scene/notice.ts';

// -- the flat map -------------------------------------------------------------
export type {
	FlatMapEvents,
	FlatMapGesture,
	FlatMapOptions,
	FlatViewState
} from '#lib/flatmap/flat-map.ts';
export type {
	Extent,
	Projection,
	ProjectionId,
	ProjectionOptions
} from '#lib/flatmap/projection.ts';
export { createProjection, PROJECTION_IDS, projectionAspect } from '#lib/flatmap/projection.ts';
export type { Interpolation, LonLat } from '#lib/flatmap/geometry.ts';
export { boxRing, graticule, pathFor, smallCircle } from '#lib/flatmap/geometry.ts';
export { Viewport } from '#lib/flatmap/view.ts';
export type { FlatMapLimits, ViewState } from '#lib/flatmap/view.ts';
export type {
	Layer,
	LayerCredit,
	LayerInfo,
	SurfaceMapInfo,
	VectorLayer
} from '#lib/flatmap/layers.ts';
export type {
	ClassScale,
	MapScale,
	NumericScale,
	SurfaceMapType,
	WordScale
} from '#lib/fetch/surface-maps.ts';
export { fetchSurfaceMapTypes } from '#lib/fetch/surface-maps.ts';
// The flat map's shapes are named apart from the scene's: a host can hold both
// maps on one page, and `Marker` there is an element pinned in three
// dimensions, not a dot on a surface. Where the two maps draw the same thing,
// the Solar System map has the plain name and the flat map's is prefixed.
export type {
	BoxOptions as FlatBoxOptions,
	CircleOptions as FlatCircleOptions,
	FlatMarker,
	FlatShape,
	MarkerOptions as FlatMarkerOptions,
	PolygonOptions as FlatPolygonOptions,
	PolylineOptions as FlatPolylineOptions,
	ShapeStyle as FlatShapeStyle
} from '#lib/flatmap/overlay.ts';

// -- the panoramas ------------------------------------------------------------
export type {
	PanoramaViewEvents,
	PanoramaViewLimits,
	PanoramaViewOptions,
	PanoramaViewState,
	ScreenAnchor
} from '#lib/panorama/view.ts';
export type { PanoramaEntry } from '#lib/fetch/objects/object-data.ts';
export { fetchPanoramaIndex, fetchPanoramas } from '#lib/fetch/panoramas.ts';
export { isViewable } from '#lib/fetch/objects/object-data.ts';
export type { PanoramaBodySummary, PanoramaMissionSummary } from '#lib/fetch/panoramas.ts';
export type { ArrowKey, Neighbour, Neighbours } from '#lib/panorama/traverse.ts';
export {
	arrowsOf,
	bearingDeg,
	findPanorama,
	groundDistanceM,
	neighboursOf,
	panoramaAt
} from '#lib/panorama/traverse.ts';

// -- the system map -----------------------------------------------------------
export type { SystemMapEvents, SystemMapOptions } from '#lib/systemmap/system-map.ts';
export type {
	SystemMapPlace,
	SystemMapTarget,
	SystemMapView,
	SystemMapZone
} from '#lib/systemmap/views.ts';

// -- the star chart -----------------------------------------------------------
export type {
	StarChartCredit,
	StarChartEvents,
	StarChartFraming,
	StarChartLabel,
	StarChartOptions,
	StarChartOverlay,
	StarChartStandIn,
	StarChartStar
} from '#lib/star-chart/star-chart.ts';
export { projectStarChart } from '#lib/star-chart/star-chart.ts';
export type { ChartFrame as StarChartFrame } from '#lib/star-chart/frame.ts';
export type { StarChartErrorReason } from '#lib/fetch/extrasolar/figures.ts';

// -- the host seam ------------------------------------------------------------
export type { CoreMessages, Host, HostOverrides } from '#lib/host.ts';
