/**
 * What the core (scene, math, fetch) needs from whoever embeds it — the
 * SvelteKit app today, the SDK later. Read lazily through {@link host} so the
 * host can configure it at boot without import-order games; the defaults are
 * what a bare embed gets. Conditions the scene reports back travel the other
 * way, as map events.
 */

/** Scene text the core renders itself; everything else is the host's to format.
 *  Spelled out rather than typed off the app's message bundle, which would
 *  put every message of the app into the SDK's types. */
export interface CoreMessages {
	body_note_no_model: () => string;
	body_note_no_radius: () => string;
	body_note_crash_site: () => string;
	carried_by_scene_label: (inputs: { carrier: string }) => string;
	scene_canvas_label: () => string;
	attribution_orbits: () => string;
	attribution_imagery: () => string;
	attribution_stars: () => string;
	attribution_galaxies: () => string;
	attribution_constellations: () => string;
	attribution_section_skybox: () => string;
	attribution_galaxy: () => string;
	attribution_galaxy_model: () => string;
	credits_see_all: () => string;
	layer_surface: () => string;
	layer_clouds: () => string;
	layer_night: () => string;
	layer_graticule: () => string;
	layer_nomenclature: () => string;
	cooperative_wheel: () => string;
	cooperative_wheel_mac: () => string;
	cooperative_touch: () => string;
	planetary_system_primary: () => string;
	planetary_system_retrograde: () => string;
	planetary_system_axis_unit: () => string;
	tab_rings: () => string;
	system_map_solar_system: () => string;
	system_map_moons: (inputs: { count: number }) => string;
	system_map_zone_inner: () => string;
	system_map_zone_outer: () => string;
	unit_symbol_astronomical_unit: () => string;
	system_map_axis_au: () => string;
	star_chart_label: (inputs: { name: string }) => string;
	held_star_name_black_hole: (inputs: { system: string }) => string;
	held_star_name_neutron_star: (inputs: { system: string }) => string;
	held_star_name_compact_object: (inputs: { system: string }) => string;
	held_star_name_pulsar: (inputs: { system: string }) => string;
	held_star_name_white_dwarf: (inputs: { system: string }) => string;
	held_star_name_donor: (inputs: { system: string }) => string;
	held_star_name_companion: (inputs: { system: string }) => string;
	central_black_hole_name: (inputs: { galaxy: string }) => string;
}

export interface Host {
	/** Root of the data export; versioned files hang off it. */
	dataUrl: string;
	/** Root of the image export, on its own origin in production. */
	imagesUrl: string;
	/** Root of the live tracking feed, rewritten every few minutes on an origin
	 *  of its own so it never waits on a catalogue deploy. */
	liveUrl: string;
	/** Root of the tile host: the surface tile pyramids and the extrasolar
	 *  export, which are too many files for the data export's host. Empty
	 *  where none is served: bodies then draw their whole-globe tiers alone,
	 *  and the map has no stars. */
	tilesUrl: string;
	/** BCP-47 tag of the reading language: picks localized names and drives Intl. */
	locale: () => string;
	messages: CoreMessages;
	/** Link target of a body's scene label. */
	bodyHref: (id: string, name: string) => string;
	/** Link target of a collection page's scene label, or of a figure of the
	 *  sky culture `slug`. */
	groupHref: (slug: string, name: string, figure?: string | null) => string;
	/** How far down the `distribution` ladder this embed may draw surface maps,
	 *  panoramas, craft models, stars and sky cultures
	 *  (docs/export-format/textures.md). `open` is
	 *  what anyone may serve, `non-commercial` adds works whose licence bars
	 *  commercial reuse, and `site-only` adds those cleared for spacemap.co
	 *  alone. A bare embed gets `open`: it cannot accept a licence for the page
	 *  it sits on. */
	textures: TextureDistribution;
}

/** Who may serve a work, widest first. A body whose map this embed may not
 *  draw renders in its fallback colour, as an untextured body does; a craft
 *  whose model it may not draw stays a marker. */
export type TextureDistribution = 'open' | 'non-commercial' | 'site-only';

const TEXTURE_LADDER: readonly TextureDistribution[] = ['open', 'non-commercial', 'site-only'];

/** Overrides, with messages filled in one key at a time. */
export type HostOverrides = Partial<Omit<Host, 'messages'>> & { messages?: Partial<CoreMessages> };

