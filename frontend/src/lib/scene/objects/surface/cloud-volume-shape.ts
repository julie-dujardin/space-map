import { glslVec3 } from '#lib/scene/dust/glsl.ts';

/**
 * The shape of a volumetric cloud layer, apart from the GPU: the column a
 * place of the weather map gives, the vertical profile in it, the elements
 * and gaps its opacity breaks into inside a texel, the ray's span through the
 * slab and the march's steps along it, and the cross-fade from the flat shell
 * to the volume.
 *
 * Inside a texel of opacity c, the elements are as opaque as their form
 * allows and cover what is left of 0.97 c. A cover field, uniform on 0 to 1
 * over any area, places them: its threshold at 1 - cover keeps that share,
 * and a rim symmetric about it keeps the mean. The field is the same all up a
 * column, so the mean vertical opacity of the texel's columns is the data's,
 * whether the elements show or not.
 *
 * Each function has a GLSL twin in this file, built from the same constants.
 * `cloud-volume-shape.test.ts` runs both and compares them.
 *
 * Lengths are km. A place is in the body's own frame, in which the ellipsoid
 * of the body is a sphere of its equatorial radius. The heights are Earth's
 * troposphere: no other body has a cloud layer of its own yet.
 */

/** Highest top that a column of the placeholder has. */
export const MAX_TOP_KM = 12;
/** The slab that the march bounds every column by. The export's tops reach
 *  15 km over the ground. */
export const SLAB_BASE_KM = 0.3;
export const SLAB_TOP_KM = 15;
/** Height that a channel of 1 holds in the volume's maps. */
export const WEATHER_KM = 16;
/** Thinnest column. */
const MIN_DEPTH_KM = 0.6;
/** Lowest base of a column: its height under no cover, and its rise under full cover. */
const BASE_KM = 0.5;
const BASE_RISE_KM = 0.7;
/** Depth of a thin cloud under its top. */
const THIN_DEPTH_KM = 1.5;
/** Top of a column under no cover. */
const LOW_TOP_KM = 1.5;
/** Depths at which a column is a flat layer and a tower. */
const FLAT_DEPTH_KM = 2;
const TOWER_DEPTH_KM = 8;
/** Share of the column that rounds off its base. */
const BASE_ROUND = 0.1;
/** Height fraction at which the density starts to thin, for a flat layer and a tower. */
const FLAT_FADE = 0.75;
const TOWER_FADE = 0.35;
/** Opacity of a column under full cover. */
const FULL_OPACITY = 0.97;
/** A thin cloud whose base is between these heights is wispy high cloud,
 *  under an opacity between these two. Its streaks are this much longer than wide. */
const WISP_FROM_KM = 6;
const WISP_FULL_KM = 9;
const WISP_THIN_FROM = 0.3;
const WISP_THIN_FULL = 0.7;
const WISP_STRETCH = 5;

/**
 * Forms of cloud, each as (deck, tower, wisp): a shallow layer, a tall
 * convective column, thin high cloud.
 * - Opacity of one whole element. The elements of a texel of opacity `c`
 *   give it a mean opacity of `0.97 c`.
 * - Weights of the cover field's octaves, coarse to fine.
 * - Edge: width of an element's soft rim, as a share of what the cover allows.
 * - Thickness: the most of the column, under its top, that the elements
 *   fill. A deck is shallow whatever the column's guessed base. A tower's
 *   is that of a scattered cumulus, up to the slab under a full cover.
 * - Flat top: share of that depth that an element's rim keeps.
 * - Erosion: of the rim by the detail, in the cover field's units at a
 *   cover of a half.
 */
const FORM_OPACITY = [0.85, 0.9, 0.5];
const FORM_OCTAVE_0 = [1, 1, 0.7];
const FORM_OCTAVE_1 = [0.6, 0.5, 1];
const FORM_OCTAVE_2 = [0.35, 0.3, 0.6];
const FORM_EDGE = [0.6, 0.5, 0.9];
const FORM_THICK_KM = [1, 3, 1];
const FORM_FLAT_TOP = [0.25, 0.15, 0.85];
const FORM_EROSION = [1.6, 1.6, 1.6];
/** Footprints, as shares of an octave's tile, at which it is whole and at which
 *  it starts. One pass aliases 1 to 3% of a rim's power at the first and 9 to 17%
 *  at the second. */
const RESOLVE_FULL = 1 / 48;
const RESOLVE_FROM = 1 / 16;
/** Deepest relief of the elements' tops. */
const TOP_RELIEF_KM = 3;
/** Under a dense cover the middle and fine octaves of the cover field fade by
 *  up to `DENSE_DAMP`, from a cover of `DENSE_FROM`: its few gaps are then
 *  large, not a regular spray of small ones. */
const DENSE_FROM = 0.7;
const DENSE_DAMP = 0.85;
/** Depth (km) under its top that a dense cover's elements fill: a deep
 *  column's optical depth spread over all of it would show no surface for its
 *  relief to shade, only a mottle. */
const DENSE_DEPTH_KM = 2.5;
/** Weights of the octaves in the relief field, which shapes the tops: lumps
 *  of every size, so a dense top has no one size of cell. */
const RELIEF_OCTAVES = [1, 0.7, 0.45];
/** Footprints (km) over which the elements fade in from the texel's mean. On a
 *  deck or a shallow sheet they start with the middle octave: earlier, they
 *  read as a grey mottle. Broken cloud as deep as a cumulus looks nothing like
 *  its mean, so it starts early, or the change would show as a pop in a zoom. */
const ELEMENT_FROM_KM = 0.55;
const ELEMENT_BROKEN_FROM_KM = 1.2;
/** Column depths (km) over which broken cloud goes from a sheet to a cumulus,
 *  and from that to a storm, whose thin part is the sheet of its anvil. */
const CUMULUS_FROM_KM = [1, 2] as const;
const CUMULUS_TO_KM = [4, 7] as const;
const ELEMENT_FULL_KM = 0.3;
/** Tile whose octave sets how sharp the rims are (`octaveWeight`): where a
 *  sample's footprint is coarse, the field shades from gap to element over its
 *  whole range, so the elements fade in as texture, not as cut-out cells. */
const EDGE_TILE_KM = 4;
/** Least gap between two layers in the model's data, least depth of a layer,
 *  and the rise of the top over the upper layer's base in which the upper
 *  layer fades in. */
const LAYER_GAP_KM = 0.5;
const MIN_LAYER_KM = 0.3;
const UPPER_FADE_KM = 1.5;
/** Growth of the march's step with the distance, times its steps, and the
 *  distance added so that the first steps are not 0. */
const STEP_GROWTH = 5.8;
const STEP_NEAR_KM = 0.35;
/** Most steps of a march over its plan's: a ray along the slab grows its steps to
 *  the even one, then goes on. Most are in clear air, which costs one read. */
export const STEP_LIMIT = 2;

/** The constants of the GLSL twins, for the test that they are in it. */
export const SHAPE_CONSTANTS = {
	MAX_TOP_KM,
	SLAB_BASE_KM,
	SLAB_TOP_KM,
	MIN_DEPTH_KM,
	BASE_KM,
	BASE_RISE_KM,
	THIN_DEPTH_KM,
	LOW_TOP_KM,
	FLAT_DEPTH_KM,
	TOWER_DEPTH_KM,
	BASE_ROUND,
	FLAT_FADE,
	TOWER_FADE,
	FULL_OPACITY,
	WISP_FROM_KM,
	WISP_FULL_KM,
	WISP_THIN_FROM,
	WISP_THIN_FULL,
	WISP_STRETCH,
	RESOLVE_FULL,
	RESOLVE_FROM,
	STEP_GROWTH,
	STEP_NEAR_KM,
	TOP_RELIEF_KM,
	EDGE_TILE_KM,
	ELEMENT_FROM_KM,
	ELEMENT_BROKEN_FROM_KM,
	ELEMENT_FULL_KM,
	DENSE_FROM,
	DENSE_DAMP,
	DENSE_DEPTH_KM,
	LAYER_GAP_KM,
	MIN_LAYER_KM,
	UPPER_FADE_KM
};

