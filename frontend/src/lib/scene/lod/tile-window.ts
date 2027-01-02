/**
 * Where a body's tile windows sit: pure geometry of the tile grids
 * (docs/export-format/tiles.md), kept apart from the textures so it can be
 * tested.
 *
 * A body has three charts: the equirectangular map, and a polar stereographic
 * cap over each pole, where the map's columns close in to nothing. A window is
 * a block of tiles of one level of one chart, around the nearest ground in
 * view. Its texture is addressed like a torus: a tile always lands in the
 * slot its own column and row pick, so moving the window by one tile reloads
 * one line of slots and leaves the rest where they are.
 */

/** Tiles along each side of a window. */
export const WINDOW_TILES = 4;

export const MAP = 0;
export const NORTH = 1;
export const SOUTH = 2;
export type Chart = typeof MAP | typeof NORTH | typeof SOUTH;

/** Folder of each chart's tiles inside a pyramid. */
export const CHART_FOLDER = ['', 'north', 'south'] as const;

/** First level with a window. The whole-globe tier under the windows of a
 *  body with tiles is the low one, which holds the level below. */
export const FIRST_TILE_LEVEL = 1;

/** Coarsest level of a cap that fills a window: one window shows it all. */
const WHOLE_CAP_LEVEL = 3;

/** How far, in tiles, the camera may stray from a window's centre before the
 *  window follows. Below half a tile a hover on a tile edge would reload a
 *  line of tiles each way it drifts. */
const HOLD_TILES = 0.75;

const BASE_WIDTH_PX = 2048;

/** A cap's sides touch latitude 45°: the tangent of half that colatitude. */
export const CAP_EDGE = Math.SQRT2 - 1;

/**
 * Latitudes where the camera's chart changes, towards a pole and back. At 60°
 * a map window is half as wide on the ground as it is tall, and a cap window
 * of all but the two coarsest levels still fits inside its cap. The gap keeps
 * a camera near the line on one chart.
 */
const CAP_ENTER_DEG = 62;
const CAP_LEAVE_DEG = 58;

/** How far past the horizon a pole may be and still have its cap held from
 *  the map: closer than that, the ground past 70° shows, where the map's
 *  columns close in. */
const POLE_IN_VIEW_DEG = 20;

/** The same for the side of the camera's cap and the map past it: the ground
 *  there shows once the side is about at the horizon. */
const SIDE_IN_VIEW_DEG = 5;

/** More reach for a chart that already has a window, so that one does not
 *  come and go while the camera stays near the line. */
const OTHER_CHART_HOLD_DEG = 5;

/** Latitude of a cap's sides, at their midpoints. */
const CAP_SIDE_DEG = 45;

export interface WindowPlacement {
	chart: Chart;
	level: number;
	/** North-west tile of the window. On the map the column is taken modulo the level's. */
	tx0: number;
	ty0: number;
}

export function chartColumns(chart: Chart, level: number): number {
	return chart === MAP ? 2 << level : 1 << (level - 1);
}

export function chartRows(chart: Chart, level: number): number {
	return chart === MAP ? 1 << level : 1 << (level - 1);
}

/** Whether tile `(x, y)` is on its chart. A window of a coarse level is wider
 *  than the chart, and its slots past the edge stay blank. */
export function onChart(chart: Chart, level: number, x: number, y: number): boolean {
	return y < chartRows(chart, level) && (chart === MAP || x < chartColumns(chart, level));
}

/**
 * The level whose pixels match the screen's on ground `range` away.
 *
 * One screen pixel there spans `range / projScale` of ground, so the whole map
 * would need `2π·radius` over that in pixels. Not clamped below: a caller
 * compares it with what the whole-globe tiers already hold.
 */
export function neededLevel(
	radiusScene: number,
	range: number,
	projScale: number,
	maxLevel: number
): number {
	const widthPx = (2 * Math.PI * radiusScene * projScale) / Math.max(range, radiusScene * 1e-6);
	return Math.min(Math.ceil(Math.log2(widthPx / BASE_WIDTH_PX)), maxLevel);
}

/**
 * Where the body-fixed unit direction `(x, y, z)` falls on `chart`, as
 * fractions of its width and height from its north-west corner. `y` is north
 * and `+x` the prime meridian, as on the sphere mesh. A cap takes ground past
 * its sides too, at fractions outside 0..1.
 */