const DEFAULT_HOST: Host = {
	dataUrl: 'https://static.spacemap.co',
	imagesUrl: 'https://images.spacemap.co',
	liveUrl: 'https://live.spacemap.co',
	tilesUrl: '',
	locale: () => 'en',
	messages: {
		body_note_no_model: () => 'no model available',
		body_note_no_radius: () => 'no size data available',
		body_note_crash_site: () => 'crash site, no wreckage model',
		carried_by_scene_label: ({ carrier }) => `Carried by ${carrier}`,
		scene_canvas_label: () => 'Interactive 3D map of the Solar System',
		attribution_orbits: () => 'Orbits',
		attribution_imagery: () => 'Imagery',
		attribution_stars: () => 'Stars',
		attribution_galaxies: () => 'Galaxies',
		attribution_constellations: () => 'Constellations',
		attribution_section_skybox: () => 'Star map',
		attribution_galaxy: () => 'Milky Way',
		attribution_galaxy_model: () => 'model',
		credits_see_all: () => 'See full credits',
		layer_surface: () => 'Surface',
		layer_clouds: () => 'Clouds',
		layer_night: () => 'Night lights',
		layer_graticule: () => 'Grid',
		layer_nomenclature: () => 'Named features',
		cooperative_wheel: () => 'Use ctrl + scroll to zoom the map',
		cooperative_wheel_mac: () => 'Use ⌘ + scroll to zoom the map',
		cooperative_touch: () => 'Use two fingers to move the map',
		planetary_system_primary: () => 'primary',
		planetary_system_retrograde: () => 'retrograde',
		planetary_system_axis_unit: () => 'primary radii · log',
		tab_rings: () => 'Rings',
		system_map_solar_system: () => 'Solar System',
		system_map_moons: ({ count }) => (count === 1 ? '1 moon' : `${count} moons`),
		system_map_zone_inner: () => 'Inner asteroids & comets',
		system_map_zone_outer: () => 'Outer asteroids & comets',
		unit_symbol_astronomical_unit: () => 'AU',
		system_map_axis_au: () => 'AU · log',
		star_chart_label: ({ name }) => `Star chart of ${name}`,
		held_star_name_black_hole: ({ system }) => `${system} black hole`,
		held_star_name_neutron_star: ({ system }) => `${system} neutron star`,
		held_star_name_compact_object: ({ system }) => `${system} compact object`,
		held_star_name_pulsar: ({ system }) => `${system} pulsar`,
		held_star_name_white_dwarf: ({ system }) => `${system} white dwarf`,
		held_star_name_donor: ({ system }) => `${system} donor star`,
		held_star_name_companion: ({ system }) => `${system} companion star`,
		central_black_hole_name: ({ galaxy }) => `${galaxy}*`
	},
	// A bare embed has no pages to link to, so labels stay put.
	bodyHref: () => '',
	groupHref: () => '',
	textures: 'open'
};

let current: Host = DEFAULT_HOST;

/** Replace the host: what an override leaves out goes back to its default, so
 *  a second embed on the page does not inherit the first one's settings.
 *  Messages are the one thing filled in key by key — an override names the few
 *  it wants reworded and the rest stay English. */
export function configureHost(overrides: HostOverrides): void {
	const { messages, ...rest } = overrides;
	current = { ...DEFAULT_HOST, ...rest };
	if (messages) current.messages = { ...DEFAULT_HOST.messages, ...messages };
	// A URL root is concatenated with paths that lead with a slash.
	current.dataUrl = current.dataUrl.replace(/\/$/, '');
	current.imagesUrl = current.imagesUrl.replace(/\/$/, '');
	current.liveUrl = current.liveUrl.replace(/\/$/, '');
	current.tilesUrl = current.tilesUrl.replace(/\/$/, '');
}

export function host(): Host {
	return current;
}

/**
 * Whether this embed may fetch a surface map whose block carries that
 * `distribution`. Absent is the common case and always allowed; a tier this
 * build doesn't know is newer than the build, so it is refused rather than
 * guessed at.
 */
export function textureAllowed(distribution: string | undefined): boolean {
	if (distribution === undefined) return true;
	const rank = TEXTURE_LADDER.indexOf(distribution as TextureDistribution);
	if (rank < 0) return false;
	return rank <= TEXTURE_LADDER.indexOf(current.textures);
}

/**
 * The best map of a body this embed may actually draw.
 *
 * The export ranks them by how good the picture is, best first, and says of
 * each who may serve it. Those are separate judgements, so an embed barred
 * from the best one walks down the list rather than going without: the reader
 * gets the second-best map instead of a flat sphere. Undefined when every
 * candidate is out of reach.
 */
export function pickTexture<T extends { distribution?: string }>(
	candidates: readonly (T | undefined)[]
): T | undefined {
	for (const candidate of candidates) {
		if (candidate && textureAllowed(candidate.distribution)) return candidate;
	}
	return undefined;
}

/** The host's reading language; the hot path in name picks and formatters. */
export function getLocale(): string {
	return current.locale();
}