/** The forms' constants, for the same test. */
export const FORM_CONSTANTS = {
	FORM_OPACITY,
	FORM_OCTAVE_0,
	FORM_OCTAVE_1,
	FORM_OCTAVE_2,
	FORM_EDGE,
	FORM_THICK_KM,
	FORM_FLAT_TOP,
	FORM_EROSION,
	RELIEF_OCTAVES
};

/** A number as a GLSL float literal. */
export function glslFloat(x: number): string {
	const s = String(x);
	return /[.e]/.test(s) ? s : `${s}.0`;
}

export interface CloudColumn {
	baseKm: number;
	topKm: number;
}

function clamp01(x: number): number {
	return Math.min(Math.max(x, 0), 1);
}

export function smoothstep(e0: number, e1: number, x: number): number {
	const t = clamp01((x - e0) / (e1 - e0));
	return t * t * (3 - 2 * t);
}

/**
 * Column over the ground at a place of opacity `coverage`, for a layer without
 * heights. The top rises with opacity to `MAX_TOP_KM`. The base is that of a
 * low cloud, a little higher under an opaque one.
 */
export function cloudColumn(coverage: number): CloudColumn {
	const c = clamp01(coverage);
	const baseKm = BASE_KM + BASE_RISE_KM * c;
	const topKm = Math.max(LOW_TOP_KM + (MAX_TOP_KM - LOW_TOP_KM) * c * c, baseKm + MIN_DEPTH_KM);
	return { baseKm, topKm };
}

/**
 * Base of a cloud whose top is `topKm` over the ground, at a place of opacity
 * `coverage`. No data gives the base yet: this is the guess. An opaque cloud
 * reaches down to a low base, as a tower or a thick layer does. A thin cloud
 * is a sheet under its top.
 */
export function cloudBase(topKm: number, coverage: number): number {
	const c = clamp01(coverage);
	const low = BASE_KM + BASE_RISE_KM * c;
	const top = Math.max(topKm, low + MIN_DEPTH_KM);
	const base = top - THIN_DEPTH_KM + (low - top + THIN_DEPTH_KM) * c * c;
	return Math.min(Math.max(base, low), top - MIN_DEPTH_KM);
}

/** Column over the ground of a cloud whose top is `topKm` over it, at a place of opacity `coverage`. */
export function cloudColumnAt(coverage: number, topKm: number): CloudColumn {
	const baseKm = cloudBase(topKm, coverage);
	return { baseKm, topKm: Math.max(topKm, baseKm + MIN_DEPTH_KM) };
}

/**
 * A column over ground `groundKm` above the datum, in heights above the datum.
 * Ground under the datum counts as the datum. A column that goes above the
 * slab moves down into it. It keeps its depth where the ground lets it, and
 * its base stays on or above the ground.
 */
export function groundedColumn(column: CloudColumn, groundKm: number): CloudColumn {
	const g = Math.max(groundKm, 0);
	const topKm = Math.min(column.topKm + g, SLAB_TOP_KM);
	const lowest = Math.min(g, SLAB_TOP_KM - MIN_DEPTH_KM);
	const baseKm = Math.max(
		Math.min(column.baseKm + g, topKm - (column.topKm - column.baseKm)),
		lowest
	);
	return { baseKm, topKm: Math.max(topKm, baseKm + MIN_DEPTH_KM) };
}

/**
 * Column above the datum of a cloud whose top is `topKm` above sea level (the
 * satellite's), at a place of opacity `coverage` over ground `groundKm`. A top
 * under the ground puts the cloud on it.
 */
export function satelliteColumn(coverage: number, topKm: number, groundKm: number): CloudColumn {
	const g = Math.max(groundKm, 0);
	return groundedColumn(cloudColumnAt(coverage, Math.max(topKm - g, 0)), g);
}

/** Type of a column from its depth: 0 a flat layer, 1 a tall convective tower. */
export function cloudType(depthKm: number): number {
	return smoothstep(FLAT_DEPTH_KM, TOWER_DEPTH_KM, depthKm);
}

/**
 * Share of the density at height fraction `h` of a column (0 base, 1 top).
 * The base is rounded off. A flat layer keeps its density near the top, a
 * tower thins out from mid height.
 */
export function cloudProfile(h: number, type: number): number {
	if (h <= 0 || h >= 1) return 0;
	const fadeFrom = FLAT_FADE + (TOWER_FADE - FLAT_FADE) * type;
	return smoothstep(0, BASE_ROUND, h) * (1 - smoothstep(fadeFrom, 1, h));
}

/** Mean of {@link cloudProfile} over a column. Exact: the base and the fade do not overlap. */
export function profileMean(type: number): number {
	const fadeFrom = FLAT_FADE + (TOWER_FADE - FLAT_FADE) * type;
	return 1 - BASE_ROUND / 2 - (1 - fadeFrom) / 2;
}

/** Integral of `smoothstep(0, 1, x)` from 0 to `x`. */
function rampIntegral(x: number): number {
	return x * x * x - (x * x * x * x) / 2;
}

/**
 * Share of a column's optical depth above height fraction `h` (0 base, 1
 * top), for a column of type `type`: the integral of {@link cloudProfile}
 * from `h` to the top, over its mean.
 */
export function profileAbove(h: number, type: number): number {
	if (h >= 1) return 0;
	if (h <= 0) return 1;
	const f = FLAT_FADE + (TOWER_FADE - FLAT_FADE) * type;
	let above = f - h + (1 - f) / 2;
	if (h >= f) above = 1 - h - (1 - f) * (0.5 - rampIntegral((h - f) / (1 - f)));
	else if (h < BASE_ROUND)
		above += BASE_ROUND * (0.5 - rampIntegral(h / BASE_ROUND)) - BASE_ROUND + h;
	return above / profileMean(type);
}

/**
 * Shares of the forms of a column of opacity `coverage` between `baseKm` and
 * `topKm`: (deck, tower, wisp), summing to 1. The one place that tells forms
 * apart: a cloud type from data would plug in here.
 */
export function formKinds(coverage: number, topKm: number, baseKm: number): number[] {
	const wisp =
		smoothstep(WISP_FROM_KM, WISP_FULL_KM, baseKm) *
		(1 - smoothstep(WISP_THIN_FROM, WISP_THIN_FULL, coverage));
	const tower = (1 - wisp) * cloudType(topKm - baseKm);
	return [1 - wisp - tower, tower, wisp];
}

/**
 * Shares of the forms of a layer of the weather model: as {@link formKinds},
 * with the share of convective cloud of the model for the towers.
 */
export function modelKinds(
	coverage: number,
	topKm: number,
	baseKm: number,
	convective: number
): number[] {
	const wisp = formKinds(coverage, topKm, baseKm)[2];
	const tower = (1 - wisp) * clamp01(convective);
	return [1 - wisp - tower, tower, wisp];
}

/** How a column's cover breaks up into elements. See the `FORM_` constants. */
export interface CloudForm {
	opacity: number;
	octaves: number[];
	edge: number;
	/** The part of the column that the elements fill: (base, top). */
	slab: [number, number];
	flatTop: number;
	/** Share of the streaked field. */
	wisp: number;
	erosion: number;
}

