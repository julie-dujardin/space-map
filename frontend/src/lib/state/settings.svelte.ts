import type { Locale } from '#lib/paraglide/runtime.js';
import { DEFAULT_SKY_CULTURE } from '#lib/constants.ts';
import {
	browserCalendar,
	FRENCH_REPUBLICAN,
	isKnownCalendar,
	type CalendarId
} from '#lib/time/calendars/index.ts';
import { getLocale } from '#lib/host.ts';
import type { PageSky, SceneSettings } from '#lib/scene/settings.svelte.ts';
import type { NebulaColour } from '#lib/scene/nebulae/colour.ts';
import type {
	AtmosphereCalibration,
	AtmosphereQualityConfig,
	ResolvedAtmosphereTier
} from '#lib/scene/objects/surface/atmosphere-quality.ts';
import {
	currentGraphics,
	type GraphicsOptions,
	type GraphicsQuality
} from '#lib/scene/graphics.ts';
import type { TiltTuning } from '#lib/scene/camera/two-finger.ts';

/**
 * User-tunable display settings, persisted to localStorage. A module-level
 * singleton because formatters (date, etc.) read these from non-component
 * code and the choices apply globally.
 *
 * Each setting can be 'auto' — meaning derived from the environment (browser
 * language, prefers-color-scheme, locale hour cycle). The UI surfaces *which*
 * environment input the auto resolved to so the user knows what's in effect.
 */

const STORAGE_KEY = 'space-map-settings';

export type Theme = 'auto' | 'light' | 'dark';
export type Clock = 'auto' | '12h' | '24h';
export type ReducedMotion = 'auto' | 'on' | 'off';
export type DateFormatChoice = 'auto' | 'iso';
/** 'auto' follows the browser's own calendar; see {@link browserCalendar}. */
export type CalendarChoice = 'auto' | CalendarId;
/** 'auto' follows reduced motion: on unless motion is being suppressed. */
export type PanoramaGyro = 'auto' | 'on' | 'off';
export type LanguageChoice = 'auto' | Locale;
export type ViewMode = 'map' | 'immersive';

/** Every display setting, and what its value is. */
interface SettingValues {
	theme: Theme;
	clock: Clock;
	reducedMotion: ReducedMotion;
	dateFormat: DateFormatChoice;
	calendar: CalendarChoice;
	panoramaGyro: PanoramaGyro;
	language: LanguageChoice;
	showDebugInfo: boolean;
	showSkyboxAlign: boolean;
	showHaloDebug: boolean;
	showLightingTuner: boolean;
	showClouds: boolean;
	surfaceMaps: Readonly<Record<string, string>>;
	showConstellations: boolean;
	constellationCulture: string;
	pageSky: PageSky | null;
	clearSky: boolean;
	nebulaColour: NebulaColour;
	showAtmospheres: boolean;
	graphicsQuality: GraphicsQuality;
	graphicsCustom: Partial<GraphicsOptions> | null;
	frameLimit: number;
	atmosphereAutoTier: ResolvedAtmosphereTier | null;
	atmosphereCalibration: AtmosphereCalibration | null;
	atmoQualityOverrides: Partial<AtmosphereQualityConfig>;
	highAmbient: boolean;
	showPanoramaTraces: boolean;
	showStarfield: boolean;
	realisticLighting: boolean;
	overexposeRings: boolean;
	physicalExposure: boolean;
	liteMilkyWay: boolean;
	liteMilkyWayDetail: boolean;
	liteMilkyWayPhoto: boolean;
	showShapeMesh: boolean;
	showSurfaceTexture: boolean;
	showDisplacement: boolean;
	showSelfShadow: boolean;
	viewMode: ViewMode;
	maxPartsPerZone: number;
	tiltTuning: Partial<TiltTuning>;
}

export type SettingKey = keyof SettingValues;

interface SettingSpec<K extends SettingKey> {
	default: SettingValues[K];
	/** False for a session-only knob — it never reaches localStorage. */
	persist: boolean;
}

/**
 * The one place a setting is declared: its default and whether it survives a
 * reload. The $state fields, hydration and `persist()` all read this table, so
 * adding a setting is one row plus its field.
 */