export function chartPoint(
	chart: Chart,
	x: number,
	y: number,
	z: number
): { x: number; y: number } {
	if (chart === MAP) {
		const east = Math.atan2(z, -x) / (2 * Math.PI);
		return { x: east < 0 ? east + 1 : east, y: Math.acos(Math.min(Math.max(y, -1), 1)) / Math.PI };
	}
	// Seen from above its pole, the prime meridian to the right.
	const side = chart === NORTH ? 1 : -1;
	const scale = 0.5 / (CAP_EDGE * (1 + side * y));
	return { x: 0.5 + x * scale, y: 0.5 + side * z * scale };
}

/** The sine of the latitude at `(x, y)` of `chart`, in the fractions of `chartPoint`. */
export function chartSinLatitude(chart: Chart, x: number, y: number): number {
	if (chart === MAP) return Math.cos(Math.PI * y);
	const t2 = (2 * CAP_EDGE) ** 2 * ((x - 0.5) ** 2 + (y - 0.5) ** 2);
	return ((chart === NORTH ? 1 : -1) * (1 - t2)) / (1 + t2);
}

/** Where `(x, y)` of `chart` is, in the fractions of `chartPoint`: its inverse. */
export function chartDirection(
	chart: Chart,
	x: number,
	y: number
): { x: number; y: number; z: number } {
	const up = chartSinLatitude(chart, x, y);
	if (chart === MAP) {
		const flat = Math.sin(Math.PI * y);
		const turn = 2 * Math.PI * x;
		return { x: -Math.cos(turn) * flat, y: up, z: Math.sin(turn) * flat };
	}
	const side = chart === NORTH ? 1 : -1;
	const scale = 2 * CAP_EDGE * (1 + side * up);
	return { x: (x - 0.5) * scale, y: up, z: side * (y - 0.5) * scale };
}

/**
 * The chart the camera's own windows are on, for a camera over the unit
 * direction `over`. Between the two latitudes a patch in reach decides, as its
 * tiles are on one chart only, and `previous` is kept where none does.
 */
export function cameraChart(
	over: { x: number; y: number; z: number },
	{ max_level, patches }: { max_level: number; patches?: readonly PatchRange[] },
	previous?: Chart
): Chart {
	const cap = over.y >= 0 ? NORTH : SOUTH;
	const latitude = (Math.asin(Math.min(Math.abs(over.y), 1)) * 180) / Math.PI;
	if (latitude > CAP_ENTER_DEG) return cap;
	if (latitude <= CAP_LEAVE_DEG) return MAP;
	const deepest = (chart: Chart) => {
		const point = chartPoint(chart, over.x, over.y, over.z);
		return deepestLevel(max_level, patches, chart, point.x, point.y);
	};
	const onMap = deepest(MAP);
	const onCap = deepest(cap);
	if (onMap !== onCap) return onMap > onCap ? MAP : cap;
	return previous === cap ? cap : MAP;
}

/**
 * The windows a camera wants, finest first: one per level from `level` down,
 * as many as `count` allows, on the camera's chart.
 *
 * The other chart gets windows too where its ground is near enough to the
 * horizon to show: from the map, the cap of each pole in view, which the map
 * draws as a pinch; from a cap, the map past the cap's sides. They are at the
 * camera's level, as coarse as a cap that one window shows whole, nearest
 * first. `horizon` is the cosine of the angle from the point under the camera
 * to the horizon, and `held` the charts the chain has windows on now. Those
 * windows come before the coarse levels of the camera's chart, which the
 * whole-globe map stands in for, and leave it one place at least.
 *
 * A level past `maxLevel`, the pyramid's finest, has tiles on a patch only.
 * The last places of the chain stay with the pyramid's own levels, which
 * cover the ground around the patch. Where that ground is on a wider patch,
 * of levels up to `around`, the first of them is at that level.
 *
 * `spread` is for a reader that compares one window with the next, as a
 * shadow ray does. A patch and its pyramid do not agree on the height of a
 * hill that only the patch resolves, so the chain must not go from a fine
 * level of the patch to the pyramid in one step. Its levels are then at even
 * steps from `level` down to `maxLevel`. With two places the first takes the
 * level half-way: at `level` it would hold only the ground at the camera's
 * feet, and the pyramid's own level all the rest of the patch. Such a reader
 * goes on from a window to a coarser one on another chart when its own has
 * none, so a cap, which holds only its pole, comes only in the places left
 * once the map's levels are all in.
 */