/** The form of a column of opacity `coverage` between `baseKm` and `topKm`. */
export function cloudForm(coverage: number, topKm: number, baseKm: number): CloudForm {
	const k = formKinds(coverage, topKm, baseKm);
	const of = (v: readonly number[]) => k[0] * v[0] + k[1] * v[1] + k[2] * v[2];
	const thick =
		of(FORM_THICK_KM) + k[1] * (SLAB_TOP_KM - FORM_THICK_KM[1]) * clamp01(coverage) ** 2;
	return {
		opacity: of(FORM_OPACITY),
		octaves: [of(FORM_OCTAVE_0), of(FORM_OCTAVE_1), of(FORM_OCTAVE_2)],
		edge: of(FORM_EDGE),
		slab: [Math.max(baseKm, topKm - thick), topKm],
		flatTop: of(FORM_FLAT_TOP),
		wisp: k[2],
		erosion: of(FORM_EROSION)
	};
}

/**
 * Weight of an octave of the cover field whose tile is `tileKm`, where a
 * march sample stands for `footKm`: 0 where that is too wide to resolve it.
 */
export function octaveWeight(footKm: number, tileKm: number): number {
	return 1 - smoothstep(RESOLVE_FULL * tileKm, RESOLVE_FROM * tileKm, footKm);
}

/** How far the elements of a column of opacity `coverage`, `depthKm` deep, are
 *  drawn, from 0 (its mean) to 1, where a march sample spans `footKm`: smooth
 *  in the footprint's log. */
export function elementResolve(footKm: number, coverage: number, depthKm: number): number {
	const deck = Math.log2(ELEMENT_FROM_KM);
	const broken =
		(1 - denseShare(elementCover(coverage, FORM_OPACITY[0]))) *
		smoothstep(...CUMULUS_FROM_KM, depthKm) *
		(1 - smoothstep(...CUMULUS_TO_KM, depthKm));
	return (
		1 -
		smoothstep(
			Math.log2(ELEMENT_FULL_KM),
			deck + (Math.log2(ELEMENT_BROKEN_FROM_KM) - deck) * broken,
			Math.log2(Math.max(footKm, 1e-6))
		)
	);
}

/** How far a cover `cover` is dense: few gaps, so no rims, and its tops' relief shows. */
export function denseShare(cover: number): number {
	return smoothstep(DENSE_FROM, 1, cover);
}

/** A dense cover's elements over the mass under them (see {@link denseSplit}). */
export interface DenseSplit {
	/** Top of the mass, which is the base of the elements. */
	massTopKm: number;
	/** Opacity of the column that the elements make, and the opacity of one element. */
	coverage: number;
	formOpacity: number;
}

/**
 * The elements of a column from `baseKm` to `topKm` of opacity `coverage`,
 * whose elements are `formOpacity` opaque. Under a dense cover they fill the
 * top `DENSE_DEPTH_KM`, over a mass (see {@link massOptics}). Each part takes
 * its share of the depth of the column's optical depth, so the two together
 * let through what the column does. The elements keep the cover of the whole
 * column, each less opaque.
 */
export function denseSplit(
	coverage: number,
	formOpacity: number,
	baseKm: number,
	topKm: number
): DenseSplit {
	const depth = topKm - baseKm;
	const cover = elementCover(coverage, formOpacity);
	const massTopKm = Math.max(
		baseKm,
		topKm - (depth + (DENSE_DEPTH_KM - depth) * denseShare(cover))
	);
	const c = layerOpacity(coverage, (topKm - massTopKm) / Math.max(depth, 1e-6));
	return { massTopKm, coverage: c, formOpacity: (formOpacity * c) / Math.max(coverage, 1e-6) };
}

/**
 * Extinction per km, vertical optical depth and share of it above `h` of the
 * mass under a dense cover's elements, from `baseKm` to `massTopKm` in a
 * column up to `topKm` under a cover `coverage` (see {@link denseSplit}). The
 * mass holds the column's share of its depth under the elements, spread by
 * the column's profile, so a tower thins out upwards as without elements. The
 * light finds the elements' share above it, as in a flat layer.
 */
export function massOptics(
	coverage: number,
	baseKm: number,
	topKm: number,
	massTopKm: number,
	h: number
): [number, number, number] {
	const tau = -Math.log(1 - FULL_OPACITY * clamp01(coverage));
	const depth = topKm - baseKm;
	const type = cloudType(depth);
	const elements = (topKm - massTopKm) / depth;
	const fromTop = profileAbove((massTopKm - baseKm) / depth, type);
	const k = (1 - elements) / Math.max(1 - fromTop, 1e-6);
	const x = (h - baseKm) / depth;
	return [
		(k * tau * cloudProfile(x, type)) / (profileMean(type) * depth),
		tau,
		elements + k * (profileAbove(x, type) - fromTop)
	];
}

/** Weight of the cover field's middle and fine octaves under a cover `cover`. */
export function denseOctaves(cover: number): number {
	return 1 - DENSE_DAMP * denseShare(cover);
}

/**
 * Normal score of the sum of a field's octaves, from each octave's own score:
 * the two coarse tiles, then the two finer, weighted by `weights` (coarse,
 * middle, fine). Independent normal scores give a normal score.
 */
export function octaveScore(scores: readonly number[], weights: readonly number[]): number {
	const sum =
		weights[0] * Math.SQRT1_2 * (scores[0] + scores[1]) +
		weights[1] * scores[2] +
		weights[2] * scores[3];
	return sum / Math.max(Math.hypot(weights[0], weights[1], weights[2]), 1e-6);
}

/**
 * Fixed axes of the body's frame. The streaked field along an axis is the
 * plain field drawn out `WISP_STRETCH` times along it. A streak in any
 * direction mixes the fields of the two axes nearest to it.
 */
const H = Math.SQRT1_2;
export const STREAK_AXES: readonly (readonly number[])[] = [
	[1, 0, 0],
	[0, 1, 0],
	[0, 0, 1],
	[H, H, 0],
	[H, -H, 0],
	[H, 0, H],
	[H, 0, -H],
	[0, H, H],
	[0, H, -H]
];

/** Place of the field streaked along unit `axis`, for a place `q` of the plain one. */
export function streakPlace(q: readonly number[], axis: readonly number[]): number[] {
	const along = (1 - 1 / WISP_STRETCH) * (q[0] * axis[0] + q[1] * axis[1] + q[2] * axis[2]);
	return q.map((v, i) => v - along * axis[i]);
}

/**
 * The two axes of {@link STREAK_AXES} nearest to the unit direction `along`,
 * and their weights: each axis's squared cosine to it, less the third
 * largest. An axis thus has no weight where it trades places with the third,
 * and the mix changes smoothly with the direction.
 */
export function streakPair(along: readonly number[]): { axes: number[]; weights: number[] } {
	const w = STREAK_AXES.map((a) => (a[0] * along[0] + a[1] * along[1] + a[2] * along[2]) ** 2);
	const order = w.map((_, i) => i).sort((a, b) => w[b] - w[a]);
	return {
		axes: order.slice(0, 2),
		weights: [w[order[0]] - w[order[2]], w[order[1]] - w[order[2]]]
	};
}

/** East at a place `p` of the body's frame, whose pole is +y and whose prime meridian is +x. */
export function localEast(p: readonly number[]): number[] {
	const n = Math.hypot(p[0], p[2]);
	return n > 1e-9 ? [p[2] / n, 0, -p[0] / n] : [0, 0, -1];
}

/**
 * The cover field, uniform on 0 to 1, from the normal scores of the plain
 * and the streaked fields, with a share `wisp` of the second. Both fields are
 * fixed in the body, so the mix is smooth where the share changes.
 */
export function coverField(plain: number, streak: number, wisp: number): number {
	const a = 1 - wisp;
	return normalCdf((a * plain + wisp * streak) / Math.hypot(a, wisp));
}