const SETTING_SPEC = {
	theme: { default: 'auto', persist: true },
	clock: { default: 'auto', persist: true },
	reducedMotion: { default: 'auto', persist: true },
	dateFormat: { default: 'auto', persist: true },
	calendar: { default: 'auto', persist: true },
	panoramaGyro: { default: 'auto', persist: true },
	language: { default: 'auto', persist: true },
	showDebugInfo: { default: false, persist: true },
	showSkyboxAlign: { default: false, persist: true },
	showHaloDebug: { default: false, persist: true },
	showLightingTuner: { default: false, persist: true },
	showClouds: { default: true, persist: true },
	surfaceMaps: { default: {}, persist: true },
	showConstellations: { default: false, persist: true },
	constellationCulture: { default: DEFAULT_SKY_CULTURE, persist: true },
	pageSky: { default: null, persist: false },
	clearSky: { default: true, persist: true },
	nebulaColour: { default: 'narrowband', persist: true },
	showAtmospheres: { default: true, persist: true },
	graphicsQuality: { default: 'auto', persist: true },
	graphicsCustom: { default: null, persist: true },
	frameLimit: { default: 0, persist: true },
	atmosphereAutoTier: { default: null, persist: true },
	atmosphereCalibration: { default: null, persist: true },
	// A debug layer on top of the tier preset: the map opens on the preset.
	atmoQualityOverrides: { default: {}, persist: false },
	highAmbient: { default: false, persist: true },
	showPanoramaTraces: { default: true, persist: true },
	showStarfield: { default: true, persist: true },
	realisticLighting: { default: false, persist: true },
	// The physical picture is the one the map opens on.
	overexposeRings: { default: false, persist: false },
	physicalExposure: { default: false, persist: true },
	liteMilkyWay: { default: false, persist: true },
	liteMilkyWayDetail: { default: true, persist: true },
	liteMilkyWayPhoto: { default: true, persist: true },
	showShapeMesh: { default: true, persist: true },
	showSurfaceTexture: { default: true, persist: true },
	showDisplacement: { default: true, persist: true },
	showSelfShadow: { default: true, persist: true },
	viewMode: { default: 'map', persist: true },
	maxPartsPerZone: { default: 0, persist: true },
	// Debug: the two-finger tilt thresholds over their defaults.
	tiltTuning: { default: {}, persist: true }
} as const satisfies { [K in SettingKey]: SettingSpec<K> };

type PersistedKey = {
	[K in SettingKey]: (typeof SETTING_SPEC)[K]['persist'] extends true ? K : never;
}[SettingKey];

/** What localStorage holds. A setting sitting at null is simply absent. */
type Persisted = { [K in PersistedKey]?: NonNullable<SettingValues[K]> };

function readPersisted(): Persisted {
	if (typeof localStorage === 'undefined') return {};
	try {
		const raw = localStorage.getItem(STORAGE_KEY);
		return raw ? (JSON.parse(raw) as Persisted) : {};
	} catch {
		return {};
	}
}

/** Per-locale cache: the time bar asks every frame. */
const hour12ByLocale = new Map<string, boolean>();
function localeUses12h(locale: string): boolean {
	let uses12h = hour12ByLocale.get(locale);
	if (uses12h === undefined) {
		const opts = new Intl.DateTimeFormat(locale, { hour: 'numeric' }).resolvedOptions();
		uses12h = opts.hour12 === true || opts.hourCycle === 'h11' || opts.hourCycle === 'h12';
		hour12ByLocale.set(locale, uses12h);
	}
	return uses12h;
}

const SPEC_ENTRIES = Object.entries(SETTING_SPEC) as [
	SettingKey,
	{ default: unknown; persist: boolean }
][];

