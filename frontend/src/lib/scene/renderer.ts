import {
	AmbientLight,
	ArrowHelper,
	CanvasTexture,
	Color,
	CubeTexture,
	DirectionalLight as DirectionalLightClass,
	type DirectionalLight,
	Group,
	type Material,
	Mesh,
	PerspectiveCamera as PerspectiveCameraClass,
	type PerspectiveCamera,
	PlaneGeometry,
	type PointLight,
	Raycaster,
	Scene as SceneClass,
	type Scene,
	ShadowMaterial,
	Sprite,
	SpriteMaterial,
	TextureLoader,
	TOUCH,
	Vector2,
	MathUtils,
	Quaternion,
	Vector3,
	type WebGLRenderer
} from 'three';
import type { ThrottledCSS2DRenderer } from '#lib/scene/label/throttled-renderer.ts';
import type { LabelledPath, PathStep } from '#lib/travel/labelled-path.ts';
import type { LabelledHazard } from '#lib/travel/hazards.ts';
import type { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { AutoExposure, type MeteredSource } from '#lib/scene/exposure/auto-exposure.ts';
import { DAY_EXPOSURE, SUN_ILLUMINANCE_LX } from '#lib/scene/exposure/units.ts';
import { EXPOSURE_UNIFORMS } from '#lib/scene/exposure/uniforms.ts';
import { setBloomLaw } from '#lib/scene/setup/bloom-high-pass.ts';
import type { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import {
	LEVEL_LOOK,
	LookOrbitControls,
	type LookAngles,
	type LookGround
} from './camera/look-controls';
import { cartesianToSpherical, sphericalToCartesian } from '#lib/math/spherical.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import {
	DEFAULT_FOCUS_ID,
	DEFAULT_FRAMING_LAT,
	DEFAULT_FRAMING_LON,
	DEFAULT_ZOOM
} from './framing';
import {
	effectiveRadiusKm,
	ObjectType,
	type FeatureAnchor,
	type PositionedBody
} from '#lib/types/objects.ts';
import { featureSeat } from './position/feature-seat';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
import { AU_SCALE, kmToScene, sceneToKm } from '#lib/math/units.ts';
import { f64dist } from '#lib/scene/animation/math.ts';
import { TRAVEL_SYSTEM_PREFETCH_MULTIPLIER } from '#lib/scene/visibility/thresholds.ts';
import { EARTH_ID, SUN_ID } from '#lib/constants.ts';
import {
	bootThree,
	CAMERA_FAR_DEFAULT,
	CAMERA_MAX_DISTANCE,
	SOLAR_MAX_DISTANCE
} from './setup/three-boot';
import { isReversedDepth } from './setup/depth-mode';
import { currentAtmosphereConfig, currentGraphics, type GraphicsOptions } from './graphics';
import {
	cloudVolumePlan,
	dustPlan,
	glowPlan,
	litePlan,
	pointBudget,
	renderPixelRatio,
	starBudget
} from './render-tier';
import { ConstellationSystem } from './constellations/constellations';
import { StarDust } from './dust/star-dust';
import { GlowSky, type SkyboxSource } from './glow/glow-sky';
import { JoinedGlow } from './glow/joined-glow';
import type { MilkyWayGlow } from './glow/milky-way';
import { extrasolarView, type ExtrasolarView } from './focus/star-focus';
import { LiteGalaxySky } from './galaxy-lite/lite-sky';
import { StarlessSky } from './glow/starless';
import { pixelAngle } from './starfield/lens';
import { StarfieldSystem } from './starfield/starfield';
import { deflectionFormat } from './black-hole/deflection-table';
import { BlackHoleLayer } from './black-hole/layer';
import { NEBULA_TREES, NebulaLayer } from './nebulae/nebulae';
import { RowTree } from './starfield/row-tree';
import { ShapeLayer } from './nebulae/shapes';
import type { NebulaColour } from './nebulae/colour';
import { extrasolarIdOf, extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { ExoplanetSystems } from '#lib/scene/exoplanets/systems.ts';
import { ViewPromotion } from '#lib/scene/focus/view-promotion.ts';
import { LABEL_TREES, RenderTreeCandidates } from '#lib/scene/starfield/candidates.ts';
import { systemShown } from './visibility/system-fade';
import { SwitchFade } from './visibility/switch-fade';
import { loadSunLadder } from './visibility/ladder';
import { PointerInteraction } from './interaction/pointer';
import { GpuPickPass } from './interaction/gpu-pick';
import { CameraUpController } from './camera/up-controller';
import {
	buildMajorBodies,
	downgradeBodyMesh,
	isMeshUpgradable,
	upgradeBodyMesh
} from './objects/body/lifecycle';
import { NearbyModels } from './objects/body/nearby-models';
import { applyStarTint } from './objects/sun';
import { getAtmosphereParams } from '#lib/fetch/atmospheres.ts';
import { applyAtmosphereParams, type AtmosphereParams } from './objects/surface/atmosphere';
import { SiteStructures } from './objects/surface/site-structures';
import { AtmosphereDepthPass } from './objects/surface/atmosphere-depth';
import { CloudVolume, cloudVolumeSupport } from './objects/surface/cloud-volume';
import { updateCloudShadow } from './objects/surface/cloud-shadow';
import { restoreCloudNode } from './objects/surface/clouds';
import { syncAnisotropy } from './objects/surface/anisotropy';
import { recordAtmospherePerf } from './perf/atmosphere-governor';
import { loadBodyTexture, unloadBodyTexture } from './objects/body/textures';
import { syncSurfaceMap } from './objects/body/system';
import { hasOwnNames, showsTerrain } from './objects/body/surface-choice';
import { joinAwaitedNutation } from './objects/body/orientation-apply';
import { onSystemsGlobalSettled } from '#lib/fetch/systems-global.ts';
import { BodyAppearances, type BodyAppearance } from './objects/body/appearance';
import { applyOrientation, bodyQuaternion } from '#lib/math/orientation.ts';
import {
	isModelBearing,
	loadBodyModel,
	unloadBodyModel,
	modelUnitScene,
	hasModelSurface,
	modelCenterOffsetScene,
	modelMinRadiusKm,
	modelOuterRadiusKm,
	modelSurfaceRadialKm
} from './objects/body/model';
import { ModelDepthPass } from './objects/body/model-depth';
import {
	AMBIENT_BOOST_INTENSITY,
	AMBIENT_INTENSITY,
	ENV_BASE_INTENSITY,
	SUN_LIGHT_COLOUR,
	SUN_LIGHT_INTENSITY,
	makeEnvMap,
	sunIrradianceFactor
} from './lighting';
import { sceneSettings } from '#lib/scene/settings.svelte.ts';
import type { PointingSpec } from '#lib/math/orientation.ts';
import {
	attachNomenclatureLabels,
	disposeNomenclatureLabels,
	setActiveFeatureLabel
} from './objects/surface/nomenclature';
import { buildTrails } from './objects/body/bulk';
import { makeCircleTexture } from './objects/pointcloud';
import { SystemDataLoader } from './system-data/loader';
import { loadSkybox, loadStarlessSky } from './objects/sky/skybox';
import { SkyboxAdjuster } from './debug/skybox-adjust';
import { CubeSkySource } from '#lib/star-chart/cube-sky.ts';
import { SkyDebugMarkers } from './debug/sky-markers';
import { HaloDebugOverlay } from './debug/halo-overlay';
import { collectDebugStats, type DebugStats } from './debug/stats';
import { PointCloudSystem, type CloudViewInfo } from './pointclouds/system';
import { rebaseTrailLocals, type TrailView } from './objects/trail/refresh';
import { rebaseProbeTrail } from './objects/trail/probe-line';
import { setTrailResolution } from './objects/trail/material';
import { TravelPathOverlay } from './objects/travel/path-overlay';
import { OrbitPreviewOverlay, type OrbitPreview } from './objects/travel/orbit-preview';
// Deep import for the same reason the overlay uses one: the kernel's index also
// re-exports Lambert, the porkchop and the vehicle catalogue.
import { eclipticToScene } from '#lib/math/travel/state.ts';
import { labelScreenRect } from './label/culling';
import {
	updatePositions,
	refreshDeferredTrails,
	probeGivenUp,
	probeLoadsPending
} from './position/update-positions';
import { Placer, turnBody } from './position/placer';
import { SSB_POSITION } from './position/placement';
import { PositionDiagnostics } from './position/diagnostics';
import { updateRingShaders } from './shaders/ring-uniforms';
import { updateAtmosphereShaders } from './shaders/atmosphere-uniforms';
import { collectOccluders, updateEclipseUniforms } from './shaders/eclipse-uniforms';
import { StarLight } from './exoplanets/star-light';
import { updatePlanetshineUniforms } from './shaders/planetshine-uniforms';
import { updateSurfaceAlbedo } from './shaders/surface-albedo-uniforms';
import {
	evaluateEclipseFactor,
	evaluateEclipseLeak,
	setEclipseLeakPhysical
} from './objects/surface/eclipse-shadow';
import { setNightLightLevel } from './objects/surface/night-lights';
import { disposeCloudTiles } from './objects/surface/cloud-tiles';
import { disposeReliefTiles } from './objects/surface/relief-tiles';
import { pointUnderCamera } from './objects/surface/tile-chain';
import { disposeTileOverlay } from './objects/surface/tile-overlay';
import { updateSunShadowLight } from './shaders/sun-shadow-light';
import { updateSphereLOD } from './lod/sphere-lod';
import { bodyLoading, updateTextureLOD } from './lod/texture-lod';
import { calibrationUi } from './perf/calibration-state.svelte';
import {
	isDrawn,
	type BodyObjects,
	type Callbacks,
	type CameraView,
	type InitialView
} from './types';
import type { Vec3 } from './animation/math';
import { type FocusState, FOCUS_DURATION_MS, stepFocusAnimation } from './animation/focus';
import {
	FocusController,
	siteQuat,
	surfaceSite,
	underHalfRadius,
	viewOverSite
} from './focus/controller';
import {
	ballVantage,
	openArea,
	tripVantage,
	type ScreenInsets,
	type TripCamera,
	type TripVantage
} from './focus/trip-view';
import { ProbeCoverageWatch } from './probe-coverage-watch';
import { OutOfRangeNotifier } from './out-of-range-notice';
import { ImpressionNotifier } from './impression-notice';
import { ExtensionRegistry } from './extensions/registry';
import { resolvePose, type CameraPose } from './extensions/camera';
import { passengerFor } from '#lib/fetch/position/probes/passenger.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import {
	LANDED_KEEP_AWAY_KM,
	POINT_MIN_DISTANCE,
	minCameraDistance,
	cameraRadiusKm,
	clampCameraOutsideBody,
	clampCameraToLimits,
	galaxyZoomFloor,
	levelClearanceKm,
	mapClearanceKm,
	reliefRadiiKm,
	smallestRadiusKm,
	surfaceClearanceKm,
	type CameraBand,
	type SurfaceClampContext
} from './visibility/camera-limits';
import {
	DAMPING_FRAME_MS,
	cameraMotionScale,
	frameDamping,
	type MotionGround,
	orbitDamping,
	type MotionScale
} from './camera/motion-scale';
import { renderedSurfaceRadialKm, surfaceDataEpoch } from './position/rendered-surface';
import { surfaceDirection } from './extensions/anchor';
import { collisionParentId } from './state/bodies.svelte';
import { updateBodyVisibility } from './visibility/update';
import { createUserLocationMarker, removeUserLocationMarker } from './user-location/marker';
import { updateUserLocationOcclusion } from './user-location/occlusion';
import type { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { jdToDate } from '#lib/time/jd.ts';
import { advanceFrameTime, frameNow, holdFrameTime } from './animation/frame-time';

/** OrbitControls acts on `touches.ONE` only where it names a one-finger
 *  gesture; anything else leaves the state alone, which is how one finger comes
 *  to do nothing at all. */
const NO_TOUCH_GESTURE = -1 as TOUCH;

/** Depth-far tuning for subsystem views (see {@link SceneRenderer.updateDepthFar}). */
const FAR_MARGIN = 1.2; // headroom past the farthest anchor so its halo isn't clipped
const FAR_MIN = kmToScene(1e6); // floor: never squeeze far below a planetary system's own extent
/** Skip the projection-matrix rebuild until far drifts more than this fraction. */
const FAR_UPDATE_EPS = 0.02;

/** Tight-far regime: camera within ~1 focused-body radius of the surface
 *  (< 2 radii from centre). The Sun leaves the far computation (a scaled proxy
 *  stands in — {@link SceneRenderer.updateSunProxy}) and heliocentric trails
 *  hide. Looser release keeps the trail from flickering at the boundary. */
const TIGHT_FAR_ENGAGE = 2;
const TIGHT_FAR_RELEASE = 2.3;
/** Proxy-Sun distance as a fraction of far. Below 1/FAR_MARGIN, so the proxy
 *  sits beyond every in-system body and depth-sorts behind them (e.g. a moon
 *  transiting the disc). */
const SUN_PROXY_FAR_FRACTION = 0.9;
/** Scratch for the refraction lift in {@link SceneRenderer.updateSunProxy}. */
const _sunLiftDir = new Vector3();
/** Scratch for {@link SceneRenderer.motionGround}. */
const _lookDir = new Vector3();
/** Scratch for `SceneRenderer.clearanceKm` and the radial it is given. */
const _clearanceDir = new Vector3();
const _cameraRadial = new Vector3();
const _bodyOffset = new Vector3();
/** Scratch for {@link SceneRenderer.groundUnderCamera}. */
const _groundDir = new Vector3();

/** Height over the ground, in radii of the body, under which the camera
 *  turns with the body's spin, and over which it holds still and watches it
 *  turn. In between it follows part of the spin. */
const SPIN_FOLLOW_FULL = 0.5;
const SPIN_FOLLOW_NONE = 2;
const _spinNow = new Quaternion();
const _spinStep = new Quaternion();
const _noTurn = new Quaternion();
/** Change in heading, in radians, worth turning the compass for. */
const HEADING_REPORT_STEP = MathUtils.degToRad(0.1);

/** On-screen drift a trail may accumulate before it is rewritten. */
const TRAIL_DRIFT_PX = 0.25;

/** Below this share the skybox does not draw: no pixel shows 1/10,000 of
 *  its brightness. */
const SKY_GONE_SHARE = 1e-4;

/** Focused mounted-model shadow frustum, in model units (× modelUnitScene per
 *  frame). Light at 10 with near 4 / far 28 reaches well past the silhouette
 *  so a grazing-Sun shadow streaking along the light axis isn't clipped. */
const MODEL_SHADOW_DIST = 10;
const MODEL_SHADOW_EXTENT = 4;
const MODEL_SHADOW_NEAR = 4;
const MODEL_SHADOW_FAR = 28;
const MODEL_SHADOW_NORMAL_BIAS = 0.02;

export class SceneRenderer {
	private renderer: WebGLRenderer;
	private composer: EffectComposer;
	private maxSceneSamples: number;
	private atmoDepthPass: AtmosphereDepthPass;
	/** The volumetric clouds, while their option is on. */
	private cloudVolume: CloudVolume | null = null;
	private readonly modelDepthPass = new ModelDepthPass();
	private bloomPass: UnrealBloomPass;
	private labelRenderer: ThrottledCSS2DRenderer;
	private scene: Scene;
	private camera: PerspectiveCamera;
	private controls: LookOrbitControls;
	/** Last {@link cameraMotionScale}; also read by the keyboard nudge. */
	private motionScale: MotionScale = { rotate: 1, translate: 1 };
	private pointerInteraction!: PointerInteraction;
	private gpuPick!: GpuPickPass;

	private canvas: HTMLCanvasElement;
	private ctx: ContextManager;
	private clock: SimClock;
	private callbacks: Callbacks;
	private selectedFeatureId: number | null = null;

	private bodyObjects = new Map<string, BodyObjects>();
	private circleTexture = makeCircleTexture();
	private pointClouds!: PointCloudSystem;
	/** @internal The stars of the Milky Way render tree. */
	readonly starfield: StarfieldSystem;
	private pendingDisc: PositionedBody | null = null;
	private readonly blackHole: BlackHoleLayer;
	private readonly constellations: ConstellationSystem;
	private readonly nebulae: NebulaLayer;
	private readonly nebulaShapes: ShapeLayer;
	/** The planetary system of another star that draws. */
	private readonly exoplanetSystems: ExoplanetSystems;
	/** The halos that the view picks among the stars and galaxies. */
	private readonly viewPromotion: ViewPromotion;
	/** The name trees that the view picks from. */
	private readonly labelTrees: RowTree[];
	private systemData!: SystemDataLoader;
	private readonly positionDiagnostics = new PositionDiagnostics();
	private readonly placer: Placer;
	private clickables: Mesh[] = [];
	private meshToBody = new Map<Mesh, PositionedBody>();
	private hoveredBodyIds = new Set<string>();
	private cullFrameCounter = 0;

	// TODO: expose via UI settings
	hideCappedMoonLabels = false;

	private focusController!: FocusController;
	/** Null until scene setup; fetches each focused probe's coverage lazily. */
	private coverageWatch: ProbeCoverageWatch | null = null;
	private readonly outOfRange: OutOfRangeNotifier;
	private readonly impressionNotice: ImpressionNotifier;
	/** Markers, lines and anything else the host added. */
	readonly extensions = new ExtensionRegistry();
	/** Set while a host drives the camera: the map's own controls, focus
	 *  animation and collision clamps stand down until it is released. */
	private cameraHold: CameraPose | null = null;
	private holdingCamera = false;
	private readonly _tmpV3 = new Vector3();
	private readonly _tmpFeet = new Vector3();
	private readonly surfaceClamps = new Map<string, SurfaceClampContext | undefined>();
	private surfaceClampsFrame = -1;
	private surfaceClampsJd = NaN;
	private nearbyModels!: NearbyModels;
	/** The spin {@link followSpin} last saw, and whose. */
	private spinFrom: { id: string; quat: Quaternion } | null = null;

	/** Where the reader may take the camera. Null is unrestricted, which is what
	 *  the app runs on. */
	private cameraBand: CameraBand | null = null;
	/** Bodies a reader click may focus; null lets it focus anything. */
	private focusableBodies: ReadonlySet<string> | null = null;
	/** The camera has been moved by the reader since the last programmatic
	 *  placement, so the band applies to it. A flight, a jump or a held camera is
	 *  the host's own move and is never pulled back inside. */
	private limitsArmed = false;
	private bodySelectEnabled = true;
	private featureSelectEnabled = true;
	/** Whether a click on a star takes the focus. Off, the stars are out of the
	 *  pick. */
	private starSelectEnabled = false;
	/** Counts the canvas picks. A star that loads after a later pick is dropped. */
	private pickSerial = 0;

	/**
	 * Isolated overlay scene for spacecraft 3D models. Main scene's log depth
	 * buffer collapses inside the focused body's ~10⁻¹⁰-scene-unit bubble and
	 * Z-fights thin structures. The overlay renders the model at unit scale
	 * with a tight near/far, projected to the same on-screen position.
	 */
	private modelScene!: Scene;
	private modelCamera!: PerspectiveCamera;
	private modelLight!: DirectionalLight;
	/** A spacecraft model is resident, so the overlay pass runs and natural-body
	 *  models join it as secondaries (probe/target depth must resolve in one
	 *  pass). Otherwise naturals render mounted in the main scene. */
	private overlayActive = false;
	/** Contact-shadow receiver for landed probes — an invisible `ShadowMaterial`
	 *  plane at the surface, so the rover casts a soft shadow onto the terrain. */
	private modelShadowPlane: Mesh | null = null;
	private readonly _tmpUp = new Vector3();
	private readonly _tmpFwd = new Vector3();
	private readonly _tmpSun = new Vector3();
	private readonly _tmpLeak = new Vector3();
	private readonly _overlaySource: MeteredSource = { luminance: 0, share: 0 };
	private readonly _occluders: BodyObjects[] = [];
	private readonly _planeNormal = new Vector3(0, 0, 1);
	private readonly _modelRaycaster = new Raycaster();
	private readonly _pickNdc = new Vector2();
	/** Debug ±XYZ axis arrows over the focused model; built lazily in the overlay. */
	private showPointingAxes = false;
	private pointingAxes: Group | null = null;

	private cameraUp!: CameraUpController;
	/** The heading last handed to {@link Callbacks.onHeading}. */
	private reportedHeading = 0;
	private skyboxAdjuster!: SkyboxAdjuster;
	/** The skybox as the coarse sky of the star charts in the drawer. */
	private cubeSky!: CubeSkySource;
	private skyDebugMarkers!: SkyDebugMarkers;
	private haloDebug!: HaloDebugOverlay;
	private travelPath!: TravelPathOverlay;
	private orbitPreview!: OrbitPreviewOverlay;
	/** Where the last preview framing flew, so the same transition is never
	 *  restarted by another ask for it. */
	private previewFlyBodyId: string | null = null;
	/** A place on the drawn trajectory the camera is parked on, held in the
	 *  transfer frame's own terms so it can be re-derived as that frame moves. */
	private travelFocus: { centerId: string; local: Vec3 } | null = null;

	private readonly focus: FocusState = {
		focusTruePos: [0, 0, 0],
		focusOriginWorld: [0, 0, 0],
		focusTargetWorld: [0, 0, 0],
		camOriginWorld: null,
		camTargetWorld: null,
		camTargetOffset: null,
		camOriginOffset: null,
		camTargetSpun: null,
		flyQ0: null,
		orbitFly: false,
		arcOrbit: false,
		cameraStaysOnBody: false,
		leavesAim: false,
		aim: null,
		aimLooks: false,
		aimPose: null,
		focusStartTime: 0,
		focusDurationMs: FOCUS_DURATION_MS
	};
	/** JD at which per-frame body positions were last computed. */
	private lastUpdatedJd = NaN;
	/** The next pass places every body, though nothing it watches changed. */
	private placeAgain = false;
	/** The date the bodies are placed for, which trails the clock while no
	 *  frame is drawn. NaN before the first one. */
	get placedJd(): number {
		return this.lastUpdatedJd;
	}
	/** Focused system at the last position update. A change re-runs updatePositions
	 *  even when jd is frozen: out-of-system moons are skipped and left stale, so
	 *  entering their system while paused must recompute them or they render detached. */
	private lastUpdatedSystemId: string | null = null;
	private lastUpdatedActiveSystemId: string | null = null;
	/** Focused landed probe's / surface feature's seat config at the last position update. */
	private lastSeatConfigKey: string | null = null;
	private lastProbeVersion = 0;
	/** Set by {@link dispose}, for loads that land after it. */
	private disposed = false;
	private lastDataVersion = -1;
	/** Live {@link holdDate} calls. */
	private dateHolds = 0;
	/** `clock.jumps` at the last look: a change is a new jump. */
	private seenJumps = 0;
	/** Date of a clock jump whose chunks are on their way, or null. */
	private jumpJd: number | null = null;
	/** A seek left the focus with its data on its way: the pass that has the
	 *  data settles what the seek does to the camera. */
	private seekAwaitsData = false;
	/** Frames rendered; the hidden-body stagger in `updatePositions` keys off it. */
	private frameIndex = 0;
	/** Frames kept rendering after the last invalidation: damping tails and
	 *  label transitions the flags below don't see. */
	private static readonly WAKE_FRAMES = 30;
	/** A render every N idle frames catches what no flag reports (texture
	 *  loads, settings) at a tenth of the cost of rendering every frame. */
	private static readonly IDLE_HEARTBEAT_FRAMES = 10;
	/** Minimum wall time between frames while only the clock moves the scene
	 *  at real-time pace, where consecutive frames are indistinguishable. */
	private static readonly REALTIME_FRAME_MS = 30;
	private wakeUntilFrame = SceneRenderer.WAKE_FRAMES;
	private lastRenderedFrame = 0;
	private lastRenderMs = 0;
	private lastRenderedJd = NaN;
	private lastRenderedFocusKey = '';
	private readonly lastRenderedCamPos = new Vector3(NaN, NaN, NaN);
	private readonly lastRenderedCamQuat = new Quaternion();
	/** Camera and focus at the end of the last drawn frame. A frame that moves
	 *  them is a change. */
	private readonly restCamPos = new Vector3(NaN, NaN, NaN);
	private readonly restCamQuat = new Quaternion();
	private restFocusKey = '';
	/** The map is at rest, and the host knows it. */
	private atRest = false;
	/** Texture, model and label loads in flight for the focused object. */
	private focusLoads = 0;
	private unsubscribeBodiesAdded: (() => void) | null = null;
	/** Stops the join of the nutation terms that wait on global.json. */
	private unsubscribeNutation: (() => void) | null = null;
	/** Per-frame camera state for the trail rewrite gate; mutated in place. */
	private readonly _trailView: TrailView = { camX: 0, camY: 0, camZ: 0, tolAngle: 0 };
	/** Canvas CSS height, cached so the per-frame maths never reads layout. */
	private viewportH = 1;
	private graphics: GraphicsOptions = currentGraphics();
	/** Least time between two frames under the frame limit, and when the next
	 *  one is due. */
	private frameGapMs = 0;
	private nextFrameMs = 0;
	private rafId = 0;
	private paused = false;
	/** Frames come from {@link step}, not the RAF loop. */
	private stepped = false;
	/** Until the skybox's full faces are up, or have failed to come. */
	private skyLoading = false;
	/** The sky must load again once the load under way is done. */
	private skyStale = false;
	/** Something fullscreen hides the canvas; see shouldRender. */
	private covered = false;
	/** The map is hidden on its way to the opening view: no one sees a fade. */
	private unseen = false;
	private firstFrame = true;
	private pendingUrlWrite = false;
	private lastTickMs = 0;
	/** OrbitControls damping per 60 Hz frame; `tick` scales it to the frame time. */
	private orbitDampingFactor: number;
	/** Ring buffer of recent tick timestamps; fps = (n-1) / (last - first). */
	private static readonly FPS_SAMPLE_FRAMES = 30;
	private fpsSamples: number[] = [];
	private fpsSampleHead = 0;
	/** The sky while it does not draw (see updateSky). */
	private stashedSky: Scene['background'] = null;
	/** The light Milky Way everywhere, its detail and its look (debug switches). */
	private liteForced = false;
	private liteDetail = true;
	private litePhoto = true;
	/** Whether the planetary system draws (`system-fade.ts`), and its fade. */
	private systemOn = true;
	/** False while a map mounted before its data waits for its opening view:
	 *  its camera sits at the barycentre, which is no sight of the solar system. */
	private viewOpen = false;
	private readonly systemFade = new SwitchFade();
	/** The ladder above the Sun loads once the solar system first leaves the
	 *  view: nothing hands over to it before. */
	private ladderAsked = false;
	private namesShown = true;
	private halosShown = true;
	private readonly textureLoader = new TextureLoader();
	/** Pictures a host has put on bodies of the map's own. */
	private readonly appearances = new BodyAppearances();
	private readonly shadowLight: DirectionalLight;
	private readonly siteStructures = new SiteStructures(() => this.invalidate());
	/** Both scenes' ambient fills; driven together by the high-ambient toggle. */
	private readonly ambientLights: AmbientLight[];
	/** The Sun's own light, which a star of another system can hold. */
	private readonly starLight = new StarLight();
	/** Tight-far regime active (see TIGHT_FAR_ENGAGE / updateDepthFar). */
	private tightFar = false;
	/** Current proxy-Sun scale factor; 1 = Sun rendered at its true position. */
	private sunProxyK = 1;
	private sunBaseMeshScale = 1;
	private sunBaseCoronaScale = 0;
	/** Pinned user-location dot on Earth's surface (Google-Maps-style). */
	private userLocationMarker: CSS2DObject | null = null;
	/** DOM container for CSS2D labels; hidden entirely in immersive mode. */
	private labelContainer: HTMLElement;
	/**
	 * Layer used for "map UI": trails + point clouds. Immersive mode
	 * disables this layer on the camera, so the WebGL pass skips them while
	 * meshes (layer 0) keep rendering.
	 */
	private static readonly MAP_LAYER = 1;
	/** Layer the atmosphere depth prepass renders alone; meshes join it per pass. */
	private static readonly ATMO_DEPTH_LAYER = 2;

	constructor(
		canvas: HTMLCanvasElement,
		labelContainer: HTMLElement,
		ctx: ContextManager,
		clock: SimClock,
		initialView: InitialView,
		callbacks: Callbacks
	) {
		this.canvas = canvas;
		this.ctx = ctx;
		ctx.hasMeshBody = (id) => this.bodyObjects.has(id);
		this.clock = clock;
		this.seenJumps = clock.jumps;
		this.callbacks = callbacks;
		this.outOfRange = new OutOfRangeNotifier(callbacks.notices);
		this.impressionNotice = new ImpressionNotifier(callbacks.notices);
		this.labelContainer = labelContainer;

		const boot = bootThree(canvas, labelContainer, ctx);
		this.viewportH = canvas.clientHeight || 1;
		this.renderer = boot.renderer;
		this.labelRenderer = boot.labelRenderer;
		this.scene = boot.scene;
		this.scene.add(this.extensions.group);
		this.camera = boot.camera;
		this.composer = boot.composer;
		this.maxSceneSamples = boot.maxSceneSamples;
		this.bloomPass = boot.bloomPass;
		this.shadowLight = boot.shadowLight;
		this.exposure = new AutoExposure(this.renderer, this.invalidate);
		const drawSize = this.renderer.getDrawingBufferSize(new Vector2());
		this.atmoDepthPass = new AtmosphereDepthPass(drawSize.x, drawSize.y);

		this.modelScene = new SceneClass();
		this.modelScene.environment = makeEnvMap(this.renderer);
		this.modelScene.environmentIntensity = ENV_BASE_INTENSITY;
		this.modelCamera = new PerspectiveCameraClass(60, 1, 0.01, 1000);
		this.modelScene.add(this.modelCamera);
		const modelAmbient = new AmbientLight(0xffffff, AMBIENT_INTENSITY);
		this.modelScene.add(modelAmbient);
		this.ambientLights = [boot.ambientLight, modelAmbient];
		this.modelLight = new DirectionalLightClass(0xffffff, SUN_LIGHT_INTENSITY);
		// Light sits at distance 10 from the unit-radius model. Frustum reaches well
		// past the silhouette (deep near/far especially) so a grazing-Sun shadow
		// streaking along the light axis isn't clipped.
		this.modelLight.castShadow = true;
		this.modelLight.shadow.mapSize.setScalar(this.graphics.modelShadowSize);
		this.modelLight.shadow.camera.left = -4;
		this.modelLight.shadow.camera.right = 4;
		this.modelLight.shadow.camera.top = 4;
		this.modelLight.shadow.camera.bottom = -4;
		this.modelLight.shadow.camera.near = 4;
		this.modelLight.shadow.camera.far = 28;
		this.modelLight.shadow.bias = -0.0001;
		this.modelLight.shadow.normalBias = 0.02;
		this.modelScene.add(this.modelLight);
		this.modelScene.add(this.modelLight.target);

		// Invisible except under the model's shadow, so only the contact shadow
		// composites onto the terrain.
		this.modelShadowPlane = new Mesh(
			new PlaneGeometry(40, 40),
			new ShadowMaterial({ opacity: 0.55 })
		);
		this.modelShadowPlane.receiveShadow = true;
		this.modelShadowPlane.visible = false;
		this.modelScene.add(this.modelShadowPlane);

		// Seed skybox rotation synchronously so frame 1 is correct and a debug-menu
		// setSkyboxAdjust isn't clobbered by the async load.
		this.skyboxAdjuster = new SkyboxAdjuster(this.scene);
		this.skyDebugMarkers = new SkyDebugMarkers(this.scene);
		this.haloDebug = new HaloDebugOverlay(this.canvas);
		this.travelPath = new TravelPathOverlay(this.scene, this.canvas);
		this.travelPath.setLayer(SceneRenderer.MAP_LAYER);
		this.orbitPreview = new OrbitPreviewOverlay(this.scene);
		this.orbitPreview.setLayer(SceneRenderer.MAP_LAYER);
		this.skyboxAdjuster.set(0, 0, 0);
		this.cubeSky = new CubeSkySource(this.renderer, () => this.skyboxSource()?.texture ?? null);
		ctx.chartSky.setCoarse(this.cubeSky);
		this.loadSky();

		this.placer = new Placer(ctx, this.bodyObjects, this.positionDiagnostics, () =>
			this.dateHeld()
		);
		ctx.placer = this.placer;
		// The camera settles on the target, or on the default view's body while
		// the target has no place. With neither, nothing is framed: the origin
		// only seeds the basis until the opening view places the camera.
		const focusBody = [
			ctx.getBody(initialView.id),
			ctx.bodies.majorBodies.find((b) => b.data.id === DEFAULT_FOCUS_ID)
		].find((b) => b && this.placer.place(b, this.clock.jd));
		const focusPos = focusBody?.position ?? SSB_POSITION;

		this.focus.focusTruePos = [...focusPos];
		this.focus.focusOriginWorld = [...focusPos];
		this.focus.focusTargetWorld = [...focusPos];
		this.focus.focusStartTime = -FOCUS_DURATION_MS; // already settled

		this.pointClouds = new PointCloudSystem(
			ctx,
			this.scene,
			this.bodyObjects,
			this.circleTexture,
			this.focus,
			SceneRenderer.MAP_LAYER,
			() => this.rebuildTrailBasis()
		);
		this.pointClouds.seedBasis(focusPos);
		this.pointClouds.setPointBudget(pointBudget());
		const dust = new StarDust(this.renderer, dustPlan(), this.invalidate);
		this.starfield = new StarfieldSystem(
			ctx,
			this.scene,
			starBudget(),
			this.invalidate,
			this.pointClouds.pickRegistry,
			dust,
			this.makeGlow(dust)
		);
		this.blackHole = new BlackHoleLayer(
			this.scene,
			this.starfield,
			deflectionFormat(this.renderer.extensions.has('OES_texture_float_linear')),
			ctx.bodies
		);
		this.constellations = new ConstellationSystem(
			ctx,
			this.scene,
			SceneRenderer.MAP_LAYER,
			this.invalidate,
			canvas,
			(slug, figure, name) => this.callbacks.onConstellationSelect?.(slug, figure, name),
			(direction, instant) => this.aimAt(direction, instant),
			() => this.focus.camOriginWorld !== null
		);
		this.nebulaShapes = new ShapeLayer(this.invalidate);
		this.nebulae = new NebulaLayer(
			ctx,
			this.scene,
			SceneRenderer.MAP_LAYER,
			canvas,
			NEBULA_TREES.map((name) => new RowTree(name, () => starBudget().bytes, this.invalidate)),
			this.nebulaShapes,
			() => this.starfield.glow,
			(id) => this.extrasolarSelectable() && this.pickExtrasolar(id)
		);

		// OrbitControls — target always at origin
		this.controls = new LookOrbitControls(
			this.camera,
			canvas,
			this.lookGround,
			() => (this.pendingUrlWrite = true)
		);
		this.controls.enableDamping = true;
		this.orbitDampingFactor = orbitDamping(sceneSettings().resolvedReducedMotion);
		// Read at each clamp: the cap holds the camera where a placement put it,
		// and the floor follows maps that land after the focus.
		Object.defineProperty(this.controls, 'minDistance', { get: () => this.minCameraDistance() });
		Object.defineProperty(this.controls, 'maxDistance', { get: () => this.maxCameraDistance() });
		this.controls.target.set(0, 0, 0);
		this.controls.update();
		this.controls.addEventListener('end', this.onControlsEnd);
		this.controls.addEventListener('start', this.invalidate);
		this.controls.addEventListener('start', this.armLimits);
		this.controls.addEventListener('end', this.invalidate);
		for (const type of SceneRenderer.INPUT_EVENTS) {
			canvas.addEventListener(type, this.invalidate, { passive: true });
		}
		window.addEventListener('keydown', this.invalidate);
		this.unsubscribeBodiesAdded = ctx.bodies.onBodiesAdded(this.invalidate);
		// A spin that came while global.json had not loaded is without its
		// nutation terms until it does. Turned at once, even while the date is
		// held: the measures read the terms from now on.
		this.unsubscribeNutation = onSystemsGlobalSettled(() => {
			for (const body of joinAwaitedNutation(ctx)) {
				const bo = this.bodyObjects.get(body.data.id);
				if (bo) turnBody(body, bo, this.sceneJd);
			}
			this.invalidate();
		});

		this.cameraUp = new CameraUpController(this.camera, ctx);

		this.systemData = new SystemDataLoader(
			this.scene,
			ctx,
			this.renderer,
			this.textureLoader,
			this.bodyObjects,
			clock,
			() => {
				this.focusController.reapplyInitialViewIfPending();
				this.invalidate();
			}
		);

		this.focusController = new FocusController(
			{
				ctx,
				clock,
				sceneJd: () => this.sceneJd,
				camera: this.camera,
				controls: this.controls,
				scene: this.scene,
				bodyObjects: this.bodyObjects,
				clickables: this.clickables,
				meshToBody: this.meshToBody,
				callbacks,
				focus: this.focus,
				pointClouds: this.pointClouds,
				systemData: this.systemData,
				loadTexture: (b) => this.maybeLoadTexture(b),
				repositionAll: () => this.repositionAll(),
				assignMapLayerToTrails: () => this.assignMapLayerToTrails(),
				onViewClick: (body) =>
					this.extrasolarSelectable() && this.pickExtrasolar(extrasolarIdOf(body.data.id))
			},
			focusBody,
			this.hoveredBodyIds,
			this.renderer
		);

		this.nearbyModels = new NearbyModels(
			(bo) => {
				if (isMeshUpgradable(bo.body)) {
					upgradeBodyMesh(bo, this.scene, this.clickables, this.meshToBody);
				}
				return bo.mesh ? loadBodyModel(bo, this.modelScene, this.ctx) : Promise.resolve();
			},
			(bo) => {
				if (bo.focusUpgraded) downgradeBodyMesh(bo, this.scene, this.clickables, this.meshToBody);
				else unloadBodyModel(bo);
			},
			(id) => this.focusController.holdsModel(id)
		);

		this.exoplanetSystems = new ExoplanetSystems(
			ctx,
			this.focusController.promotion,
			this.invalidate
		);

		const promotion = this.focusController.promotion;
		this.labelTrees = Object.keys(LABEL_TREES).map(
			(name) => new RowTree(name, () => starBudget().bytes, this.invalidate)
		);
		const candidates = new RenderTreeCandidates(this.starfield, this.labelTrees);
		this.viewPromotion = new ViewPromotion([candidates], {
			bodyObjects: this.bodyObjects,
			heldForView: (id) => promotion.heldForView(id),
			syncViewBodies: (bodies) => promotion.syncViewBodies(bodies)
		});

		this.coverageWatch = new ProbeCoverageWatch(clock, callbacks.notices);

		// Camera initial placement: focus-relative. lat/lon are body-fixed, but
		// the mesh quaternion is still identity (orientation metadata hasn't
		// loaded yet), so this falls back to scene-frame. Stash the requested
		// view and re-apply once orientation loads.
		// The URL framing belongs to the target: a probe's metre-scale zoom against
		// the fallback body would bury the camera inside it. Default framing until
		// the target lands.
		const framing: CameraView =
			focusBody?.data.id === initialView.id
				? initialView
				: {
						latitude: DEFAULT_FRAMING_LAT,
						longitude: DEFAULT_FRAMING_LON,
						zoom: DEFAULT_ZOOM
					};
		const camPos = sphericalToCartesian(
			[0, 0, 0],
			framing.latitude,
			framing.longitude,
			framing.zoom,
			this.focusController.focusedBodyQuat()
		);
		this.camera.position.set(...camPos);
		this.controls.setLook(framing.look ?? LEVEL_LOOK);
		this.focusController.setPendingInitialView({
			latitude: framing.latitude,
			longitude: framing.longitude,
			zoom: framing.zoom,
			look: framing.look
		});

		if (focusBody) ctx.visibility.setFocused(focusBody);
		ctx.visibility.updateCamera(framing.zoom, this.clock.jd);
		// Built after the load, the map is on its opening view already.
		this.viewOpen = !ctx.loading;
		// Before the first pass asks for data: a map that opens at another star
		// does not show the solar system, and loads none of its zones.
		this.updateSystemShare(0);

		callbacks.onFocusChange(focusBody, focusBody, false);

		this.buildScene();

		if (focusBody) this.focusController.promotion.ensureBodyObjects(focusBody);

		// Initial focus on a halo-only type (asteroid/comet/probe) builds its mesh
		// immediately; for moons-of-asteroids and probes the sync also upgrades
		// the parent host so it appears alongside the focused body.
		// setFocusTarget handles subsequent focus changes symmetrically.
		if (focusBody) this.focusController.syncUpgradeTargets(focusBody);

		this.repositionAll();

		if (focusBody) this.maybeLoadTexture(focusBody);
		this.systemData.syncToFocus();

		this.focusController.readerFocusFilter = this.readerMayFocus;

		this.gpuPick = new GpuPickPass(this.renderer, this.camera);
		this.pointerInteraction = new PointerInteraction(
			canvas,
			this.camera,
			ctx,
			clock,
			this.focus,
			this.clickables,
			this.meshToBody,
			this.pickBody,
			(ndcX, ndcY) => this.pickFocusedModel(ndcX, ndcY),
			this.gpuPick,
			() => [...this.pointClouds.asteroids().values(), ...this.pointClouds.spacecraft().values()],
			this.pointClouds.pickRegistry,
			() => (this.extrasolarSelectable() ? this.starfield.pickDraws() : []),
			(pickId) => {
				const star = this.starfield.pickedStar(pickId);
				return this.pickExtrasolar(star && this.starfield.starId(star));
			},
			(x, y, radiusPx) =>
				this.extrasolarSelectable() && this.pickExtrasolar(this.nebulae.pick(x, y, radiusPx))
		);
		this.pointerInteraction.attach();

		// A landed probe opens on the body it stands on, its view read off that
		// body as everywhere else.
		if (focusBody && this.focusController.landedSite(focusBody)) {
			this.focusController.snapToBody(
				focusBody.data.id,
				framing.latitude,
				framing.longitude,
				framing.zoom,
				framing.look
			);
		}

		this.tick();
	}

	private buildScene(): void {
		buildMajorBodies(
			this.ctx.bodies.majorBodies,
			this.scene,
			this.clickables,
			this.meshToBody,
			this.bodyObjects,
			this.renderer.domElement,
			(body) => this.focusController.handleFocus(body),
			(id, hovered) => {
				if (hovered) this.hoveredBodyIds.add(id);
				else this.hoveredBodyIds.delete(id);
				this.invalidate();
			}
		);
		this.pointClouds.buildInitial(new Set(this.bodyObjects.keys()));
		// Defer trail geometry (100K+ Kepler solves) to after first paint.
		const basis = this.pointClouds.basis();
		const scheduleIdle = globalThis.requestIdleCallback ?? ((cb: () => void) => setTimeout(cb, 0));
		scheduleIdle(() => {
			buildTrails(this.bodyObjects, this.scene, basis, this.clock.jd);
			this.assignMapLayerToTrails();
		});
	}

	/** Draw the planned trajectory over the map, with `options` behind it (both
	 *  empty clears the map). The path's centre body is looked up per frame
	 *  rather than resolved here, since it may still be streaming in. */
	setTravelPath(
		plan: LabelledPath | null,
		options: readonly LabelledPath[] = [],
		hazards: readonly LabelledHazard[] = [],
		steps: readonly PathStep[] = []
	): void {
		this.travelPath.set(plan, options, hazards, steps);
		// The barycentre a crossing is drawn about is neither end of the trip.
		const centerId = this.travelPath.centerId;
		this.ctx.bodies.pinExtrasolarFor('trip', centerId === null ? [] : [centerId]);
		if (centerId !== null && !this.ctx.getBody(centerId)) {
			const at = jdToDate(this.sceneJd);
			void this.ctx
				.ensureBody(centerId, at)
				.catch((e) => console.warn(`[map] no centre ${centerId} for the trip:`, e));
		}
		this.refreshTravelPath();
	}

	/** Light up one of the offered trajectories, or none. Costs no rebuild — the
	 *  line's colour and width are uniforms. */
	setTravelHover(id: string | null): void {
		this.travelPath.setHovered(id);
	}

	/** Draw the orbits the trip's ends are being picked in, round their live
	 *  bodies — empty clears them. `frame` names the ring being interacted with,
	 *  for the camera to put on screen; null leaves the camera alone. */
	setOrbitPreview(
		previews: readonly OrbitPreview[],
		frame: { bodyId: string; radiusKm: number } | null = null
	): void {
		this.orbitPreview.set(previews);
		this.refreshOrbitPreview();
		if (frame) this.frameOrbitPreview(frame);
	}

	private frameOrbitPreview(frame: { bodyId: string; radiusKm: number }): void {
		const body = this.ctx.getBody(frame.bodyId);
		if (!body) return;
		const rScene = kmToScene(frame.radiusKm);
		if (!(rScene > 0)) return;
		// A fly already heading to this body is this transition: restarting it on
		// every hover over the list reads as stutter, so it is left to land. The
		// camera's mid-flight position says nothing anyway.
		const flying = frameNow() - this.focus.focusStartTime < this.focus.focusDurationMs;
		if (flying && this.previewFlyBodyId === frame.bodyId) return;
		const pos = this.whereBody(body);
		if (!pos) return;
		const basis = this.focus.focusTruePos;
		const dx = pos[0] - basis[0] - this.camera.position.x;
		const dy = pos[1] - basis[1] - this.camera.position.y;
		const dz = pos[2] - basis[2] - this.camera.position.z;
		const distance = Math.hypot(dx, dy, dz);
		// The ring already reads at this vantage — neither inside it nor so far
		// out it is a speck — so the reader's own framing survives.
		if (distance > rScene * 1.35 && distance < rScene * 45) return;
		this.previewFlyBodyId = frame.bodyId;
		this.focusController.focusOnBody(frame.bodyId, rScene * 4);
	}

	/** Place the preview rings on their live bodies — every frame, like the
	 *  path, since the bodies move under them. */
	private refreshOrbitPreview(): void {
		if (this.orbitPreview.isEmpty) return;
		this.orbitPreview.reposition((id) => this.where(id), this.focus.focusTruePos);
		this.orbitPreview.updateCameraOffset(this.camera.position);
	}

	/** Place the drawn path against this frame's positions — the centre body
	 *  runs along its own orbit and the basis follows the focus. Hidden rather
	 *  than dropped when the centre isn't resident, to avoid drawing at the origin. */
	private refreshTravelPath(): void {
		if (this.travelPath.isEmpty) {
			this.reserveTravelLabelSpace();
			return;
		}
		const centerId = this.travelPath.centerId;
		const center = centerId ? this.where(centerId) : null;
		if (!center) {
			this.travelPath.setVisible(false);
			this.reserveTravelLabelSpace();
			return;
		}
		this.travelPath.setVisible(true);
		this.travelPath.setClock(this.craftJd);
		// Planet-frame ends hang off the live body, which may not be streamed in.
		this.travelPath.reposition(center, this.focus.focusTruePos, (id) => this.where(id));
		this.travelPath.updateCameraOffset(this.camera.position);
		this.reserveTravelLabelSpace();
	}

	/** Hand the label cull the space the trajectory labels are taking. */
	private reserveTravelLabelSpace(): void {
		this.travelPath.reserveLabelSpace(
			this.camera,
			this.renderer.domElement.clientWidth,
			this.renderer.domElement.clientHeight
		);
	}

	/** Turn the camera to a direction of the sky, or back to the focus with
	 *  null. The camera stays where it is, and stays put when the focused body or
	 *  its parent stands in the way: the sky is hidden there. */
	private aimAt(direction: Vector3 | null, instant: boolean): void {
		if (!direction) {
			this.focusController.endAim();
			return;
		}
		const focused = this.focusController.current;
		const parentId = focused && collisionParentId(focused.data.parentId);
		const parent = parentId ? this.ctx.getBody(parentId) : undefined;
		if ([focused, parent].some((body) => body && this.hides(body, direction))) return;
		this.disarmLimits();
		this.focusController.aimAt(direction, instant);
	}

	/** Whether `body` stands on the line from the camera along `direction`. */
	private hides(body: PositionedBody, direction: Vector3): boolean {
		const where = this.placeOf(body);
		if (!where || body.data.radiusKm <= 0) return false;
		const [x, y, z] = this.focusController.cameraTruePos();
		const [dx, dy, dz] = [where[0] - x, where[1] - y, where[2] - z];
		const along = dx * direction.x + dy * direction.y + dz * direction.z;
		const off = Math.hypot(
			dx - along * direction.x,
			dy - along * direction.y,
			dz - along * direction.z
		);
		return along > 0 && off < kmToScene(body.data.radiusKm);
	}

	/** Look at a place on the drawn trajectory (transfer frame, same as the path)
	 *  — mid-cruise belongs to no body. Only re-aims, holding the vantage the
	 *  reader already chose rather than closing in on every timeline touch. */
	focusOnPathPoint(centerId: string, rKm: readonly [number, number, number]): void {
		this.disarmLimits();
		const center = this.where(centerId);
		if (!center) return;
		const [x, y, z] = eclipticToScene(rKm);
		this.travelFocus = { centerId, local: [x, y, z] };
		const world = this.travelFocusWorld(center);
		if (!world) return;
		this.focusController.focusOnPoint(world);
	}

	/**
	 * Move an existing trajectory focus onto another point without re-flying —
	 * for following the craft along the arc as the clock is dragged.
	 * `refreshTravelFocus` re-derives the world position every frame, so the
	 * camera keeps its distance/orientation and slides along. First call with
	 * nothing focused yet swings the pivot over instead.
	 */
	trackPathPoint(centerId: string, rKm: readonly [number, number, number]): void {
		if (!this.travelFocus) {
			this.focusOnPathPoint(centerId, rKm);
			return;
		}
		const [x, y, z] = eclipticToScene(rKm);
		this.travelFocus = { centerId, local: [x, y, z] };
	}

	private travelFocusWorld(centerPos: Vec3): Vec3 | null {
		const target = this.travelFocus;
		if (!target) return null;
		return [
			centerPos[0] + target.local[0],
			centerPos[1] + target.local[1],
			centerPos[2] + target.local[2]
		];
	}

	/** Keep a trajectory focus on its point as the frame it's measured in moves
	 *  — `updatePositions` does this for a focused body, but a point focus has
	 *  none, so without this a trip inside a system slides off its own arc. */
	private refreshTravelFocus(): void {
		if (!this.travelFocus) return;
		// Focusing anything at all takes the camera back: a point focus only lives
		// while nothing else owns the focus.
		if (this.focusController.current) {
			this.travelFocus = null;
			return;
		}
		const center = this.where(this.travelFocus.centerId);
		if (!center) return;
		const world = this.travelFocusWorld(center);
		if (!world) return;
		const f = this.focus;
		f.focusTargetWorld = world;
		const camOffset = f.camTargetOffset;
		if (camOffset && f.camTargetWorld) {
			f.camTargetWorld = [
				world[0] + camOffset[0],
				world[1] + camOffset[1],
				world[2] + camOffset[2]
			];
		}
		if (frameNow() - f.focusStartTime >= f.focusDurationMs) f.focusTruePos = [...world];
	}

	/**
	 * While the scrubbed craft owns the camera, its position names the focused
	 * system: within the outermost resident moon's orbit (a slice of the sphere
	 * Hill sphere for a moonless end) it is in-system, and texture load and
	 * declutter follow through the same machinery as a flyby probe. A system
	 * ahead is warmed before the flip so it doesn't land on white spheres.
	 */
	private updateTravelCraftSystem(): void {
		const target = this.travelFocus;
		const path = this.travelPath.plan;
		if (!target || !path) {
			this.ctx.visibility.clearTravelSystem();
			return;
		}
		const center = this.where(target.centerId);
		const world = center ? this.travelFocusWorld(center) : null;
		if (!world) return;
		let inSystem: string | null = null;
		for (const stop of path.stops) {
			const body = this.ctx.getBody(stop.bodyId);
			const bodyPos = body && this.whereBody(body);
			if (!body || !bodyPos) continue;
			const sysId = this.ctx.visibility.resolveSystemId(body);
			if (!sysId) continue;
			// The same reach the declutter measures the camera against.
			const enterAU = this.ctx.visibility.systemReachAU(sysId);
			if (!(enterAU > 0)) continue;
			const distAU = f64dist(world, bodyPos) / AU_SCALE;
			if (!inSystem && distAU <= enterAU) {
				inSystem = sysId;
			} else if (distAU <= enterAU * TRAVEL_SYSTEM_PREFETCH_MULTIPLIER) {
				this.systemData.prefetch(sysId);
			} else {
				this.systemData.discardPrefetch(sysId);
			}
		}
		this.ctx.visibility.setTravelSystem(inSystem);
	}

	/** Assign all current trails to MAP_LAYER so they can be hidden together by immersive mode. */
	private assignMapLayerToTrails(): void {
		for (const bo of this.bodyObjects.values()) {
			if (bo.trail) bo.trail.layers.set(SceneRenderer.MAP_LAYER);
		}
	}

	/**
	 * Map vs immersive view. Immersive hides CSS2D labels (DOM), trails,
	 * and point clouds — leaving only meshes + skybox visible. Picking and
	 * camera controls keep working, so the user can still navigate (with
	 * difficulty) and toggle back.
	 */
	setImmersive(immersive: boolean): void {
		if (immersive) {
			this.camera.layers.disable(SceneRenderer.MAP_LAYER);
			this.labelContainer.style.display = 'none';
		} else {
			this.camera.layers.enable(SceneRenderer.MAP_LAYER);
			this.labelContainer.style.display = '';
		}
	}

	rebuildMinorPointClouds(): void {
		this.pointClouds.rebuildMinor();
	}

	private repositionAll(): void {
		this.repositionBodies();
		this.rebuildTrailBasis();
	}

	/** Dev check, once a frame: nothing is on screen for a body with no place. */
	private checkDrawnArePlaced(): void {
		for (const bo of this.bodyObjects.values()) {
			if (bo.body.position) continue;
			const drawn = bo.root.visible
				? 'root'
				: bo.trail?.visible
					? 'trail'
					: bo.model?.parent === this.modelScene
						? 'model'
						: null;
			if (!drawn) continue;
			this.positionDiagnostics.warnOnce(
				'drawn-unplaced',
				bo.body.data.id,
				() =>
					`[scene] ${bo.body.data.id} has no place (${bo.body.unplaced}) and its ${drawn} is drawn`
			);
		}
	}

	/** Place of `body` at the clock's date, once the scene has caught up with
	 *  the clock. Null when it has none. */
	placeOf(body: PositionedBody): Vec3 | null {
		this.applyJdUpdate();
		return this.whereBody(body);
	}

	/** Whether the halo of the object `id` is on screen. */
	haloOnScreen(id: string): boolean {
		const bo = this.bodyObjects.get(this.exoplanetSystems.haloBody(id));
		if (!bo?.label?.visible) return false;
		const { clientWidth: width, clientHeight: height } = this.renderer.domElement;
		const rect = { x: 0, y: 0, left: 0, right: 0, h: 0 };
		const inFront = labelScreenRect(bo, this.camera, this.focus.focusTruePos, width, height, rect);
		return inFront && rect.x >= 0 && rect.x <= width && rect.y >= 0 && rect.y <= height;
	}

	/** The camera as a vantage sees it. `insets` is what the page covers of the map. */
	private tripCamera(insets: ScreenInsets): TripCamera {
		const { clientWidth, clientHeight } = this.renderer.domElement;
		const { up } = this.camera;
		return {
			fovDeg: this.camera.fov,
			aspect: this.camera.aspect,
			up: [up.x, up.y, up.z],
			open: openArea(insets, clientWidth || 1, clientHeight || 1)
		};
	}

	/** Where the camera goes to show a trip between two systems whole, as an
	 *  offset from the target. `ringKm` is the widest ring at a star of the trip.
	 *  Null when an end has no place. */
	tripVantage(
		originId: string,
		targetId: string,
		insets: ScreenInsets,
		ringKm = 0
	): TripVantage | null {
		const origin = this.where(originId);
		const target = this.where(targetId);
		if (!origin || !target) return null;
		const camera = this.focusController.cameraTruePos();
		return tripVantage(target, origin, camera, this.tripCamera(insets), kmToScene(ringKm));
	}

	/** Where the camera goes to show the ball of `radiusKm` about the body
	 *  `centerId` from the target, as an offset from the target. `normal` is the
	 *  plane it looks down on, north if null. Null when either body has no place. */
	ballVantage(
		targetId: string,
		centerId: string,
		radiusKm: number,
		normal: Vec3 | null,
		insets: ScreenInsets
	): TripVantage | null {
		const target = this.where(targetId);
		const center = this.where(centerId);
		if (!target || !center) return null;
		const camera = this.focusController.cameraTruePos();
		const radius = kmToScene(radiusKm);
		return ballVantage(target, center, radius, normal, camera, this.tripCamera(insets));
	}

	/** The camera at `offset` from the body `id`, in the degrees that a move to
	 *  the body reads. Null when the body has no place. */
	viewFrom(
		id: string,
		offset: Vec3
	): { latitude: number; longitude: number; distance: number } | null {
		const body = this.ctx.getBody(id);
		const at = body && this.whereBody(body);
		if (!body || !at) return null;
		const camera: Vec3 = [at[0] + offset[0], at[1] + offset[1], at[2] + offset[2]];
		// A move to a landed probe reads the degrees of the body it stands on.
		const host = this.focusController.landedSite(body, this.sceneJd)?.host;
		const hostAt = host && this.whereBody(host);
		if (host && hostAt) return cartesianToSpherical(camera, hostAt, siteQuat(host, this.sceneJd));
		return cartesianToSpherical(camera, at, this.focusController.focusedBodyQuat(body));
	}

	/** Place of the body `id` at the scene date. Null when it has none. */
	private where(id: string): Vec3 | null {
		return this.placer.at(id, this.sceneJd);
	}

	private whereBody(body: PositionedBody): Vec3 | null {
		return this.placer.place(body, this.sceneJd);
	}

	/** Like {@link repositionAll} but skips the trail rewrite — for callers that already refreshed lines per-body. */
	private repositionBodies(): void {
		const [fx, fy, fz] = this.focus.focusTruePos;
		for (const bo of this.bodyObjects.values()) {
			const p = bo.body.position;
			// A body with no place is not drawn: its root stays hidden.
			if (p) bo.root.position.set(p[0] - fx, p[1] - fy, p[2] - fz);
		}
		this.pointClouds.reposition();
	}

	/**
	 * Rebase cached orbit-local vertices against the current focus. No Kepler
	 * recompute; the per-jd path uses {@link refreshTrail} instead.
	 */
	private rebuildTrailBasis(): void {
		const basis = this.focus.focusTruePos;
		const [fx, fy, fz] = basis;
		for (const bo of this.bodyObjects.values()) {
			const line = bo.trail;
			// New lines have visible=false until updateBodyVisibility flips them
			// later this frame, so don't gate on .visible — they still need rebase.
			if (!line) continue;
			if (line.userData.probeLine) {
				rebaseProbeTrail(bo.body, line, basis);
				continue;
			}
			const localPositions = line.userData.trailLocalPositions as
				| [number, number, number][]
				| undefined;
			if (!localPositions) continue;
			const oc = line.userData.orbitCenter as Vector3;
			rebaseTrailLocals(line, localPositions, oc.x - fx, oc.y - fy, oc.z - fz);
		}
	}

	private tick = (): void => {
		if (!this.stepped) this.rafId = requestAnimationFrame(this.tick);
		const nowMs = frameNow();
		if (this.frameGapMs > 0 && !this.stepped) {
			// A display frame can come a little early and still be the one due.
			if (nowMs < this.nextFrameMs - 1) return;
			this.nextFrameMs = Math.max(this.nextFrameMs + this.frameGapMs, nowMs);
		}
		this.frameIndex++;

		const frameDtMs = this.lastTickMs ? nowMs - this.lastTickMs : 0;
		this.lastTickMs = nowMs;
		this.controls.dampingFactor = frameDamping(
			this.orbitDampingFactor,
			frameDtMs || DAMPING_FRAME_MS
		);

		// The north reference writes camera.up, which a held pose owns instead.
		if (!this.holdingCamera) {
			this.cameraUp.update(this.sceneJd);
			// The bearing is read off north: a switch that ends changes it.
			if (this.cameraUp.settled && !this.controls.northSettled) this.pendingUrlWrite = true;
			this.controls.northSettled = this.cameraUp.settled;
		}

		if (this.firstFrame) {
			this.firstFrame = false;
			this.controls.target.set(0, 0, 0);
			this.controls.update();
		}

		// Arm coverage-end stops before the clock advances so a forward tick
		// lands exactly on the focused probe's end_jd (and pauses) instead of
		// flying past into the no-data region.
		this.coverageWatch?.sync(
			this.focusController.subject ?? this.focusController.current,
			this.clock.jd
		);

		this.clock.tick(performance.now());
		if (!this.shouldRender(nowMs)) {
			// Damping keeps stepping: a camera still moving fires 'change' and
			// wakes the loop on the next frame. The band holds here too, or a
			// camera resting against an edge would drift off it unwatched, and
			// so do the surfaces under a turned view, which the orbit sets again
			// each frame.
			this.controls.update();
			this.applyReaderLimits(nowMs);
			const near = this.controls.turned ? this.nearSurfaces() : undefined;
			if (near) this.clampToSurfaces(near);
			this.settleCamera();
			return;
		}
		if (this.fpsSamples.length < SceneRenderer.FPS_SAMPLE_FRAMES) {
			this.fpsSamples.push(nowMs);
		} else {
			this.fpsSamples[this.fpsSampleHead] = nowMs;
			this.fpsSampleHead = (this.fpsSampleHead + 1) % SceneRenderer.FPS_SAMPLE_FRAMES;
		}
		// Only a frame that follows a rendered one measures a real frame time.
		const renderedDtMs = this.lastRenderedFrame === this.frameIndex - 1 ? frameDtMs : 0;
		this.lastRenderedFrame = this.frameIndex;
		this.lastRenderMs = nowMs;
		this.lastRenderedJd = this.clock.askedJd;
		this.lastRenderedFocusKey = this.focusKey();
		this.lastRenderedCamPos.copy(this.camera.position);
		this.lastRenderedCamQuat.copy(this.camera.quaternion);

		// Gate body updates on jd actually changing — skips work while paused.
		this.applyJdUpdate();
		// The bodies are at the clock's date. The clock jumps up to now are done.
		if (!this.dateHeld() && !this.seekAwaitsData) this.clock.placed(this.seenJumps);
		// After the bodies move, before the focus animation reads its target: the
		// point is measured off a body that has just been advanced.
		this.refreshTravelFocus();
		// Bodies are at this frame's positions and the camera has not been moved
		// yet: the seam where a host can read one and drive the other.
		this.callbacks.onFrame?.(this.sceneJd, renderedDtMs);
		this.followLanding(nowMs);
		this.followSpin(nowMs);

		const controlsSettled = this.holdingCamera
			? this.applyHeldCamera()
			: stepFocusAnimation(
					this.focus,
					this.camera,
					this.controls,
					() => this.repositionAll(),
					() => this.pointClouds.rebuildBasis()
				);

		if (this.pendingDisc && nowMs - this.focus.focusStartTime >= this.focus.focusDurationMs)
			this.settleDiscView(this.pendingDisc);
		this.applyReaderLimits(nowMs);

		const near = this.nearSurfaces();
		if (near) {
			this.clampToSurfaces(near);
			this.setMotionScale(
				cameraMotionScale(
					this.camera,
					this.focus.focusTruePos,
					near.focused,
					near.parent,
					this.controls.orbitPosition,
					this.motionGround
				)
			);
		} else {
			this.setMotionScale({ rotate: 1, translate: 1 });
		}
		this.settleCamera();

		if (this.pendingUrlWrite && controlsSettled && !this.focusController.awaitsInitialView) {
			// The angles of a link are read off the ground at the view's centre.
			this.controls.seatPivot();
			this.pendingUrlWrite = false;
			this.focusController.reportCamera();
		}

		// Deferred system-data unload so a reversed mid-fly doesn't thrash the GPU.
		if (
			this.systemData.hasPendingUnloads() &&
			frameNow() - this.focus.focusStartTime >= this.focus.focusDurationMs
		) {
			this.systemData.drainPendingUnloads();
		}

		const { distance } = this.getCameraState();
		this.updateTravelCraftSystem();
		this.updateSystemShare(renderedDtMs);
		this.ctx.visibility.updateCamera(distance, this.sceneJd);
		this.ctx.visibility.clearSky =
			(sceneSettings().clearSky ?? true) && this.constellations.wanted();
		this.ctx.visibility.stepZones(this.unseen ? Number.POSITIVE_INFINITY : renderedDtMs);
		this.updateTightFar(distance);

		// A flyby probe entering a planet's system mid-play (time advancing, not a
		// focus change) flips `focusedSystemId` inside updateCamera with no focus
		// event — without this the new system's textures never load and its bodies
		// render white. syncToFocus is idempotent (no-op until the barycenter changes).
		this.systemData.syncToFocus();

		// Ahead of the visibility pass, not after it: the trajectory labels hold
		// screen space against every other label, and the cull inside that pass is
		// where the space is handed out.
		this.refreshTravelPath();
		this.refreshOrbitPreview();
		this.extensions.update({
			jd: this.sceneJd,
			basis: this.focus.focusTruePos,
			camera: this.camera,
			viewportPx: this.viewportH,
			ctx: this.ctx
		});

		// The starfield's shares from the frame before: it updates after this pass.
		this.ctx.visibility.starShare = this.starfield.share();
		this.ctx.visibility.exactStarShare = this.starfield.exactShare();
		this.updateExoplanetSystems(renderedDtMs);
		this.updateViewPromotion(renderedDtMs, nowMs);
		this.cullFrameCounter = updateBodyVisibility(
			this.bodyObjects,
			this.camera,
			this.ctx,
			this.focus.focusTruePos,
			this.focusController.current?.data.id,
			this.hideCappedMoonLabels,
			this.hoveredBodyIds,
			this.cullFrameCounter,
			this.renderer,
			this._tmpV3,
			// Camera moving (drag/inertia/fly): label screen positions shift many
			// px/frame, so the overlap cull must run every frame to stay in sync —
			// the throttled (every-3rd-frame) pass judges stale positions and lets
			// overlapping labels both stay maximized mid-motion. Throttle resumes
			// once the camera settles; clock-only drift at 1x is sub-pixel/frame.
			!controlsSettled,
			this.tightFar
		);
		this.nearbyModels.update(this.bodyObjects, this.pxPerRad());
		const { impressionInView: surface, placementInView: pair } = this.ctx.visibility;
		this.impressionNotice.update(
			surface !== null
				? { topic: 'artist-impression', id: surface }
				: pair !== null
					? { topic: 'orbital-placement', id: extrasolarObjectId(pair) }
					: null
		);
		this.pointClouds.updateVisibility(renderedDtMs);

		// Point visibility just changed above; the budget spreads over what shows.
		this.pointClouds.applyPointBudget();

		// Catches lines updatePositions skipped (visible=false) that updateBodyVisibility
		// just flipped on, so they don't render at a stale basis for one frame.
		refreshDeferredTrails(this.bodyObjects, this.focus, this.lastUpdatedJd, this.trailView());

		this.physical = sceneSettings().physicalExposure ?? false;
		this.exposureGain = this.physical ? this.exposure.value / DAY_EXPOSURE : 1;
		EXPOSURE_UNIFORMS.uPhysical.value = this.physical;
		EXPOSURE_UNIFORMS.uExposure.value = this.exposure.value;
		// An exposure for the place needs the sunlight of the place.
		const realistic = this.physical || sceneSettings().realisticLighting;
		const sunScale = this.sunIntensityScale * this.exposureGain;
		updateSurfaceAlbedo(this.bodyObjects, this.physical, this.exposureGain);
		setEclipseLeakPhysical(this.physical);
		setNightLightLevel(
			this.physical ? this.exposure.value : null,
			this.exposure.tuning.nightLights
		);
		updateRingShaders(
			this.bodyObjects,
			this.focus.focusTruePos,
			realistic,
			this.exposureGain,
			sceneSettings().overexposeRings,
			this.camera.position,
			this.pxPerRad()
		);
		const starPointLight = this.starLight.seat(
			this.bodyObjects,
			this.exoplanetSystems.lightStar ?? SUN_ID
		);
		// The atmosphere update below culls each shell's list from the pool that updateEclipseUniforms fills.
		const occluders = collectOccluders(this.bodyObjects, this._occluders);
		updateEclipseUniforms(
			this.bodyObjects,
			occluders,
			this.focus.focusTruePos,
			this.camera.position.length(),
			sceneSettings().showAtmospheres,
			this.starLight.starId
		);
		updatePlanetshineUniforms(this.bodyObjects, occluders, realistic, sunScale, this.physical);
		// Cleared so the list does not keep disposed bodies alive.
		occluders.length = 0;
		const atmoState = updateAtmosphereShaders(
			this.bodyObjects,
			this.camera.position,
			sceneSettings().showAtmospheres,
			realistic,
			sunScale,
			currentAtmosphereConfig(),
			this.sceneJd
		);
		recordAtmospherePerf(renderedDtMs, atmoState.shellProminent);
		this.applyLayerChrome();
		// Corona/star-point chroma through nearby air; the disc's per-fragment
		// tint is aimed inside updateAtmosphereShaders.
		const sunBo = this.bodyObjects.get(SUN_ID);
		if (sunBo) applyStarTint(sunBo.corona, sunBo.starPoint, atmoState.sunTint);

		// The fill follows the sunlight at the focus. "High ambient" under the fixed lights keeps its level.
		const highAmbient = sceneSettings().highAmbient;
		let ambient = highAmbient ? AMBIENT_BOOST_INTENSITY : this.physical ? 0 : AMBIENT_INTENSITY;
		if (this.physical || (!highAmbient && sceneSettings().realisticLighting)) {
			const sunPos = this.bodyObjects.get(SUN_ID)?.body.position;
			if (sunPos && this.ctx.visibility.activeSystemId) {
				const [fx, fy, fz] = this.focus.focusTruePos;
				ambient *= sunIrradianceFactor(Math.hypot(sunPos[0] - fx, sunPos[1] - fy, sunPos[2] - fz));
			}
		}
		for (const light of this.ambientLights) light.intensity = ambient * this.exposureGain;

		updateUserLocationOcclusion(this.userLocationMarker, this.bodyObjects, this.camera);

		// Terrain/texture LOD follow the surface the camera orbits.
		const focusedIdLod = this.focusController.current?.data.id;
		updateTextureLOD(
			this.bodyObjects,
			this.camera,
			this.renderer,
			this.ctx,
			this.textureLoader,
			focusedIdLod,
			this.sceneJd,
			this.appearances,
			this.invalidate
		);
		updateSphereLOD(
			this.bodyObjects,
			this.camera,
			this.renderer,
			this.ctx,
			focusedIdLod,
			this.invalidate
		);

		updateSunShadowLight(
			this.bodyObjects,
			this.focus.focusTruePos,
			this.ctx,
			this.shadowLight,
			starPointLight,
			distance,
			this._tmpV3,
			// The inverse square is tuned to the Sun, so another star keeps the flat light.
			realistic && this.starLight.starId === SUN_ID,
			sunScale
		);
		this.siteStructures.update(
			this.bodyObjects.get(EARTH_ID),
			this.camera,
			this.viewportH * this.renderer.getPixelRatio(),
			this.renderer
		);
		// After updateSunShadowLight: may re-seat the shadow light around a
		// focused mounted model with a model-tight frustum.
		this.updateModelMounts();
		if (import.meta.env.DEV) this.checkDrawnArePlaced();

		// One point-cloud upload per frame to spread GPU cost. Auto-promotion
		// now happens push-style at chunk-arrival time (PromotionRegistry
		// listens on `BodyIndex.onBodiesAdded`).
		this.pointClouds.drainOnePendingSceneAdd();

		this.updateDepthFar();
		this.updateSunProxy(atmoState.sunRefraction);
		const focusedStar = this.focusController.current;
		const exactStars = this.exoplanetSystems.exactStars(focusedStar, this.travelPath.endIds);
		this.starfield.setExactStars(exactStars, this.exoplanetSystems.companions(exactStars));
		this.blackHole.update(
			this.exoplanetSystems.holes(focusedStar),
			focusedStar?.extrasolar,
			this.camera,
			this.focus.focusTruePos,
			this.viewportH * this.renderer.getPixelRatio(),
			this.graphics.blackHoleImages,
			this.graphics.blackHoleImages ? 2 : 1
		);
		this.starfield.update(
			this.camera,
			this.focus.focusTruePos,
			this.renderer.getPixelRatio(),
			atmoState.skyboxIntensity,
			nowMs,
			this.viewportH,
			this.physical ? this.exposure : null
		);
		// After the starfield's update, which can free the glow that the hole lensed.
		this.blackHole.updateSky(this.camera, this.viewportH * this.renderer.getPixelRatio());
		this.constellations.update(
			this.camera,
			this.focus.focusTruePos,
			atmoState.skyboxIntensity,
			nowMs,
			this.viewportH
		);
		// Inside another star's system the stars are its sky, with no names.
		this.nebulae.update(
			this.camera,
			this.focus.focusTruePos,
			focusedStar?.data.id,
			atmoState.skyboxIntensity * this.starfield.share() * (1 - this.ctx.visibility.insideShare),
			this.viewportH,
			this.extrasolarSelectable(),
			nowMs
		);
		this.updateSky(atmoState.skyboxIntensity);
		if (sunBo?.starPoint) {
			this.starfield.updateLocalStar(sunBo.starPoint, focusedStar?.data.id === SUN_ID);
		}
		// Only when the camera is inside a shell (surface zoom): supplies the
		// opaque depth those shells clamp their march to, so haze stops at
		// foreground terrain instead of painting over it.
		if (atmoState.insideShell) {
			this.atmoDepthPass.run(
				this.renderer,
				this.scene,
				this.camera,
				this.bodyObjects,
				SceneRenderer.ATMO_DEPTH_LAYER
			);
		}

		// After the depth prepass, which the march stops at.
		this.updateCloudVolume(starPointLight, atmoState.insideShell);
		// Once the clouds' windows and the volume's shadow are this frame's.
		for (const bo of this.bodyObjects.values()) updateCloudShadow(bo);

		this.syncSceneSamples(atmoState.insideShell);
		this.composer.readBuffer.resolveDepthBuffer = this.overlayActive;
		setBloomLaw(this.bloomPass, this.physical ? this.exposure.tuning.glare : null);
		this.composer.render();
		const overlaySource = this.renderModelOverlay();
		if (this.physical) {
			this.exposure.frame(this.renderer, this.composer.readBuffer, renderedDtMs, overlaySource);
		}
		this.labelRenderer.render(this.scene, this.camera);

		if (this.haloDebug.active) {
			this.haloDebug.draw(
				this.bodyObjects,
				this.camera,
				this.focus.focusTruePos,
				this.focusController.current?.data.id,
				this.renderer.domElement.clientWidth,
				this.renderer.domElement.clientHeight
			);
		}
		this.checkRest(nowMs);
	};

	/** Tell the host when a drawn frame leaves the map at rest. */
	private checkRest(nowMs: number): void {
		const moved =
			this.cameraMovedFrom(this.restCamPos, this.restCamQuat) ||
			this.focusKey() !== this.restFocusKey;
		this.restCamPos.copy(this.camera.position);
		this.restCamQuat.copy(this.camera.quaternion);
		this.restFocusKey = this.focusKey();
		if (moved || this.settling(nowMs)) {
			this.atRest = false;
		} else if (!this.atRest) {
			this.atRest = true;
			this.callbacks.onIdle?.();
		}
	}

	/** Whether something that the view needs is still on its way. The catalogue
	 *  points and the star background do not count. They load after the boot
	 *  and can take minutes. */
	private settling(nowMs: number): boolean {
		if (this.covered || this.ctx.loading || calibrationUi.bootPending) return true;
		if (nowMs - this.focus.focusStartTime < this.focus.focusDurationMs) return true;
		if (this.jumpJd !== null || this.seekAwaitsData) return true;
		if (this.focusLoads > 0 || this.systemData.isLoading()) return true;
		if (this.systemFade.fading || this.ctx.visibility.fading) return true;
		if (this.pointClouds.fading || this.exoplanetSystems.fading) return true;
		if (this.siteStructures.loading) return true;
		for (const bo of this.bodyObjects.values()) {
			if (bo.group.visible && bodyLoading(bo)) return true;
		}
		return false;
	}

	/** March the volumetric clouds. Free them when their option is off or the
	 *  GPU cannot draw them. `depthReady`: the air's prepass ran. */
	private updateCloudVolume(starPointLight: PointLight | undefined, depthReady: boolean): void {
		const plan = cloudVolumePlan();
		const support = plan && cloudVolumeSupport(this.renderer);
		if (!plan || !support) {
			this.cloudVolume?.dispose();
			this.cloudVolume = null;
			return;
		}
		if (!this.cloudVolume) {
			this.cloudVolume = new CloudVolume(this.renderer, support);
			this.scene.add(this.cloudVolume.composite);
		}
		const sun = this._cloudSun
			.copy(this.shadowLight.color)
			.multiplyScalar(this.shadowLight.intensity);
		if (starPointLight)
			sun.add(this._cloudPoint.copy(starPointLight.color).multiplyScalar(starPointLight.intensity));
		const ambient = this.ambientLights[0];
		this.cloudVolume.update({
			bodyObjects: this.bodyObjects,
			camera: this.camera,
			sunLight: sun,
			ambient: this._cloudAmbient.copy(ambient.color).multiplyScalar(ambient.intensity),
			plan,
			showClouds: sceneSettings().showClouds,
			depthReady,
			invalidate: this.invalidate
		});
	}

	private readonly _cloudSun = new Color();
	private readonly _cloudPoint = new Color();
	private readonly _cloudAmbient = new Color();

	/** Give the scene's target the option's sample count, or none inside a shell.
	 *  The haze there stops at one depth for each pixel, and more samples put
	 *  dark dots on a ridge against the sky. */
	private syncSceneSamples(insideShell: boolean): void {
		const target = this.composer.readBuffer;
		const samples = insideShell ? 0 : Math.min(this.graphics.msaaSamples, this.maxSceneSamples);
		if (target.samples === samples) return;
		target.samples = samples;
		// three reads the count only when it builds the target's buffers.
		target.dispose();
	}

	/** Closest the orbit comes to the focus: off its shape model or the lowest
	 *  of its relief, by the clearance its maps allow. The clamps hold the
	 *  surface itself. A galaxy holds the reader off where its data ends
	 *  (`galaxyZoomFloor`); a host's move lands where it was told. */
	private minCameraDistance(): number {
		const body = this.focusController?.current;
		if (!body) return POINT_MIN_DISTANCE;
		if (body.extrasolar) {
			const floor = this.limitsArmed ? this.galaxyZoomFloor(body) : 0;
			if (floor > 0) return floor;
		}
		const bo = this.bodyObjects.get(body.data.id);
		// Until its relief is in, the lowest the ground may go is not known: a
		// link into a basin must not open pushed up to the equator's height.
		const lowest = bo && (modelMinRadiusKm(bo) ?? reliefRadiiKm(bo)?.min ?? smallestRadiusKm(bo));
		if (this.focusController.groundView) {
			return kmToScene((lowest ?? effectiveRadiusKm(body.data)) + LANDED_KEEP_AWAY_KM);
		}
		return minCameraDistance(body, lowest, this.mapClearanceKm(bo));
	}

	/** `galaxyZoomFloor` of `body`, from the finest texel of its images. */
	private galaxyZoomFloor(body: PositionedBody): number {
		const id = body.extrasolar?.id;
		const texel = id === undefined ? null : (this.starfield.galaxyCards()?.texelArcsec(id) ?? null);
		return galaxyZoomFloor(body, this.camera, this.viewportH, texel);
	}

	/** `mapClearanceKm` at the point of `bo` straight under the camera. */
	private mapClearanceKm(bo: BodyObjects | undefined): number | undefined {
		if (!bo) return undefined;
		// The clamps run before the render that would bring the body's new spin
		// into its matrix: the stale one points beside the patch after a seek.
		bo.mesh?.updateWorldMatrix(true, false);
		return mapClearanceKm(bo, bo.mesh ? pointUnderCamera(bo.mesh, this.camera) : undefined);
	}

	/** Clearance the clamps keep over the ground of `body` along the unit
	 *  `direction` from its centre: finer where its maps are under the camera,
	 *  and level over its relief where it can be. */
	private clearanceKm(body: PositionedBody, direction: Vector3): number {
		const bo = this.bodyObjects.get(body.data.id);
		const clearance = surfaceClearanceKm(body, this.mapClearanceKm(bo));
		const surface = this.surfaceClamp(body, false);
		if (!bo || !surface || hasModelSurface(bo)) return clearance;
		const dir = _clearanceDir.copy(direction).applyQuaternion(surface.invQuat);
		const groundKm = surface.radialKm([dir.x, dir.y, dir.z]);
		return groundKm === null ? clearance : levelClearanceKm(bo, dir, groundKm, clearance);
	}

	/** {@link clearanceKm} along the camera's own radial, the one a clamp samples. */
	private clampClearanceKm(body: PositionedBody): number {
		const [x, y, z] = body.position ?? this.focus.focusTruePos;
		const [fx, fy, fz] = this.focus.focusTruePos;
		const from = _cameraRadial
			.copy(this.camera.position)
			.sub(_bodyOffset.set(x - fx, y - fy, z - fz));
		return this.clearanceKm(body, from.normalize());
	}

	/**
	 * Turn the camera with the spin of the body under it, so that close to the
	 * ground the ground holds still. A flight, a held camera and a view off the
	 * body hold their own course, and start the count again after.
	 */
	private followSpin(nowMs: number): void {
		const body = this.focusController.current;
		const flying = nowMs - this.focus.focusStartTime < this.focus.focusDurationMs;
		if (!body?.orientation || flying || this.holdingCamera || this.focus.aim) {
			this.spinFrom = null;
			return;
		}
		_spinNow.copy(bodyQuaternion(body.orientation, this.sceneJd, body.nutPrec));
		const from = this.spinFrom;
		this.spinFrom = { id: body.data.id, quat: _spinNow.clone() };
		if (!from || from.id !== body.data.id) return;
		const radiusKm = effectiveRadiusKm(body.data);
		const height = sceneToKm(this.controls.orbitPosition.length()) / radiusKm - 1;
		const t = MathUtils.clamp(
			(SPIN_FOLLOW_NONE - height) / (SPIN_FOLLOW_NONE - SPIN_FOLLOW_FULL),
			0,
			1
		);
		const share = t * t * (3 - 2 * t);
		if (share === 0) return;
		_spinStep.copy(_spinNow).multiply(from.quat.invert());
		this.controls.carry(_noTurn.identity().slerp(_spinStep, share));
	}

	/** A focused probe that touches down hands the camera to the body it
	 *  lands on, turned onto it; one that lifts off takes the camera back.
	 *  While it stands there, the camera goes where it goes. Not while the
	 *  date is held: the clock is then at a date the scene does not show. */
	private followLanding(nowMs: number): void {
		const flying = nowMs - this.focus.focusStartTime < this.focus.focusDurationMs;
		if (flying || this.holdingCamera || this.dateHeld()) return;
		const fc = this.focusController;
		const subject = fc.subject;
		if (subject) {
			// Only its record says it lifted off: a frame without its data is not that.
			const onGround = fc.onGroundAt(subject);
			if (onGround === false) fc.leaveGround();
			else if (onGround) fc.followSubject(this.sceneJd);
			return;
		}
		const current = fc.current;
		const landed = current && fc.landedSite(current);
		if (landed) fc.panToSurfacePoint(landed.host, landed.site, undefined, current);
	}

	/** The last move of the camera in a tick. The controls, clamps and flights
	 *  set the pose but not `matrixWorld`, so it is set here, after all of
	 *  them. The rest of the frame and the pointer handlers until the next
	 *  tick project with it. */
	private settleCamera(): void {
		this.settleLook();
		this.focusController.holdInitialView();
		this.camera.updateMatrixWorld();
		const heading = this.controls.heading;
		if (Math.abs(heading - this.reportedHeading) > HEADING_REPORT_STEP) {
			this.reportedHeading = heading;
			this.callbacks.onHeading?.(heading);
		}
	}

	/** A flight or a held camera owns the camera, and ends a turn where the
	 *  view stands; otherwise a clamp's push this frame goes into the orbit. */
	private settleLook(): void {
		// A flight holds its camera target until it settles.
		if (this.holdingCamera || this.focus.camTargetWorld) this.controls.endLook();
		else this.controls.adoptPlacement();
	}

	/** The focused object and the body it may tunnel into. None while the
	 *  camera is held. */
	private nearSurfaces():
		| { focused: PositionedBody; parent: PositionedBody | undefined; onGround: boolean }
		| undefined {
		const focused = this.holdingCamera ? undefined : this.focusController.current;
		if (!focused) return undefined;
		const parentId = collisionParentId(focused.data.parentId);
		const parent = parentId ? this.ctx.getBody(parentId) : undefined;
		return { focused, parent, onGround: this.focusController.groundView };
	}

	/**
	 * Keep the camera from tunnelling into the focused object's parent (e.g.
	 * Earth while focused on the ISS): minDistance only guards the focused body
	 * itself, but the orbit sphere around a low orbiter dips below its parent.
	 * The clamp caps its wall at the focused object's own radial distance, so a
	 * low orbiter stays reachable without clipping the parent.
	 *
	 * The focused body needs the same wall where its surface leaves the sphere
	 * minDistance describes: a shape model, or relief the camera may come down
	 * to. A planet is its own parent, and is walled once. Turned onto a point
	 * of its ground, the camera may come down to that ground.
	 */
	private clampToSurfaces({
		focused,
		parent,
		onGround
	}: {
		focused: PositionedBody;
		parent: PositionedBody | undefined;
		onGround: boolean;
	}): void {
		const { camera } = this;
		const at = this.focus.focusTruePos;
		const own = parent?.data.id === focused.data.id;
		if (parent) {
			const surface = this.surfaceClamp(parent, own && onGround);
			clampCameraOutsideBody(camera, parent, at, surface, this.clampClearanceKm(parent));
		}
		if (own) return;
		const surface = this.surfaceClamp(focused, onGround);
		if (surface)
			clampCameraOutsideBody(camera, focused, at, surface, this.clampClearanceKm(focused));
	}

	/** The ground the gestures scale to: the one the clamps hold. */
	private readonly motionGround: MotionGround = {
		clearanceKm: (body, direction) =>
			this.focusController.groundView && body === this.focusController.current
				? LANDED_KEEP_AWAY_KM
				: this.clearanceKm(body, direction),
		radiusKm: (body, direction) => {
			const surface = this.surfaceClamp(body, false);
			if (!surface) return null;
			const dir = _lookDir.copy(direction).applyQuaternion(surface.invQuat);
			const radialKm = surface.radialKm([dir.x, dir.y, dir.z]);
			// A shape model's radii run from its own centre, off the body's.
			const off = surface.centerOffsetScene;
			if (radialKm === null || !off) return radialKm;
			return (
				radialKm + sceneToKm(off[0] * direction.x + off[1] * direction.y + off[2] * direction.z)
			);
		}
	};

	/** Without stars to draw, the camera stays inside the solar system. Until
	 *  the starfield knows, the camera goes no farther out than it is. With
	 *  galaxies it goes out to their tree's reach. */
	private maxCameraDistance(): number {
		switch (this.starfield.availability()) {
			case 'yes':
				return this.starfield.galaxyReach() ?? CAMERA_MAX_DISTANCE;
			case 'no':
				return SOLAR_MAX_DISTANCE;
			case 'unknown':
				return Math.max(SOLAR_MAX_DISTANCE, this.camera.position.distanceTo(this.controls.target));
		}
	}

	/** The planetary system of the focused star or planet. It draws only out
	 *  of the solar system, where the stars take the sky. */
	private updateExoplanetSystems(dtMs: number): void {
		const [fx, fy, fz] = this.focus.focusTruePos;
		const cam = this.camera.position;
		this.exoplanetSystems.update({
			jd: this.sceneJd,
			camera: [fx + cam.x, fy + cam.y, fz + cam.z],
			viewportPx: this.viewportH,
			fovDeg: this.camera.fov,
			dtMs,
			outside: 1 - this.starfield.skyboxShare(),
			lensPixel: pixelAngle(this.camera, this.viewportH * this.renderer.getPixelRatio()),
			focused: this.focusController.current ?? this.tripEndInView()
		});
	}

	/** The halos that the view picks. They show out of the solar system, in
	 *  the sky of stars, and not inside a planetary system of another star,
	 *  whose sky the other stars are. */
	private updateViewPromotion(dtMs: number, nowMs: number): void {
		const visibility = this.ctx.visibility;
		this.viewPromotion.update({
			camera: this.camera,
			basis: this.focus.focusTruePos,
			widthPx: this.viewportH * this.camera.aspect,
			heightPx: this.viewportH,
			dtMs,
			nowMs,
			active:
				this.viewOpen &&
				visibility.systemShare === 0 &&
				visibility.starShare > 0 &&
				visibility.insideShare < 1
		});
		visibility.viewShares = this.viewPromotion.shares;
	}

	/** The end of the drawn trip nearest a point the camera follows on it. Its system
	 *  stays drawn, or a star of a pair leaves the orbit the trip meets it on. */
	private tripEndInView(): PositionedBody | undefined {
		if (!this.travelFocus) return undefined;
		const at = this.focus.focusTruePos;
		let nearest: PositionedBody | undefined;
		let nearestDistance = Infinity;
		for (const id of this.travelPath.endIds) {
			const body = this.ctx.getBody(id);
			const place = body && this.whereBody(body);
			if (!place) continue;
			const distance = f64dist(at, place);
			if (distance < nearestDistance) {
				nearest = body;
				nearestDistance = distance;
			}
		}
		return nearest;
	}

	/** The solar system's share of the view. Its zones refresh when the fade
	 *  brings it back, and the data that waits for it loads when it first shows. */
	private updateSystemShare(dtMs: number): void {
		const visibility = this.ctx.visibility;
		if (!this.viewOpen) {
			visibility.systemShare = 0;
			return;
		}
		const [fx, fy, fz] = this.focus.focusTruePos;
		const cam = this.camera.position;
		const fromBarycentre = Math.hypot(fx + cam.x, fy + cam.y, fz + cam.z);
		this.systemOn = systemShown(fromBarycentre, this.viewportH, this.camera.fov, this.systemOn);
		this.systemFade.step(this.systemOn, dtMs);
		const share = this.systemFade.share;
		const wasHidden = visibility.systemShare === 0;
		visibility.systemShare = share;
		this.pointClouds.setFade(share);
		if (share > 0) this.ctx.showSolarSystem();
		if (wasHidden && share > 0) this.ctx.refreshTick(jdToDate(this.clock.jd));
		if (share === 0 && !this.ladderAsked) {
			this.ladderAsked = true;
			void loadSunLadder(this.ctx).then((ids) => {
				if (this.disposed) return;
				visibility.ladder = ids;
				const bodies = ids.map((id) => this.ctx.getBody(id)).filter((b) => b !== undefined);
				this.focusController.promotion.buildLadder(bodies);
			});
		}
	}

	/** Hysteresis gate for the tight-far regime (`distance` = camera to focus,
	 *  scene units). */
	private updateTightFar(distance: number): void {
		// Reversed-Z precision is distance-relative — no far squeeze needed, the
		// real Sun and heliocentric trails stay renderable at any zoom.
		if (isReversedDepth()) return;
		const id = this.focusController.current?.data.id;
		const radius = (id && this.bodyObjects.get(id)?.radiusScene) || 0;
		const bound = this.tightFar ? TIGHT_FAR_RELEASE : TIGHT_FAR_ENGAGE;
		this.tightFar =
			radius > 0 && this.ctx.visibility.activeSystemId !== null && distance < radius * bound;
	}

	/**
	 * The far plane of the logarithmic-depth fallback. Its precision scales as
	 * 1/log2(far + 1). Zoomed into a subsystem, far comes in to what the
	 * subsystem draws, so close-up terrain does not z-fight. Bodies outside the
	 * active system are hidden and do not hold the plane out. The Sun and the
	 * system's extent hold it out; in tight-far a proxy Sun stands in
	 * (updateSunProxy). Outside a subsystem, far goes past the camera's target
	 * and past the barycentre, so the Sun draws from a far star too.
	 */
	private updateDepthFar(): void {
		if (isReversedDepth()) return;
		const [fx, fy, fz] = this.focus.focusTruePos;
		const cam = this.camera.position;
		const span = Math.max(cam.length(), Math.hypot(fx + cam.x, fy + cam.y, fz + cam.z));
		let far = Math.max(CAMERA_FAR_DEFAULT, span * FAR_MARGIN);
		const sysId = this.ctx.visibility.activeSystemId;
		if (sysId) {
			// Seed with the camera's own reach so we never clip what we're looking at.
			let maxDistSq = this.camera.position.lengthSq();
			const consider = (pos: [number, number, number]) => {
				const dx = pos[0] - fx;
				const dy = pos[1] - fy;
				const dz = pos[2] - fz;
				const d2 = dx * dx + dy * dy + dz * dz;
				if (d2 > maxDistSq) maxDistSq = d2;
			};
			const sunBo = this.bodyObjects.get(SUN_ID);
			if (this.tightFar) {
				// Any in-system orbit stays within apoapsis < 2·a of the root.
				const root = this.bodyObjects.get(sysId)?.body.position;
				if (root) {
					const rootDist = Math.hypot(root[0] - fx, root[1] - fy, root[2] - fz);
					const reach = rootDist + this.ctx.bodies.getSystemExtent(sysId) * AU_SCALE * 2;
					maxDistSq = Math.max(maxDistSq, reach * reach);
				}
			} else {
				// The Sun stays lit and visible from inside a subsystem
				// (hasFullRendering excludes it) — keep it in range.
				if (sunBo?.body.position) consider(sunBo.body.position);
			}
			// Everything rendered while zoomed in holds the far plane — bodyObjects,
			// not ctx.bodies.majorBodies, so in-system probes (JWST from the Moon)
			// and L-point markers count too. Out-of-system bodies fail
			// hasFullRendering; their sub-pixel meshes clip harmlessly.
			for (const bo of this.bodyObjects.values()) {
				const p = bo.body.position;
				if (p && this.ctx.visibility.hasFullRendering(bo.body)) consider(p);
			}
			far = Math.min(far, Math.max(FAR_MIN, Math.sqrt(maxDistSq) * FAR_MARGIN));
		}
		if (Math.abs(far - this.camera.far) > this.camera.far * FAR_UPDATE_EPS) {
			this.camera.far = far;
			this.camera.updateProjectionMatrix();
		}
	}

	/**
	 * Stand-in Sun for the tight-far regime: re-seat the Sun's visuals at
	 * SUN_PROXY_FAR_FRACTION × far along the true direction, scaled the same
	 * factor — angular size and surface brightness are distance-invariant, so
	 * disc/corona/bloom render pixel-identical. Lighting reads the true
	 * `body.position`, unaffected. Must run after updateDepthFar and after
	 * repositionBodies (so this write wins). `refraction` rotates the visual
	 * direction by the atmospheric lift; lighting keeps the true direction.
	 */
	private updateSunProxy(refraction: { angleRad: number; up: Vector3 } | null): void {
		const sunBo = this.bodyObjects.get(SUN_ID);
		const sunAt = sunBo?.body.position;
		if (!sunBo || !sunAt) return;
		const [fx, fy, fz] = this.focus.focusTruePos;
		const [sx, sy, sz] = sunAt;
		let rx = sx - fx;
		let ry = sy - fy;
		let rz = sz - fz;
		if (refraction) {
			const cam = this.camera.position;
			const dir = this._tmpV3.set(rx - cam.x, ry - cam.y, rz - cam.z);
			const dist = dir.length();
			dir.divideScalar(dist);
			// Lift toward the zenith component perpendicular to the view ray;
			// small-angle rotation is exact enough at ≲1°.
			const lift = _sunLiftDir.copy(refraction.up).addScaledVector(dir, -refraction.up.dot(dir));
			if (lift.lengthSq() > 1e-12) {
				dir.addScaledVector(lift.normalize(), refraction.angleRad).normalize();
				rx = cam.x + dir.x * dist;
				ry = cam.y + dir.y * dist;
				rz = cam.z + dir.z * dist;
			}
		}
		let k = 1;
		if (this.tightFar) {
			const proxyDist = this.camera.far * SUN_PROXY_FAR_FRACTION;
			const trueDist = Math.hypot(rx, ry, rz);
			if (trueDist > proxyDist) k = proxyDist / trueDist;
		}
		// k = 1 with no proxy and no lift applied: positions are
		// repositionBodies' — nothing to do.
		if (k === 1 && this.sunProxyK === 1 && !refraction) return;
		if (this.sunProxyK === 1) {
			// Entering the regime: capture bases (mesh scale may carry PCK radii).
			this.sunBaseMeshScale = sunBo.mesh?.scale.x ?? 1;
			this.sunBaseCoronaScale = sunBo.corona?.scale.x ?? 0;
		}
		sunBo.root.position.set(rx * k, ry * k, rz * k);
		sunBo.mesh?.scale.setScalar(this.sunBaseMeshScale * k);
		sunBo.corona?.scale.set(this.sunBaseCoronaScale * k, this.sunBaseCoronaScale * k, 1);
		this.sunProxyK = k;
	}

	/** OrbitControls applies its speeds when the gesture event fires, not in
	 *  `update()`, so the scale is refreshed once a frame and read from there. */
	private setMotionScale(scale: MotionScale): void {
		this.motionScale = scale;
		this.controls.rotateSpeed = scale.rotate;
		this.controls.panSpeed = scale.translate;
		this.controls.zoomSpeed = scale.translate;
	}

	/** @internal Whether the probe stands on a body at the clock's date, as the
	 *  last frame drew it; its parent is then the body it stands on. */
	isLanded(id: string): boolean {
		return Boolean(this.bodyObjects.get(id)?.isLanded);
	}

	/** @internal Whether the map on the ground of `id` hides what stands on it. */
	hasOwnNames(id: string): boolean {
		const bo = this.bodyObjects.get(id);
		return !!bo && hasOwnNames(bo);
	}

	/** @internal Whether the tile host has failed the tiles that `id` draws its
	 *  surface from: they are not asked for again this session. */
	tilesFailed(id: string): boolean {
		const bo = this.bodyObjects.get(id);
		const drawn = bo?.surfaceMap?.from ? bo.reliefTiles : bo?.tileOverlay;
		return Boolean(drawn?.chain.dead);
	}

	/** @internal Distance from `bodyId`'s centre to the surface as it is drawn
	 *  this frame, in km, under a body-fixed place; null while its terrain or
	 *  radii are still loading. What a shape laid on the ground follows. */
	surfaceRadialKm(bodyId: string, latitude: number, longitude: number): number | null {
		const body = this.ctx.getBody(bodyId);
		if (!body) return null;
		const dir = surfaceDirection(latitude, longitude, body.drawnRadii);
		return renderedSurfaceRadialKm(
			this.bodyObjects.get(bodyId),
			bodyId,
			effectiveRadiusKm(body.data),
			dir
		);
	}

	/** {@link buildSurfaceClamp}, built once a frame for each body: the clamps
	 *  and the gestures ask for it many times over. */
	private surfaceClamp(body: PositionedBody, seated: boolean): SurfaceClampContext | undefined {
		if (this.surfaceClampsFrame !== this.frameIndex || this.surfaceClampsJd !== this.sceneJd) {
			this.surfaceClamps.clear();
			this.surfaceClampsFrame = this.frameIndex;
			this.surfaceClampsJd = this.sceneJd;
		}
		const key = seated ? `${body.data.id}|seated` : body.data.id;
		if (this.surfaceClamps.has(key)) return this.surfaceClamps.get(key);
		const surface = this.buildSurfaceClamp(body, seated);
		this.surfaceClamps.set(key, surface);
		return surface;
	}

	/** How to sample the camera floor under `body`: its shape model when one is
	 *  mounted, else the rendered relief, where the body carries an orientation
	 *  to sample it in. Undefined leaves the clamp on the sphere at the body's
	 *  radius. */
	private buildSurfaceClamp(
		body: PositionedBody,
		seated: boolean
	): SurfaceClampContext | undefined {
		const bo = this.bodyObjects.get(body.data.id);
		if (hasModelSurface(bo))
			// The model's own quaternion, not a recomputed one: the mount carries
			// no rotation, so this is exactly the frame the mesh is drawn in —
			// including for bodies whose attitude comes from somewhere other than
			// the IAU spin the sphere would use.
			return {
				invQuat: bo!.model!.quaternion.clone().invert(),
				seated,
				outerRadiusKm: modelOuterRadiusKm(bo),
				centerOffsetScene: modelCenterOffsetScene(bo),
				radialKm: (dir) => modelSurfaceRadialKm(bo, dir)
			};
		const relief = bo && reliefRadiiKm(bo);
		if (!body.orientation || (!seated && !relief)) return undefined;
		return {
			invQuat: bodyQuaternion(body.orientation, this.sceneJd, body.nutPrec).invert(),
			seated,
			outerRadiusKm: relief?.max,
			radialKm: (dir) => renderedSurfaceRadialKm(bo, body.data.id, body.data.radiusKm, dir)
		};
	}

	/**
	 * Route resident models between the main scene and the overlay, and run the
	 * per-frame upkeep of a focused mounted model. Natural-body models render
	 * mounted in the main scene — reversed-Z holds up at asteroid scale, and
	 * single closed scan meshes don't carry the coplanar geometry that z-fights
	 * on spacecraft GLBs. While a spacecraft model is resident they re-parent
	 * into the overlay instead, so probe/target depth resolves in one pass.
	 */
	private updateModelMounts(): void {
		let overlayActive = false;
		for (const bo of this.bodyObjects.values()) {
			if (bo.model && isModelBearing(bo.body) && isDrawn(bo)) {
				overlayActive = true;
				break;
			}
		}
		this.overlayActive = overlayActive;
		for (const bo of this.bodyObjects.values()) {
			const root = bo.model;
			if (!root) continue;
			const drawn = isDrawn(bo);
			const mount = bo.modelRoot;
			if (!mount) {
				// A spacecraft model has no place in the main scene: the overlay
				// scene holds it, and only while the craft is drawn.
				if (drawn && root.parent !== this.modelScene) this.modelScene.add(root);
				else if (!drawn && root.parent) root.removeFromParent();
				continue;
			}
			if (overlayActive && drawn) {
				if (root.parent !== this.modelScene) this.modelScene.add(root);
			} else if (root.parent !== mount) {
				// Back from an overlay episode: restore the fit normalisation the
				// secondary-model pass overwrote.
				mount.add(root);
				const fit = root.userData as { fitScale?: number; centerOffset?: Vector3 };
				root.scale.setScalar(fit.fitScale ?? 1);
				root.position.set(0, 0, 0);
				if (fit.centerOffset) root.position.addScaledVector(fit.centerOffset, -1);
			}
		}
		if (overlayActive) {
			this.shadowLight.castShadow = false;
			return;
		}
		this.updateFocusedMountedModel();
	}

	/**
	 * Per-frame upkeep of a focused mounted model: mount scale and a
	 * model-tight self-shadow frustum on the shared subsystem sun light.
	 * Direct lighting and eclipse need no special handling — the model shares
	 * the scene lights and per-fragment eclipse factor with every other body.
	 */
	private updateFocusedMountedModel(): void {
		const bo = this.overlayModelBo();
		const mount = bo?.model && bo.model.parent === bo.modelRoot ? bo.modelRoot : null;
		if (!bo || !mount) {
			this.shadowLight.castShadow = false;
			return;
		}
		// radiusScene can move after load (true_scale); keep the mount's
		// model-unit → scene-unit scale synced.
		const s = modelUnitScene(bo);
		mount.scale.setScalar(s);

		// Self-shadows reuse the subsystem sun light with its frustum shrunk to
		// a tight box around the model. The light is re-seated MODEL_SHADOW_DIST·s
		// from the model: lighting only reads the direction, but shadow-depth
		// float32 math would cancel catastrophically at scene-scale distance.
		const castShadow = this.shadowLight.intensity > 0;
		this.shadowLight.castShadow = castShadow;
		if (!castShadow) return;
		const sunAt = this.bodyObjects.get(SUN_ID)?.body.position;
		const at = bo.body.position;
		if (!sunAt || !at) return;
		this._tmpSun.set(sunAt[0] - at[0], sunAt[1] - at[1], sunAt[2] - at[2]).normalize();
		this.shadowLight.position
			.copy(bo.root.position)
			.addScaledVector(this._tmpSun, MODEL_SHADOW_DIST * s);
		this.shadowLight.target.position.copy(bo.root.position);
		const cam = this.shadowLight.shadow.camera;
		cam.left = cam.bottom = -MODEL_SHADOW_EXTENT * s;
		cam.right = cam.top = MODEL_SHADOW_EXTENT * s;
		cam.near = MODEL_SHADOW_NEAR * s;
		cam.far = MODEL_SHADOW_FAR * s;
		cam.updateProjectionMatrix();
		this.shadowLight.shadow.normalBias = MODEL_SHADOW_NORMAL_BIAS * s;
	}

	/**
	 * Composite the focused body's 3D model over the main render. The model
	 * lives in `modelScene` at unit scale; the overlay camera mirrors the main
	 * camera's orientation at a distance that keeps the model's screen footprint
	 * matching what the body sphere occupied, with tight near/far for depth.
	 * The main scene's depth goes into the canvas first, so that the ground in
	 * front of the model hides it.
	 * Skipped while no spacecraft model is resident — natural-body models then
	 * render mounted in the main scene (see `updateModelMounts`).
	 * Returns the model as a source for the exposure meter, which reads only the
	 * main render. The source is a white face toward the Sun over the disc of the model.
	 */
	private renderModelOverlay(): MeteredSource | null {
		if (!this.overlayActive) return null;
		const bo = this.overlayModelBo();
		if (!bo?.model) return null;

		// Seat a landed probe on its feet at the surface (origin) so it rests on the
		// terrain, not bbox-centred half-buried; flying probes stay centred. Scale
		// and position may carry a secondary-model transform from an earlier frame
		// (see below) — reset to the fit normalisation before seating.
		const fit = bo.model.userData as {
			centerOffset?: Vector3;
			feetOffset?: Vector3;
			fitScale?: number;
		};
		bo.model.scale.setScalar(fit.fitScale ?? 1);
		bo.model.position.set(0, 0, 0);
		if (bo.isLanded && fit.feetOffset) {
			bo.model.position
				.copy(fit.feetOffset)
				.applyQuaternion(bo.model.quaternion)
				.multiplyScalar(-1);
		} else if (fit.centerOffset) {
			bo.model.position.copy(fit.centerOffset).multiplyScalar(-1);
		}

		// Mirror the overlay camera off the body's render-space position, not the
		// focus origin — during flies focusTruePos lags the body's true motion and
		// the model would render displaced from the main-scene body (labels detach).
		this._tmpV3.copy(this.camera.position).sub(bo.root.position);
		const camDist = this._tmpV3.length();
		// Model is normalised to radius 1 in modelScene; this overlayDist makes it
		// subtend exactly what the radiusScene sphere would, so the model renders
		// true-to-scale and label occlusion/anchoring can mirror it via modelUnitScene.
		const unit = modelUnitScene(bo);
		const overlayDist = camDist / unit;
		this.modelCamera.position.copy(this._tmpV3).normalize().multiplyScalar(overlayDist);
		this.modelCamera.quaternion.copy(this.camera.quaternion);
		this.modelCamera.aspect = this.camera.aspect;

		// Secondary resident models — a focused probe and its fit-center target
		// (OSIRIS-REx over Bennu) hold one model each — draw in the same pass at
		// their true relative offset and scale, expressed in primary-model units.
		let extraReach = 0;
		for (const other of this.bodyObjects.values()) {
			const m = other.model;
			if (!m || other === bo || !isDrawn(other)) continue;
			const s = modelUnitScene(other) / unit;
			const ofitScale = (m.userData as { fitScale?: number }).fitScale ?? 1;
			m.scale.setScalar(ofitScale * s);
			m.position.subVectors(other.root.position, bo.root.position).divideScalar(unit);
			const ofit = m.userData as { centerOffset?: Vector3; feetOffset?: Vector3 };
			// A landed craft stands on its feet, as the primary does.
			if (other.isLanded && ofit.feetOffset) {
				m.position.addScaledVector(
					this._tmpFeet.copy(ofit.feetOffset).applyQuaternion(m.quaternion),
					-s
				);
			} else if (ofit.centerOffset) m.position.addScaledVector(ofit.centerOffset, -s);
			const reach = m.position.length() + s;
			if (reach > extraReach) extraReach = reach;
		}
		this.modelCamera.near = Math.max(0.01, overlayDist - 5 - extraReach);
		this.modelCamera.far = overlayDist + 50 + extraReach;
		this.modelCamera.updateProjectionMatrix();

		// Sun direction in the overlay = (sun - focus) normalised, applied as
		// the directional light position (target at origin, distance arbitrary).
		const sunAt = this.bodyObjects.get(SUN_ID)?.body.position;
		// `overlayModelBo` returns a drawn body: it has a place.
		const at = bo.body.position!;
		let irradiance = 1;
		if (sunAt) {
			this._tmpSun.set(sunAt[0] - at[0], sunAt[1] - at[1], sunAt[2] - at[2]);
			if (this.physical || sceneSettings().realisticLighting)
				irradiance = sunIrradianceFactor(this._tmpSun.length());
			this._tmpSun.normalize();
			this.modelLight.position.copy(this._tmpSun).multiplyScalar(10);
		}

		// Contact shadow only for a landed probe in local daytime: nothing to cast
		// onto in flight, no craft to cast one at a crash site, unlit at night.
		// Tilt the receiver to the local tangent — model +Y is up under the nadir
		// orientation.
		if (this.modelShadowPlane) {
			this._tmpUp.set(0, 1, 0).applyQuaternion(bo.model.quaternion);
			const daytime = this._tmpSun.dot(this._tmpUp) > 0.03;
			this.modelShadowPlane.visible = Boolean(bo.isLanded) && !bo.isCrashed && daytime;
			if (this.modelShadowPlane.visible) {
				this.modelShadowPlane.quaternion.setFromUnitVectors(this._planeNormal, this._tmpUp);
			}
		}

		// The sunlight that the occluders leave where the model stands, with the
		// light their air bends in: a nearby rover is in its own planet's night.
		this._tmpV3.copy(bo.root.position);
		const inView = evaluateEclipseFactor(this._tmpV3, this._tmpV3);
		const leak = evaluateEclipseLeak(this._tmpV3, this._tmpV3, this._tmpLeak);
		const [sr, sg, sb] = SUN_LIGHT_COLOUR;
		this.modelLight.color.setRGB(
			sr * (inView + leak.x),
			sg * (inView + leak.y),
			sb * (inView + leak.z)
		);
		this.modelLight.intensity =
			SUN_LIGHT_INTENSITY * irradiance * this.sunIntensityScale * this.exposureGain;
		this.modelScene.environmentIntensity =
			ENV_BASE_INTENSITY * inView * irradiance * this.exposureGain;

		// Debug axis arrows share the model's world attitude (model sits at the
		// overlay origin), drawn over it so the pointing config reads clearly.
		if (this.showPointingAxes) {
			if (!this.pointingAxes) {
				this.pointingAxes = this.buildPointingAxes();
				this.modelScene.add(this.pointingAxes);
			}
			this.pointingAxes.quaternion.copy(bo.model.quaternion);
			// Arrows are built at unit length; scale them to a constant angular size
			// (~0.45·overlayDist keeps tips inside the 60° overlay frame) so they stay
			// on-screen when the model is zoomed in enough to overflow, capped at 0.8
			// so they stay glued to the model when zoomed out.
			this.pointingAxes.scale.setScalar(Math.min(0.8, 0.45 * overlayDist));
			this.pointingAxes.visible = true;
		} else if (this.pointingAxes) {
			this.pointingAxes.visible = false;
		}

		const box = bo.model.userData as { boxCenter: Vector3; halfExtents: Vector3 };
		this._tmpV3.copy(box.boxCenter).applyQuaternion(bo.model.quaternion).add(bo.model.position);
		this.modelCamera.getWorldDirection(this._tmpFwd);
		const boxFront =
			this._tmpV3.sub(this.modelCamera.position).dot(this._tmpFwd) - box.halfExtents.length();

		this.renderer.autoClear = false;
		this.renderer.clearDepth();
		this.modelDepthPass.run(
			this.renderer,
			this.composer.readBuffer.depthTexture!,
			this.camera,
			this.modelCamera,
			unit,
			boxFront
		);
		this.renderer.render(this.modelScene, this.modelCamera);
		this.renderer.autoClear = true;

		const radiusPx = Math.asin(Math.min(1 / overlayDist, 1)) * this.pxPerRad();
		const source = this._overlaySource;
		source.luminance = (SUN_ILLUMINANCE_LX / Math.PI) * irradiance * (inView + leak.y);
		source.share = Math.min(
			(Math.PI * radiusPx * radiusPx) / (this.camera.aspect * this.viewportH ** 2),
			1
		);
		return source;
	}

	/** CSS pixels per radian of angular size at the camera. */
	private pxPerRad(): number {
		return this.viewportH / 2 / Math.tan((this.camera.fov * Math.PI) / 360);
	}

	private trailView(): TrailView {
		const v = this._trailView;
		const cam = this.camera.position;
		v.camX = cam.x;
		v.camY = cam.y;
		v.camZ = cam.z;
		v.tolAngle = TRAIL_DRIFT_PX / this.pxPerRad();
		return v;
	}

	private cloudViewInfo(): CloudViewInfo {
		const cam = this.camera.position;
		return {
			camPos: [cam.x, cam.y, cam.z],
			pxPerRad: this.pxPerRad()
		};
	}

	/** @internal Where the camera orbits the focused body, in scene units: a
	 *  middle-drag tilt is the view's, not the place's. */
	getCameraState() {
		const cam = this.controls.orbitPosition;
		return cartesianToSpherical(
			[cam.x, cam.y, cam.z],
			[0, 0, 0],
			this.focusController.focusedBodyQuat()
		);
	}

	// -- what the reader may do -------------------------------------------------

	/** @internal Turn dragging the camera round the focused body on or off. Pan
	 *  goes with it: a two-finger drag and a right-drag are the same gesture to
	 *  a reader told the map does not move. */
	setDragEnabled(enabled: boolean): void {
		this.controls.enableRotate = enabled;
		this.controls.enablePan = enabled;
	}

	/** @internal */
	setZoomEnabled(enabled: boolean): void {
		this.controls.enableZoom = enabled;
	}

	/** @internal Whether a click on a body, a dot or a scene label takes the
	 *  focus. */
	setBodySelectEnabled(enabled: boolean): void {
		this.bodySelectEnabled = enabled;
	}

	/** @internal Whether a click on a nomenclature label is reported. */
	setFeatureSelectEnabled(enabled: boolean): void {
		this.featureSelectEnabled = enabled;
	}

	/** @internal Whether a click on a star takes the focus. */
	setStarSelectEnabled(enabled: boolean): void {
		this.starSelectEnabled = enabled;
	}

	/** Every way a reader takes the focus runs through the focus controller, so
	 *  the gesture and the host's list of focusable bodies are answered there. */
	private readonly readerMayFocus = (body: PositionedBody): boolean =>
		this.bodySelectEnabled && this.focusable(body.data.id);

	private focusable(id: string): boolean {
		return this.focusableBodies?.has(id) ?? true;
	}

	/** A body, a dot or a star picked on the canvas takes the focus. */
	private readonly pickBody = (body: PositionedBody): void => {
		this.pickSerial++;
		this.focusController.handleFocus(body);
	};

	/** @internal Forget a clicked star or nebula whose body is still loading. */
	dropPendingPick(): void {
		this.pickSerial++;
	}

	/** Whether a click may take a star or a nebula. Inside another star's
	 *  planetary system the other stars are its sky, as the skybox is in the
	 *  solar system: they take no clicks. */
	private extrasolarSelectable(): boolean {
		return (
			this.starSelectEnabled && this.bodySelectEnabled && this.ctx.visibility.insideShare === 0
		);
	}

	/**
	 * A click on a star, a nebula or a halo of the view, with the ID that its
	 * node's ID file or its name-tree row gives. The lookup that a link to it
	 * uses gives its body. Then it is a picked body like a dot. A later pick or
	 * any change of focus before the loads end drops it. False for none.
	 */
	private pickExtrasolar(id: number | Promise<number> | null): boolean {
		if (!id) return false;
		const serial = ++this.pickSerial;
		const focusChanges = this.focusController.focusChanges;
		const current = (): boolean =>
			serial === this.pickSerial && focusChanges === this.focusController.focusChanges;
		void (async () => {
			const objectId = extrasolarObjectId(await id);
			if (!current() || !this.focusable(objectId)) return;
			this.callbacks.onStarPick?.();
			await this.ctx.ensureBody(objectId, jdToDate(this.clock.jd));
			const body = this.ctx.getBody(objectId);
			if (!body) throw new Error(`no record for ${objectId}`);
			if (current()) this.pickBody(body);
		})().catch((err: unknown) => console.warn('[extrasolar] the picked object did not load:', err));
		return true;
	}

	/** @internal One finger drags the page instead of the map: the camera answers
	 *  to two fingers only, and the canvas lets the browser scroll on one. */
	setCooperativeTouch(cooperative: boolean): void {
		this.controls.touches.ONE = cooperative ? NO_TOUCH_GESTURE : TOUCH.ROTATE;
		this.canvas.style.touchAction = cooperative ? 'pan-x pan-y' : 'none';
	}

	/** @internal Where the reader may take the camera; null lifts every limit.
	 *  `bodies` names the ids a reader click may focus. */
	setCameraLimits(band: CameraBand | null, bodies: readonly string[] | null): void {
		this.cameraBand = band;
		this.focusableBodies = bodies ? new Set(bodies) : null;
	}

	/** The reader has taken the camera, so the band applies to where it goes
	 *  next. Fired by the orbit controls and by the keyboard step. */
	private armLimits = (): void => {
		this.limitsArmed = true;
	};

	/** @internal A move the host asked for. It lands wherever it was told to,
	 *  band or no band, and the limits pick up again on the reader's next move. */
	disarmLimits(): void {
		this.limitsArmed = false;
	}

	/**
	 * Hold the camera inside the host's band, if this frame's move was the
	 * reader's to hold: a flight is the host's, and so is a held camera.
	 *
	 * Ahead of the surface clamps, which only push the camera out along its own
	 * radial and so leave the lat and lon this settles on untouched. The band is
	 * read on the body's own frame, so a turning body carries a camera resting
	 * against an edge round with it.
	 */
	private applyReaderLimits(nowMs: number): void {
		if (!this.limitsArmed || !this.cameraBand || this.holdingCamera) return;
		if (nowMs - this.focus.focusStartTime < this.focus.focusDurationMs) return;
		const band = this.cameraBand;
		const quat = this.focusController.focusedBodyQuat();
		this.controls.moveOrbit((orbit) => clampCameraToLimits(orbit, band, quat));
	}

	private static readonly INPUT_EVENTS = [
		'pointerdown',
		'pointermove',
		'pointerup',
		'wheel'
	] as const;

	/** Keep rendering for a while: something the frame flags can't see changed. */
	invalidate = (): void => {
		this.wakeUntilFrame = this.frameIndex + SceneRenderer.WAKE_FRAMES;
	};

	private focusKey(): string {
		const vis = this.ctx.visibility;
		return `${this.focusController.current?.data.id ?? ''}|${vis.focusedSystemId ?? ''}|${vis.activeSystemId ?? ''}`;
	}

	/**
	 * Render on demand: an idle scene (clock paused, camera at rest, nothing
	 * streaming) renders only a heartbeat frame, and one moved by the clock
	 * alone at real-time pace renders at half rate. Everything else renders
	 * every frame. Under a cover only loading renders — a flight, and the
	 * uploads and unloads spread over frames — so the scene is ready to show
	 * the moment the cover goes.
	 */
	/** Camera position relative to the focused body, in scene units. */
	cameraOffsetFromFocus(): Vec3 {
		const focused = this.focusController.current;
		const basis = this.focus.focusTruePos;
		const cam = this.camera.position;
		const at = focused?.position;
		if (!at) return [cam.x, cam.y, cam.z];
		return [cam.x + basis[0] - at[0], cam.y + basis[1] - at[1], cam.z + basis[2] - at[2]];
	}

	/** Hand the camera to a host until {@link releaseCamera}. Any fly in flight
	 *  is dropped: two things cannot drive one camera. */
	holdCamera(): void {
		if (this.holdingCamera) return;
		this.disarmLimits();
		this.holdingCamera = true;
		this.controls.enabled = false;
		this.controls.endLook();
		this.focus.camOriginWorld = null;
		this.focus.camTargetWorld = null;
		this.focus.camTargetOffset = null;
		this.focus.camOriginOffset = null;
		this.focus.camTargetSpun = null;
		this.focus.flyQ0 = null;
		this.focus.orbitFly = false;
		this.focus.arcOrbit = false;
		this.focus.cameraStaysOnBody = false;
		this.focus.aim = null;
		this.focus.aimLooks = false;
		this.focus.aimPose = null;
	}

	setHeldPose(pose: CameraPose): void {
		this.cameraHold = pose;
	}

	/** Give the camera back: the controls pick it up where the host left it,
	 *  orbiting the focused body again. */
	releaseCamera(): void {
		if (!this.holdingCamera) return;
		this.holdingCamera = false;
		this.cameraHold = null;
		this.controls.enabled = true;
		this.controls.target.set(0, 0, 0);
		// Drop the damping delta accumulated while the controls were off, or the
		// first frame back drags the camera toward a stale target.
		this.controls.enableDamping = false;
		this.controls.update();
		this.controls.enableDamping = true;
		this.invalidate();
	}

	/** Place the camera at the held pose for this frame. Returns true, standing
	 *  in for "the controls have settled": nothing is animating. */
	private applyHeldCamera(): boolean {
		const pose = this.cameraHold;
		const resolved = pose && resolvePose(pose, this.ctx, this.sceneJd);
		if (!resolved) return true;
		const basis = this.focus.focusTruePos;
		this.camera.up.set(resolved.up[0], resolved.up[1], resolved.up[2]).normalize();
		this.camera.position.set(
			resolved.position[0] - basis[0],
			resolved.position[1] - basis[1],
			resolved.position[2] - basis[2]
		);
		this.camera.lookAt(
			resolved.target[0] - basis[0],
			resolved.target[1] - basis[1],
			resolved.target[2] - basis[2]
		);
		return true;
	}

	private shouldRender(nowMs: number): boolean {
		// A held camera moves between frames for reasons the frame flags cannot
		// see, and the host's next pose arrives from a frame that is drawn.
		if (this.holdingCamera) return true;
		const flying = nowMs - this.focus.focusStartTime < this.focus.focusDurationMs;
		const loading =
			flying ||
			this.focusKey() !== this.lastRenderedFocusKey ||
			this.ctx.bodies.minorStreaming ||
			this.pointClouds.hasPendingSceneAdds() ||
			this.systemData.hasPendingUnloads() ||
			this.systemFade.fading ||
			this.ctx.visibility.fading ||
			this.pointClouds.fading ||
			this.exoplanetSystems.fading ||
			this.viewPromotion.busy ||
			this.constellations.fading ||
			this.starfield.busy();
		if (loading) return true;
		if (this.covered) return false;
		if (this.frameIndex - this.lastRenderedFrame >= SceneRenderer.IDLE_HEARTBEAT_FRAMES)
			return true;
		const cameraMoved = this.cameraMovedFrom(this.lastRenderedCamPos, this.lastRenderedCamQuat);
		if (cameraMoved || this.frameIndex < this.wakeUntilFrame || this.haloDebug.active) return true;
		if (this.clock.askedJd === this.lastRenderedJd) return false;
		return (
			Math.abs(this.clock.timeScale) > 1 ||
			nowMs - this.lastRenderMs >= SceneRenderer.REALTIME_FRAME_MS
		);
	}

	/** Whether the camera moved from `pos` and `quat` by enough to move a pixel.
	 *  Damping never stops exactly. The limit is about 1e-3 of the distance, with
	 *  two orders of margin. A pose that is not known yet counts as moved. */
	private cameraMovedFrom(pos: Vector3, quat: Quaternion): boolean {
		const cam = this.camera;
		return !(
			cam.position.distanceToSquared(pos) <= cam.position.lengthSq() * 1e-10 &&
			8 * (1 - Math.abs(cam.quaternion.dot(quat))) <= 1e-8
		);
	}

	/** @internal The drawn ground under the camera, in km from the focused
	 *  body's centre, and the clearance the clamps keep over it. Null with
	 *  nothing focused. */
	groundUnderCamera(): { groundKm: number; clearanceKm: number } | null {
		const body = this.focusController?.current;
		if (!body) return null;
		const down = _groundDir.copy(this.controls.orbitPosition).normalize();
		return {
			groundKm: this.motionGround.radiusKm(body, down) ?? cameraRadiusKm(body),
			clearanceKm: this.motionGround.clearanceKm(body, down)
		};
	}

	/** The ground the tilt and the wheel work over: the focused body's drawn
	 *  surface, or a black hole's horizon. None where nothing is drawn to
	 *  stand on — a craft, a star with no disc — and none while the camera is
	 *  held or looks away. */
	private readonly lookGround: LookGround = {
		radius: (direction) => {
			const focused = this.focusController.current;
			if (this.holdingCamera || this.focus.aim || !focused) return null;
			const horizonKm = holeHorizonKm(focused);
			if (horizonKm) return kmToScene(horizonKm);
			const bo = this.bodyObjects.get(focused.data.id);
			if (isModelBearing(focused) || !(bo?.mesh || hasModelSurface(bo))) return null;
			const radiusKm = effectiveRadiusKm(focused.data);
			return kmToScene(this.motionGround.radiusKm(focused, direction) ?? radiusKm);
		},
		horizon: () => !!holeHorizonKm(this.focusController.current)
	};

	private onControlsEnd = (): void => {
		this.pendingUrlWrite = true;
		// User-initiated motion wins — don't overwrite it when orientation loads.
		this.focusController.clearPendingInitialView();
	};

	/** Keyboard camera step (canvas arrow keys / zoom keys). Angles in radians;
	 *  `dolly` > 1 zooms in. A step is a gesture, as a drag is: it lets go of a
	 *  placed view and syncs the URL. */
	nudgeCamera(azimuth: number, polar: number, dolly: number): void {
		this.controls.dispatchEvent({ type: 'start' });
		// These bypass rotateSpeed/zoomSpeed, so they take the ground-relative
		// scale themselves — an arrow key over a surface must step as small as a
		// drag does. Raising the dolly factor to it keeps the step multiplicative.
		const { rotate, translate } = this.motionScale;
		if (azimuth !== 0) this.controls.rotateLeft(azimuth * rotate);
		if (polar !== 0) this.controls.rotateUp(polar * rotate);
		// dollyIn scales the orbit radius by its argument, so zooming in needs <1.
		if (dolly !== 1) this.controls.dollyIn(1 / Math.pow(dolly, translate));
		this.controls.dispatchEvent({ type: 'end' });
	}

	private loadMaps(bo: BodyObjects): Promise<void> {
		return loadBodyTexture(
			bo,
			this.textureLoader,
			this.sceneJd,
			this.scene,
			this.renderer.capabilities.maxTextureSize,
			this.ctx
		);
	}

	private maybeLoadTexture(body: PositionedBody): void {
		const bo = this.bodyObjects.get(body.data.id);
		if (!bo) return;
		this.focusLoads += 2;
		const done = () => this.focusLoads--;
		void this.loadMaps(bo)
			.then(() => {
				// Standalone focus (asteroids, comets) doesn't go through
				// systemData.onLoaded, so the URL-load snap initially runs with an
				// identity mesh quat and any queued pendingInitialView never gets
				// replayed. Force-apply orientation now and trigger reapply so the
				// camera lands on the body-fixed feature once orientation arrives.
				if (this.focusController.current?.data.id !== body.data.id) return;
				if (body.orientation && bo.mesh) {
					applyOrientation(bo.mesh, body.orientation, this.sceneJd, body.nutPrec);
					this.focusController.reapplyInitialViewIfPending();
				}
			})
			.finally(done);
		// Cheap no-op for bodies without a model bundle (gated inside loadBodyModel).
		// On resolve the body's radius may have been true-sized from the model's
		// scale_meters; refresh closest-approach so zoom-in tracks real size.
		//
		// Nomenclature labels are focus-scoped and idempotent. They wait on the
		// model load: shape-model bodies ray-cast the mesh for feature placement.
		void loadBodyModel(bo, this.modelScene, this.ctx)
			.then(() => this.attachFeatureLabels(bo))
			.finally(done);
	}

	private async attachFeatureLabels(bo: BodyObjects): Promise<void> {
		if (!this.ctx.layers.skipped.has('nomenclature')) {
			await attachNomenclatureLabels(
				bo,
				this.canvas,
				(featureId, lat, lon, diameterM) => {
					if (!this.featureSelectEnabled) return;
					this.callbacks.onFeatureSelect?.(bo.body.data.id, featureId, lat, lon, diameterM);
				},
				(label) => {
					if (this.featureSelectEnabled) this.callbacks.onLaunchSelect?.(label);
				}
			);
		}
		// `setSelectedFeature` may have run before the labels were there (URL load).
		if (this.selectedFeatureId !== null) setActiveFeatureLabel(bo, this.selectedFeatureId);
	}

	/** Debug: rebuild the focused body's render stack so the current body-layer
	 *  toggles (shape mesh / texture / displacement / self-shadow) take effect.
	 *  Tears the appearance down and re-runs the focus load path, which reads the
	 *  flags as it rebuilds. No-op with nothing focused. */
	reapplyBodyLayers(): void {
		const focused = this.focusController.current;
		if (!focused) return;
		const bo = this.bodyObjects.get(focused.data.id);
		if (!bo) return;
		unloadBodyModel(bo);
		unloadBodyTexture(bo);
		this.maybeLoadTexture(focused);
	}

	/** Draw on each body the map that the settings choose for it. */
	syncSurfaceMaps(): void {
		const env = { textureLoader: this.textureLoader, currentJd: this.sceneJd, ctx: this.ctx };
		for (const bo of this.bodyObjects.values()) {
			const terrain = showsTerrain(bo.surfaceMap);
			syncSurfaceMap(bo, env);
			if (!bo.nomenclatureLabels || showsTerrain(bo.surfaceMap) === terrain) continue;
			// The names stand on the ground, which rose or went flat. Names still
			// on their way read the map when they are placed.
			disposeNomenclatureLabels(bo);
			void this.attachFeatureLabels(bo);
		}
		// Landed craft stand on the ground too, and a paused clock asks for no pass.
		this.placeAgain = true;
		this.invalidate();
	}

	/** Load again the maps of each body that has no height windows. */
	private addHeightWindows(): void {
		const focusedId = this.focusController.current?.data.id;
		this.reapplyBodyLayers();
		for (const [id, bo] of this.bodyObjects) {
			if (id === focusedId || !bo.mapsWanted || bo.reliefTiles) continue;
			if (!bo.surfaceMaps?.maps.displacement || !showsTerrain(bo.surfaceMap)) continue;
			unloadBodyTexture(bo);
			void this.loadMaps(bo);
		}
	}

	/** Update which surface-feature label renders as "active" (larger, bolder).
	 *  Tracked on the renderer so a body's labels picked up after a fly-in still
	 *  see the right selection. */
	setSelectedFeature(featureId: number | null): void {
		this.selectedFeatureId = featureId;
		const nomId = this.focusController.current?.data.id;
		const bo = nomId ? this.bodyObjects.get(nomId) : undefined;
		if (bo) setActiveFeatureLabel(bo, featureId);
	}

	clearUserPromoted(): void {
		this.focusController.promotion.clearUserPromoted();
	}

	/** Rendered-mesh state a landed probe's seat is keyed on (host grid incl.
	 *  window recenters + the bound height texture + async surface-data epoch);
	 *  null when the craft in view can't be seated. Gated on it being a
	 *  spacecraft, not `isLanded`: that flag is itself only set by a position
	 *  pass, which is exactly what this key must force. */
	private focusedSeatConfigKey(): string | null {
		const focused = this.focusController.subject ?? this.focusController.current;
		if (!focused) return null;
		if (focused.data.objectType !== ObjectType.SPACECRAFT) return null;
		const parentId = collisionParentId(focused.data.parentId);
		const bo = parentId ? this.bodyObjects.get(parentId) : undefined;
		if (!bo) return null;
		const tw = bo.terrainWindow;
		const grid = tw
			? `w${tw.stepLevel}x${tw.texWidth}@${tw.centerTheta.toFixed(6)},${tw.centerPhi.toFixed(6)}`
			: `u${bo.currentSegments ?? 128}`;
		return `${grid}|${bo.displacementMap?.uuid ?? 'none'}|${surfaceDataEpoch()}`;
	}

	private lastProbeTargetCheck: string | null = null;
	/** Fit-center ids already sent to `ensureBody`, so a frame loop never
	 *  re-requests a stream. */
	private requestedProbeTargets = new Set<string>();
	/** Fit-center bodies whose load failed, till they can be asked for again.
	 *  The check runs once for a focus and a date: the end of a wait runs it
	 *  again. */
	private probeTargetRetries = new RetryBackoff<string>(() => {
		this.lastProbeTargetCheck = null;
		this.invalidate();
	});
	/** Craft already asked about a ride, so a re-focus doesn't re-ask. */
	private askedProbeRides = new Set<string>();

	/** Stream + promote the focused probe's stamped fit-center body (Bennu for
	 *  OSIRIS-REx, Ryugu for Hayabusa2, …) so its body-relative fit can take
	 *  over, then re-run the focus flow's `syncUpgradeTargets` — the single
	 *  owner of mesh/texture/model upgrades — since the probe's parentId flips
	 *  per-frame, outside setFocusTarget. Cheap no-op unless focus or jd changed. */
	private ensureFocusedProbeTarget(): void {
		const focused = this.focusController.current;
		const store = this.ctx.probeStore;
		if (!focused || !store?.fitCenterUsable) return;
		if (focused.data.orbitalSource !== OrbitalSource.SPICE_PROBE) return;
		// A craft reached by any path but the loader's — clicked through from its
		// carrier's card, picked out of the search bar — is already in the scene,
		// so nothing has told the store it rides anything. Without that it has no
		// position at all before separation, and no carrier to credit.
		if (!this.askedProbeRides.has(focused.data.id)) {
			this.askedProbeRides.add(focused.data.id);
			void passengerFor(focused.data.id).then((ride) => ride && store.registerCarried(ride));
		}
		const checkKey = `${focused.data.id}@${this.clock.jd}`;
		if (checkKey === this.lastProbeTargetCheck) return;
		this.lastProbeTargetCheck = checkKey;
		const fcId = store.stampedFitCenterAt(focused.data.id, this.clock.jd);
		if (!fcId) return;
		const body = this.ctx.getBody(fcId);
		if (!body) {
			if (this.requestedProbeTargets.has(fcId) || this.probeTargetRetries.waiting(fcId)) return;
			this.requestedProbeTargets.add(fcId);
			this.ctx.ensureBody(fcId, jdToDate(this.clock.jd)).then(
				() => this.probeTargetRetries.clear(fcId),
				(error: unknown) => {
					// A bundle that did not load says nothing about the body: it is
					// asked for again after a wait, and the craft keeps its own fit.
					console.warn(`[renderer] the body ${fcId} a craft is fit to did not load:`, error);
					this.requestedProbeTargets.delete(fcId);
					this.probeTargetRetries.fail(fcId);
				}
			);
			return;
		}
		// Promotion makes `fitCenterUsable` pass, which flips the probe onto the
		// body-relative fit; the parent then enters upgradeTargets next tick.
		this.focusController.promotion.ensureBodyObjects(body);
		this.focusController.syncUpgradeTargets(focused);
	}

	/**
	 * Keep the scene at the date it shows until the returned function is called.
	 * A navigation holds it while the data for the new date loads: without the
	 * hold, every body whose data is not there yet goes off the screen for a moment.
	 */
	holdDate(): () => void {
		this.dateHolds++;
		let held = true;
		return () => {
			if (held) this.dateHolds--;
			held = false;
		};
	}

	/**
	 * True while the chunks for the date of a clock jump are on their way. The
	 * scene stays at the date it shows till then, for the reason of {@link holdDate}.
	 */
	private jumpLoads(): boolean {
		const { clock, ctx } = this;
		if (clock.jumps !== this.seenJumps) {
			this.seenJumps = clock.jumps;
			this.jumpJd = clock.jd;
			// A pass asks for the data of its date, and no pass runs here.
			ctx.refreshTick(jdToDate(clock.jd));
			ctx.chebStore?.request(clock.jd);
			ctx.probeStore?.request(clock.jd);
		}
		const jd = this.jumpJd;
		if (jd === null) return false;
		if (!ctx.chebStore?.loadingAt(jd) && !ctx.probeStore?.loadingAt(jd)) {
			this.jumpJd = null;
			return false;
		}
		// A clock that stands still draws no frame: stay awake for the data.
		this.invalidate();
		return true;
	}

	/** True while the scene stays at the date of its last pass. Before the first
	 *  pass it shows no date. */
	private dateHeld(): boolean {
		return !Number.isNaN(this.lastUpdatedJd) && (this.dateHolds > 0 || this.jumpLoads());
	}

	/** The date the scene shows: behind the clock while the date is held. */
	private get sceneJd(): number {
		return this.dateHeld() ? this.lastUpdatedJd : this.clock.jd;
	}

	/** The date the trip's craft is drawn at. Past the range of `Date` the scene
	 *  stops, and the craft goes on to the date asked for. */
	private get craftJd(): number {
		return this.dateHeld() ? this.lastUpdatedJd : this.clock.askedJd;
	}

	/** Process a pending jd change now instead of next frame, re-anchoring focus to
	 *  the current body's new-time position. No-op when jd is already current. */
	private applyJdUpdate(): void {
		if (this.dateHolds > 0 || this.jumpLoads()) return;
		this.ensureFocusedProbeTarget();
		// Recompute on a focused-system change too, not just a jd change: moons
		// outside the focused system are skipped and their world positions freeze.
		// Zooming into or out of a system changes what the out-of-range notice
		// reports.
		// Likewise on a seat config change: the host body's mesh upgrades on
		// camera-driven schedules (sphere LOD, terrain window, DEM tier) with no
		// jd change, and a paused clock would strand the probe/feature on a seat
		// computed against the boot-time mesh. Probe-chunk arrival is a trigger
		// too: a deep link boots paused, and the boot pass runs before the
		// records exist — without it the probe stays wherever that first pass
		// left it (e.g. inside the planet, unlanded).
		const systemId = this.ctx.visibility.focusedSystemId;
		const activeSystemId = this.ctx.visibility.activeSystemId;
		const seatKey = this.focusedSeatConfigKey();
		const probeVersion = this.ctx.probeStore?.version ?? 0;
		// A body that arrived, or took a new row, is placed by a pass too. So is
		// one whose load was put off, when the pass that asks for it again is due.
		const dataVersion =
			this.ctx.bodies.dataVersion +
			(this.ctx.chebStore?.version ?? 0) +
			(this.ctx.refresher?.wakes ?? 0);
		if (
			!this.placeAgain &&
			this.clock.jd === this.lastUpdatedJd &&
			systemId === this.lastUpdatedSystemId &&
			activeSystemId === this.lastUpdatedActiveSystemId &&
			seatKey === this.lastSeatConfigKey &&
			probeVersion === this.lastProbeVersion &&
			dataVersion === this.lastDataVersion
		) {
			this.clock.seeked = false;
			return;
		}
		const seeked = this.clock.seeked || this.seekAwaitsData;
		this.clock.seeked = false;
		this.placeAgain = false;
		this.lastUpdatedJd = this.clock.jd;
		this.lastUpdatedSystemId = systemId;
		this.lastUpdatedActiveSystemId = activeSystemId;
		this.lastSeatConfigKey = seatKey;
		this.lastProbeVersion = probeVersion;
		this.lastDataVersion = dataVersion;
		this.ctx.refreshTick(jdToDate(this.clock.jd));
		this.focusController.promotion.onSimTimeChanged();
		const result = updatePositions({
			jd: this.clock.jd,
			ctx: this.ctx,
			bodyObjects: this.bodyObjects,
			focus: this.focus,
			focusedBody: this.focusController.current,
			placer: this.placer,
			trailView: this.trailView(),
			frame: this.frameIndex,
			outOfRange: this.outOfRange
		});
		this.pointClouds.updateForJd(this.clock.jd, this.cloudViewInfo());
		// The travel focus is measured off a body this update just moved: re-derive
		// it before the rebase below, or everything is rebased against the previous
		// frame's origin and the focused body wobbles by its own per-frame motion —
		// frame-time sized, so worst mid-drag. A body focus is re-anchored inside
		// updatePositions itself and doesn't need this.
		this.refreshTravelFocus();
		// stepFocusAnimation handles repositionAll while animating.
		const elapsed = frameNow() - this.focus.focusStartTime;
		if (elapsed >= this.focus.focusDurationMs) {
			this.repositionBodies();
			this.pointClouds.maybeRebase();
		}

		this.seekAwaitsData = seeked && result.focusLoading;
	}

	/** Reduced motion: shorten orbit inertia so the camera stops promptly on release. */
	setReducedMotion(on: boolean): void {
		this.orbitDampingFactor = orbitDamping(on);
	}

	galaxyView(body: PositionedBody): ExtrasolarView {
		const star = body.extrasolar!;
		const normal = star.homeGalaxy ? null : this.starfield.discNormal(star.id);
		this.pendingDisc = normal === undefined ? body : null;
		return extrasolarView(body, normal ?? undefined);
	}

	private settleDiscView(body: PositionedBody): void {
		if (this.holdingCamera || this.focusController.current !== body || this.controls.turned) {
			this.pendingDisc = null;
			return;
		}
		const normal = this.starfield.discNormal(body.extrasolar!.id);
		if (normal === undefined) return;
		this.pendingDisc = null;
		if (!normal) return;
		// A late row must not undo the reader's camera move.
		const initial = extrasolarView(body);
		const offset = sphericalToCartesian(
			[0, 0, 0],
			initial.latitude!,
			initial.longitude!,
			initial.distance
		);
		if (f64dist(offset, this.controls.orbitPosition.toArray()) > initial.distance * 1e-5) return;
		const view = extrasolarView(body, normal);
		this.snapToBody(body.data.id, view.latitude!, view.longitude!, view.distance);
	}

	focusOnBody(id: string, zoom?: number, latitude?: number, longitude?: number): number {
		this.disarmLimits();
		// Settle a pending time jump first so the fly starts from the focus's
		// new-time position, not its pre-jump one (else it swoops the orbital arc).
		this.applyJdUpdate();
		// A galaxy is framed no nearer than the reader may go.
		const body = this.ctx.getBody(id);
		const floor = body ? this.galaxyZoomFloor(body) : 0;
		const distance = floor > 0 ? Math.max(zoom ?? 0, floor) : zoom;
		return this.focusController.focusOnBody(id, distance, latitude, longitude);
	}

	/** Move the camera onto a surface feature of `anchor.hostId`. `turn` turns
	 *  to it as to any point of its ground ({@link FocusController.panToSurfacePoint}),
	 *  `frame` flies to `zoom` above it, `snap` is there at once, at `view`
	 *  when a link carries one and `look` turned. Returns the duration in ms. */
	focusOnFeature(
		anchor: FeatureAnchor,
		zoom: number,
		move: 'turn' | 'frame' | 'snap' = 'turn',
		view: CameraView | null = null,
		look: LookAngles = LEVEL_LOOK
	): number {
		this.disarmLimits();
		this.applyJdUpdate();
		const host = this.ctx.getBody(anchor.hostId);
		const hostPos = host && this.whereBody(host);
		// A feature of a body with no place has nowhere to be framed.
		if (!host || !hostPos) return 0;
		// The held view of the host would put the camera back when the host's data lands.
		const fc = this.focusController;
		fc.clearPendingInitialView();
		// Tag the feature's label active first, so the seat below is the
		// labelled point once the label is placed.
		const hostBo = this.bodyObjects.get(host.data.id);
		this.selectedFeatureId = anchor.featureId;
		if (hostBo) setActiveFeatureLabel(hostBo, anchor.featureId);
		const seat = featureSeat(anchor, host, hostPos, hostBo, this.sceneJd);
		const site = surfaceSite(host, seat, hostPos, this.sceneJd);
		if (move === 'turn') return fc.panToSurfacePoint(host, site, zoom);
		if (move === 'frame' || !view)
			return fc.arriveAbove(host, site, zoom, undefined, move === 'snap', look);
		if (underHalfRadius(host, view.zoom)) {
			// Links made before at= was the host's hold the camera's offset from the feature, in scene axes.
			const offset = sphericalToCartesian([0, 0, 0], view.latitude, view.longitude, view.zoom);
			const quat = siteQuat(host, this.sceneJd);
			const north = this.cameraUp.north(this.sceneJd);
			view = viewOverSite(site, new Vector3(...offset), north, quat);
		}
		fc.snapOntoGround(host, view);
		return 0;
	}

	/** @internal Fly to `height` over the ground the probe `id` stands on,
	 *  looking down at it, wherever the camera is. Null when it is not on the
	 *  ground. */
	frameLanded(id: string, height: number): number | null {
		const body = this.ctx.getBody(id);
		if (!body) return null;
		this.applyJdUpdate();
		const landed = this.focusController.landedSite(body);
		if (!landed) return null;
		this.disarmLimits();
		return this.focusController.arriveAbove(landed.host, landed.site, height, body);
	}

	/** @internal Scene units from the camera to a feature's seat, or to the
	 *  probe `target` while it stands on the ground. Null for anything else,
	 *  and with no place. It reads the drawn date and starts no loads, because
	 *  a page calls it from reactive code. */
	groundRange(target: string | FeatureAnchor): number | null {
		const jd = this.placedJd;
		if (Number.isNaN(jd)) return null;
		const camera = this.focusController.cameraTruePos();
		if (typeof target === 'string') {
			const body = this.ctx.getBody(target);
			if (!body || !this.focusController.onGroundAt(body, jd)) return null;
			const at = this.placer.place(body, jd);
			return at && f64dist(camera, at);
		}
		const host = this.ctx.getBody(target.hostId);
		const hostPos = host && this.placer.place(host, jd);
		if (!host || !hostPos) return null;
		const hostBo = this.bodyObjects.get(host.data.id);
		return f64dist(camera, featureSeat(target, host, hostPos, hostBo, jd));
	}

	/** Focused body when the NDC ray hits its overlay model, else null. Cast in
	 *  overlay space with `modelCamera` (refreshed every rendered frame), which
	 *  mirrors the main camera exactly. */
	private pickFocusedModel(ndcX: number, ndcY: number): PositionedBody | null {
		// Overlay idle → mounted models are main-scene meshes; the pointer's own
		// raycast picks them.
		if (!this.overlayActive) return null;
		const bo = this.overlayModelBo();
		if (!bo?.model) return null;
		this._pickNdc.set(ndcX, ndcY);
		this._modelRaycaster.setFromCamera(this._pickNdc, this.modelCamera);
		// Every resident model renders in the overlay (probe + fit-center target);
		// pick the nearest hit so clicking the target's shape focuses it.
		let best: PositionedBody | null = null;
		let bestDist = Infinity;
		for (const other of this.bodyObjects.values()) {
			if (!other.model || !isDrawn(other)) continue;
			const hits = this._modelRaycaster.intersectObject(other.model, true);
			if (hits.length > 0 && hits[0].distance < bestDist) {
				bestDist = hits[0].distance;
				best = other.body;
			}
		}
		return best;
	}

	/** The body whose model the overlay composites: the focused body (a surface
	 *  feature defers to its host), else a focused flying probe's fit-center
	 *  target (Bennu under OSIRIS-REx) once its model is resident — a close
	 *  orbit needs terrain to read against. A trajectory-point focus has no
	 *  body at all, but the point is framed off one, and a resident model is
	 *  that body's whole visual — the sphere mesh stays hidden under it, so
	 *  skipping the overlay would blank the body out of its own descent. */
	private overlayModelBo(): BodyObjects | null {
		// A body that is not drawn has no model on screen either.
		const withModel = (bo: BodyObjects | undefined) => (bo?.model && isDrawn(bo) ? bo : null);
		const focusBody = this.focusController.subject ?? this.focusController.current;
		if (!focusBody) {
			const centerId = this.travelFocus?.centerId;
			return withModel(centerId ? this.bodyObjects.get(centerId) : undefined);
		}
		const bo = this.bodyObjects.get(focusBody.data.id);
		const own = withModel(bo);
		if (own) return own;
		if (focusBody.data.orbitalSource === OrbitalSource.SPICE_PROBE && !bo?.isLanded) {
			const parent = withModel(this.bodyObjects.get(focusBody.data.parentId));
			if (parent) return parent;
		}
		// A craft near enough to show, while the focus has no model of its own.
		return this.nearbyModels.nearest();
	}

	snapToBodyFacing(
		id: string,
		towardId: string,
		elevationDeg: number,
		distance: number,
		subjectId?: string
	): boolean {
		this.disarmLimits();
		return this.focusController.snapToBodyFacing(id, towardId, elevationDeg, distance, subjectId);
	}

	/** The camera is on the map's opening view: the solar system's share reads it. */
	openView(): void {
		this.viewOpen = true;
	}

	setUnseen(unseen: boolean): void {
		this.unseen = unseen;
	}

	/** The view just placed is not on screen as it will stay: the focused
	 *  body's spin is on its way and will turn the camera, or no frame has
	 *  drawn it yet. Names and halos do not fade while unseen. */
	viewSettling(): boolean {
		// A spin comes with a load of the focus or of its system: with none
		// running, none is coming.
		const spinDue =
			this.focusController.awaitsSpin && (this.focusLoads > 0 || this.systemData.isLoading());
		// A host's hold moves the camera every frame, so it never comes to rest.
		const undrawn =
			!this.holdingCamera &&
			this.cameraMovedFrom(this.lastRenderedCamPos, this.lastRenderedCamQuat);
		return spinDue || undrawn;
	}

	snapToBody(
		id: string,
		latitude: number,
		longitude: number,
		zoom: number,
		look?: LookAngles
	): void {
		this.disarmLimits();
		this.focusController.snapToBody(id, latitude, longitude, zoom, look);
	}

	/** @internal How the view is turned off the orbit pose. */
	getLook(): LookAngles {
		return this.controls.look;
	}

	/** @internal Turn the view off the orbit pose the camera is on. */
	setLook(look: LookAngles): void {
		this.controls.setLook(look);
		this.pendingUrlWrite = true;
	}

	snapToBodyFrom(id: string, fromId: string, distance: number): void {
		this.disarmLimits();
		this.focusController.snapToBodyFrom(id, fromId, distance);
	}

	setFocusTarget(body: PositionedBody, camPos?: Vec3): void {
		this.disarmLimits();
		this.applyJdUpdate();
		this.focusController.setFocusTarget(body, camPos);
	}

	getFocusedBody(): PositionedBody | undefined {
		return this.focusController.current;
	}

	getDebugStats(): DebugStats {
		const samples = this.fpsSamples;
		let fps = 0;
		if (samples.length >= 2) {
			const head = samples.length < SceneRenderer.FPS_SAMPLE_FRAMES ? 0 : this.fpsSampleHead;
			const oldest = samples[head];
			const newest = samples[(head - 1 + samples.length) % samples.length];
			const dtSec = (newest - oldest) / 1000;
			if (dtSec > 0) fps = (samples.length - 1) / dtSec;
		}
		return collectDebugStats({
			fps,
			orbitPool: this.pointClouds.orbitPool,
			renderer: this.renderer,
			bodyObjects: this.bodyObjects,
			focusedBody: this.focusController.current,
			cameraDistanceScene: this.getCameraState().distance
		});
	}

	/** Give a body the host's own pictures, or take them back off. The change
	 *  lands on the next frame, as every other drawing decision does. */
	setBodyAppearance(id: string, appearance: BodyAppearance): void {
		this.appearances.set(id, appearance);
	}

	/** Keep these bodies in sight at every scale. One that is a dot of a point
	 *  cloud is built as a body for as long as it is pinned: a dot has no name
	 *  or orbit to keep. */
	setPinnedBodies(ids: readonly string[]): void {
		this.ctx.visibility.setPinned(ids);
		this.focusController.promotion.setPinned(ids);
	}

	setNorthReference(id: string | null): void {
		this.cameraUp.setNorthReference(id);
	}

	/** Turn the view round the centre of the screen until north is up. */
	resetNorth(): void {
		this.controls.resetNorth();
		this.focusController.turnHeldViewNorth();
		this.invalidate();
	}

	/** Debug: the focused body's natural pointing (config or south-default,
	 *  ignoring any live override) and whether the per-frame loop applies it
	 *  (model-bearing). `base` is always populated so the panel can label its
	 *  "default (…)" options with the current values. */
	getFocusedPointing(): { supported: boolean; base: PointingSpec } | null {
		const body = this.focusController.current;
		if (!body) return null;
		const base = body.pointing ?? { primary: { axis: '-y', target: 'parent' } };
		return { supported: isModelBearing(body), base };
	}

	/** Debug: override the focused body's pointing live (null clears it, restoring
	 *  the config/default). Re-focusing reloads the config value. */
	setFocusedPointing(spec: PointingSpec | null): void {
		const body = this.focusController.current;
		if (body) body.pointingOverride = spec ?? undefined;
	}

	/** Debug: overlay ±XYZ body-axis arrows on the focused model (x=red,
	 *  y=green, z=blue; negatives dimmed) so the pointing config is legible. */
	setPointingAxesVisible(visible: boolean): void {
		this.showPointingAxes = visible;
	}

	private buildPointingAxes(): Group {
		const g = new Group();
		const O = new Vector3(0, 0, 0);
		// Built at unit length; renderModelOverlay scales the group per-frame to a
		// constant angular size so the arrows stay inside the overlay frame.
		const add = (dir: Vector3, color: number, label: string, labelColor: string) => {
			const arrow = new ArrowHelper(dir, O, 1, color, 0.22, 0.12);
			// Draw over the model so the arrows never hide inside its geometry.
			(arrow.line.material as Material).depthTest = false;
			(arrow.cone.material as Material).depthTest = false;
			arrow.renderOrder = 999;
			g.add(arrow);
			const tag = this.makeAxisLabel(label, labelColor);
			tag.position.copy(dir).multiplyScalar(1.12);
			g.add(tag);
		};
		add(new Vector3(1, 0, 0), 0xff4444, '+X', '#ff9999');
		add(new Vector3(-1, 0, 0), 0x884444, '-X', '#cc7777');
		add(new Vector3(0, 1, 0), 0x44ff44, '+Y', '#99ff99');
		add(new Vector3(0, -1, 0), 0x448844, '-Y', '#77cc77');
		add(new Vector3(0, 0, 1), 0x4488ff, '+Z', '#99bbff');
		add(new Vector3(0, 0, -1), 0x445588, '-Z', '#7799cc');
		return g;
	}

	/** Camera-facing text sprite for an axis arrow tip, drawn over the model. */
	private makeAxisLabel(text: string, color: string): Sprite {
		const size = 128;
		const canvas = document.createElement('canvas');
		canvas.width = canvas.height = size;
		const cx = canvas.getContext('2d')!;
		cx.font = 'bold 72px sans-serif';
		cx.textAlign = 'center';
		cx.textBaseline = 'middle';
		cx.fillStyle = color;
		cx.fillText(text, size / 2, size / 2);
		const mat = new SpriteMaterial({
			map: new CanvasTexture(canvas),
			depthTest: false,
			transparent: true
		});
		const sprite = new Sprite(mat);
		sprite.scale.setScalar(0.175);
		sprite.renderOrder = 1000;
		return sprite;
	}

	/** The automatic exposure, which the lighting tuner reads and tunes. */
	readonly exposure: AutoExposure;
	/** The `physicalExposure` setting at the last frame, and the exposure over
	 *  the one of the fixed lights (1 with the setting off). */
	private physical = false;
	private exposureGain = 1;

	/** Debug lighting-tuner multiplier applied to every direct-sunlight path
	 *  (point/shadow/model lights + atmosphere shells) each frame. */
	private sunIntensityScale = 1;

	getSunIntensityScale(): number {
		return this.sunIntensityScale;
	}

	setSunIntensityScale(v: number): void {
		this.sunIntensityScale = v;
	}

	/** Debug: the focused body's live atmosphere params and the shipped set to
	 *  reset/diff against; null when the focused body has no scattering shell. */
	getFocusedAtmosphere(): {
		id: string;
		current: AtmosphereParams;
		shipped: AtmosphereParams;
	} | null {
		const id = this.focusController.current?.data.id;
		if (!id) return null;
		const node = this.bodyObjects.get(id)?.atmosphere;
		const shipped = getAtmosphereParams(id);
		if (!node || !shipped) return null;
		return { id, current: node.params, shipped };
	}

	/** Debug: swap the focused body's atmosphere params live (uniforms + shell
	 *  scale re-derived). Lost if the body's render stack rebuilds. */
	setFocusedAtmosphereParams(params: AtmosphereParams): void {
		const id = this.focusController.current?.data.id;
		const node = id ? this.bodyObjects.get(id)?.atmosphere : undefined;
		if (node) applyAtmosphereParams(node, params);
	}

	getSkyboxAdjust(): { rxDeg: number; ryDeg: number; rzDeg: number } {
		return this.skyboxAdjuster.get();
	}

	setSkyboxAdjust(rxDeg: number, ryDeg: number, rzDeg: number): void {
		this.skyboxAdjuster.set(rxDeg, ryDeg, rzDeg);
	}

	setSkyDebugMarkersVisible(visible: boolean): void {
		this.skyDebugMarkers.setVisible(visible);
	}

	private loadSky(): void {
		if (this.skyLoading) {
			this.skyStale = true;
			return;
		}
		this.skyLoading = true;
		const old = this.scene.background ?? this.stashedSky;
		void loadSkybox(
			this.scene,
			this.renderer,
			this.ctx,
			() => this.disposed,
			() => this.cubeSky.changed()
		).finally(() => {
			this.skyLoading = false;
			const sky = this.scene.background ?? this.stashedSky;
			if (old !== sky) disposeTexture(old);
			if (this.skyStale && !this.disposed) {
				this.skyStale = false;
				this.loadSky();
			}
		});
	}

	/** The skybox's cube for the glow past the join, drawn or kept aside. */
	private skyboxSource(): SkyboxSource | null {
		const sky = this.scene.background ?? this.stashedSky;
		if (!(sky instanceof CubeTexture) || !(sky.userData.faceTexels > 0)) return null;
		return {
			texture: sky,
			rotation: this.scene.backgroundRotation,
			faceTexels: sky.userData.faceTexels
		};
	}

	/**
	 * The skybox, which is the sky only inside the solar system.
	 * `skyboxIntensity` holds the extinction of the air above the camera and
	 * the daylight exposure (skyboxDimFactor). With the `stars` layer off, or
	 * the skybox's share below SKY_GONE_SHARE, the texture is kept aside so
	 * the GPU does not draw it, but stays uploaded so it comes back at no cost.
	 *
	 * Run per frame, since the sky lands well after the map opens.
	 */
	private updateSky(skyboxIntensity: number): void {
		const share = this.starfield.skyboxShare();
		const drawn = this.ctx.layers.isVisible('stars') && share > SKY_GONE_SHARE;
		// Past the join the glow draws the sky from the Sun, from the same maps.
		this.ctx.credits.skyboxDrawn = drawn || !!this.starfield.glow?.skyFromSun;
		if (drawn) {
			if (this.stashedSky) {
				this.scene.background = this.stashedSky;
				this.stashedSky = null;
			}
		} else if (this.scene.background) {
			// A sky that loads while one is kept aside replaces it.
			if (this.stashedSky !== this.scene.background) disposeTexture(this.stashedSky);
			this.stashedSky = this.scene.background;
			this.scene.background = null;
		}
		this.scene.backgroundIntensity = skyboxIntensity * share;
	}

	/**
	 * The two layers that are DOM. Names are a class on the layer they live
	 * in. The ring that marks a body too far to have a disc is not a name, and
	 * answers to `halos` the same way.
	 */
	private applyLayerChrome(): void {
		const names = this.ctx.layers.isVisible('labels');
		if (names !== this.namesShown) {
			this.namesShown = names;
			this.labelContainer.classList.toggle('scene-overlay--no-names', !names);
		}
		const halos = this.ctx.layers.isVisible('halos');
		if (halos !== this.halosShown) {
			this.halosShown = halos;
			this.labelContainer.classList.toggle('scene-overlay--no-halos', !halos);
		}
	}

	/** Toggle the virtual-halo debug overlay (label-anchor silhouette discs). */
	setHaloDebugVisible(visible: boolean): void {
		this.haloDebug.setVisible(visible);
	}

	/** The colour of the nebulae's light: narrowband or true. */
	setNebulaColour(mode: NebulaColour): void {
		this.nebulaShapes.setColour(mode);
	}

	/**
	 * The Milky Way's renderer: the volume glow joined to the light Galaxy
	 * where the plan holds the volume and the dust is in, else the light
	 * Galaxy alone, as also by the debug switch. A switch disposes the one
	 * that drew.
	 */
	private makeGlow(dust: StarDust | null): MilkyWayGlow | null {
		const plan = glowPlan();
		const lite = new LiteGalaxySky(
			this.renderer,
			this.scene,
			litePlan(),
			this.invalidate,
			() => this.skyboxSource(),
			new StarlessSky(loadStarlessSky, this.invalidate)
		);
		lite.setStyle(this.liteDetail, this.litePhoto);
		if (!plan || this.liteForced || !dust) return lite;
		const volume = new GlowSky(
			this.renderer,
			this.scene,
			plan,
			dust,
			this.invalidate,
			() => this.skyboxSource(),
			new StarlessSky(loadStarlessSky, this.invalidate)
		);
		return new JoinedGlow(volume, lite);
	}

	setLiteMilkyWay(forced: boolean, detail: boolean, photo: boolean): void {
		const changed = forced !== this.liteForced;
		this.liteForced = forced;
		this.liteDetail = detail;
		this.litePhoto = photo;
		const glow = this.starfield?.glow;
		const lite = glow instanceof JoinedGlow ? glow.lite : glow;
		if (lite instanceof LiteGalaxySky) lite.setStyle(detail, photo);
		if (!changed || !this.starfield) return;
		glow?.dispose();
		this.starfield.glow = this.makeGlow(this.starfield.dust);
		this.invalidate();
	}

	/** Drop a "you are here" pin at lat/lon on Earth; re-pins if already set. */
	setUserLocation(latitude: number, longitude: number): void {
		const earth = this.bodyObjects.get(EARTH_ID);
		if (!earth?.mesh) return;
		if (this.userLocationMarker) removeUserLocationMarker(this.userLocationMarker);
		this.userLocationMarker = createUserLocationMarker(
			earth.mesh,
			earth.radiusScene,
			latitude,
			longitude
		);
	}

	clearUserLocation(): void {
		if (this.userLocationMarker) {
			removeUserLocationMarker(this.userLocationMarker);
			this.userLocationMarker = null;
		}
	}

	/** Stop the RAF loop; rendering against a lost GL context throws. */
	pause(): void {
		if (this.paused) return;
		this.paused = true;
		cancelAnimationFrame(this.rafId);
		this.rafId = 0;
	}

	resume(): void {
		if (!this.paused) return;
		this.paused = false;
		this.invalidate();
		if (!this.stepped) this.tick();
	}

	/** @internal From now on a frame is drawn only here, `dtMs` of animation
	 *  time after the one before, so a recording comes out evenly paced however
	 *  long each frame takes to draw. The exposure takes its metered value at
	 *  each frame. */
	step(dtMs: number): void {
		if (!this.stepped) {
			this.stepped = true;
			this.exposure.instant = true;
			holdFrameTime();
			cancelAnimationFrame(this.rafId);
			this.rafId = 0;
		}
		advanceFrameTime(dtMs);
		this.tick();
	}

	/** @internal Place every body again on the next frame, though the date
	 *  has not moved: a reader placed some of them at other dates. */
	placeAllAgain(): void {
		this.placeAgain = true;
	}

	/** @internal The camera's vertical field of view, in degrees. */
	setFieldOfView(deg: number): void {
		if (this.camera.fov === deg) return;
		this.camera.fov = deg;
		this.camera.updateProjectionMatrix();
		this.invalidate();
	}

	/** @internal What the view still waits for, by name: empty once what it
	 *  shows is in. A fade is not a wait. */
	loadsPending(): string[] {
		const out: string[] = [];
		if (this.ctx.loading) out.push('context');
		if (this.jumpJd !== null || this.seekAwaitsData) out.push('date');
		if (this.focusLoads > 0) out.push('focus');
		if (this.systemData.isLoading()) out.push('system');
		if (this.ctx.bodies.minorStreaming) out.push('minor bodies');
		if (this.pointClouds.hasPendingSceneAdds()) out.push('point clouds');
		if (this.pointClouds.solvesOwed(this.clock.jd, this.cloudViewInfo())) {
			out.push('orbit solves');
			// A held clock asks for no pass of its own, and only a pass sends them.
			this.placeAgain = true;
		}
		if (this.starfield.loadingData()) out.push('stars');
		if (this.nebulae.busy()) out.push('nebulae');
		if (this.siteStructures.loading) out.push('buildings');
		if (this.skyLoading) out.push('sky');
		if (this.nebulaShapes.busy()) out.push('nebula shapes');
		if (this.physical && this.exposure.settling) out.push('exposure');
		for (const bo of this.bodyObjects.values()) {
			if (bo.group.visible && bodyLoading(bo)) out.push(bo.body.data.id);
		}
		out.push(...probeLoadsPending(this.ctx.probeStore, this.bodyObjects));
		return out;
	}

	/** @internal What the view is drawn without because its loads failed and
	 *  were given up on; not waited for. */
	loadsGivenUp(): string[] {
		return probeGivenUp(this.ctx.probeStore, this.bodyObjects);
	}

	/** Stop drawing under a fullscreen cover; the loop keeps ticking so the
	 *  clock and coverage stops run on, and the first frame after uncovering
	 *  is drawn at once. */
	setCovered(covered: boolean): void {
		if (this.covered === covered) return;
		this.covered = covered;
		// Showing the view again is a change.
		if (covered) this.atRest = false;
		else this.invalidate();
	}

	isContextLost(): boolean {
		return this.renderer.getContext().isContextLost();
	}

	/** three re-inits its own GL state on restore, but the composer's render
	 *  targets don't — re-applying pixel ratio + size rebuilds them. */
	handleContextRestored(): void {
		this.renderer.setPixelRatio(renderPixelRatio());
		this.composer.setPixelRatio(renderPixelRatio());
		this.resize(this.canvas.clientWidth, this.canvas.clientHeight);
		// The skybox's decoded faces are freed after upload, so three cannot
		// re-upload the old CubeTexture — refetch and rebuild it instead. With
		// none installed yet, the load under way installs it in the new context.
		if (this.scene.background || this.stashedSky) {
			this.loadSky();
		}
		// Its noise, weather map and target are empty now; the next frame builds it again.
		this.cloudVolume?.dispose();
		this.cloudVolume = null;
		this.siteStructures.handleContextRestored();
		for (const bo of this.bodyObjects.values()) if (bo.clouds) restoreCloudNode(bo.clouds);
		this.resume();
	}

	/** Respawn orbit workers if the OS killed them (frozen asteroids/spacecraft). */
	recoverWorkersIfDead(timeoutMs?: number): Promise<boolean> {
		return this.pointClouds.recoverWorkersIfDead(timeoutMs);
	}

	/** Most frames drawn in a second; 0 is no limit. */
	setFrameLimit(fps: number): void {
		this.frameGapMs = fps > 0 ? 1000 / fps : 0;
	}

	/** Bring the scene to the graphics options in effect. What reads them each
	 *  frame, as the texture and terrain LOD do, follows on its own. */
	applyGraphics(): void {
		const old = this.graphics;
		const graphics = (this.graphics = currentGraphics());
		const ratio = renderPixelRatio();
		if (ratio !== this.renderer.getPixelRatio() || graphics.bloomScale !== old.bloomScale) {
			this.renderer.setPixelRatio(ratio);
			this.composer.setPixelRatio(ratio);
			this.resize(this.canvas.clientWidth, this.canvas.clientHeight);
		}
		if (graphics.modelShadowSize !== old.modelShadowSize) {
			for (const { shadow } of [this.modelLight, this.shadowLight]) {
				shadow.mapSize.setScalar(graphics.modelShadowSize);
				// three makes the map again at the new size.
				shadow.map?.dispose();
				shadow.map = null;
			}
		}
		if (graphics.anisotropy !== old.anisotropy) syncAnisotropy(this.renderer);
		if (graphics.skyboxFace !== old.skyboxFace) this.loadSky();
		// A body loaded with no tiles took no height windows, or no relief at all.
		if (graphics.surfaceWindows > 0 && old.surfaceWindows === 0) this.addHeightWindows();
		this.invalidate();
		this.pointClouds.setPointBudget(pointBudget());
		this.starfield.setBudget(starBudget());
		this.starfield.dust?.setPlan(dustPlan());
		const glow = this.starfield.glow;
		const plan = glowPlan();
		if (glow instanceof JoinedGlow && plan) glow.volume.setPlan(plan);
		const lite = glow instanceof JoinedGlow ? glow.lite : glow;
		if (lite instanceof LiteGalaxySky) lite.setPlan(litePlan());
		if (glow instanceof JoinedGlow !== (!!plan && !this.liteForced && !!this.starfield.dust)) {
			glow?.dispose();
			this.starfield.glow = this.makeGlow(this.starfield.dust);
		}
	}

	resize(width: number, height: number): void {
		this.invalidate();
		this.viewportH = height || 1;
		this.renderer.setSize(width, height, false);
		this.composer.setSize(width, height);
		const drawSize = this.renderer.getDrawingBufferSize(new Vector2());
		this.atmoDepthPass.setSize(drawSize.x, drawSize.y);
		const { bloomScale } = this.graphics;
		this.bloomPass.setSize(width * bloomScale, height * bloomScale);
		this.labelRenderer.setSize(width, height);
		this.camera.aspect = width / height;
		this.camera.updateProjectionMatrix();
		this.ctx.visibility.updateViewport(height);
		setTrailResolution(width, height);
	}

	dispose(): void {
		this.disposed = true;
		this.ctx.chartSky.setCoarse(null);
		this.cubeSky.dispose();
		cancelAnimationFrame(this.rafId);
		this.pointerInteraction.detach();
		this.gpuPick.dispose();
		this.controls.removeEventListener('end', this.onControlsEnd);
		this.controls.removeEventListener('start', this.invalidate);
		this.controls.removeEventListener('start', this.armLimits);
		this.controls.removeEventListener('end', this.invalidate);
		for (const type of SceneRenderer.INPUT_EVENTS)
			this.canvas.removeEventListener(type, this.invalidate);
		window.removeEventListener('keydown', this.invalidate);
		this.unsubscribeBodiesAdded?.();
		this.unsubscribeNutation?.();
		this.controls.dispose();
		this.haloDebug.dispose();
		this.travelPath.dispose();
		this.extensions.dispose();
		// Unload resident models: the module-level mount registry must not carry
		// disposed meshes into the next renderer lifetime. A load still on the
		// way is given up too, or it mounts once the renderer is gone.
		for (const bo of this.bodyObjects.values()) unloadBodyModel(bo);
		// A tile that arrives after this would be copied in by a renderer that
		// is gone.
		for (const bo of this.bodyObjects.values()) {
			disposeTileOverlay(bo);
			disposeReliefTiles(bo);
			if (bo.clouds) disposeCloudTiles(bo.clouds);
		}
		// Worker pool + cloud buffers — the biggest per-navigation leak.
		this.pointClouds.dispose();
		this.blackHole.dispose();
		this.starfield.dispose();
		this.constellations.dispose();
		this.nebulae.dispose();
		for (const tree of this.labelTrees) tree.dispose();
		// renderer.dispose() frees only its own caches, not our geometries/
		// materials/textures. Env maps aren't scene children — dispose explicitly.
		this.disposeScene(this.scene);
		this.siteStructures.dispose(this.bodyObjects.get(EARTH_ID));
		this.disposeScene(this.modelScene);
		disposeTexture(this.scene.background);
		disposeTexture(this.stashedSky);
		disposeTexture(this.scene.environment);
		disposeTexture(this.modelScene.environment);
		this.circleTexture.dispose();
		this.bodyObjects.clear();
		// EffectComposer render targets (bloom mips) survive renderer.dispose().
		this.composer.dispose();
		this.exposure.dispose();
		this.atmoDepthPass.dispose();
		this.cloudVolume?.dispose();
		this.modelDepthPass.dispose();
		this.renderer.dispose();
	}

	/** Dispose every geometry/material/texture in `scene`; materials deduped. */
	private disposeScene(scene: Scene): void {
		const seen = new Set<Material>();
		scene.traverse((obj) => {
			const mesh = obj as Mesh;
			mesh.geometry?.dispose();
			const mat = mesh.material;
			const mats = Array.isArray(mat) ? mat : mat ? [mat] : [];
			for (const m of mats) {
				if (seen.has(m)) continue;
				seen.add(m);
				for (const v of Object.values(m)) disposeTexture(v);
				m.dispose();
			}
		});
	}
}

/** Dispose `value` if it's a three Texture; no-op otherwise. */
function disposeTexture(value: unknown): void {
	if (value && typeof value === 'object' && (value as { isTexture?: boolean }).isTexture) {
		(value as { dispose(): void }).dispose();
	}
}

/** The horizon's radius (km) of a black hole, null for any other body. */
function holeHorizonKm(body: PositionedBody | null | undefined): number | null {
	const anchor = body?.extrasolar;
	return anchor?.lensRsKm && !anchor.neutronStar ? anchor.lensRsKm : null;
}