/** The standard normal distribution function, to 2e-4. */
export function normalCdf(z: number): number {
	return 0.5 + 0.5 * Math.tanh(0.7978845608 * (z + 0.044715 * z * z * z));
}

/**
 * Share of an element at a place whose cover field is `field`, under a cover
 * `cover`, with a rim `edge` wide. Over a field uniform on 0 to 1 its mean is
 * `cover`: the rim is symmetric about the threshold and kept inside 0 to 1.
 */
export function coverMask(field: number, cover: number, edge: number): number {
	const f = clamp01(cover);
	const rim = edge * Math.min(f, 1 - f);
	const t = 1 - f;
	if (rim <= 1e-6) return field >= t ? 1 : 0;
	return smoothstep(t - rim, t + rim, field);
}

/** Share of a texel of opacity `coverage` that elements `formOpacity` opaque cover. */
export function elementCover(coverage: number, formOpacity: number): number {
	const mean = FULL_OPACITY * clamp01(coverage);
	return mean / Math.max(formOpacity, mean, 1e-6);
}

/**
 * Shift of the cover field by an erosion `erosion` of zero mean, under a
 * cover `cover`: it keeps the share over the threshold while the shift stays
 * inside 0 to 1, as the rim does.
 */
export function erodedField(field: number, cover: number, erosion: number): number {
	const f = clamp01(cover);
	return clamp01(field + 2 * Math.min(f, 1 - f) * erosion);
}

/**
 * Vertical opacity at a place of a texel of opacity `coverage`, where the
 * elements are `formOpacity` opaque and the cover field is `field`. `resolve`
 * 0 gives the texel's own opacity everywhere, 1 its elements and gaps. The
 * mean over a uniform field is the texel's opacity for any `resolve`.
 */
export function elementOpacity(
	coverage: number,
	formOpacity: number,
	field: number,
	edge: number,
	resolve: number
): number {
	const mean = FULL_OPACITY * clamp01(coverage);
	const cover = elementCover(coverage, formOpacity);
	return mean + (Math.max(formOpacity, mean) * coverMask(field, cover, edge) - mean) * resolve;
}

/**
 * Share of the column's depth that an element reaches at a place of relief
 * field `field`: a dome from its rim, which keeps `flatTop` of it, to its
 * core. Under a dense cover, where there are no rims, the field is the top's
 * relief as it is. `coverage`, `formOpacity`, `resolve` as for
 * {@link elementOpacity}.
 */
export function elementTopShare(
	coverage: number,
	formOpacity: number,
	field: number,
	flatTop: number,
	resolve: number
): number {
	const cover = elementCover(coverage, formOpacity);
	const e = clamp01((field - (1 - cover)) / Math.max(cover, 1e-3));
	const round = Math.sqrt(e * (2 - e));
	const shape = round + (e - round) * denseShare(cover);
	return 1 + (flatTop + (1 - flatTop) * shape - 1) * resolve;
}

/** Edge of the elements' rims (see {@link coverMask}) where a sample spans
 *  `footKm`, for a form whose own is `edge`. */
export function footEdge(edge: number, footKm: number): number {
	return 1 + (edge - 1) * octaveWeight(footKm, EDGE_TILE_KM);
}

/**
 * Depth of an element whose top share is `share` (see {@link elementTopShare})
 * in a column `depthKm` deep: the dome is at most `TOP_RELIEF_KM` deep, so a
 * deep tower is a mass under turrets.
 */
export function elementDepth(depthKm: number, share: number): number {
	return depthKm - (1 - share) * Math.min(depthKm, TOP_RELIEF_KM);
}

/**
 * Extinction per km at height share `h` of a column `depthKm` deep, of type
 * `type`, whose vertical opacity is `opacity`.
 */
export function elementExtinction(
	opacity: number,
	h: number,
	type: number,
	depthKm: number
): number {
	const tau = -Math.log(1 - Math.min(Math.max(opacity, 0), FULL_OPACITY));
	return (tau * cloudProfile(h, type)) / (profileMean(type) * depthKm);
}

/** What the light of a sample needs of its element. */
export interface ColumnOptics {
	/** Extinction per km. */
	sigma: number;
	/** Vertical optical depth of the element. */
	tau: number;
	/** Share of it above the sample. */
	above: number;
}

/**
 * Optics at height `h` of an element of a column of opacity `coverage`, of
 * form `form`, where the cover field is `field`, the relief field `relief`,
 * and the elements resolve by `resolve`. Its vertical opacity is that of
 * {@link elementOpacity}: the relief only moves the element's top.
 */
export function columnOptics(
	coverage: number,
	form: CloudForm,
	field: number,
	relief: number,
	resolve: number,
	h: number
): ColumnOptics {
	const [base, top] = form.slab;
	const depth = top - base;
	const opacity = elementOpacity(coverage, form.opacity, field, form.edge, resolve);
	const share = elementTopShare(coverage, form.opacity, relief, form.flatTop, resolve);
	const local = elementDepth(depth, share);
	const x = (h - base) / local;
	const type = cloudType(depth);
	return {
		sigma: elementExtinction(opacity, x, type, local),
		tau: -Math.log(1 - Math.min(Math.max(opacity, 0), FULL_OPACITY)),
		above: profileAbove(x, type)
	};
}

/** Heights of the weather model's layers above sea level. */
export interface ModelHeights {
	baseKm: number;
	lowerTopKm: number;
	upperBaseKm: number;
	ceilingKm: number;
}

/**
 * Column from the model's heights and the satellite's top `topKm`, all above
 * sea level, over ground `groundKm`. The top is the satellite's, at least four
 * steps of the model's heights (`stepKm`) over the base, at most the model's
 * ceiling. The base stays on the ground, both in the slab.
 */
export function modelColumn(
	m: ModelHeights,
	topKm: number,
	groundKm: number,
	stepKm: number
): CloudColumn {
	const baseKm = Math.min(Math.max(m.baseKm, groundKm, 0), SLAB_TOP_KM - MIN_LAYER_KM);
	const top = Math.max(topKm, baseKm + 4 * stepKm);
	return {
		baseKm,
		topKm: Math.max(Math.min(top, m.ceilingKm, SLAB_TOP_KM), baseKm + MIN_LAYER_KM)
	};
}

/** A layer of a column, and its share of the column's optical depth. */
export interface CloudLayer {
	baseKm: number;
	topKm: number;
	share: number;
	/** For the upper layer, how far the two layers are apart (see {@link cloudLayer}); 0 for the lower or the one layer. */
	upper: number;
}

/**
 * The layer of `column` at height `h`, null in the clear air between two.
 * The lower layer reaches to the model's lower top, the upper from its upper
 * base to the column's top. The upper layer takes its share of the optical
 * depth, `1 - lowerShare`, as the top rises over its base, so it fades in
 * where the satellite sees it. The model's gaps are 0 or at least
 * `LAYER_GAP_KM`; a filtered gap between is the edge of a region of two
 * layers. There the gap opens down from the column's top, so the upper layer
 * grows from nothing and its own field shows no step.
 */
export function cloudLayer(
	h: number,
	column: CloudColumn,
	lowerTopKm: number,
	upperBaseKm: number,
	lowerShare: number
): CloudLayer | null {
	const { baseKm, topKm } = column;
	const apart = smoothstep(0, LAYER_GAP_KM, upperBaseKm - lowerTopKm);
	if (apart <= 0) return { baseKm, topKm, share: 1, upper: 0 };
	const upBase = topKm * (1 - apart) + upperBaseKm * apart;
	const lowTop = Math.min(
		Math.max(topKm * (1 - apart) + lowerTopKm * apart, baseKm + MIN_LAYER_KM),
		upBase
	);
	const fade = smoothstep(upBase, upBase + UPPER_FADE_KM, topKm);
	const byHeight = clamp01((lowTop - baseKm) / Math.max(topKm - baseKm, 1e-6));
	const lower = byHeight + (clamp01(lowerShare) - byHeight) * apart;
	const share = 1 + (lower - 1) * fade;
	if (h < lowTop) return { baseKm, topKm: Math.min(lowTop, topKm), share, upper: 0 };
	if (h > upBase && fade > 0) return { baseKm: upBase, topKm, share: 1 - share, upper: apart };
	return null;
}