// `implements SettingValues` ties the fields to the table: a key the spec
// declares and the class misses (or types differently) fails to compile.
class SettingsState implements SceneSettings, SettingValues {
	// Declared one by one: a $state field cannot be generated in a loop. Only the
	// metadata behind them comes from the table.
	theme = $state<Theme>(SETTING_SPEC.theme.default);
	clock = $state<Clock>(SETTING_SPEC.clock.default);
	reducedMotion = $state<ReducedMotion>(SETTING_SPEC.reducedMotion.default);
	dateFormat = $state<DateFormatChoice>(SETTING_SPEC.dateFormat.default);
	calendar = $state<CalendarChoice>(SETTING_SPEC.calendar.default);
	/** Whether the device's orientation sensor turns a panorama. */
	panoramaGyro = $state<PanoramaGyro>(SETTING_SPEC.panoramaGyro.default);
	language = $state<LanguageChoice>(SETTING_SPEC.language.default);
	showDebugInfo = $state<boolean>(SETTING_SPEC.showDebugInfo.default);
	showSkyboxAlign = $state<boolean>(SETTING_SPEC.showSkyboxAlign.default);
	showHaloDebug = $state<boolean>(SETTING_SPEC.showHaloDebug.default);
	showLightingTuner = $state<boolean>(SETTING_SPEC.showLightingTuner.default);
	showClouds = $state<boolean>(SETTING_SPEC.showClouds.default);
	/** Body id to map id, for the bodies that do not draw their default map. */
	surfaceMaps = $state.raw<Readonly<Record<string, string>>>(SETTING_SPEC.surfaceMaps.default);
	showConstellations = $state<boolean>(SETTING_SPEC.showConstellations.default);
	/** Kept while the layer is off. */
	constellationCulture = $state<string>(SETTING_SPEC.constellationCulture.default);
	pageSky = $state.raw<PageSky | null>(SETTING_SPEC.pageSky.default);
	clearSky = $state<boolean>(SETTING_SPEC.clearSky.default);
	nebulaColour = $state<NebulaColour>(SETTING_SPEC.nebulaColour.default);
	/** Per-body atmospheric-scattering shells (sky glow, sunset limb). */
	showAtmospheres = $state<boolean>(SETTING_SPEC.showAtmospheres.default);
	graphicsQuality = $state<GraphicsQuality>(SETTING_SPEC.graphicsQuality.default);
	/** Kept while a preset is on. */
	graphicsCustom = $state.raw<Partial<GraphicsOptions> | null>(SETTING_SPEC.graphicsCustom.default);
	frameLimit = $state<number>(SETTING_SPEC.frameLimit.default);
	/** Tier the perf governor settled on for this device (auto mode only);
	 *  null until a downgrade has ever triggered. */
	atmosphereAutoTier = $state<ResolvedAtmosphereTier | null>(
		SETTING_SPEC.atmosphereAutoTier.default
	);
	/** Boot benchmark result; null until the first calibration completes. */
	atmosphereCalibration = $state<AtmosphereCalibration | null>(
		SETTING_SPEC.atmosphereCalibration.default
	);
	/** Debug knob overrides on top of the graphics options. */
	atmoQualityOverrides = $state<Partial<AtmosphereQualityConfig>>(
		SETTING_SPEC.atmoQualityOverrides.default
	);
	/** Flood the scene with flat ambient fill so night sides are fully lit. */
	highAmbient = $state<boolean>(SETTING_SPEC.highAmbient.default);
	showPanoramaTraces = $state<boolean>(SETTING_SPEC.showPanoramaTraces.default);
	/** Debug menu only; an embed sets the `starfield` layer instead. */
	showStarfield = $state<boolean>(SETTING_SPEC.showStarfield.default);
	/** Scale sunlight with the true inverse-square distance from the Sun instead
	 *  of lighting every body as if it sat at 1 AU. Debug menu only. */
	realisticLighting = $state<boolean>(SETTING_SPEC.realisticLighting.default);
	/** Render ring systems at their full stored dynamic range instead of the
	 *  physical intensity scale — Jupiter/Uranus/Neptune's rings are otherwise
	 *  (correctly) near-invisible. */
	overexposeRings = $state<boolean>(SETTING_SPEC.overexposeRings.default);
	physicalExposure = $state<boolean>(SETTING_SPEC.physicalExposure.default);
	liteMilkyWay = $state<boolean>(SETTING_SPEC.liteMilkyWay.default);
	liteMilkyWayDetail = $state<boolean>(SETTING_SPEC.liteMilkyWayDetail.default);
	liteMilkyWayPhoto = $state<boolean>(SETTING_SPEC.liteMilkyWayPhoto.default);
	/** Debug body-layer toggles: peel back the focused body's render stack to
	 *  isolate a layer (e.g. shape mesh off → textured triaxial sphere). */
	showShapeMesh = $state<boolean>(SETTING_SPEC.showShapeMesh.default);
	showSurfaceTexture = $state<boolean>(SETTING_SPEC.showSurfaceTexture.default);
	showDisplacement = $state<boolean>(SETTING_SPEC.showDisplacement.default);
	showSelfShadow = $state<boolean>(SETTING_SPEC.showSelfShadow.default);
	viewMode = $state<ViewMode>(SETTING_SPEC.viewMode.default);
	/** Debug cap on parts loaded per zone. 0 = unlimited. Only takes effect on
	 *  the next page load — already-resident chunks aren't unloaded. */
	maxPartsPerZone = $state<number>(SETTING_SPEC.maxPartsPerZone.default);
	tiltTuning = $state<Partial<TiltTuning>>(SETTING_SPEC.tiltTuning.default);
	#systemDark = $state(false);
	#systemReducedMotion = $state(false);

