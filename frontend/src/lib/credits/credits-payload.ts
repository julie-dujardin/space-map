/**
 * Shape of `/v1/credits.json` plus the sections /credits renders from it.
 * Lives here rather than in the route's `+page.ts`, which may only export
 * SvelteKit's own page options.
 */

import * as m from '#lib/paraglide/messages.js';
import type { LayerFields } from '#lib/fetch/surface-maps.ts';
import type { CreditWork } from './credit-works';
import type { CreditFields } from './imagery-layers';

/** A spacecraft, or a constellation of them, whose observations a work is made from. */
export interface ObserverRef {
	/** The global name of its page; `Credits.names` has the others, by `primary_id`. */
	name: string;
	primary_type: 'object' | 'group';
	primary_id: string;
	instrument?: string;
	/** One input among others that are not spacecraft. */
	partial?: boolean;
}

/** What the app holds from one spacecraft or constellation. */
export interface SpacecraftCredit extends Pick<
	ObserverRef,
	'name' | 'primary_type' | 'primary_id'
> {
	works: Array<{
		title: string;
		url: string;
		kind: 'map' | 'catalogue' | 'data';
		body_id?: string;
		/** The instrument layer that a map is, which its title leaves out. */
		layer?: Pick<LayerFields, 'kind' | 'name'>;
		instrument?: string;
		partial?: boolean;
	}>;
	discoveries?: Array<{
		kind: 'comet' | 'exoplanet';
		count: number;
		group: { primary_type: 'group'; primary_id: string };
	}>;
}

/** One credited work behind a body's imagery. The layer it belongs to is the
 *  array it sits in — `textures`, `rings`, … — matching `export/credits.py`. */
export interface BodyCredit {
	body_id: string;
	/** The global name of the body's page; `Credits.names` has the others. */
	name: string;
	source: string;
	organisation: string;
	license?: string;
	attribution?: string;
	/** The works of a layer made from several, which the other fields join. */
	credits?: CreditWork[];
	description?: string;
	/** Surface and height maps only: the tile pyramid's own credit, with its
	 *  spacecraft where its source is another than the map's. */
	tiles?: CreditFields & { observers?: ObserverRef[] };
	/** An artist's picture of a body no camera has resolved. */
	artist_impression?: boolean;
	/** The map it is, where the reader can choose it in place of the body's own. */
	layer?: Pick<LayerFields, 'kind' | 'name'>;
	observers?: ObserverRef[];
}

/**
 * Credit-worthy bodies grouped by planetary system: of the Sun's (`naif-<n>`)
 * or of another star (`x-<host>`). `id`/`name` are null for the standalone
 * bucket (bodies with no planetary system, e.g. Bennu, Ceres).
 */
export interface SystemGroup {
	id: string | null;
	/** The global name of the primary planet's page; `Credits.names` has the
	 *  others, by the system's `id`. */
	name: string | null;
	textures?: BodyCredit[];
	/** Surface maps drawn where the host may not show the body's own. */
	alternates?: BodyCredit[];
	/** Maps that instruments made; each has its `layer`. */
	layers?: BodyCredit[];
	rings?: BodyCredit[];
	clouds?: BodyCredit[];
	night?: BodyCredit[];
	glow?: BodyCredit[];
	specular?: BodyCredit[];
	displacement?: BodyCredit[];
}

/** Whole-sky cubemap backdrop credit; sits alongside `systems` since it has no host body. */
export interface SkyboxCredit {
	source: string;
	organisation: string;
	license?: string;
	attribution?: string;
	description?: string;
	observers?: ObserverRef[];
}

/** Entry in the orbital-credits section; `id` matches `global.ephemeris_source`. */
export interface EphemerisArchive {
	id: string;
	source: string;
	organisation: string;
}

/**
 * One row in the 3D-models section: a catalog name + landing page.
 * Per-spacecraft credits aren't shipped — the catalog license covers every model from that source.
 */
export interface ModelCatalog {
	name: string;
	url: string;
	license?: string;
	/** The bundles that take a tier from it; absent from older exports. */
	models?: number;
}

/** The author of models that no catalog covers; `url` is their one source page, or their own page. */
export interface ModelContributor {
	name: string;
	url?: string;
	licenses: string[];
	/** The bundles that take a tier from them; absent from older exports. */
	models?: number;
}

/** One literature source behind a hand-curated constant (see `references.py` beside each in data/src/space_map_data/constants/). */
export interface Reference {
	title: string;
	url: string;
	contribution: string;
	license?: string;
	/** The acknowledgement the work asks for. */
	attribution?: string;
}

/** Wire field names of the reference bundles, as `export/credits.py` writes them. */
export type ReferenceSection =
	| 'atmosphere_references'
	| 'ring_references'
	| 'interior_references'
	| 'activity_references'
	| 'age_references'
	| 'temperature_references'
	| 'radiation_references'
	| 'spacecraft_references'
	| 'traverse_references'
	| 'orientation_references'
	| 'star_references'
	| 'galaxy_references';

/**
 * The reference sections, declared once: array order is render order on
 * /credits, so a new bundle needs an entry here and nothing in the template.
 */
export const REFERENCE_SECTIONS = [
	{ key: 'atmosphere_references', label: m.attribution_section_atmospheres },
	{ key: 'ring_references', label: m.attribution_section_rings },
	{ key: 'orientation_references', label: m.attribution_section_rotation },
	{ key: 'interior_references', label: m.attribution_section_interiors },
	{ key: 'activity_references', label: m.attribution_section_activity },
	{ key: 'age_references', label: m.attribution_section_ages },
	{ key: 'temperature_references', label: m.attribution_section_temperatures },
	{ key: 'radiation_references', label: m.attribution_section_radiation },
	{ key: 'spacecraft_references', label: m.attribution_section_spacecraft },
	{ key: 'traverse_references', label: m.attribution_section_traverses },
	{ key: 'star_references', label: m.attribution_stars },
	{ key: 'galaxy_references', label: m.attribution_galaxies }
] as const satisfies readonly { key: ReferenceSection; label: () => string }[];

export interface Credits extends Partial<Record<ReferenceSection, Reference[]>> {
	/** Language → system `id`, `body_id` or `primary_id` → its name in that language, where
	 *  it differs from the global one. Optional: the app can deploy before the
	 *  export that writes it, and then the global names show. */
	names?: Record<string, Record<string, string>>;
	systems: SystemGroup[];
	/** Absent from older exports. */
	spacecraft?: SpacecraftCredit[];
	ephemeris_archives: EphemerisArchive[];
	models?: ModelCatalog[];
	model_contributors?: ModelContributor[];
	skybox?: SkyboxCredit;
}