/** Optical depth per km of the model's low, mid and high cloud: water cloud is
 *  denser than ice. The limits of these layers, 800 and 400 hPa, are about
 *  2 and 7 km high; the share of each changes over a km about them. */
const BAND_DEPTH_PER_KM = [15, 5, 0.5];
const BAND_LIMITS_KM = [2, 7];
const BAND_BLEND_KM = 1;

/** Cover and optical depth per km of the model's cloud at height `h`, from its covers (low, mid, high). */
function bandAt(h: number, covers: readonly number[]): [number, number] {
	const a = smoothstep(
		BAND_LIMITS_KM[0] - BAND_BLEND_KM / 2,
		BAND_LIMITS_KM[0] + BAND_BLEND_KM / 2,
		h
	);
	const b = smoothstep(
		BAND_LIMITS_KM[1] - BAND_BLEND_KM / 2,
		BAND_LIMITS_KM[1] + BAND_BLEND_KM / 2,
		h
	);
	const mix3 = (v: readonly number[]) => {
		const lowMid = v[0] + (v[1] - v[0]) * a;
		return lowMid + (v[2] - lowMid) * b;
	};
	return [mix3(covers), mix3(BAND_DEPTH_PER_KM)];
}

/**
 * Share of a column's optical depth in the lower of two layers of the model,
 * from its heights and covers (low, mid, high): each layer by its cover,
 * depth and the density of its band. {@link cloudLayer} does not read it
 * where there is one layer.
 */
export function lowerShare(m: ModelHeights, covers: readonly number[]): number {
	const layer = (base: number, top: number) => {
		const [cover, density] = bandAt((base + top) / 2, covers);
		return cover * density * Math.max(top - base, MIN_LAYER_KM);
	};
	const lower = layer(m.baseKm, m.lowerTopKm);
	const upper = layer(m.upperBaseKm, m.ceilingKm);
	return lower + upper > 1e-6 ? lower / (lower + upper) : 0.5;
}

/** Opacity of a layer that holds `share` of the optical depth of a column of opacity `coverage`. */
export function layerOpacity(coverage: number, share: number): number {
	return (1 - (1 - FULL_OPACITY * clamp01(coverage)) ** clamp01(share)) / FULL_OPACITY;
}

/**
 * Step (km) of the march at `km` from the camera, where the ray's whole way
 * through the slab in `steps` even steps takes `evenKm` each: it grows with the
 * distance, up to the even one. It must not depend on where the ray meets cloud or
 * terrain: neighbours that differ there would sample the same cloud unlike, and
 * draw a line that moves with the camera. A march takes up to
 * `STEP_LIMIT * steps` of them.
 */
export function marchStep(km: number, evenKm: number, steps: number): number {
	return Math.min((STEP_GROWTH / steps) * (km + STEP_NEAR_KM), evenKm);
}

/**
 * Where a ray from `o` along unit `d` meets the sphere of radius `altKm` above
 * `radiusKm`, both roots ascending, or null. `o` is from the body's centre;
 * `camAltKm` is its height over `radiusKm`, found apart so that the product
 * that cancels near the sphere keeps its digits.
 */
export function sphereHits(
	o: readonly number[],
	d: readonly number[],
	camAltKm: number,
	radiusKm: number,
	altKm: number
): [number, number] | null {
	const r = radiusKm + altKm;
	const b = o[0] * d[0] + o[1] * d[1] + o[2] * d[2];
	const px = o[0] - b * d[0];
	const py = o[1] - b * d[1];
	const pz = o[2] - b * d[2];
	const p = Math.hypot(px, py, pz);
	const disc = (r - p) * (r + p);
	if (disc < 0) return null;
	const c = (camAltKm - altKm) * (2 * radiusKm + camAltKm + altKm);
	const q = -b - Math.sign(b || 1) * Math.sqrt(disc);
	const t1 = q;
	const t2 = q !== 0 ? c / q : 0;
	return t1 < t2 ? [t1, t2] : [t2, t1];
}

/**
 * The first span of the ray inside the slab between `baseKm` and `topKm`, cut
 * where it meets the ground, or null. `o`, `d`, `camAltKm`, `radiusKm` as for
 * {@link sphereHits}.
 */
export function slabSpan(
	o: readonly number[],
	d: readonly number[],
	camAltKm: number,
	radiusKm: number,
	baseKm: number,
	topKm: number
): [number, number] | null {
	const top = sphereHits(o, d, camAltKm, radiusKm, topKm);
	if (!top || top[1] <= 0) return null;
	let t0 = Math.max(top[0], 0);
	let t1 = top[1];
	const base = sphereHits(o, d, camAltKm, radiusKm, baseKm);
	if (base) {
		if (camAltKm >= baseKm) {
			if (base[0] > 0) t1 = Math.min(t1, base[0]);
		} else {
			t0 = Math.max(t0, base[1]);
		}
	}
	const ground = sphereHits(o, d, camAltKm, radiusKm, 0);
	if (ground && ground[0] > 0) t1 = Math.min(t1, ground[0]);
	return t1 > t0 ? [t0, t1] : null;
}

/**
 * CSS pixels that 10 km of height spans at the camera's horizon, for a camera
 * `altKm` over a body of `radiusKm`. `projScale` is pixels per radian.
 */
export function horizonReliefPx(altKm: number, radiusKm: number, projScale: number): number {
	const h = Math.max(altKm, 0);
	const horizonKm = Math.sqrt(h * (2 * radiusKm + h));
	return (10 * projScale) / Math.max(horizonKm, 1);
}

/** Relief (px, {@link horizonReliefPx}) at which the volume starts and is whole. */
export const VOLUME_FROM_PX = 1;
export const VOLUME_FULL_PX = 2.7;

/** Weight of the volume: 0 while a cloud's height is under a pixel or two. */
export function volumeShare(reliefPx: number): number {
	return smoothstep(VOLUME_FROM_PX, VOLUME_FULL_PX, reliefPx);
}

/** Camera altitudes (km) over which the composite's depth rises from the cloud
 *  to the top of the slab. In orbit the march does not know the terrain, whose
 *  coarse mesh pokes through low cloud at another place for each level of
 *  detail. Lower, a ridge has to hide the cloud behind it. */
const LIFT_FROM_KM = 30;
const LIFT_FULL_KM = 250;

/** Share of the way to the top of the slab at which the clouds are depth-tested. */
export function depthLift(altKm: number): number {
	return smoothstep(LIFT_FROM_KM, LIFT_FULL_KM, altKm);
}

/** Camera altitudes (km) over which the march's target grows finer by its
 *  plan's reach, and the steps it takes there. Lower, rays cross the slab at a
 *  slant and run long through cloud, so a pass costs about twice as much. */
export const REACH_FROM_KM = SLAB_TOP_KM;
export const REACH_FULL_KM = 45;
const REACH_STEPS = 8;

/**
 * How many times finer than its plan's divisor the march's target is, for a
 * camera `altKm` high and a plan reach `reach`. The elements resolve by a
 * march texel's span, so they start this much farther out.
 * In steps, so a zoom remakes the target only a few times.
 */