export function windowChain(
	level: number,
	count: number,
	chart: Chart,
	y: number,
	maxLevel: number,
	spread = false,
	horizon = 1,
	held: readonly Chart[] = [],
	around = maxLevel
): { chart: Chart; level: number }[] {
	const chain: { chart: Chart; level: number }[] = [];
	const deep = level - maxLevel;
	if (spread && count > 1 && deep >= count) {
		const top = count === 2 ? maxLevel + Math.ceil(deep / 2) : level;
		for (let i = 0; i < count; i++) {
			chain.push({ chart, level: Math.round(top - (i * (top - maxLevel)) / (count - 1)) });
		}
		return chain;
	}
	if (level < FIRST_TILE_LEVEL) return chain;

	// The other chart's windows, with how far past the horizon each one's ground is.
	const horizonAngle = (Math.acos(Math.min(horizon, 1)) * 180) / Math.PI;
	const otherLevel = Math.min(level, maxLevel, WHOLE_CAP_LEVEL);
	const latitude = (Math.asin(Math.min(Math.max(y, -1), 1)) * 180) / Math.PI;
	const candidates: { chart: Chart; away: number; margin: number }[] =
		chart === MAP
			? [
					{ chart: NORTH, away: 90 - latitude, margin: POLE_IN_VIEW_DEG },
					{ chart: SOUTH, away: 90 + latitude, margin: POLE_IN_VIEW_DEG }
				]
			: [{ chart: MAP, away: Math.abs(latitude) - CAP_SIDE_DEG, margin: SIDE_IN_VIEW_DEG }];
	const others = candidates
		.filter((other) => {
			const hold = held.includes(other.chart) ? OTHER_CHART_HOLD_DEG : 0;
			return other.away < horizonAngle + other.margin + hold;
		})
		.sort((a, b) => a.away - b.away)
		.map((other) => ({ chart: other.chart, level: otherLevel }));
	const before = spread && chart === MAP ? [] : others.slice(0, count - 1);

	const own = count - before.length;
	const pyramid = Math.max(around > maxLevel && own > 2 ? 2 : 1, Math.floor(own / 3));
	let z = level;
	while (z >= FIRST_TILE_LEVEL && chain.length < own) {
		chain.push({ chart, level: z });
		const ahead = chain.length - (own - pyramid);
		z = z > maxLevel && ahead >= 0 ? Math.min(z - 1, ahead ? maxLevel : around) : z - 1;
	}
	if (before.length) return [...chain, ...before];
	const reached = chain.length > 0 && chain[chain.length - 1].level === FIRST_TILE_LEVEL;
	if (reached) for (const other of others) if (chain.length < count) chain.push(other);
	return chain;
}

/** First tile of a window along one axis of `count` tiles, for a camera `at`
 *  tiles from the axis's start. `kept` is the first tile it had. */
function placeAxis(at: number, count: number, wraps: boolean, kept?: number): number {
	const last = Math.max(count - WINDOW_TILES, 0);
	if (kept !== undefined) {
		let off = at - (kept + WINDOW_TILES / 2);
		if (wraps) off -= count * Math.round(off / count);
		// At an end the window cannot centre on the camera; it is as close as it gets.
		const pinned = !wraps && ((kept === 0 && off < 0) || (kept === last && off > 0));
		if (pinned || Math.abs(off) <= HOLD_TILES) return kept;
	}
	const first = Math.round(at - WINDOW_TILES / 2);
	return wraps ? ((first % count) + count) % count : Math.min(Math.max(first, 0), last);
}

/**
 * A window of `level` of `chart` around the chart point `(x, y)`, as
 * `chartPoint` gives it. `previous` is kept while the point stays near its
 * middle.
 */
export function placeWindow(
	chart: Chart,
	level: number,
	x: number,
	y: number,
	previous?: WindowPlacement
): WindowPlacement {
	const columns = chartColumns(chart, level);
	const rows = chartRows(chart, level);
	const kept = previous?.chart === chart && previous.level === level ? previous : undefined;
	const tx0 = placeAxis(x * columns, columns, chart === MAP, kept?.tx0);
	const ty0 = placeAxis(y * rows, rows, false, kept?.ty0);
	if (kept && kept.tx0 === tx0 && kept.ty0 === ty0) return kept;
	return { chart, level, tx0, ty0 };
}

/** How far apart two windows of one level of one chart are, in tiles along the
 *  axis where they are further. */
