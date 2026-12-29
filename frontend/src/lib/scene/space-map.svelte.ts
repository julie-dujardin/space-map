/**
 * One map: its data, clock, renderer and the DOM they live in, behind a plain
 * API and events. Knows nothing of routes or the page around it — the app's
 * `Scene.svelte` and the SDK both drive it.
 *
 * Every distance a host gives or is given is in kilometres. The scene's own
 * unit stops at this class.
 */

import { untrack } from 'svelte';
import { MathUtils } from 'three';
import { ContextManager } from './state/context-manager.svelte';
import { SimClock } from './state/clock.svelte';
import { CoverageWatch } from './coverage-watch';
import { SceneRenderer } from './renderer';
import { calibrationUi } from './perf/calibration-state.svelte';
import { scheduleAtmosphereCalibration } from './perf/atmosphere-calibration';
import { sceneSettings, setSceneSettings, type SceneSettings } from './settings.svelte';
import {
	DEFAULT_FOCUS_ID,
	DEFAULT_FRAMING_LAT,
	DEFAULT_FRAMING_LON,
	DEFAULT_ZOOM
} from './framing';
import type { Callbacks, CameraView, InitialView } from './types';
import { LEVEL_LOOK, type LookAngles } from './camera/look-controls';
import type { Notice, NoticeSink, NoticeTopic } from './notice';
import { MarkerExtension, type Marker, type MarkerOptions } from './extensions/marker';
import { sceneToEcliptic, type CameraHold, type CameraPose } from './extensions/camera';
import { PolylineExtension, type Polyline, type PolylineOptions } from './extensions/polyline';
import { PolygonExtension, type Polygon, type PolygonOptions } from './extensions/polygon';
import { CircleExtension, type Circle, type CircleOptions } from './extensions/circle';
import { LabelExtension, type Label, type LabelOptions } from './extensions/label';
import { IconExtension, type Icon, type IconOptions } from './extensions/icon';
import {
	SurfaceShapeExtension,
	type SurfaceCircleOptions,
	type SurfacePolygonOptions,
	type SurfacePolylineOptions,
	type SurfaceShape
} from './extensions/surface';
import type { Extension } from './extensions/registry';
import { MapObjectCollection, MapObjectExtension, type MapObjects } from './extensions/objects';
import type { BodyAppearance } from './objects/body/appearance';
import { shapeModelSkipReason } from './objects/body/shape-model-policy';
import { surfaceTilesEnabled, tilesDrawable } from './objects/surface/tile-overlay';
import { anchorDistanceKm, anchorOffsetKm, subsolarPoint } from './extensions/measure';
import type { Anchor, OffsetKm } from './extensions/anchor';
import { smallCircle, type LonLat } from '#lib/flatmap/geometry.ts';
import { loadProgress } from './state/load-progress.svelte';
import type { Vec3 } from './animation/math';
import type { OrbitPreview } from './objects/travel/orbit-preview';
import type { ScreenInsets, TripVantage } from './focus/trip-view';
import { effectiveRadiusKm, type FeatureAnchor, type PositionedBody } from '#lib/types/objects.ts';
import { kmToScene, sceneToKm } from '#lib/math/units.ts';
import type { TripBall } from '#lib/travel/trip-ball.ts';
import { minCameraDistance, type CameraBand } from './visibility/camera-limits';
import { GestureHandler, gestureStart } from '#lib/interaction/gesture.ts';
import { CooperativeGestures } from '#lib/interaction/cooperative.ts';
import { dateToJD, jdToDate } from '#lib/time/jd.ts';
import {
	coverageOf,
	ephemerisSpan,
	nearestCoveredJd,
	type CoverageWindow
} from '#lib/fetch/coverage.ts';
import { host } from '#lib/host.ts';
import { pickSurface } from './objects/body/surface-choice';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import type { LabelledPath, PathStep } from '#lib/travel/labelled-path.ts';
import type { LabelledHazard } from '#lib/travel/hazards.ts';
import { bodyView, type Body } from './body-view';
import { LayerSet, MAP_LAYERS, type MapLayerId } from './layers';
import { ControlHost, type Control, type ControlPosition } from './controls';
import { onExtrasolarStale } from '#lib/fetch/extrasolar/files.ts';
import { isExtrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { featureStandoff } from '#lib/scene/objects/surface/nomenclature.ts';
import './map.css';

export interface SpaceMapOptions {
	/** Display settings for the page; defaults suit a bare embed. */
	settings?: SceneSettings;
	/** Simulation start, wall-clock time when omitted. `live` keeps the clock
	 *  on wall-clock time; defaults to true only when no date is given. In the
	 *  Solar System a date outside the planets' ephemeris goes to its nearest end. */
	date?: Date;
	live?: boolean;
	/** Where the map opens. */
	view?: CameraOptions & CameraAngles;
	/** Whether the reader may move the map at all. True unless it is said
	 *  otherwise; false switches every gesture off. */
	interactive?: boolean;
	/** Gestures to start on or off one at a time, over whatever `interactive`
	 *  said. Each is a handler on the map afterwards. */
	interactions?: Partial<Record<MapGesture, boolean>>;
	/** The map inside a page the reader scrolls past: the wheel scrolls the page
	 *  unless ctrl (⌘ on a Mac) is held, and one finger drags the page rather
	 *  than the map. A hint says so whenever the plain gesture is tried. */
	cooperativeGestures?: boolean;
	/** Where the reader may take the camera. Reader input only — see
	 *  {@link SpaceMap.setLimits}. */
	limits?: CameraLimits;
	/** Which layers the map draws, by id; everything left out is drawn. A layer
	 *  switched off here is never fetched — see {@link SpaceMap.setLayerVisible}
	 *  for what that costs later. */
	layers?: Partial<Record<MapLayerId, boolean>>;
}

/** The gestures the map hangs a handler off for. */
export type MapGesture = 'dragRotate' | 'scrollZoom' | 'keyboard' | 'bodySelect' | 'featureSelect';

/** The nearest the camera comes to a body, in km. Both change as the body's
 *  relief and finer imagery load. */
export interface ClosestApproach {
	/** From the body's centre to its ground under the camera. */
	groundKm: number;
	/** How far over that ground the camera stops. */
	clearanceKm: number;
}

/**
 * How far the reader may take the camera, and which objects they may put it
 * around. Everything left out is unrestricted.
 *
 * These gate reader input and nothing else. {@link SpaceMap.flyTo},
 * {@link SpaceMap.jumpTo}, {@link SpaceMap.panTo} and a held camera go where
 * they are told, outside the limits included; the reader's next gesture brings
 * the camera back inside. That is a deliberate departure from Mapbox, where
 * `maxBounds` holds the map wherever the move came from.
 */
export interface CameraLimits {
	/** How close and how far the reader may get to the focused body's centre. */
	minDistanceKm?: number;
	maxDistanceKm?: number;
	/** The band of the focused body the reader may look down from, in the same
	 *  body-fixed degrees {@link SpaceMap.getCamera} reports. A longitude band
	 *  may run through the antimeridian: 170 to −170 is the twenty degrees
	 *  across it. One edge alone leaves the other at the antimeridian. */
	minLat?: number;
	maxLat?: number;
	minLon?: number;
	maxLon?: number;
	/** Export ids of the only objects a reader click may focus. Any of them when
	 *  left out. */
	bodies?: string[];
}

/** Where the camera sits: over a place on a body, at a distance from it. */
export interface CameraOptions {
	/** The body the camera orbits, by export id — `"naif-499"` for Mars. */
	body?: string;
	/** The place on it the camera looks down at, in degrees. */
	lat?: number;
	lon?: number;
	/** How far the camera is from the body's centre, in kilometres. */
	distanceKm?: number;
}

/** How the view is turned off looking straight down at the place, north up,
 *  in degrees. */
export interface CameraAngles {
	/** Off the vertical toward the horizon: 0 looks straight down. Close to a
	 *  surface only: from half a radius up the pitch allowed shrinks, and from
	 *  one radius up there is none. */
	pitch?: number;
	/** Clockwise from the map's north, at any height. */
	bearing?: number;
}

/** The camera as it stands. `body` is what it orbits, which is also what the
 *  map draws in most detail. */
export interface CameraState extends Required<CameraAngles> {
	/** What `lat`, `lon` and `distanceKm` are measured from: the focused body,
	 *  or the one a landed probe in focus stands on. */
	body: string;
	lat: number;
	lon: number;
	distanceKm: number;
}

/** @internal The renderer's turn for `angles`. */
export function lookOf(angles: CameraAngles): LookAngles {
	return {
		tilt: MathUtils.degToRad(angles.pitch ?? 0),
		heading: -MathUtils.degToRad(angles.bearing ?? 0)
	};
}

/** The public angles of the renderer's turn. */
function anglesOf(look: LookAngles): Required<CameraAngles> {
	const bearing = MathUtils.euclideanModulo(-MathUtils.radToDeg(look.heading) + 180, 360) - 180;
	return { pitch: MathUtils.radToDeg(look.tilt), bearing: bearing === -180 ? 180 : bearing };
}

/** A named surface feature, as a `featureselect` event carries it. */
export interface FeatureRef {
	featureId: number;
	/** Planetographic degrees, IAU convention. */
	lat: number;
	lon: number;
	/** IAU diameter in metres; 0 when it gives none. */
	diameterM: number;
}

/** Somewhere to move the camera to. What is left out is left as it is. */
export interface CameraTarget extends CameraOptions {
	/** A feature on `body` to look at, rather than the body as a whole. Its
	 *  size frames the view: `lat`, `lon` and `distanceKm` are not read. */
	feature?: FeatureRef;
}

/** A move onto a named feature, which is the one thing the camera can turn to
 *  without travelling. */
export interface FeatureTarget extends CameraTarget {
	feature: FeatureRef;
}

/** The same, for a move that does not animate: framing a body against another
 *  one only makes sense as a placement, never as a flight. */
export interface JumpTarget extends CameraTarget, CameraAngles {
	/** Put this other body — the Sun, usually — behind the one being framed. */
	facing?: string;
	/** How far above the ecliptic to look from, in degrees. */
	elevationDeg?: number;
}

export interface FocusChange {
	body: Body | undefined;
	/** The first settle after boot. */
	initial: boolean;
	/** The camera moved onto a surface feature of `body`. */
	feature: boolean;
	/** @internal The reader clicked `body`, which can be the focus already. */
	picked: boolean;
}

export interface FeatureSelect extends FeatureRef {
	bodyId: string;
}

export interface LaunchSelect {
	/** Collection page of the launch range, the same for all that is in it. */
	slug: string;
	/** English name of the range or the place, or a pad's code. */
	name: string;
	/** Midpoint of the ground it names, degrees. */
	lat: number;
	lon: number;
	/** Extent of that ground. */
	diameterM: number;
}

/** The clock as the host sees it, sent whenever any of it changes. */
export interface ClockState {
	/** Simulation time, Julian date and as a `Date`. */
	jd: number;
	date: Date;
	playing: boolean;
	/** Simulated seconds per real second, and which way time runs. */
	timeScale: number;
	direction: 1 | -1;
	/** The clock tracks wall-clock time. */
	live: boolean;
}

/** @internal What a navigation does on its way to an object. */
export interface GoToOptions {
	/** `snap` moves the clock to the nearest date the object has a place at.
	 *  `keep` leaves the date to the caller. Default `snap`. */
	clock?: 'snap' | 'keep';
	/** The date to go to first, JD. Default: the date the clock is at. */
	at?: number;
	/** How the camera gets there: `fly` travels, `cut` is there at once, `pan`
	 *  turns to it from where it is, `none` leaves it to the caller. Default `fly`. */
	camera?: 'fly' | 'cut' | 'pan' | 'none';
	/** Where the camera ends up: scene units and body-fixed degrees. Read once
	 *  the body is in the scene. */
	view?: (body: PositionedBody) => {
		distance?: number;
		latitude?: number;
		longitude?: number;
		/** A cut's only: a flight lands level. */
		angles?: CameraAngles;
	};
	/** Called once the object is in the scene, before it takes the focus:
	 *  where a page records the navigation. */
	commit?: (body: PositionedBody) => void;
	/** Whether the caller no longer wants it. Read up to `commit`: the navigation
	 *  then ends as superseded. */
	cancelled?: () => boolean;
}

/** @internal How a navigation ended. */
export interface Arrival {
	/**
	 * - `placed`: the object has a place, and the camera is on it or left to the caller.
	 * - `nowhere`: the map has no place for it at any date. It has the focus,
	 *   and the camera stayed where it was.
	 * - `unplaced`: it has a place at other dates and none at this one. It has
	 *   the focus, and the camera stayed where it was.
	 * - `missing`: the map has no such object.
	 * - `failed`: a load failed, and the object is not in the scene or has no
	 *   place where the export gives it one. Nothing moved but the clock.
	 * - `superseded`: a later navigation took over before this one moved anything.
	 */
	outcome: 'placed' | 'nowhere' | 'unplaced' | 'missing' | 'failed' | 'superseded';
	/** What the load failed with, on `failed`. */
	error?: unknown;
	body?: PositionedBody;
	/** Set when the clock moved: the date it left, and the date it is at. Left
	 *  out on `superseded` when the clock jumped again since. */
	clockMoved?: { from: number; to: number };
	/** How long the flight takes, in milliseconds. */
	flightMs: number;
}

export interface MapEvents {
	focuschange: (e: FocusChange) => void;
	/** The camera came to rest around the focused body. */
	camera: (view: CameraState) => void;
	/** A nomenclature label was clicked; carries what a fly-to needs. */
	featureselect: (e: FeatureSelect) => void;
	/** The label of a launch range, of a place in one, or of a pad was clicked. */
	launchselect: (e: LaunchSelect) => void;
	/** A constellation's name was clicked; `slug` is its collection page. */
	constellationselect: (e: { slug: string; figure: string; name: string }) => void;
	/** User-promoted bodies that can be cleared (the focused one excluded). */
	userpromoted: (count: number) => void;
	contextlost: () => void;
	contextrestored: () => void;
	/** The clock moved, or its play state, rate or direction changed. */
	clock: (e: ClockState) => void;
	/** Data loading started or finished, the one-off quality benchmark
	 *  included; `false` means the map is ready to look at. */
	loading: (loading: boolean) => void;
	/** Boot progress, 0 to 1, monotonic within one load. */
	progress: (fraction: number) => void;
	/** The map is at rest. The camera does not move, and the view has every
	 *  picture, model, tile and terrain grid that it needs. The event fires once
	 *  each time that the map comes to rest after a change. The clock can run. A
	 *  covered map is not at rest. The catalogue points and the star background
	 *  do not count. */
	idle: () => void;
	/** The data could not be loaded. The map stays mounted and empty. */
	error: (message: string) => void;
	/** The export was republished while this map was open: its data is now a
	 *  version behind, and reloading the page picks the new one up. */
	datastale: () => void;
	/** A condition worth telling the reader about; one live notice per topic. */
	notice: (notice: Notice) => void;
	/** That topic's condition cleared. */
	noticedismiss: (topic: NoticeTopic) => void;
	/** A layer was switched, by the host or by a control on the map. Carries
	 *  the ids left visible, which is what a switcher redraws from. */
	layerschange: (visible: MapLayerId[]) => void;
	/** Once per drawn frame, with the bodies at that frame's positions and the
	 *  camera not yet moved. `dtMs` is 0 after a skipped frame. */
	frame: (e: { jd: number; dtMs: number }) => void;
}

/** Renderer state derived from settings. One sink per field, so a reactive
 *  settings object re-runs only the sink whose field changed: `applyGraphics`
 *  re-applies point budgets unconditionally. */
const SETTING_SINKS: ReadonlyArray<(r: SceneRenderer, s: SceneSettings) => void> = [
	(r, s) => r.setReducedMotion(s.resolvedReducedMotion),
	(r, s) => r.setImmersive(s.viewMode === 'immersive'),
	(r, s) => r.setHaloDebugVisible(s.showHaloDebug),
	(r, s) => r.setNebulaColour(s.nebulaColour ?? 'narrowband'),
	(r, s) =>
		r.setLiteMilkyWay(
			s.liteMilkyWay ?? false,
			s.liteMilkyWayDetail ?? true,
			s.liteMilkyWayPhoto ?? true
		),
	(r, s) => {
		void s.showConstellations;
		void s.constellationCulture;
		void s.pageSky;
		void s.clearSky;
		r.invalidate();
	},
	(r, s) => {
		void s.surfaceMaps;
		untrack(() => r.syncSurfaceMaps());
	},
	(r, s) => r.setFrameLimit(s.frameLimit ?? 0),
	// The options come from the preset, which a recalibration can move.
	(r, s) => {
		void s.graphicsQuality;
		void { ...s.graphicsCustom };
		void s.atmosphereCalibration;
		// It reads scene state that changes each frame.
		untrack(() => r.applyGraphics());
	}
];

/** Keyboard camera controls: arrows orbit, +/- zoom, Shift speeds up —
 *  OrbitControls' pointer gestures for keyboard-only users. */
const KEY_ROTATE_RAD = 0.05;
const KEY_ZOOM_FACTOR = 1.15;

/** Restore usually lands within a frame or two; the "stopped" panel waits this
 *  long so it does not flash. */
const CONTEXT_LOST_PANEL_DELAY_MS = 2000;
/** The main thread is re-uploading every VBO after a restore, so a live
 *  worker's pong can be slow; a false negative costs a full belt repack. */
const RESTORE_PING_TIMEOUT_MS = 4000;

/** Longest the opening view stays hidden while it settles: past it, a late
 *  turn beats a map that never shows. */
const OPENING_SETTLE_WAIT_MS = 4000;

/** Run `poll` on the next frame, or on a timer in a backgrounded tab, which
 *  fires no rAF and would never call it back. */
function nextPoll(poll: () => void): void {
	if (document.hidden) setTimeout(poll, 100);
	else requestAnimationFrame(poll);
}

/** Maps mounted in each container. A host remounting into the same element
 *  can have the new map up before the old one is removed, and the old one must
 *  not take the container's class from under the new. */
const mapsIn = new WeakMap<HTMLElement, number>();

/** The listener each `once` wrapper stands in for, so `off` can find it. */
const onceTarget = new WeakMap<object, unknown>();

export class SpaceMap {
	/** @internal The map's data layer: the app drives it directly, a host
	 *  reaches it through {@link getBody}, {@link getChildren} and events. */
	readonly ctx = new ContextManager();
	readonly clock: SimClock;
	/** @internal */
	readonly initialView: InitialView;
	/** @internal Null until {@link mount} builds it, and again after
	 *  {@link unmount}; reactive so the app's debug overlays can wait on it. */
	renderer = $state.raw<SceneRenderer | null>(null);
	/** @internal WebGL could not start: show a panel, not a black canvas. */
	webglError = $state(false);
	/** @internal The GPU context dropped mid-session (common on mobile) and has
	 *  not come back. */
	contextLost = $state(false);
	/** @internal What the renderer last settled on.
	 *  `.raw`: the renderer mutates position/satrec internals every frame. */
	focusedBody = $state.raw<PositionedBody | undefined>();
	/** @internal The body the camera orbits: for a landed probe, the body it
	 *  stands on. A focused point keeps the last one. */
	cameraBody = $state.raw<PositionedBody | undefined>();
	/** @internal The view's heading off north, in radians, live: what the
	 *  compass shows. */
	heading = $state(0);
	/** A move onto a surface feature is under way: the focus it hands the
	 *  host is that move's. */
	private movingToFeature = false;
	/** @internal The credit line, which no host may take back off. */
	attribution: Control<SpaceMap> | null = null;
	/** Objects of the host's own: a spacecraft, a station, a body the export
	 *  has never heard of. */
	readonly objects: MapObjects = new MapObjectCollection(
		() => this.requireRenderer().extensions,
		() => this.requireCanvas()
	);

	/** Dragging to turn the camera round the focused body. A two-finger drag and
	 *  a right-drag go with it: they are the same gesture to a reader told the
	 *  camera does not move. */
	readonly dragRotate: GestureHandler;
	/** The wheel and the pinch. */
	readonly scrollZoom: GestureHandler;
	/** Arrow keys to turn, +/− to zoom, on the focused canvas. */
	readonly keyboard: GestureHandler;
	/** Clicking an object to focus it. */
	readonly bodySelect: GestureHandler;
	/** Clicking a named surface feature or a launch site, which the map reports
	 *  as a `featureselect` or a `launchselect` event. */
	readonly featureSelect: GestureHandler;
	/** The wheel and one finger belong to the page, not the map. */
	readonly cooperativeGestures: GestureHandler;

	private container: HTMLElement | null = null;
	private canvas: HTMLCanvasElement | null = null;
	private labelLayer: HTMLDivElement | null = null;
	private stopWatching: (() => void) | null = null;
	private stopExtrasolarStale: (() => void) | null = null;
	private controls: ControlHost<SpaceMap> | null = null;
	private lostPanelTimer: ReturnType<typeof setTimeout> | undefined;
	private cooperative: CooperativeGestures | null = null;
	/** Whether a click on a star takes the focus. A host's map has no page to
	 *  open for a star, so it is off unless the app turns it on. */
	private starSelectEnabled = false;
	private tripPins: readonly string[] = [];
	/** Both ends of a trip are set. */
	private tripOpen = false;
	private limits: CameraLimits = {};
	private initialFocusPending = true;
	private pendingFocusId: string | null = null;
	/** The first load, started once. */
	private opening: Promise<void> | null = null;
	/** The camera is on the opening view; the map shows once it stops moving. */
	private openingPlaced = false;
	private openingShown = false;
	/** Counts navigations: a later one supersedes an earlier one still on its way. */
	private navigation = 0;
	/** The navigation, while under way, that takes the clock to a date the
	 *  present focus may not have. */
	private datingNavigation: number | null = null;
	private readonly notices: NoticeSink = {
		notify: (notice) => this.emit('notice', notice),
		dismiss: (topic) => this.emit('noticedismiss', topic)
	};
	private readonly coverageWatch: CoverageWatch;
	/** Retires the host's hold on the camera. Kept so that a second hold, or
	 *  unmounting, can take the camera off the hold before it. */
	private retireCameraHold: (() => void) | null = null;
	private readonly listeners: { [K in keyof MapEvents]: Set<MapEvents[K]> } = {
		focuschange: new Set(),
		camera: new Set(),
		featureselect: new Set(),
		launchselect: new Set(),
		constellationselect: new Set(),
		userpromoted: new Set(),
		contextlost: new Set(),
		contextrestored: new Set(),
		clock: new Set(),
		loading: new Set(),
		progress: new Set(),
		idle: new Set(),
		error: new Set(),
		datastale: new Set(),
		notice: new Set(),
		noticedismiss: new Set(),
		layerschange: new Set(),
		frame: new Set()
	};

	constructor(options: SpaceMapOptions = {}) {
		if (options.settings) setSceneSettings(options.settings);
		this.clock = new SimClock(
			dateToJD(options.date ?? new Date()),
			options.live ?? options.date === undefined
		);
		this.coverageWatch = new CoverageWatch(this.clock, this.notices);
		const view = options.view ?? {};
		this.initialView = {
			id: view.body ?? DEFAULT_FOCUS_ID,
			latitude: view.lat ?? DEFAULT_FRAMING_LAT,
			longitude: view.lon ?? DEFAULT_FRAMING_LON,
			zoom: view.distanceKm === undefined ? DEFAULT_ZOOM : kmToScene(view.distanceKm),
			look: lookOf(view)
		};
		const on = (gesture: MapGesture) =>
			new GestureHandler(gestureStart(options.interactions?.[gesture], options.interactive), () =>
				this.applyGestures()
			);
		this.dragRotate = on('dragRotate');
		this.scrollZoom = on('scrollZoom');
		this.keyboard = on('keyboard');
		this.bodySelect = on('bodySelect');
		this.featureSelect = on('featureSelect');
		this.cooperativeGestures = new GestureHandler(options.cooperativeGestures ?? false, () =>
			this.applyGestures()
		);
		if (options.limits) this.limits = { ...options.limits };
		this.ctx.layers = new LayerSet(options.layers);
		this.ctx.layers.onChange = () => this.onLayerChange();
		this.ctx.onDataStale = () => this.emit('datastale');
		// Starts now so the bench overlaps the whole boot — clock snapping and
		// data loads included — behind the host's loading screen, never the
		// live scene. A stored result for this device returns at once.
		scheduleAtmosphereCalibration();
	}

	/** Listen for `event`. The returned function stops listening, which is the
	 *  same thing {@link off} does. */
	on<K extends keyof MapEvents>(event: K, listener: MapEvents[K]): () => void {
		this.listeners[event].add(listener);
		return () => this.listeners[event].delete(listener);
	}

	/** Listen for the next `event` only. */
	once<K extends keyof MapEvents>(event: K, listener: MapEvents[K]): () => void {
		const wrapped = ((...args: Parameters<MapEvents[K]>) => {
			off();
			(listener as (...a: Parameters<MapEvents[K]>) => void)(...args);
		}) as MapEvents[K];
		onceTarget.set(wrapped, listener);
		const off = this.on(event, wrapped);
		return off;
	}

	off<K extends keyof MapEvents>(event: K, listener: MapEvents[K]): void {
		const set = this.listeners[event];
		set.delete(listener);
		// A `once` listener is held as its wrapper, which the host never sees.
		for (const held of set) if (onceTarget.get(held) === listener) set.delete(held);
	}

	private emit<K extends keyof MapEvents>(event: K, ...args: Parameters<MapEvents[K]>): void {
		for (const listener of this.listeners[event]) {
			(listener as (...a: Parameters<MapEvents[K]>) => void)(...args);
		}
	}

	/** What the map knows about an object it has loaded; undefined for one it
	 *  has not, which for a small body may simply mean not yet. */
	getBody(id: string): Body | undefined {
		const body = this.ctx.getBody(id);
		return body && bodyView(body);
	}

	/** The object in view. For a landed probe this is the probe, and the
	 *  camera orbits the body it stands on. */
	getFocusedBody(): Body | undefined {
		const focused = this.focusedBody;
		return focused && bodyView(focused);
	}

	/** Ids of the objects orbiting `id` that this map has loaded. Loading is
	 *  driven by focus and by the clock, so the list grows as the reader moves. */
	getChildren(id: string): string[] {
		return [...(this.ctx.bodies.getChildren(id) ?? [])];
	}

	/** The date the measures answer for: the one the bodies are placed at,
	 *  which the clock runs ahead of while no frame is drawn. */
	private get placedJd(): number {
		const jd = this.renderer?.placedJd;
		return jd === undefined || Number.isNaN(jd) ? this.clock.jd : jd;
	}

	/** Kilometres between two places, as the last frame drew them: a body's
	 *  centre, a point on its surface, anything an anchor names. Null while
	 *  either end is on a body this map has not loaded, or one that is nowhere
	 *  at that date, and while a point on a surface is on a body that may yet
	 *  turn (see {@link getSubsolarPoint}). */
	distanceKm(from: Anchor, to: Anchor): number | null {
		return anchorDistanceKm(from, to, this.ctx, this.placedJd);
	}

	/** The same measure with its direction kept: from one place to the other,
	 *  in kilometres on ecliptic J2000 axes. What a held camera's `up` is made
	 *  from, when up is a way along a body's surface. */
	offsetKm(from: Anchor, to: Anchor): OffsetKm | null {
		return anchorOffsetKm(from, to, this.ctx, this.placedJd);
	}

	/** Where on `id` the Sun is overhead, as the last frame drew it: the middle
	 *  of the lit half, in the frame a surface anchor is placed in. Null for a
	 *  body not loaded, and until the map has read how it spins, which it does
	 *  once the camera is on the body or its system. On a bad line that can
	 *  take longer: a moon's spin can come before the file of the terms that
	 *  sway it, and the map asks for that file again until it has it, or the
	 *  data host says it has none. */
	getSubsolarPoint(id: string): LonLat | null {
		return subsolarPoint(id, this.ctx, this.placedJd);
	}

	/** Whether this map draws surface tiles at all. False where no tile host is
	 *  set, and on a device short of memory: every body then shows its
	 *  whole-globe maps alone, and close up they go soft. */
	tilesEnabled(): boolean {
		return surfaceTilesEnabled();
	}

	/** Whether tiles sharpen `id`'s surface up close. False for a body without
	 *  a tile pyramid this embed may draw, one that is a shape model up close,
	 *  and one whose tiles the tile host has failed. Read from the body's own
	 *  data, so the answer does not wait for the camera to get there. */
	async hasTiles(id: string): Promise<boolean> {
		const global = (await fetchObjectDetail(id, false).catch(() => null))?.global;
		if (!global?.map_texture_available || shapeModelSkipReason(global) === null) return false;
		const best = global.texture && { ...global.texture, id };
		const surface = pickSurface(id, [best, ...(global.alternates ?? [])], global.layers);
		const tiles = surface?.from ? global.displacement?.tiles : surface?.tiles;
		return tilesDrawable(tiles) && !this.renderer?.tilesFailed(id);
	}

	/** @internal Fetch the scene's data for the clock's date. Resolves when all of it is
	 *  in, small bodies included, which is well after there is something to
	 *  look at — {@link open} is what a caller opening a map wants. A map that
	 *  opens at another star loads its small bodies when the solar system
	 *  first shows. */
	load(targetId: string = this.initialView.id): Promise<void> {
		return this.ctx.load(jdToDate(this.clock.jd), targetId);
	}

	/**
	 * @internal
	 * Load the scene and resolve as soon as it is worth looking at: the opening
	 * body placed, with a renderer to draw it. That is the end of the load's
	 * first phase; the small bodies behind it go on streaming for a second or
	 * two, under a map the reader can already move.
	 *
	 * Rejects only if the load fails before there is anything to look at. Past
	 * that point a failure has nowhere left to reject to, and reaches the host
	 * as an `error` event instead.
	 */
	open(targetId: string = this.initialView.id): Promise<void> {
		return (this.opening ??= this.openOnce(targetId));
	}

	private async openOnce(targetId: string): Promise<void> {
		const loaded = this.load(targetId);
		loaded.catch(() => {
			/* reported by the error effect, and logged by the data layer */
		});
		let watching = true;
		const framable = new Promise<void>((resolve) => {
			const check = (): void => {
				if (!watching) return;
				// The first phase ends with what the opening body is placed from:
				// before that, it can be in the scene with no place.
				if (this.renderer && !this.ctx.loading && this.ctx.getBody(targetId)) resolve();
				else nextPoll(check);
			};
			check();
		});
		try {
			await Promise.race([loaded, framable]);
		} finally {
			// The body may never arrive — a probe whose record streams in later —
			// and then the load wins the race and the poll has to be called off.
			watching = false;
		}
	}

	/** @internal Settle the camera on the opening view. The renderer could not do it when
	 *  it was built: no data had loaded yet, so it framed nothing and reported
	 *  no focus. Call it once {@link open} resolves. */
	applyInitialView(): void {
		this.renderer?.openView();
		const { id, latitude, longitude, zoom, look } = this.initialView;
		if (!this.focusedBody && this.ctx.getBody(id)) {
			this.renderer?.snapToBody(id, latitude, longitude, zoom, look);
		}
		this.showOpeningView();
	}

	/** @internal Show the map: the camera is on its opening view. Until then
	 *  the map is hidden, so no one sees the camera jump onto that view. It
	 *  shows once that view has settled on screen. */
	showOpeningView(): void {
		if (this.openingPlaced) return;
		this.openingPlaced = true;
		this.revealWhenSettled(performance.now() + OPENING_SETTLE_WAIT_MS);
	}

	private revealWhenSettled(deadline: number): void {
		const { canvas, labelLayer } = this;
		if (!canvas || !labelLayer || !this.openingPlaced || this.openingShown) return;
		if ((this.renderer?.viewSettling() ?? true) && performance.now() < deadline) {
			nextPoll(() => this.revealWhenSettled(deadline));
			return;
		}
		this.openingShown = true;
		this.renderer?.setUnseen(false);
		canvas.classList.remove('sm-map--opening');
		labelLayer.classList.remove('sm-map--opening');
	}

	/** @internal Build the canvas and label layer inside `container` and start
	 *  rendering. {@link createMap} does this; a host never has to. */
	mount(container: HTMLElement): void {
		if (this.container) throw new Error('SpaceMap is already mounted');
		this.container = container;
		container.classList.add('sm-map');
		mapsIn.set(container, (mapsIn.get(container) ?? 0) + 1);
		this.controls = new ControlHost(this, container);
		// A star file from another export than the tab's prompts a reload too.
		this.stopExtrasolarStale = onExtrasolarStale(() => this.ctx.onDataStale?.());

		const canvas = document.createElement('canvas');
		canvas.className = 'sm-map__canvas';
		// role="application" hands arrow keys through screen readers to the map.
		canvas.tabIndex = 0;
		canvas.setAttribute('role', 'application');
		canvas.setAttribute('aria-label', host().messages.scene_canvas_label());
		const labels = document.createElement('div');
		labels.className = 'scene-overlay';
		// On the map's own elements: another map can share the container.
		if (!this.openingShown) {
			canvas.classList.add('sm-map--opening');
			labels.classList.add('sm-map--opening');
		}
		container.append(canvas, labels);
		this.canvas = canvas;
		this.labelLayer = labels;

		this.cooperative = new CooperativeGestures(container, this.cooperativeGestures.isEnabled());
		canvas.addEventListener('keydown', this.onKeyDown);
		canvas.addEventListener('touchmove', this.onTouchMove, { passive: true });
		// On the container, so it runs before the orbit controls' own listener on
		// the canvas and can keep the event from ever reaching them.
		container.addEventListener('wheel', this.onWheelCapture, { capture: true, passive: false });
		// The container's touch-action keeps a pinch on a control or a notice off
		// the page, but Safari's touch pinch has to be cancelled as well. Not a
		// Mac's trackpad pinch: it never reaches the map, and it can always zoom
		// the page back out.
		if (navigator.maxTouchPoints > 0) {
			container.addEventListener('gesturestart', this.onPageZoom, { passive: false });
			container.addEventListener('gesturechange', this.onPageZoom, { passive: false });
		}
		canvas.addEventListener('webglcontextlost', this.onContextLost, false);
		document.addEventListener('visibilitychange', this.onVisibility);

		let renderer: SceneRenderer;
		try {
			renderer = new SceneRenderer(
				canvas,
				labels,
				this.ctx,
				this.clock,
				this.initialView,
				this.callbacks()
			);
		} catch (e) {
			console.error('[scene] renderer init failed:', e);
			this.webglError = true;
			return;
		}
		this.renderer = renderer;
		// After three's own listener, which the renderer adds: the restore draws a
		// frame at once, and three must have rebuilt its GL state first.
		canvas.addEventListener('webglcontextrestored', this.onContextRestored, false);
		renderer.setUnseen(!this.openingShown);
		this.applyGestures();
		this.applyLimits();
		renderer.setPinnedBodies(this.tripPins);
		if (this.pendingFocusId !== null) {
			renderer.focusOnBody(this.pendingFocusId);
			this.pendingFocusId = null;
		}
		// Dev-only handle for headless render diagnostics (CDP scripts).
		if (import.meta.env.DEV || import.meta.env.VITE_BENCH_HOOK) {
			const w = window as unknown as Record<string, unknown>;
			w.__smRenderer = renderer;
			w.__smCtx = this.ctx;
			w.__smMap = this;
		}

		const resize = new ResizeObserver(() =>
			renderer.resize(canvas.clientWidth, canvas.clientHeight)
		);
		resize.observe(canvas);
		const stopEffects = $effect.root(() => this.watch(renderer));
		this.stopWatching = () => {
			resize.disconnect();
			stopEffects();
		};
		this.revealWhenSettled(performance.now() + OPENING_SETTLE_WAIT_MS);
	}

	/** Hang a control in one of the map's corners; top-right unless the control
	 *  or the caller names another. Adding the same control twice does nothing. */
	addControl(control: Control<SpaceMap>, position?: ControlPosition): this {
		if (!this.controls) throw new Error('spacemap: the map is not mounted');
		this.controls.add(control, position);
		return this;
	}

	/** Take a control back off. The credit line is not one a host may remove —
	 *  the imagery terms the map draws under require it. */
	removeControl(control: Control<SpaceMap>): this {
		if (control === this.attribution)
			throw new Error('spacemap: the attribution control cannot be removed');
		this.controls?.remove(control);
		return this;
	}

	/** Stop rendering and take the map's DOM back out of the container. The map
	 *  is finished afterwards; open another with {@link createMap}. */
	remove(): void {
		this.unmount();
	}

	/** @internal What {@link remove} does; the app drives the map's DOM itself. */
	unmount(): void {
		const { container, canvas } = this;
		if (!container || !canvas) return;
		this.controls?.clear();
		this.controls = null;
		this.stopWatching?.();
		this.stopWatching = null;
		this.stopExtrasolarStale?.();
		this.stopExtrasolarStale = null;
		clearTimeout(this.lostPanelTimer);
		canvas.removeEventListener('keydown', this.onKeyDown);
		canvas.removeEventListener('touchmove', this.onTouchMove);
		container.removeEventListener('wheel', this.onWheelCapture, { capture: true });
		container.removeEventListener('gesturestart', this.onPageZoom);
		container.removeEventListener('gesturechange', this.onPageZoom);
		this.cooperative?.dispose();
		this.cooperative = null;
		canvas.removeEventListener('webglcontextlost', this.onContextLost);
		canvas.removeEventListener('webglcontextrestored', this.onContextRestored);
		document.removeEventListener('visibilitychange', this.onVisibility);
		this.retireCameraHold?.();
		this.retireCameraHold = null;
		this.renderer?.dispose();
		this.renderer = null;
		canvas.remove();
		this.labelLayer?.remove();
		const left = (mapsIn.get(container) ?? 1) - 1;
		mapsIn.set(container, left);
		if (left === 0) container.classList.remove('sm-map');
		this.container = this.canvas = this.labelLayer = null;
	}

	/** Reactions that outlive any one caller. Each reads its signal before the
	 *  renderer call so the dependency is tracked from the first run. */
	private watch(renderer: SceneRenderer): void {
		$effect(() => {
			void this.ctx.bodies.minorBodyVersion;
			renderer.rebuildMinorPointClouds();
		});
		const s = sceneSettings();
		for (const sink of SETTING_SINKS) $effect(() => sink(renderer, s));
		const clock = this.clock;
		$effect(() => {
			// Every field is read before anything is decided: an effect only
			// follows what it reads, and the clock ticks about sixty times a
			// second, so the date and the event are built for a host that is
			// listening and skipped for one that is not.
			const { jd, playing, timeScale, direction, live } = clock;
			if (this.listeners.clock.size === 0) return;
			this.emit('clock', { jd, date: jdToDate(jd), playing, timeScale, direction, live });
		});
		$effect(() => {
			// The boot benchmark counts as loading: it is the rest of what
			// `createMap` waits for, and a host watching this would otherwise be
			// told the map was ready and then left waiting with no signal.
			const loading = this.ctx.loading;
			const benching = calibrationUi.bootPending;
			this.emit('loading', loading || benching);
		});
		$effect(() => this.emit('progress', loadProgress.value));
		$effect(() => {
			const error = this.ctx.error;
			if (error !== null) this.emit('error', error);
		});
		// A benchmark re-run needs an uncontended GPU. Resume must not race the
		// context-lost pause.
		$effect(() => {
			const benchRunning = calibrationUi.progress !== null;
			if (benchRunning) renderer.pause();
			else if (!renderer.isContextLost()) renderer.resume();
		});
	}

	/** @internal Re-read the settings into the renderer. The effects above do this on
	 *  their own for a reactive settings object; a plain one calls it after
	 *  each change. */
	applySettings(): void {
		const r = this.renderer;
		if (!r) return;
		const s = sceneSettings();
		for (const sink of SETTING_SINKS) sink(r, s);
	}

	private callbacks(): Callbacks {
		return {
			notices: this.notices,
			beforeClock: (inView) => this.boundClock(inView),
			onFocusChange: (body, orbited, picked) => {
				const initial = this.initialFocusPending;
				this.initialFocusPending = false;
				this.focusedBody = body;
				this.cameraBody = orbited;
				if (picked) this.dropNavigation();
				const feature = this.movingToFeature;
				this.emit('focuschange', { body: this.getFocusedBody(), initial, feature, picked });
			},
			onStarPick: () => this.dropNavigation(),
			onFrame: (jd, dtMs) => {
				if (this.listeners.frame.size > 0) this.emit('frame', { jd, dtMs });
			},
			onIdle: () => this.emit('idle'),
			onHeading: (heading) => (this.heading = heading),
			onCameraPosition: (latitude, longitude, zoom, look = LEVEL_LOOK) => {
				const body = this.cameraBody?.data.id;
				// Nothing focused means nothing to measure the camera against, and
				// the renderer reports one such settle while the scene is still empty.
				if (body === undefined) return;
				this.emit('camera', {
					body,
					lat: latitude,
					lon: longitude,
					distanceKm: sceneToKm(zoom),
					...anglesOf(look)
				});
			},
			onUserPromotedChange: (count) => this.emit('userpromoted', count),
			onFeatureSelect: (bodyId, featureId, lat, lon, diameterM) =>
				this.emit('featureselect', { bodyId, featureId, lat, lon, diameterM }),
			onLaunchSelect: ({ slug, name, lat, lon, diameter_m }) =>
				this.emit('launchselect', { slug, name, lat, lon, diameterM: diameter_m }),
			onConstellationSelect: (slug, figure, name) =>
				this.emit('constellationselect', { slug, figure, name })
		};
	}

	/** Say how far the clock may go now. */
	private boundClock(inView = this.focusedBody): void {
		// Until the first navigation the focus can be a stand-in for the opening body.
		const focus = this.navigation === 0 ? undefined : this.focusedBody?.data.id;
		this.coverageWatch.sync(
			inView,
			this.tripOpen ||
				this.datingNavigation === this.navigation ||
				isExtrasolarObjectId(focus ?? this.initialView.id)
		);
	}

	private readonly onKeyDown = (e: KeyboardEvent): void => {
		if (!this.keyboard.isEnabled()) return;
		if (e.ctrlKey || e.metaKey || e.altKey) return;
		const step = (e.shiftKey ? 4 : 1) * KEY_ROTATE_RAD;
		let azimuth = 0;
		let polar = 0;
		let dolly = 1;
		switch (e.key) {
			case 'ArrowLeft':
				azimuth = step;
				break;
			case 'ArrowRight':
				azimuth = -step;
				break;
			case 'ArrowUp':
				polar = step;
				break;
			case 'ArrowDown':
				polar = -step;
				break;
			case '+':
			case '=':
				dolly = KEY_ZOOM_FACTOR;
				break;
			case '-':
			case '_':
				dolly = 1 / KEY_ZOOM_FACTOR;
				break;
			default:
				return;
		}
		e.preventDefault();
		this.renderer?.nudgeCamera(azimuth, polar, dolly);
	};

	// Reclaiming a backgrounded mobile tab drops the GL context (and can kill
	// workers). preventDefault opts into the browser's own restore on tab return.
	private readonly onContextLost = (e: Event): void => {
		e.preventDefault();
		console.warn('[scene] WebGL context lost');
		this.renderer?.pause();
		clearTimeout(this.lostPanelTimer);
		this.lostPanelTimer = setTimeout(() => {
			this.contextLost = true;
			this.emit('contextlost');
		}, CONTEXT_LOST_PANEL_DELAY_MS);
	};

	private readonly onContextRestored = (): void => {
		console.warn('[scene] WebGL context restored');
		clearTimeout(this.lostPanelTimer);
		this.contextLost = false;
		this.renderer?.handleContextRestored();
		// Context loss often coincides with dead workers, which onVisibility
		// skips while the context is lost — so probe here too.
		void this.renderer?.recoverWorkersIfDead(RESTORE_PING_TIMEOUT_MS);
		this.emit('contextrestored');
	};

	// OS-killed workers fire no event; probe on tab-return to recover frozen clouds.
	private readonly onVisibility = (): void => {
		if (document.visibilityState !== 'visible') return;
		if (this.renderer?.isContextLost()) return;
		void this.renderer?.recoverWorkersIfDead();
	};

	/**
	 * Fly the camera to a body, or to a named feature on one. Resolves when the
	 * flight lands. Whatever the target leaves out the map frames itself, so
	 * `{ body }` alone is the ordinary way to move. A body the map has not
	 * loaded is loaded first. The clock stays where the host set it.
	 */
	async flyTo(target: CameraTarget): Promise<void> {
		const body = this.targetBody(target);
		if (target.feature) return this.toFeature(body, target.feature, 'frame');
		// Always with a distance: told to fly to a body and nothing more, the
		// focus controller re-aims without approaching, and the host asked to be
		// taken there.
		const arrival = await this.goTo(body, {
			clock: 'keep',
			view: () => ({
				distance: this.framing(target, body),
				latitude: target.lat,
				longitude: target.lon
			})
		});
		if (arrival.outcome === 'failed') throw arrival.error;
		return this.settled(arrival.flightMs);
	}

	/**
	 * @internal
	 * The one way to navigate to an object. It runs these steps in order, so
	 * that no caller can skip one: move the clock to a date the object has a
	 * place at, wait for the data of that date, add the object to the scene,
	 * place it, then give it the focus and move the camera.
	 *
	 * An object with no place takes the focus all the same: it has a page. The
	 * camera stays where it is.
	 *
	 * A load that fails is an outcome like the others, not a rejection: most
	 * callers do not wait on the navigation, and a rejection there is a click
	 * that does nothing and says nothing. It is the outcome only when the
	 * object is what the failure cost. A zone the object is not in can fail,
	 * and the navigation goes on.
	 */
	async goTo(id: string, options: GoToOptions = {}): Promise<Arrival> {
		const token = ++this.navigation;
		this.datingNavigation = token;
		try {
			return await this.travel(id, options, token);
		} finally {
			if (this.datingNavigation === token) this.datingNavigation = null;
		}
	}

	/** The steps of {@link goTo}, as navigation `token`. */
	private async travel(id: string, options: GoToOptions, token: number): Promise<Arrival> {
		const superseded = (): boolean => token !== this.navigation || options.cancelled?.() === true;
		const coverage = (): Promise<CoverageWindow[]> =>
			coverageOf(id).catch((e) => {
				console.warn(`[map] goTo ${id}: no coverage to read, the clock stays:`, e);
				return [];
			});

		// Measured before the clock moves: after it, the camera is far from
		// where the focused body went.
		const distanceBefore = this.cameraDistance();
		let clockMoved: Arrival['clockMoved'];
		let jump = 0;
		const gone = (): Arrival => ({
			outcome: 'superseded',
			clockMoved: jump === this.clock.jumps ? clockMoved : undefined,
			flightMs: 0
		});
		let windows: CoverageWindow[] | null = null;
		// The scene stays at the old date while the data of the new one loads.
		let release = (): void => {};
		let span: CoverageWindow | null = null;
		if (options.clock !== 'keep') {
			windows = await coverage();
			if (!isExtrasolarObjectId(id)) span = await ephemerisSpan().catch(() => null);
			if (superseded()) return gone();
		}
		const from = options.at ?? this.clock.jd;
		const to = (windows && nearestCoveredJd(windows, from)) ?? from;
		if (to !== this.clock.jd) {
			release = this.renderer?.holdDate() ?? release;
			this.boundClock();
			void this.clock.jumpTo(to);
		}
		if (to !== from) {
			jump = this.clock.jumps;
			clockMoved = { from, to };
			// Nothing to play on to past an end of the ephemeris.
			const { timeScale } = this.clock;
			if (span && (timeScale > 0 ? from >= span[1] : from <= span[0])) this.clock.pause();
		}
		if (options.at === undefined && !isExtrasolarObjectId(id)) this.datingNavigation = null;

		let renderer: SceneRenderer | null;
		// The first load that failed on the way.
		let loadError: unknown;
		const note = (error: unknown): void => {
			loadError ??= error;
		};
		const failed = (): Arrival => {
			console.warn(`[map] goTo ${id}: its data did not load:`, loadError);
			return { outcome: 'failed', error: loadError, clockMoved, flightMs: 0 };
		};
		try {
			await this.open(id).catch(() => {
				/* reported by the error effect */
			});
			const date = jdToDate(this.clock.jd);
			// An object of another star is placed from its record alone.
			if (!isExtrasolarObjectId(id)) await this.ctx.ready(date).catch(note);
			await this.ctx.ensureBody(id, date).catch(note);
			renderer = await this.rendering();
		} finally {
			release();
		}
		if (superseded()) return gone();
		const body = this.ctx.getBody(id);
		if (!body || !renderer) {
			if (loadError !== undefined) return failed();
			console.warn(`[map] goTo ${id}: not an object of this map`);
			return { outcome: 'missing', clockMoved, flightMs: 0 };
		}

		const placed = renderer.placeOf(body) !== null;
		if (!placed && loadError !== undefined) {
			windows ??= await coverage();
			if (superseded()) return gone();
			// The export gives it a place at this date: the failed load is why it has none.
			if (nearestCoveredJd(windows, this.clock.jd) === this.clock.jd) return failed();
		}

		options.commit?.(body);
		if (placed) {
			const view = options.view?.(body) ?? {};
			const distance =
				view.distance ?? (body.data.radiusKm > 0 ? this.framing({}, id) : distanceBefore);
			let flightMs = 0;
			switch (options.camera ?? 'fly') {
				case 'fly':
					flightMs = renderer.focusOnBody(id, distance, view.latitude, view.longitude);
					break;
				case 'cut':
					renderer.snapToBody(
						id,
						view.latitude ?? DEFAULT_FRAMING_LAT,
						view.longitude ?? DEFAULT_FRAMING_LON,
						distance,
						view.angles && lookOf(view.angles)
					);
					break;
				case 'pan':
					flightMs = renderer.focusOnBody(id);
					break;
				case 'none':
			}
			return { outcome: 'placed', body, clockMoved, flightMs };
		}

		// No place: it takes the focus, and the camera stays off it.
		renderer.focusOnBody(id);
		windows ??= await coverage();
		if (windows.length > 0) {
			// The export gives it a place at this date and it has none. A fast clock
			// can run past a coverage edge while the data loads, which is no fault.
			if (options.clock !== 'keep' && nearestCoveredJd(windows, this.clock.jd) === this.clock.jd) {
				console.error(
					`[map] goTo ${id}: no place at jd ${this.clock.jd} (${body.unplaced}), inside its coverage`
				);
			}
			return { outcome: 'unplaced', body, clockMoved, flightMs: 0 };
		}
		return { outcome: 'nowhere', body, clockMoved, flightMs: 0 };
	}

	/** The renderer, once the map draws. Null when it never will. */
	private rendering(): Promise<SceneRenderer | null> {
		return new Promise((resolve) => {
			const check = (): void => {
				if (this.renderer) resolve(this.renderer);
				else if (this.webglError || this.ctx.error) resolve(null);
				else nextPoll(check);
			};
			check();
		});
	}

	/** Turn to a feature on the body already framed, without travelling to it.
	 *  This is the move a click on its label makes. On another body the camera
	 *  flies to the feature, as {@link SpaceMap.flyTo} does. Resolves when the
	 *  camera comes round. */
	panTo(target: FeatureTarget): Promise<void> {
		return this.toFeature(this.targetBody(target), target.feature, 'turn');
	}

	/**
	 * Put the camera at a place at once, with no flight. Use it to restore a
	 * stored view. A body that the map has not loaded loads first. The promise
	 * resolves one frame after the camera is in its place. It rejects when the
	 * data of the body does not load. A later move stops this move.
	 */
	async jumpTo(target: JumpTarget): Promise<void> {
		const body = this.targetBody(target);
		const resident =
			this.placedNow(body) && (target.facing === undefined || this.placedNow(target.facing));
		if (resident) {
			// The moves before this one stop.
			this.navigation++;
		} else {
			const loading = this.goTo(body, { clock: 'keep', camera: 'none' });
			const token = this.navigation;
			const arrival = await loading;
			if (arrival.outcome === 'failed') throw arrival.error;
			if (arrival.outcome !== 'placed' || token !== this.navigation) return;
		}
		this.snap(target, body);
		return this.settled(0);
	}

	/** @internal Whether the halo of the object `id` is on screen now. */
	haloOnScreen(id: string): boolean {
		return this.renderer?.haloOnScreen(id) ?? false;
	}

	/** Whether `id` is in the scene, with a place at the date it shows. */
	private placedNow(id: string): boolean {
		const body = this.ctx.getBody(id);
		return !!body && !!this.renderer?.placeOf(body);
	}

	/** The placement of {@link jumpTo}, on a body in the scene. */
	private snap(target: JumpTarget, body: string): void {
		if (target.facing !== undefined) {
			this.snapToBodyFacing(
				body,
				target.facing,
				target.elevationDeg ?? 0,
				this.framing(target, body)
			);
			this.renderer?.setLook(lookOf(target));
			return;
		}
		if (target.feature) {
			const { featureId, lat, lon, diameterM } = target.feature;
			this.focusOnFeature(body, featureId, lat, lon, diameterM, 'snap', null, lookOf(target));
			return;
		}
		const camera = this.getCamera();
		this.snapToBody(
			body,
			target.lat ?? camera?.lat ?? DEFAULT_FRAMING_LAT,
			target.lon ?? camera?.lon ?? DEFAULT_FRAMING_LON,
			this.framing(target, body),
			target
		);
	}

	/** Where the camera is now. Null before the first frame, and while nothing
	 *  is focused. */
	getCamera(): CameraState | null {
		const renderer = this.renderer;
		const body = this.cameraBody?.data.id;
		if (!renderer || body === undefined) return null;
		const { latitude, longitude, distance } = renderer.getCameraState();
		return {
			body,
			lat: latitude,
			lon: longitude,
			distanceKm: sceneToKm(distance),
			...anglesOf(renderer.getLook())
		};
	}

	// -- what is drawn ----------------------------------------------------------

	/**
	 * Switch a layer on or off. The change is a drawing decision and lands on
	 * the next frame: nothing is fetched, whatever is switched on.
	 *
	 * That is the other half of the `layers` option, which is a downloading
	 * decision — a layer switched off there is never fetched, so switching it
	 * back on here shows nothing. Switch off at open time what the map is not
	 * for, and switch here what the reader is to have a say in.
	 */
	setLayerVisible(id: MapLayerId, visible: boolean): this {
		this.ctx.layers.setVisible(id, visible);
		return this;
	}

	isLayerVisible(id: MapLayerId): boolean {
		return this.ctx.layers.isVisible(id);
	}

	/** Every layer id, so a switcher can be built without spelling them out. */
	getLayers(): MapLayerId[] {
		return [...MAP_LAYERS];
	}

	/** Earth's satellites and its debris ride one point cloud, so leaving one
	 *  kind out means repacking it. Everything else is decided per frame. */
	private onLayerChange(): void {
		for (const parentId of this.ctx.bodies.spacecraftByParent.keys()) {
			this.ctx.bodies.dirtySpacecraftGroups.add(parentId);
		}
		this.ctx.bodies.minorBodyVersion++;
		this.emit(
			'layerschange',
			MAP_LAYERS.filter((id) => this.ctx.layers.isVisible(id))
		);
	}

	// -- what the reader may do -------------------------------------------------

	/**
	 * Replace the reader's limits, whole. What the new set leaves out is
	 * unrestricted again, so `setLimits({})` lifts them all.
	 *
	 * Limits gate reader input only: a flight or a jump lands where it was told
	 * to, and the reader's next gesture brings the camera back inside.
	 */
	setLimits(limits: CameraLimits): this {
		this.limits = { ...limits };
		this.applyLimits();
		return this;
	}

	/** The limits as they stand. */
	getLimits(): CameraLimits {
		return { ...this.limits };
	}

	/** How near the map lets the camera come to what it orbits, where the
	 *  camera is now, whatever {@link SpaceMap.setLimits} adds. Null while
	 *  nothing is focused. */
	getClosestApproach(): ClosestApproach | null {
		return this.renderer?.groundUnderCamera() ?? null;
	}

	private applyLimits(): void {
		const l = this.limits;
		const band: CameraBand = {};
		if (l.minDistanceKm !== undefined) band.minDistance = kmToScene(l.minDistanceKm);
		if (l.maxDistanceKm !== undefined) band.maxDistance = kmToScene(l.maxDistanceKm);
		if (l.minLat !== undefined) band.minLat = l.minLat;
		if (l.maxLat !== undefined) band.maxLat = l.maxLat;
		if (l.minLon !== undefined) band.minLon = l.minLon;
		if (l.maxLon !== undefined) band.maxLon = l.maxLon;
		const restricted = Object.keys(band).length > 0;
		this.renderer?.setCameraLimits(restricted ? band : null, l.bodies ?? null);
	}

	private applyGestures(): void {
		const cooperative = this.cooperativeGestures.isEnabled();
		this.cooperative?.setEnabled(cooperative);
		const renderer = this.renderer;
		if (!renderer) return;
		renderer.setDragEnabled(this.dragRotate.isEnabled());
		renderer.setZoomEnabled(this.scrollZoom.isEnabled());
		renderer.setBodySelectEnabled(this.bodySelect.isEnabled());
		renderer.setFeatureSelectEnabled(this.featureSelect.isEnabled());
		renderer.setStarSelectEnabled(this.starSelectEnabled);
		renderer.setCooperativeTouch(cooperative);
	}

	/** @internal Whether a click on a star takes the focus, as a click on a
	 *  body does. */
	setStarSelectEnabled(enabled: boolean): void {
		this.starSelectEnabled = enabled;
		this.renderer?.setStarSelectEnabled(enabled);
	}

	/** @internal Changes with each navigation that starts. */
	get navigationId(): number {
		return this.navigation;
	}

	/** End a {@link goTo} still on its way as superseded: the reader or the host
	 *  moved on. */
	private dropNavigation(): void {
		this.navigation++;
	}

	/** @internal The ends of the open trip that are chosen; none without a trip.
	 *  A trip owns its dates: with both ends the clock is not bounded, since an
	 *  arrival can be thousands of years on. The page sets them before the
	 *  renderer can be up. */
	setTripEnds(ids: readonly string[]): void {
		this.tripPins = ids.filter(isExtrasolarObjectId);
		this.tripOpen = ids.length === 2;
		this.renderer?.setPinnedBodies(this.tripPins);
		this.ctx.visibility.setTripEnds(ids);
	}

	/** A wheel the page is to keep never reaches the orbit controls, and is not
	 *  cancelled, so the page scrolls as it would over any other element. A
	 *  pinch over the map is never the page's. */
	private readonly onWheelCapture = (e: WheelEvent): void => {
		// With zoom off the wheel is the page's anyway; a hint to hold ctrl would
		// promise a zoom that never comes.
		if (!this.scrollZoom.isEnabled()) return;
		if (this.cooperative && !this.cooperative.allowsWheel(e)) {
			e.stopPropagation();
			return;
		}
		// A trackpad pinch is a wheel with ctrl held. The orbit controls skip the
		// wheel mid-drag and while the camera is held, and a control over the map
		// has no wheel of its own, so unclaimed here it would zoom the page.
		if (e.ctrlKey) e.preventDefault();
	};

	/** A page zoomed from the map could not be zoomed back from it: every
	 *  pinch on the canvas is the camera's. */
	private readonly onPageZoom = (e: Event): void => {
		e.preventDefault();
	};

	/** One finger is the page's; the orbit controls already ignore it, so this
	 *  is only here to say why nothing moved. */
	private readonly onTouchMove = (e: TouchEvent): void => {
		this.cooperative?.allowsTouchDrag(e.touches.length);
	};

	private toFeature(body: string, feature: FeatureRef, move: 'turn' | 'frame'): Promise<void> {
		const { featureId, lat, lon, diameterM } = feature;
		return this.settled(this.focusOnFeature(body, featureId, lat, lon, diameterM, move));
	}

	/** The focus controller reports how long its move takes. One frame past
	 *  that: the camera is placed during the render after the move ends, so a
	 *  host reading it the moment the flight is over would be a frame behind. */
	private settled(ms: number): Promise<void> {
		return new Promise((resolve) => {
			setTimeout(() => requestAnimationFrame(() => resolve()), ms);
		});
	}

	/** A move with no body named moves around the one already focused. */
	private targetBody(target: CameraTarget): string {
		const body = target.body ?? this.focusedBody?.data.id;
		if (body === undefined) throw new Error('spacemap: no body to move to, and none focused');
		return body;
	}

	/** Camera distance in scene units: what was asked for, else a distance that
	 *  frames the body, else where the camera already is. */
	private framing(target: CameraTarget, id: string): number {
		if (target.distanceKm !== undefined) return kmToScene(target.distanceKm);
		const body = this.ctx.getBody(id);
		if (body && body.data.radiusKm > 0) return minCameraDistance(body) * 5;
		return this.cameraDistance();
	}

	/** How far the camera is from what it orbits, in scene units. */
	private cameraDistance(): number {
		return this.renderer?.getCameraState().distance ?? DEFAULT_ZOOM;
	}

	/** @internal */
	focusOnBody(id: string, zoom?: number, latitude?: number, longitude?: number): number {
		this.dropNavigation();
		// A caller can ask for focus while the scene is still mounting: hold the
		// ask, and mount applies it.
		if (!this.renderer) {
			this.pendingFocusId = id;
			return 0;
		}
		return this.renderer.focusOnBody(id, zoom, latitude, longitude);
	}

	/** @internal Instantly focus + frame a body (no fly) — for deep links whose
	 *  target loaded after the initial render settled on the placeholder parent. */
	snapToBody(
		id: string,
		latitude: number,
		longitude: number,
		zoom: number,
		angles: CameraAngles = {}
	): void {
		this.renderer?.snapToBody(id, latitude, longitude, zoom, lookOf(angles));
	}

	/** @internal Snap focus onto a body, the camera on the line to another
	 *  body and looking away from it. */
	snapToBodyFrom(id: string, fromId: string, distance: number): void {
		this.renderer?.snapToBodyFrom(id, fromId, distance);
	}

	/** @internal Snap focus onto a body, framed looking toward another body (e.g.
	 *  the Sun) above the ecliptic. False when either has no place. `subjectId`
	 *  keeps the focus, on a body with no place to frame. */
	snapToBodyFacing(
		id: string,
		towardId: string,
		elevationDeg: number,
		distance: number,
		subjectId?: string
	): boolean {
		return (
			this.renderer?.snapToBodyFacing(id, towardId, elevationDeg, distance, subjectId) ?? false
		);
	}

	/**
	 * @internal Where a move to the target of a trip between two systems takes
	 * the camera, as the `view` of {@link goTo}. The camera goes out until both
	 * ends are on screen, clear of `insets`, which the page covers. `ringKm` is the
	 * widest ring at a star of the trip. Null when the camera can stay where it
	 * is, because it already shows the trip or because an end has no place.
	 */
	tripView(
		originId: string,
		targetId: string,
		insets: ScreenInsets,
		ringKm = 0
	): GoToOptions['view'] | null {
		return this.vantageView(this.renderer?.tripVantage(originId, targetId, insets, ringKm));
	}

	/**
	 * @internal As {@link tripView}, for a trip that stays inside one system. The
	 * camera goes where `ball` is on screen, seen from above the plane that a link
	 * to the target is framed by.
	 */
	tripBallView(targetId: string, ball: TripBall, insets: ScreenInsets): GoToOptions['view'] | null {
		const normal = this.ctx.exoplanets.planeNormal(targetId);
		const { centerId, radiusKm } = ball;
		return this.vantageView(
			this.renderer?.ballVantage(targetId, centerId, radiusKm, normal, insets)
		);
	}

	private vantageView(vantage: TripVantage | null | undefined): GoToOptions['view'] | null {
		const renderer = this.renderer;
		if (!renderer || !vantage || vantage.kept) return null;
		return (body) => renderer.viewFrom(body.data.id, vantage.offset) ?? {};
	}

	/** @internal Move the camera onto a surface feature, its host becoming the
	 *  body it orbits. `turn` turns to it from where the camera is, or from
	 *  another body flies to a standoff over it. `frame` flies to that standoff
	 *  and `snap` is there at once, at `view` when a link carries one and
	 *  `look` turned. The standoff scales with the feature, floored and capped
	 *  so it never collapses or overshoots. */
	focusOnFeature(
		bodyId: string,
		featureId: number | null,
		lat: number,
		lon: number,
		diameterM: number,
		move: 'turn' | 'frame' | 'snap' = 'turn',
		view: CameraView | null = null,
		look?: LookAngles
	): number {
		const hostBody = this.ctx.getBody(bodyId);
		if (!hostBody) return 0;
		const zoom = featureStandoff(diameterM, effectiveRadiusKm(hostBody.data));
		const anchor: FeatureAnchor = { hostId: bodyId, featureId, lat, lon, diameterM };
		return this.featureMove(anchor, zoom, move, view, look);
	}

	/** @internal Fly to `height` scene units over a surface feature, wherever
	 *  the camera is: the standoff {@link focusOnFeature} frames it at when
	 *  left out. A turn from over its host would only aim the view at it. */
	frameFeature(anchor: FeatureAnchor, height?: number): number {
		const hostBody = this.ctx.getBody(anchor.hostId);
		if (!hostBody) return 0;
		const zoom = height ?? featureStandoff(anchor.diameterM, effectiveRadiusKm(hostBody.data));
		return this.featureMove(anchor, zoom, 'frame');
	}

	private featureMove(
		anchor: FeatureAnchor,
		zoom: number,
		move: 'turn' | 'frame' | 'snap',
		view: CameraView | null = null,
		look?: LookAngles
	): number {
		// The host takes the focus inside, and that is a move onto the feature.
		this.movingToFeature = true;
		try {
			return this.renderer?.focusOnFeature(anchor, zoom, move, view, look) ?? 0;
		} finally {
			this.movingToFeature = false;
		}
	}

	/** @internal Fly to `height` scene units over the ground the probe `id`
	 *  stands on, wherever the camera is: a move to it from over that ground
	 *  would only aim the view at it. Null when `id` is not on the ground. */
	frameLanded(id: string, height: number): number | null {
		return this.renderer?.frameLanded(id, height) ?? null;
	}

	/** @internal Scene units from the camera to the seat of a surface feature,
	 *  or to the probe `id` while it stands on the ground: what tells whether
	 *  the camera is on either, where its distance to the body it orbits, the
	 *  host's centre, cannot. Null for anything else, and with no place. */
	groundRange(target: string | FeatureAnchor): number | null {
		return this.renderer?.groundRange(target) ?? null;
	}

	/** @internal Re-aim at `body` without the focus handshake — for browser history. */
	setFocusTarget(body: PositionedBody, camPos?: Vec3): void {
		this.renderer?.setFocusTarget(body, camPos);
	}

	/** Where the camera is and what it orbits, as anchors a host can store,
	 *  change and hand back to {@link holdCamera}. Null before the first frame
	 *  or while nothing is focused. */
	getPose(): CameraPose | null {
		const renderer = this.renderer;
		const body = this.cameraBody?.data.id;
		if (!renderer || body === undefined) return null;
		return {
			position: { body, offsetKm: sceneToEcliptic(renderer.cameraOffsetFromFocus()) },
			target: { body }
		};
	}

	/** Take the camera off the map's own controls and place it yourself. The
	 *  focused body still decides what is drawn in detail, so hold and focus
	 *  the same body when you move in close. */
	holdCamera(): CameraHold {
		const renderer = this.renderer;
		if (!renderer) throw new Error('SpaceMap is not mounted');
		// Two things cannot drive one camera, so taking the hold again retires
		// the one before it: that handle reports it no longer has the camera and
		// stops writing poses nothing would apply. The renderer is already
		// holding, so the camera itself never goes back to the controls between
		// the two.
		this.retireCameraHold?.();
		renderer.holdCamera();
		let held = true;
		const retire = (): void => {
			held = false;
		};
		this.retireCameraHold = retire;
		return {
			get held() {
				return held;
			},
			set: (pose: CameraPose) => {
				if (held) renderer.setHeldPose(pose);
			},
			release: () => {
				if (!held) return;
				retire();
				this.retireCameraHold = null;
				renderer.releaseCamera();
			}
		};
	}

	// -- drawing ----------------------------------------------------------------

	/** Pin the host's own element to a place on the map. It is drawn in the
	 *  map's label layer, so it pans with the scene and is removed with it. */
	addMarker(options: MarkerOptions): Marker {
		return this.track(new MarkerExtension(options, this.requireCanvas()));
	}

	/** Draw a line on the map. Its points are measured from an anchor, so a
	 *  line round a body travels with it. */
	addPolyline(options: PolylineOptions): Polyline {
		return this.track(new PolylineExtension(options));
	}

	/** Draw an area on the map, measured from an anchor like a line. It is
	 *  filled in its own colour unless the host says otherwise. */
	addPolygon(options: PolygonOptions): Polygon {
		return this.track(new PolygonExtension({ fill: options.color ?? '#ffffff', ...options }));
	}

	/** Draw a circle round a place — an orbit's reach, a distance from a body.
	 *  It is a ring rather than a disc unless the host asks for a fill, since
	 *  what it is drawn round is usually the point. */
	addCircle(options: CircleOptions): Circle {
		return this.track(new CircleExtension(options));
	}

	/** Write a word at a place, in the map's own way of drawing one. A marker
	 *  is for an element the host has styled itself. */
	addLabel(options: LabelOptions): Label {
		return this.track(new LabelExtension(options, this.requireCanvas()));
	}

	/** Draw a picture at a place. It holds its size on screen wherever the
	 *  camera goes. */
	addIcon(options: IconOptions): Icon {
		return this.track(new IconExtension(options, this.requireCanvas()));
	}

	/** Draw a line on a body's surface, following its curve and turning with
	 *  it. The places are longitude and latitude, as the flat map's are. */
	addSurfacePolyline(options: SurfacePolylineOptions): SurfaceShape {
		return this.track(new SurfaceShapeExtension(options));
	}

	/** Draw an area on a body's surface. It is filled in its own colour unless
	 *  the host says otherwise, and closes itself. */
	addSurfacePolygon(options: SurfacePolygonOptions): SurfaceShape {
		return this.track(
			new SurfaceShapeExtension({ fill: options.color ?? '#ffffff', ...options, closed: true })
		);
	}

	/** Draw a cap on a body's surface: a footprint, a range, a horizon. */
	addSurfaceCircle(options: SurfaceCircleOptions): SurfaceShape {
		return this.addSurfacePolygon({
			...options,
			points: smallCircle(options.center, this.capRadiusDeg(options), options.steps)
		});
	}

	/** Remove every drawing the host has added, leaving the map itself alone.
	 *  Objects the host has put on the map are not drawings and stay;
	 *  {@link objects}.clear() takes those. */
	clearDrawings(): void {
		this.renderer?.extensions.clear((extension) => extension instanceof MapObjectExtension);
	}

	/**
	 * Put the host's own pictures on a body the map already knows, in place of
	 * the ones the export publishes: a surface map, lights for the unlit side,
	 * a cloud layer. Each is a URL, and what is left out stays the map's own,
	 * so `setBodyAppearance(id, {})` gives the body its own imagery back.
	 *
	 * A picture given here is what the body wears at every distance. The map's
	 * own imagery is chosen by how much of the screen the body fills, and there
	 * is nothing to choose once a host has said what it looks like.
	 */
	setBodyAppearance(id: string, appearance: BodyAppearance): this {
		this.requireRenderer().setBodyAppearance(id, appearance);
		return this;
	}

	/**
	 * Keep these bodies in sight from however far: named, with their orbits,
	 * where the map would let a small or distant one drop out and would give
	 * its name up to a bigger neighbour's. A hidden layer does not take them
	 * either. An id the map has not loaded yet is pinned once it has. Each call
	 * replaces the last; an empty list gives the map its own judgement back.
	 *
	 * A moon is only drawn inside the system the camera is in, pinned or not:
	 * pin its planet to mark it from outside.
	 */
	setPinnedBodies(ids: readonly string[]): this {
		this.requireRenderer().setPinnedBodies(ids);
		return this;
	}

	/** A cap's radius as an angle, from whichever of the two ways the host gave
	 *  it. A radius in kilometres needs the body's own radius, which an
	 *  unloaded body has not published yet. */
	private capRadiusDeg(options: SurfaceCircleOptions): number {
		if (options.radiusDeg !== undefined) return options.radiusDeg;
		const bodyRadiusKm = this.getBody(options.body)?.radiusKm;
		if (options.radiusKm !== undefined && bodyRadiusKm) {
			return (options.radiusKm / bodyRadiusKm) * (180 / Math.PI);
		}
		return 1;
	}

	/** Add a drawing and hand it the way back out. */
	private track<T extends Extension & { bind(removeSelf: () => void): void }>(drawing: T): T {
		const renderer = this.requireRenderer();
		drawing.bind(() => renderer.extensions.remove(drawing));
		renderer.extensions.add(drawing);
		return drawing;
	}

	private requireCanvas(): HTMLCanvasElement {
		const canvas = this.canvas;
		if (!canvas) throw new Error('SpaceMap is not mounted');
		return canvas;
	}

	private requireRenderer(): SceneRenderer {
		const renderer = this.renderer;
		if (!renderer) throw new Error('SpaceMap is not mounted');
		return renderer;
	}

	setNorthReference(id: string | null): void {
		this.renderer?.setNorthReference(id);
	}

	/** @internal Turn the view round the centre of the screen until north is up. */
	resetNorth(): void {
		this.renderer?.resetNorth();
	}

	setUserLocation(latitude: number, longitude: number): void {
		this.renderer?.setUserLocation(latitude, longitude);
	}

	clearUserPromoted(): void {
		this.renderer?.clearUserPromoted();
	}

	/** @internal */
	setSelectedFeature(featureId: number | null): void {
		this.renderer?.setSelectedFeature(featureId);
	}

	/** @internal Draw the trip the planner is showing, and whatever it is being
	 *  chosen from. */
	setTravelPath(
		plan: LabelledPath | null,
		options: readonly LabelledPath[] = [],
		hazards: readonly LabelledHazard[] = [],
		steps: readonly PathStep[] = []
	): void {
		this.renderer?.setTravelPath(plan, options, hazards, steps);
	}

	/** @internal Draw (or clear) the orbits the travel panel's ends are being
	 *  picked in, round their live bodies. `frame` names the ring being
	 *  interacted with, for the camera to put on screen. */
	setOrbitPreview(
		previews: readonly OrbitPreview[],
		frame: { bodyId: string; radiusKm: number } | null
	): void {
		this.renderer?.setOrbitPreview(previews, frame);
	}

	/** @internal */
	setTravelHover(id: string | null): void {
		this.renderer?.setTravelHover(id);
	}

	/** @internal Look at a place on the trip, which is usually nowhere near a body. */
	focusOnPathPoint(centerId: string, rKm: readonly [number, number, number]): void {
		this.renderer?.focusOnPathPoint(centerId, rKm);
	}

	/** @internal Follow a place along the trip without re-framing — for a
	 *  dragged clock. */
	trackPathPoint(centerId: string, rKm: readonly [number, number, number]): void {
		this.renderer?.trackPathPoint(centerId, rKm);
	}

	/** Stop drawing while opaque UI covers the map. */
	setCovered(covered: boolean): void {
		this.renderer?.setCovered(covered);
	}
}