export function marchReach(reach: number, altKm: number): number {
	const t = smoothstep(REACH_FROM_KM, REACH_FULL_KM, altKm);
	return 1 + ((reach - 1) * Math.round(t * REACH_STEPS)) / REACH_STEPS;
}

/**
 * The cloud layer's pixel at volume share `share`, from the flat shell's and
 * the volume's, each premultiplied (r, g, b, opacity). Colour and opacity both
 * mix linearly, so the ground shows through as the mix of the two layers lets
 * it, and share 0 is the flat shell alone.
 */
export function crossFade(
	flat: readonly number[],
	volume: readonly number[],
	share: number
): number[] {
	const s = clamp01(share);
	return flat.map((f, i) => f + (volume[i] - f) * s);
}

/**
 * Angle about the point under the camera that holds every point of the slab
 * the camera can see: its horizon, then the slab top's past it. With a margin.
 */
export function weatherHalfAngle(altKm: number, radiusKm: number): number {
	const h = Math.max(altKm, 0);
	const view = Math.acos(radiusKm / (radiusKm + h));
	const top = Math.acos(radiusKm / (radiusKm + SLAB_TOP_KM));
	return Math.min((view + top) * 1.05 + 0.01, 1.2);
}

/**
 * The ground shadow's map holds the weather map's plane warped about its
 * centre: a place at radius `g` (0 to 1 of the half-width) is at radius
 * `s = g (1 + a) / (g + a)`, so texels near the camera are `1 + 1 / a` times
 * finer than an even spread.
 */
export function shadowWarp(g: number, a: number): number {
	return (g * (1 + a)) / (g + a);
}

/** The radius on the plane at radius `s` of the map: the inverse of {@link shadowWarp}. */
export function shadowUnwarp(s: number, a: number): number {
	return (s * a) / (1 + a - s);
}

/** Width on the plane of a texel at radius `s` of the map, over an even texel's: dg/ds. */
export function shadowTexelShare(s: number, a: number): number {
	return (a * (1 + a)) / (1 + a - s) ** 2;
}

/** GLSL of `shadowWarp`, `shadowUnwarp` and `shadowTexelShare`. */
export const SHADOW_WARP_GLSL = /* glsl */ `
float shadowWarp( float g, float a ) {
	return g * ( 1.0 + a ) / ( g + a );
}

float shadowUnwarp( float s, float a ) {
	return s * a / ( 1.0 + a - s );
}

float shadowTexelShare( float s, float a ) {
	return a * ( 1.0 + a ) / ( ( 1.0 + a - s ) * ( 1.0 + a - s ) );
}
`;

/** GLSL of the functions above, from `cloudColumn` to `marchStep`, by the same
 *  names. Columns are `vec2( base, top )`, form shares `vec3`. `cloudForm` is
 *  `formSlab`, `formLook` and `formOctaves`. */