export function tilesApart(a: WindowPlacement, b: WindowPlacement): number {
	let east = a.tx0 - b.tx0;
	if (a.chart === MAP) {
		const columns = chartColumns(a.chart, a.level);
		east -= columns * Math.round(east / columns);
	}
	return Math.max(Math.abs(east), Math.abs(a.ty0 - b.ty0));
}

/** The tiles of a patch: the levels of a pyramid past its finest, over the
 *  ground of one regional mosaic, on the map or on a cap. */
export interface PatchRange {
	/** The cap the patch is on. None for the map. */
	cap?: 'north' | 'south';
	max_level: number;
	/** Its first level, where that is not the first past the pyramid: the
	 *  ground around it is then on a wider patch, of the levels between. */
	min_level?: number;
	/** First and last column, then first and last row, at `max_level`. */
	x: [number, number];
	y: [number, number];
	/** The first and last column of each row of `level`, from the north, for a
	 *  patch that does not fill its rectangle. */
	rows?: { level: number; x: [number, number][] };
	/** How many of the pyramid's own levels, from its finest up, show the
	 *  patch in the tiles under it. */
	map_levels?: number;
}

/** The chart that a patch, or a site's mesh tiles, are on. */
export function patchChart({ cap }: Pick<PatchRange, 'cap'>): Chart {
	return cap === 'north' ? NORTH : cap === 'south' ? SOUTH : MAP;
}

/** First and last column of a patch in row `y` of `level`, if it has any. */
export function columnsInRow(
	patch: PatchRange,
	level: number,
	y: number
): readonly [number, number] | undefined {
	const up = patch.max_level - level;
	if (up < 0 || y < patch.y[0] >> up || y > patch.y[1] >> up) return undefined;
	const rows = patch.rows;
	if (!rows) return [patch.x[0] >> up, patch.x[1] >> up];
	const north = patch.y[0] >> (patch.max_level - rows.level);
	const down = level - rows.level;
	if (down >= 0) {
		const row = rows.x[(y >> down) - north];
		return row && [row[0] << down, ((row[1] + 1) << down) - 1];
	}
	const under = rows.x.slice(Math.max((y << -down) - north, 0), ((y + 1) << -down) - north);
	if (!under.length) return undefined;
	return [
		Math.min(...under.map((row) => row[0])) >> -down,
		Math.max(...under.map((row) => row[1])) >> -down
	];
}

/** Whether tile `(x, y)` of `level` of `chart` is in the range of a patch. */
function inRange(patch: PatchRange, chart: Chart, level: number, x: number, y: number): boolean {
	if (patchChart(patch) !== chart) return false;
	const columns = columnsInRow(patch, level, y);
	return columns !== undefined && x >= columns[0] && x <= columns[1];
}

/** The patch that has tile `(x, y)` of `level` of `chart`. No other tile
 *  exists past a pyramid's finest level, and a host would answer 404 for it. */
export function patchOfTile<P extends PatchRange>(
	patches: readonly P[] | undefined,
	chart: Chart,
	level: number,
	x: number,
	y: number
): P | undefined {
	return patches?.find(
		(patch) => level >= (patch.min_level ?? 0) && inRange(patch, chart, level, x, y)
	);
}

/** The patches that tile `(x, y)` of `level` of `chart` shows: the one it is
 *  of, or those drawn over it at the finest of the pyramid's own levels. */
export function patchesInTile<P extends PatchRange>(
	{ max_level, patches }: { max_level: number; patches?: readonly P[] },
	chart: Chart,
	level: number,
	x: number,
	y: number
): P[] {
	if (level > max_level) {
		const own = patchOfTile(patches, chart, level, x, y);
		return own ? [own] : [];
	}
	return (patches ?? []).filter(
		(patch) => level > max_level - (patch.map_levels ?? 0) && inRange(patch, chart, level, x, y)
	);
}

/** The cache token of tile `(x, y)` of one of a pyramid's own levels: such a
 *  tile changes with the patches it shows and not with the pyramid alone. */
export function tileVersion(
	pyramid: {
		version: string;
		max_level: number;
		patches?: readonly (PatchRange & { version: string })[];
	},
	chart: Chart,
	level: number,
	x: number,
	y: number
): string {
	const over = patchesInTile(pyramid, chart, level, x, y);
	return over.map((patch) => patch.version).join('.') || pyramid.version;
}

