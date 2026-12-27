import { untrack } from 'svelte';
import { DEFAULT_SKY_CULTURE } from '#lib/constants.ts';
import type { MapLayerId } from '#lib/scene/layers.ts';
import type { NebulaColour } from '#lib/scene/nebulae/colour.ts';
import type { GraphicsOptions, GraphicsQuality } from '#lib/scene/graphics.ts';
import type {
	AtmosphereCalibration,
	AtmosphereQualityConfig,
	AtmosphereQualityTier,
	ResolvedAtmosphereTier
} from './objects/surface/atmosphere-quality';

/** The sky of a page. It leaves the reader's own layer settings alone. */
export interface PageSky {
	/** The culture to draw. */
	culture: string;
	/** The figure to aim at, by its `slug`. */
	figure: string | null;
	/** Aim at once: the page opened the map. */
	opening: boolean;
	/** The reader turned the layer off on this page. */
	hidden: boolean;
}

/**
 * The display settings the scene reads. The app's persisted store satisfies
 * this structurally; an embed passes its own or takes the default. One per
 * page, registered through {@link setSceneSettings}: the tier and quality
 * helpers run deep in material code with no map instance at hand.
 *
 * A field added after a release is optional, so a host's own object stays
 * valid. {@link defaultSceneSettings} shows the default of each.
 */
export interface SceneSettings {
	resolvedReducedMotion: boolean;
	viewMode: 'map' | 'immersive';
	showClouds: boolean;
	/** The map drawn on a body in place of its default: body id to map id. */
	surfaceMaps?: Readonly<Record<string, string>>;
	showConstellations?: boolean;
	/** Key of the sky culture the constellation layer draws. */
	constellationCulture?: string;
	/** What a constellation or culture page shows of the sky, for that view. */
	pageSky?: PageSky | null;
	/** The constellation layer hides the asteroids, comets and probes, and the
	 *  cloud of Earth satellites, which bury its faint figures. */
	clearSky?: boolean;
	/** The colour of the nebulae's light: a fixed colour per line, or each
	 *  line's own. */
	nebulaColour?: NebulaColour;
	showAtmospheres: boolean;
	/** The graphics preset; `auto` takes the one the boot benchmark picks. */
	graphicsQuality?: GraphicsQuality;
	/** The options under `custom`. One left out takes the medium preset's. */
	graphicsCustom?: Partial<GraphicsOptions> | null;
	/** Most frames drawn in a second; 0 is no limit. */
	frameLimit?: number;
	/** The atmospheres' tier under an `auto` {@link SceneSettings.graphicsQuality},
	 *  which it leaves alone.
	 *  @deprecated Set `graphicsQuality`. */
	atmosphereQuality?: AtmosphereQualityTier;
	atmosphereAutoTier: ResolvedAtmosphereTier | null;
	atmosphereCalibration: AtmosphereCalibration | null;
	atmoQualityOverrides: Partial<AtmosphereQualityConfig>;
	highAmbient: boolean;
	realisticLighting: boolean;
	overexposeRings: boolean;
	/** Physical brightness under an automatic exposure. Debug only. */
	physicalExposure?: boolean;
	/** The light Milky Way everywhere, not only where the volume glow cannot
	 *  draw. Debug only. */
	liteMilkyWay?: boolean;
	/** The light Milky Way's procedural clumps and filaments. Debug only. */
	liteMilkyWayDetail?: boolean;
	/** The light Milky Way's look by place, as a processed photograph. Debug only. */
	liteMilkyWayPhoto?: boolean;
	showShapeMesh: boolean;
	showSurfaceTexture: boolean;
	showDisplacement: boolean;
	showSelfShadow: boolean;
	showHaloDebug: boolean;
	maxPartsPerZone: number;
	/** Written by the boot calibration and the perf governor. */
	setAtmosphereCalibration(v: AtmosphereCalibration | null): void;
	setAtmosphereAutoTier(v: ResolvedAtmosphereTier | null): void;
}

/** Where an embed keeps its measured quality tier. The record carries the GPU
 *  and resolution it was measured on, so a stale one re-calibrates itself. */
const CALIBRATION_KEY = 'spacemap.atmosphere-calibration';

function storedCalibration(): AtmosphereCalibration | null {
	try {
		const raw = localStorage.getItem(CALIBRATION_KEY);
		return raw ? (JSON.parse(raw) as AtmosphereCalibration) : null;
	} catch {
		return null;
	}
}

function storeCalibration(v: AtmosphereCalibration | null): void {
	try {
		if (v) localStorage.setItem(CALIBRATION_KEY, JSON.stringify(v));
		else localStorage.removeItem(CALIBRATION_KEY);
	} catch {
		// Private mode or blocked storage: the bench just runs again next load.
	}
}

/** The reader or the page in view asks for the constellation layer. */
export function constellationsAsked({
	showConstellations,
	pageSky
}: Pick<SceneSettings, 'showConstellations' | 'pageSky'>): boolean {
	const forPage = !!pageSky && !pageSky.hidden;
	return !!showConstellations || forPage;
}

/** Whether the constellation layer draws. The sky is the skybox near the Sun
 *  and the starfield past it. */
export function constellationsWanted(
	settings: Pick<SceneSettings, 'showConstellations' | 'pageSky' | 'viewMode'>,
	isLayerVisible: (id: MapLayerId) => boolean
): boolean {
	const sky = isLayerVisible('stars') || isLayerVisible('starfield');
	const asked = constellationsAsked(settings);
	return asked && settings.viewMode !== 'immersive' && sky;
}

/** What a bare embed renders with: everything on, quality measured at boot and
 *  remembered per device. Reactive, so the calibration's tier reaches the
 *  renderer through the same effects a host's own store drives. */
export function defaultSceneSettings(): SceneSettings {
	const settings = $state<SceneSettings>({
		resolvedReducedMotion:
			typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches,
		viewMode: 'map',
		showClouds: true,
		surfaceMaps: {},
		showConstellations: false,
		constellationCulture: DEFAULT_SKY_CULTURE,
		pageSky: null,
		clearSky: true,
		nebulaColour: 'narrowband',
		showAtmospheres: true,
		graphicsQuality: 'auto',
		graphicsCustom: null,
		frameLimit: 0,
		atmosphereQuality: 'auto',
		atmosphereAutoTier: null,
		atmosphereCalibration: storedCalibration(),
		atmoQualityOverrides: {},
		highAmbient: false,
		realisticLighting: false,
		overexposeRings: false,
		physicalExposure: false,
		liteMilkyWay: false,
		liteMilkyWayDetail: true,
		liteMilkyWayPhoto: true,
		showShapeMesh: true,
		showSurfaceTexture: true,
		showDisplacement: true,
		showSelfShadow: true,
		showHaloDebug: false,
		maxPartsPerZone: 0,
		setAtmosphereCalibration(v) {
			this.atmosphereCalibration = v;
			storeCalibration(v);
		},
		setAtmosphereAutoTier(v) {
			this.atmosphereAutoTier = v;
		}
	});
	return settings;
}

let current: SceneSettings | null = null;

export function sceneSettings(): SceneSettings {
	return (current ??= defaultSceneSettings());
}

export function setSceneSettings(settings: SceneSettings): void {
	current = settings;
}

/** Call `changed` on each change of the maps chosen for the bodies, until the
 *  returned function is called. */
export function watchSurfaceMaps(changed: () => void): () => void {
	let seen = sceneSettings().surfaceMaps;
	return $effect.root(() => {
		$effect(() => {
			const maps = sceneSettings().surfaceMaps;
			if (maps === seen) return;
			seen = maps;
			untrack(changed);
		});
	});
}