export const CLOUD_SHAPE_GLSL = /* glsl */ `
#define CLOUD_SLAB_BASE_KM ${glslFloat(SLAB_BASE_KM)}
#define CLOUD_SLAB_TOP_KM ${glslFloat(SLAB_TOP_KM)}

vec2 cloudColumn( float c ) {
	c = clamp( c, 0.0, 1.0 );
	float base = ${glslFloat(BASE_KM)} + ${glslFloat(BASE_RISE_KM)} * c;
	float top = ${glslFloat(LOW_TOP_KM)} + ( ${glslFloat(MAX_TOP_KM)} - ${glslFloat(LOW_TOP_KM)} ) * c * c;
	return vec2( base, max( top, base + ${glslFloat(MIN_DEPTH_KM)} ) );
}

float cloudBase( float top, float c ) {
	c = clamp( c, 0.0, 1.0 );
	float low = ${glslFloat(BASE_KM)} + ${glslFloat(BASE_RISE_KM)} * c;
	top = max( top, low + ${glslFloat(MIN_DEPTH_KM)} );
	float base = top - ${glslFloat(THIN_DEPTH_KM)} + ( low - top + ${glslFloat(THIN_DEPTH_KM)} ) * c * c;
	return min( max( base, low ), top - ${glslFloat(MIN_DEPTH_KM)} );
}

vec2 cloudColumnAt( float c, float top ) {
	float base = cloudBase( top, c );
	return vec2( base, max( top, base + ${glslFloat(MIN_DEPTH_KM)} ) );
}

vec2 groundedColumn( vec2 column, float groundKm ) {
	float g = max( groundKm, 0.0 );
	float top = min( column.y + g, CLOUD_SLAB_TOP_KM );
	float lowest = min( g, CLOUD_SLAB_TOP_KM - ${glslFloat(MIN_DEPTH_KM)} );
	float base = max( min( column.x + g, top - ( column.y - column.x ) ), lowest );
	return vec2( base, max( top, base + ${glslFloat(MIN_DEPTH_KM)} ) );
}

vec2 satelliteColumn( float c, float topKm, float groundKm ) {
	float g = max( groundKm, 0.0 );
	return groundedColumn( cloudColumnAt( c, max( topKm - g, 0.0 ) ), g );
}

float cloudType( float depthKm ) {
	return smoothstep( ${glslFloat(FLAT_DEPTH_KM)}, ${glslFloat(TOWER_DEPTH_KM)}, depthKm );
}

float cloudProfile( float h, float type ) {
	if ( h <= 0.0 || h >= 1.0 ) return 0.0;
	float fadeFrom = ${glslFloat(FLAT_FADE)} + ( ${glslFloat(TOWER_FADE)} - ${glslFloat(FLAT_FADE)} ) * type;
	return smoothstep( 0.0, ${glslFloat(BASE_ROUND)}, h ) * ( 1.0 - smoothstep( fadeFrom, 1.0, h ) );
}

float profileMean( float type ) {
	float fadeFrom = ${glslFloat(FLAT_FADE)} + ( ${glslFloat(TOWER_FADE)} - ${glslFloat(FLAT_FADE)} ) * type;
	return 1.0 - ${glslFloat(BASE_ROUND)} / 2.0 - ( 1.0 - fadeFrom ) / 2.0;
}

float rampIntegral( float x ) {
	return x * x * x - x * x * x * x / 2.0;
}

float profileAbove( float h, float type ) {
	if ( h >= 1.0 ) return 0.0;
	if ( h <= 0.0 ) return 1.0;
	float f = ${glslFloat(FLAT_FADE)} + ( ${glslFloat(TOWER_FADE)} - ${glslFloat(FLAT_FADE)} ) * type;
	float above = f - h + ( 1.0 - f ) / 2.0;
	if ( h >= f ) above = 1.0 - h - ( 1.0 - f ) * ( 0.5 - rampIntegral( ( h - f ) / ( 1.0 - f ) ) );
	else if ( h < ${glslFloat(BASE_ROUND)} ) above += ${glslFloat(BASE_ROUND)} * ( 0.5 - rampIntegral( h / ${glslFloat(BASE_ROUND)} ) ) - ${glslFloat(BASE_ROUND)} + h;
	return above / profileMean( type );
}

#define FORM_OPACITY ${glslVec3(FORM_OPACITY)}
#define FORM_OCTAVE_0 ${glslVec3(FORM_OCTAVE_0)}
#define FORM_OCTAVE_1 ${glslVec3(FORM_OCTAVE_1)}
#define FORM_OCTAVE_2 ${glslVec3(FORM_OCTAVE_2)}
#define FORM_EDGE ${glslVec3(FORM_EDGE)}
#define FORM_THICK_KM ${glslVec3(FORM_THICK_KM)}
#define FORM_FLAT_TOP ${glslVec3(FORM_FLAT_TOP)}
#define FORM_EROSION ${glslVec3(FORM_EROSION)}

vec3 formKinds( float c, float top, float base ) {
	float wisp = smoothstep( ${glslFloat(WISP_FROM_KM)}, ${glslFloat(WISP_FULL_KM)}, base ) * ( 1.0 - smoothstep( ${glslFloat(WISP_THIN_FROM)}, ${glslFloat(WISP_THIN_FULL)}, c ) );
	float tower = ( 1.0 - wisp ) * cloudType( top - base );
	return vec3( 1.0 - wisp - tower, tower, wisp );
}

vec3 modelKinds( float c, float top, float base, float convective ) {
	float wisp = formKinds( c, top, base ).z;
	float tower = ( 1.0 - wisp ) * clamp( convective, 0.0, 1.0 );
	return vec3( 1.0 - wisp - tower, tower, wisp );
}

// (base, top) of the part of the column that the elements fill.
vec2 formSlab( float c, vec2 column, vec3 kinds ) {
	float thick = dot( kinds, FORM_THICK_KM ) + kinds.y * ( CLOUD_SLAB_TOP_KM - FORM_THICK_KM.y ) * clamp( c, 0.0, 1.0 ) * clamp( c, 0.0, 1.0 );
	return vec2( max( column.x, column.y - thick ), column.y );
}

// (opacity, edge, flat top, erosion) of the form.
vec4 formLook( vec3 kinds ) {
	return vec4( dot( kinds, FORM_OPACITY ), dot( kinds, FORM_EDGE ), dot( kinds, FORM_FLAT_TOP ), dot( kinds, FORM_EROSION ) );
}

vec3 formOctaves( vec3 kinds ) {
	return vec3( dot( kinds, FORM_OCTAVE_0 ), dot( kinds, FORM_OCTAVE_1 ), dot( kinds, FORM_OCTAVE_2 ) );
}

float octaveWeight( float footKm, float tileKm ) {
	return 1.0 - smoothstep( ${glslFloat(RESOLVE_FULL)} * tileKm, ${glslFloat(RESOLVE_FROM)} * tileKm, footKm );
}

float denseShare( float cover ) {
	return smoothstep( ${glslFloat(DENSE_FROM)}, 1.0, cover );
}

// slab: (base, top).
// See massOptics.
vec3 massOptics( float c, vec2 slab, float massTop, float h ) {
	float tau = - log( 1.0 - ${glslFloat(FULL_OPACITY)} * clamp( c, 0.0, 1.0 ) );
	float depth = slab.y - slab.x;
	float type = cloudType( depth );
	float elements = ( slab.y - massTop ) / depth;
	float fromTop = profileAbove( ( massTop - slab.x ) / depth, type );
	float k = ( 1.0 - elements ) / max( 1.0 - fromTop, 1e-6 );
	float x = ( h - slab.x ) / depth;
	return vec3( k * tau * cloudProfile( x, type ) / ( profileMean( type ) * depth ), tau, elements + k * ( profileAbove( x, type ) - fromTop ) );
}

float layerOpacity( float c, float share ) {
	return ( 1.0 - pow( 1.0 - ${glslFloat(FULL_OPACITY)} * clamp( c, 0.0, 1.0 ), clamp( share, 0.0, 1.0 ) ) ) / ${glslFloat(FULL_OPACITY)};
}

float elementCover( float c, float formOpacity ) {
	float mean = ${glslFloat(FULL_OPACITY)} * clamp( c, 0.0, 1.0 );
	return mean / max( max( formOpacity, mean ), 1e-6 );
}

// slab: (base, top). (mass top, the elements' opacity, their form's opacity): see denseSplit.
vec3 denseSplit( float c, float formOpacity, vec2 slab ) {
	float depth = slab.y - slab.x;
	float massTop = max( slab.x, slab.y - ( depth + ( ${glslFloat(DENSE_DEPTH_KM)} - depth ) * denseShare( elementCover( c, formOpacity ) ) ) );
	float layer = layerOpacity( c, ( slab.y - massTop ) / max( depth, 1e-6 ) );
	return vec3( massTop, layer, formOpacity * layer / max( c, 1e-6 ) );
}

float denseOctaves( float cover ) {
	return 1.0 - ${glslFloat(DENSE_DAMP)} * denseShare( cover );
}

#define RELIEF_OCTAVES ${glslVec3(RELIEF_OCTAVES)}

float octaveScore( vec4 scores, vec3 weights ) {
	float sum = weights.x * ${glslFloat(Math.SQRT1_2)} * ( scores.x + scores.y ) + weights.y * scores.z + weights.z * scores.w;
	return sum / max( length( weights ), 1e-6 );
}

float normalCdf( float z ) {
	return 0.5 + 0.5 * tanh( 0.7978845608 * ( z + 0.044715 * z * z * z ) );
}

float coverField( float plain, float streak, float wisp ) {
	float a = 1.0 - wisp;
	return normalCdf( ( a * plain + wisp * streak ) / sqrt( a * a + wisp * wisp ) );
}

float coverMask( float field, float cover, float edge ) {
	float f = clamp( cover, 0.0, 1.0 );
	float rim = edge * min( f, 1.0 - f );
	float t = 1.0 - f;
	if ( rim <= 1e-6 ) return field >= t ? 1.0 : 0.0;
	return smoothstep( t - rim, t + rim, field );
}

float erodedField( float field, float cover, float erosion ) {
	float f = clamp( cover, 0.0, 1.0 );
	return clamp( field + 2.0 * min( f, 1.0 - f ) * erosion, 0.0, 1.0 );
}

float elementOpacity( float c, float formOpacity, float field, float edge, float resolve ) {
	float mean = ${glslFloat(FULL_OPACITY)} * clamp( c, 0.0, 1.0 );
	float cover = elementCover( c, formOpacity );
	return mean + ( max( formOpacity, mean ) * coverMask( field, cover, edge ) - mean ) * resolve;
}

float elementTopShare( float c, float formOpacity, float field, float flatTop, float resolve ) {
	float cover = elementCover( c, formOpacity );
	float e = clamp( ( field - ( 1.0 - cover ) ) / max( cover, 1e-3 ), 0.0, 1.0 );
	float round = sqrt( e * ( 2.0 - e ) );
	float shape = round + ( e - round ) * denseShare( cover );
	return 1.0 + ( flatTop + ( 1.0 - flatTop ) * shape - 1.0 ) * resolve;
}

float footEdge( float edge, float footKm ) {
	return 1.0 + ( edge - 1.0 ) * octaveWeight( footKm, ${glslFloat(EDGE_TILE_KM)} );
}

float elementDepth( float depthKm, float share ) {
	return depthKm - ( 1.0 - share ) * min( depthKm, ${glslFloat(TOP_RELIEF_KM)} );
}

float elementExtinction( float opacity, float h, float type, float depthKm ) {
	float tau = - log( 1.0 - min( max( opacity, 0.0 ), ${glslFloat(FULL_OPACITY)} ) );
	return tau * cloudProfile( h, type ) / ( profileMean( type ) * depthKm );
}

float elementResolve( float footKm, float c, float depth ) {
	float broken = ( 1.0 - denseShare( elementCover( c, ${glslFloat(FORM_OPACITY[0])} ) ) ) * smoothstep( ${CUMULUS_FROM_KM.map(glslFloat).join(', ')}, depth )
		* ( 1.0 - smoothstep( ${CUMULUS_TO_KM.map(glslFloat).join(', ')}, depth ) );
	return 1.0 - smoothstep( log2( ${glslFloat(ELEMENT_FULL_KM)} ), mix( log2( ${glslFloat(ELEMENT_FROM_KM)} ), log2( ${glslFloat(ELEMENT_BROKEN_FROM_KM)} ), broken ), log2( max( footKm, 1e-6 ) ) );
}

// (extinction per km, vertical optical depth of the element, share of it above h).
vec3 columnOptics( float c, vec4 look, float field, float relief, float resolve, float h, vec2 slab ) {
	float depth = slab.y - slab.x;
	float opacity = elementOpacity( c, look.x, field, look.y, resolve );
	float local = elementDepth( depth, elementTopShare( c, look.x, relief, look.z, resolve ) );
	float x = ( h - slab.x ) / local;
	float type = cloudType( depth );
	float tau = - log( 1.0 - min( max( opacity, 0.0 ), ${glslFloat(FULL_OPACITY)} ) );
	return vec3( elementExtinction( opacity, x, type, local ), tau, profileAbove( x, type ) );
}

// m: (base, lower top, upper base, ceiling). See modelColumn.
vec2 modelColumn( vec4 m, float top, float groundKm, float stepKm ) {
	float base = min( max( m.x, max( groundKm, 0.0 ) ), CLOUD_SLAB_TOP_KM - ${glslFloat(MIN_LAYER_KM)} );
	float t = max( top, base + 4.0 * stepKm );
	return vec2( base, max( min( min( t, m.w ), CLOUD_SLAB_TOP_KM ), base + ${glslFloat(MIN_LAYER_KM)} ) );
}

// (base, top, share, the upper layer's apart); share 0 in the gap. See cloudLayer.
vec4 cloudLayer( float h, vec2 column, float lowerTop, float upperBase, float lowerShare ) {
	float apart = smoothstep( 0.0, ${glslFloat(LAYER_GAP_KM)}, upperBase - lowerTop );
	if ( apart <= 0.0 ) return vec4( column, 1.0, 0.0 );
	float upBase = mix( column.y, upperBase, apart );
	float lowTop = min( max( mix( column.y, lowerTop, apart ), column.x + ${glslFloat(MIN_LAYER_KM)} ), upBase );
	float fade = smoothstep( upBase, upBase + ${glslFloat(UPPER_FADE_KM)}, column.y );
	float byHeight = clamp( ( lowTop - column.x ) / max( column.y - column.x, 1e-6 ), 0.0, 1.0 );
	float share = 1.0 + ( mix( byHeight, clamp( lowerShare, 0.0, 1.0 ), apart ) - 1.0 ) * fade;
	if ( h < lowTop ) return vec4( column.x, min( lowTop, column.y ), share, 0.0 );
	if ( h > upBase && fade > 0.0 ) return vec4( upBase, column.y, 1.0 - share, apart );
	return vec4( 0.0 );
}

// Cover and optical depth per km of the model's band at h.
vec2 bandAt( float h, vec3 covers ) {
	float a = smoothstep( ${glslFloat(BAND_LIMITS_KM[0] - BAND_BLEND_KM / 2)}, ${glslFloat(BAND_LIMITS_KM[0] + BAND_BLEND_KM / 2)}, h );
	float b = smoothstep( ${glslFloat(BAND_LIMITS_KM[1] - BAND_BLEND_KM / 2)}, ${glslFloat(BAND_LIMITS_KM[1] + BAND_BLEND_KM / 2)}, h );
	float cover = mix( mix( covers.x, covers.y, a ), covers.z, b );
	float density = mix( mix( ${glslFloat(BAND_DEPTH_PER_KM[0])}, ${glslFloat(BAND_DEPTH_PER_KM[1])}, a ), ${glslFloat(BAND_DEPTH_PER_KM[2])}, b );
	return vec2( cover, density );
}

float lowerShare( vec4 m, vec3 covers ) {
	vec2 l = bandAt( 0.5 * ( m.x + m.y ), covers );
	vec2 u = bandAt( 0.5 * ( m.z + m.w ), covers );
	float lower = l.x * l.y * max( m.y - m.x, ${glslFloat(MIN_LAYER_KM)} );
	float upper = u.x * u.y * max( m.w - m.z, ${glslFloat(MIN_LAYER_KM)} );
	return lower + upper > 1e-6 ? lower / ( lower + upper ) : 0.5;
}

float marchStep( float km, float evenKm, float steps ) {
	return min( ${glslFloat(STEP_GROWTH)} / steps * ( km + ${glslFloat(STEP_NEAR_KM)} ), evenKm );
}
`;