/** How far from its point a window is sure to have a tile, in tiles: half a
 *  window, less the half tile its first column is rounded by. */
const REACH_TILES = WINDOW_TILES / 2 - 0.5;

/** The finest level whose window around the point `(x, y)` of `chart`, as
 *  `chartPoint` gives it, has a tile: the pyramid's own, or a level of a patch
 *  the window reaches. A coarser window reaches further, so the levels of a
 *  patch come in one by one on the way to it. */
export function deepestLevel(
	maxLevel: number,
	patches: readonly PatchRange[] | undefined,
	chart: Chart,
	x: number,
	y: number
): number {
	let deepest = maxLevel;
	for (const patch of patches ?? []) {
		if (patchChart(patch) !== chart) continue;
		const coarsest = Math.max(deepest + 1, patch.min_level ?? 0);
		for (let level = patch.max_level; level >= coarsest; level--) {
			if (tilesAway(patch, chart, level, x, y, REACH_TILES) > REACH_TILES) continue;
			deepest = level;
			break;
		}
	}
	return deepest;
}

/** How far the point `(x, y)` of `chart` is from the tiles of `level` of a
 *  patch on it, in tiles along the axis where it is further: 0 over them.
 *  Infinity where the rectangle of the patch is already more than `limit` away. */
function tilesAway(
	patch: PatchRange,
	chart: Chart,
	level: number,
	x: number,
	y: number,
	limit = Infinity
): number {
	const up = patch.max_level - level;
	const columns = chartColumns(chart, level);
	const south = y * chartRows(chart, level);
	const away = (first: number, last: number, north: number, end: number): number => {
		const half = (last + 1 - first) / 2;
		let east = x * columns - (first + half);
		// The nearer way around the globe.
		if (chart === MAP) east -= columns * Math.round(east / columns);
		return Math.max(Math.abs(east) - half, north - south, south - end, 0);
	};
	const north = patch.y[0] >> up;
	const end = (patch.y[1] >> up) + 1;
	const whole = away(patch.x[0] >> up, patch.x[1] >> up, north, end);
	if (!patch.rows || whole > limit) return whole > limit ? Infinity : whole;
	// Rows of tiles under one entry of `rows` have the same columns.
	const down = Math.max(level - patch.rows.level, 0);
	let nearest = Infinity;
	for (let row = north; row < end; ) {
		const next = Math.min(((row >> down) + 1) << down, end);
		const span = columnsInRow(patch, level, row);
		if (span) nearest = Math.min(nearest, away(span[0], span[1], row, next));
		row = next;
	}
	return nearest;
}

/** Radians of ground from the point `(x, y)` of `chart` to a patch: 0 over
 *  it, Infinity for a patch on another chart. */
export function patchAwayRad(patch: PatchRange, chart: Chart, x: number, y: number): number {
	if (patchChart(patch) !== chart) return Infinity;
	const level = patch.rows?.level ?? patch.max_level;
	return tilesAway(patch, chart, level, x, y) * (Math.PI / 2 ** level);
}

/**
 * The point `(x, y)` of the window's chart counted from its north-west
 * corner, in tiles of the window's level. The shader adds a fragment's own
 * small offset from the point to this, so a position keeps its digits at
 * levels where a tile index alone takes all a float has.
 */
export function windowHome(
	placement: WindowPlacement,
	x: number,
	y: number
): { x: number; y: number } {
	const columns = chartColumns(placement.chart, placement.level);
	let east = x * columns - placement.tx0;
	// The nearer way around the globe.
	if (placement.chart === MAP) east -= columns * Math.round(east / columns);
	return { x: east, y: y * chartRows(placement.chart, placement.level) - placement.ty0 };
}

/** The tile of `placement` that lives in slot `(sx, sy)` of its texture. */
export function slotTile(
	placement: WindowPlacement,
	sx: number,
	sy: number
): { x: number; y: number } {
	const columns = chartColumns(placement.chart, placement.level);
	const dx = (((sx - placement.tx0) % WINDOW_TILES) + WINDOW_TILES) % WINDOW_TILES;
	const dy = (((sy - placement.ty0) % WINDOW_TILES) + WINDOW_TILES) % WINDOW_TILES;
	// Only the map wraps. A cap narrower than a window leaves slots off it.
	const x = placement.tx0 + dx;
	return { x: placement.chart === MAP ? x % columns : x, y: placement.ty0 + dy };
}