	constructor() {
		const stored = readPersisted() as Record<string, unknown>;
		const fields = this as unknown as Record<string, unknown>;
		for (const [key, spec] of SPEC_ENTRIES) {
			if (spec.persist) fields[key] = stored[key] ?? spec.default;
		}

		if (typeof window !== 'undefined' && window.matchMedia) {
			const mq = window.matchMedia('(prefers-color-scheme: dark)');
			this.#systemDark = mq.matches;
			mq.addEventListener('change', (e) => (this.#systemDark = e.matches));

			const rm = window.matchMedia('(prefers-reduced-motion: reduce)');
			this.#systemReducedMotion = rm.matches;
			rm.addEventListener('change', (e) => (this.#systemReducedMotion = e.matches));
		}
	}

	/** Write one setting, persisting it when the spec says it survives a reload. */
	set<K extends SettingKey>(key: K, value: SettingValues[K]): void {
		(this as unknown as Record<string, unknown>)[key] = value;
		if (SETTING_SPEC[key].persist) this.persist();
	}

	// Named setters are the call surface the menus use; each is a thin wrapper
	// over `set`, bar the three that do something else besides.

	setTheme(v: Theme) {
		this.set('theme', v);
	}

	setClock(v: Clock) {
		this.set('clock', v);
	}

	setReducedMotion(v: ReducedMotion) {
		this.set('reducedMotion', v);
	}

	setDateFormat(v: DateFormatChoice) {
		this.set('dateFormat', v);
	}

	setCalendar(v: CalendarChoice) {
		this.set('calendar', v);
	}

	setPanoramaGyro(v: PanoramaGyro) {
		this.set('panoramaGyro', v);
	}

	setShowDebugInfo(v: boolean) {
		this.set('showDebugInfo', v);
	}

	setShowSkyboxAlign(v: boolean) {
		this.set('showSkyboxAlign', v);
	}

	setShowHaloDebug(v: boolean) {
		this.set('showHaloDebug', v);
	}

	setShowLightingTuner(v: boolean) {
		this.set('showLightingTuner', v);
	}

	setShowClouds(v: boolean) {
		this.set('showClouds', v);
	}

	/** Put a map on a body; null goes back to its default. */
	setSurfaceMap(bodyId: string, mapId: string | null) {
		const maps = { ...this.surfaceMaps };
		if (mapId === null) delete maps[bodyId];
		else maps[bodyId] = mapId;
		this.set('surfaceMaps', maps);
	}

	/** Put every body back on its default map. */
	resetSurfaceMaps() {
		this.set('surfaceMaps', {});
	}

	setShowConstellations(v: boolean) {
		this.set('showConstellations', v);
	}

	setConstellationCulture(key: string) {
		this.set('constellationCulture', key);
	}

	setPageSky(sky: PageSky | null) {
		this.set('pageSky', sky);
	}

	setClearSky(v: boolean) {
		this.set('clearSky', v);
	}

	setShowAtmospheres(v: boolean) {
		this.set('showAtmospheres', v);
	}

	/** The first `custom` starts from the options in effect. */
	setGraphicsQuality(v: GraphicsQuality) {
		if (v === 'custom' && !this.graphicsCustom) this.set('graphicsCustom', currentGraphics());
		this.set('graphicsQuality', v);
	}

	/** Change options over those in effect, which makes the quality `custom`. */
	setGraphicsOptions(patch: Partial<GraphicsOptions>) {
		this.set('graphicsCustom', { ...currentGraphics(), ...patch });
		this.set('graphicsQuality', 'custom');
	}

	setFrameLimit(v: number) {
		this.set('frameLimit', v);
	}

	setAtmosphereAutoTier(v: ResolvedAtmosphereTier | null) {
		this.set('atmosphereAutoTier', v);
	}

	setAtmosphereCalibration(v: AtmosphereCalibration | null) {
		this.set('atmosphereCalibration', v);
	}

	/** Merge debug knob overrides onto the graphics options. */
	setAtmoQualityOverrides(patch: Partial<AtmosphereQualityConfig>) {
		this.set('atmoQualityOverrides', { ...this.atmoQualityOverrides, ...patch });
	}

	setHighAmbient(v: boolean) {
		this.set('highAmbient', v);
	}

	setShowPanoramaTraces(v: boolean) {
		this.set('showPanoramaTraces', v);
	}

	setShowStarfield(v: boolean) {
		this.set('showStarfield', v);
	}

	setRealisticLighting(v: boolean) {
		this.set('realisticLighting', v);
	}

	setOverexposeRings(v: boolean) {
		this.set('overexposeRings', v);
	}

	setPhysicalExposure(v: boolean) {
		this.set('physicalExposure', v);
	}

	setLiteMilkyWay(v: boolean) {
		this.set('liteMilkyWay', v);
	}

	setLiteMilkyWayDetail(v: boolean) {
		this.set('liteMilkyWayDetail', v);
	}

	setLiteMilkyWayPhoto(v: boolean) {
		this.set('liteMilkyWayPhoto', v);
	}

	setShowShapeMesh(v: boolean) {
		this.set('showShapeMesh', v);
	}

	setShowSurfaceTexture(v: boolean) {
		this.set('showSurfaceTexture', v);
	}

	setShowDisplacement(v: boolean) {
		this.set('showDisplacement', v);
	}

	setShowSelfShadow(v: boolean) {
		this.set('showSelfShadow', v);
	}

	setViewMode(v: ViewMode) {
		this.set('viewMode', v);
	}

	/** A cap, so a fractional or negative request lands on the nearest real one. */
	setMaxPartsPerZone(v: number) {
		this.set('maxPartsPerZone', Math.max(0, Math.floor(v)));
	}

	/** Merge `patch` into the tilt thresholds; null goes back to the defaults. */
	setTiltTuning(patch: Partial<TiltTuning> | null) {
		this.set('tiltTuning', patch ? { ...this.tiltTuning, ...patch } : {});
	}

	/** The stored choice only; `switchLanguage` reloads the page into it. */
	setLanguage(v: LanguageChoice) {
		this.set('language', v);
	}

	/** Resolved theme — never 'auto'. */
	get resolvedTheme(): 'light' | 'dark' {
		if (this.theme === 'auto') return this.#systemDark ? 'dark' : 'light';
		return this.theme;
	}

	/** Whether to suppress motion: the OS preference under 'auto', else the explicit choice. */
	get resolvedReducedMotion(): boolean {
		if (this.reducedMotion === 'auto') return this.#systemReducedMotion;
		return this.reducedMotion === 'on';
	}

	/** Whether the orientation sensor should turn a panorama. Motion the reader
	 *  did not ask for is exactly what reduced motion suppresses, so 'auto'
	 *  follows it. */
	get resolvedPanoramaGyro(): boolean {
		if (this.panoramaGyro === 'auto') return !this.resolvedReducedMotion;
		return this.panoramaGyro === 'on';
	}

	/** Resolved hour-cycle preference: true for 12h, false for 24h. */
	get resolvedHour12(): boolean {
		if (this.clock === '12h') return true;
		if (this.clock === '24h') return false;
		return localeUses12h(getLocale());
	}

	/** Decimal hours come with the Republican calendar, which decreed them. */
	get resolvedDecimalTime(): boolean {
		return this.resolvedCalendar === FRENCH_REPUBLICAN;
	}

	/** Resolved date format. */
	get resolvedDateFormat(): 'locale' | 'iso' {
		return this.dateFormat === 'iso' ? 'iso' : 'locale';
	}

	/** The calendar dates are written in. ISO 8601 is Gregorian; a stored
	 *  calendar this browser lacks falls back to auto. */
	get resolvedCalendar(): CalendarId {
		if (this.resolvedDateFormat === 'iso') return 'gregory';
		if (this.calendar !== 'auto' && isKnownCalendar(this.calendar)) return this.calendar;
		return browserCalendar();
	}

	/** Browser language tag, used to label the "auto" language source. */
	get browserLanguage(): string {
		if (typeof navigator === 'undefined') return 'en';
		return navigator.language || 'en';
	}

	private persist() {
		if (typeof localStorage === 'undefined') return;
		try {
			const fields = this as unknown as Record<string, unknown>;
			const data: Record<string, unknown> = {};
			for (const [key, spec] of SPEC_ENTRIES) {
				if (spec.persist && fields[key] !== null) data[key] = fields[key];
			}
			localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
		} catch {
			// localStorage can throw in private-mode Safari — drop silently.
		}
	}
}

let instance: SettingsState | undefined;

/** Lazily construct on first access; SSR is disabled so this only runs client-side. */
export function getSettings(): SettingsState {
	if (!instance) instance = new SettingsState();
	return instance;
}