/** GLSL of `streakPlace`, `streakPair` and `localEast`, by the same names. */
export const STREAK_GLSL = /* glsl */ `
vec3 streakPlace( vec3 q, vec3 axis ) {
	return q - ( 1.0 - 1.0 / ${glslFloat(WISP_STRETCH)} ) * dot( q, axis ) * axis;
}

const vec3 STREAK_AXES[ 9 ] = vec3[ 9 ](
	${STREAK_AXES.map(glslVec3).join(',\n\t')}
);

// (first axis, second axis, their weights): see streakPair.
vec4 streakPair( vec3 along ) {
	vec3 w = vec3( - 1.0 );
	vec2 pick = vec2( 0.0 );
	for ( int k = 0; k < 9; k ++ ) {
		float c = dot( STREAK_AXES[ k ], along );
		c *= c;
		if ( c > w.x ) {
			w = vec3( c, w.xy );
			pick = vec2( float( k ), pick.x );
		} else if ( c > w.y ) {
			w = vec3( w.x, c, w.y );
			pick.y = float( k );
		} else if ( c > w.z ) w.z = c;
	}
	return vec4( pick, w.xy - w.z );
}

vec3 localEast( vec3 p ) {
	float n = length( p.xz );
	return n > 1e-9 ? vec3( p.z, 0.0, - p.x ) / n : vec3( 0.0, 0.0, - 1.0 );
}
`;

/** GLSL of `crossFade`. */
export const CROSS_FADE_GLSL = /* glsl */ `
vec4 crossFade( vec4 shell, vec4 volume, float share ) {
	return mix( shell, volume, clamp( share, 0.0, 1.0 ) );
}
`;

/** GLSL of `sphereHits` and `slabSpan`: the same names and arguments. */
export const SLAB_SPAN_GLSL = /* glsl */ `
// Both roots ascending; x > y when the ray misses.
vec2 sphereHits( vec3 o, vec3 d, float camAlt, float radius, float alt ) {
	float r = radius + alt;
	float b = dot( o, d );
	float p = length( o - b * d );
	float disc = ( r - p ) * ( r + p );
	if ( disc < 0.0 ) return vec2( 1.0, - 1.0 );
	float c = ( camAlt - alt ) * ( 2.0 * radius + camAlt + alt );
	float q = - b - ( b < 0.0 ? - 1.0 : 1.0 ) * sqrt( disc );
	float t2 = q != 0.0 ? c / q : 0.0;
	return vec2( min( q, t2 ), max( q, t2 ) );
}

// The first span in the slab, cut at the ground; x >= y when there is none.
vec2 slabSpan( vec3 o, vec3 d, float camAlt, float radius, float base, float top ) {
	vec2 hitTop = sphereHits( o, d, camAlt, radius, top );
	if ( hitTop.x > hitTop.y || hitTop.y <= 0.0 ) return vec2( 1.0, 0.0 );
	float t0 = max( hitTop.x, 0.0 );
	float t1 = hitTop.y;
	vec2 hitBase = sphereHits( o, d, camAlt, radius, base );
	if ( hitBase.x <= hitBase.y ) {
		if ( camAlt >= base ) {
			if ( hitBase.x > 0.0 ) t1 = min( t1, hitBase.x );
		} else {
			t0 = max( t0, hitBase.y );
		}
	}
	vec2 ground = sphereHits( o, d, camAlt, radius, 0.0 );
	if ( ground.x <= ground.y && ground.x > 0.0 ) t1 = min( t1, ground.x );
	return vec2( t0, t1 );
}
`;
