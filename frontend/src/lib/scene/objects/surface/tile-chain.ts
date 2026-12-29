import {
	type AnyPixelFormat,
	Box3,
	type ColorSpace,
	DataArrayTexture,
	DataTexture,
	LinearFilter,
	LinearMipmapLinearFilter,
	Matrix4,
	type Object3D,
	type PerspectiveCamera,
	FloatType,
	RGBAFormat,
	RedFormat,
	RepeatWrapping,
	type Texture,
	type TextureDataType,
	UnsignedByteType,
	Vector2,
	Vector3,
	Vector4,
	SRGBColorSpace,
	type WebGLRenderer
} from 'three';
import { tileUrl } from '#lib/fetch/data-base.ts';
import {
	CAP_EDGE,
	CHART_FOLDER,
	type Chart,
	FIRST_TILE_LEVEL,
	MAP,
	NORTH,
	SOUTH,
	WINDOW_TILES,
	type WindowPlacement,
	cameraChart,
	chartColumns,
	chartPoint,
	chartRows,
	deepestLevel,
	onChart,
	patchOfTile,
	patchesInTile,
	placeWindow,
	slotTile,
	tileVersion,
	windowChain,
	windowHome
} from '#lib/scene/lod/tile-window.ts';
import { type PresenceLoad, tilePresence } from '#lib/scene/lod/tile-presence.ts';
import type { TilePatch, TilesBlock } from '#lib/scene/types.ts';
import { filterAnisotropic } from './anisotropy';

/**
 * A chain of tile windows of one pyramid, kept on the nearest ground in view.
 *
 * Each window is a block of tiles around that point (`groundInView`): the
 * finest at the level the screen needs there, each next one a level coarser
 * and so twice as wide, for the ground further out. A window has no mipmaps:
 * the next one is its mipmap. A slot whose tile is missing is masked off, so
 * a slow or unreachable tile host only costs detail.
 *
 * Near a pole the windows are on that pole's cap, where a tile is as wide on
 * the ground as it is tall. A window that changes chart loads on a spare
 * layer while the one it replaces stays drawn, so the change does not show.
 *
 * Near a patch the chain goes past the pyramid's finest level, as deep as a
 * window still reaches the patch. Those levels have tiles on the ground of the
 * patch only, so the chain's last windows stay on the pyramid's own levels,
 * for the ground around it.
 *
 * A sparse pyramid has no tiles of open ocean: its slots there take the
 * pyramid's ocean colour, as open water, once its list of tiles is in.
 */

/** Windows a chain can hold. A device holds as many as its tier allows. */
export const MAX_WINDOWS = 6;

/** Windows drawn at once: the chain, and one on its way out. */
export const MAX_DRAWN = MAX_WINDOWS + 1;

/** Tile fetches in flight per chain. */
const MAX_INFLIGHT = 6;

/** Failed fetches after which the pyramid is given up for the session: the
 *  host is down or does not carry it, and the tiers are the fallback. */
const MAX_FAILURES = 4;

/** Seconds a tile may take. A host that hangs, as a server on an absent
 *  network mount does, must count as failed like one that refuses. */
const FETCH_TIMEOUT_S = 30;

/** Seconds a chain's windows outlive the last frame that needed them. */
const IDLE_DISPOSE_S = 5;

/** Width of the fade at a window's edge, in tiles. */
const FEATHER_TILES = 0.5;

const SLOTS = WINDOW_TILES * WINDOW_TILES;

/** One decoded tile, as a texture the renderer can copy into a window. */
export interface LoadedTile {
	texture: Texture;
	/** The height plane of a kind with `heights`. */
	heights?: Texture;
	release(): void;
}

/** What a pyramid's tiles hold, and how they reach the window texture. */
export interface TileKind {
	format: AnyPixelFormat;
	type: TextureDataType;
	colorSpace: ColorSpace;
	/** A second plane per tile, of the same format: the height of a cloud layer. */
	heights?: boolean;
	/** Fetch and decode one tile, south row first: the window is stored north up. */
	load(url: string, signal: AbortSignal): Promise<LoadedTile>;
}

/** One layer of the window texture: a window of one level of one chart. */
interface TileWindow {
	layer: number;
	chart: Chart;
	level: number;
	placement?: WindowPlacement;
	frame?: number | string;
	/** Place in the chain, finest first; past it for a window on its way out. */
	rank: number;
	/** Per slot: the tile it shows or waits for. */
	wanted: (string | undefined)[];
	/** Per slot: the fetch in flight, keyed like `wanted`. */
	pending: Map<number, { key: string; abort: AbortController }>;
}

interface WindowStore {
	/** What its layers hold. A chain that takes a kind of other texels starts over. */
	kind: TileKind;
	/** Every window, one layer each, and one layer to spare. */
	texture: DataArrayTexture;
	/** The height plane, layer for layer, of a kind with `heights`. */
	heights?: DataArrayTexture;
	/** Slots (`layer · SLOTS + slot`) that are in without their heights. They
	 *  draw, and load again. */
	stale?: Set<number>;
	/** Per layer, a row of slots per tile row: 255 where the tile is in. */
	mask: DataArrayTexture;
	windows: TileWindow[];
	free: number[];
	tileSize: number;
	/** What `shownPatches` found, until a slot changes. */
	patches?: readonly TilePatch[];
	/** A tile of a sparse pyramid's ocean, made at its first use. */
	ocean?: DataTexture;
}

export interface TileChain {
	kind: TileKind;
	/** Its levels past the pyramid are at even steps: see `windowChain`. */
	spread: boolean;
	store?: WindowStore;
	uniforms: {
		map: { value: DataArrayTexture | null };
		/** The store's height plane; null where its kind has none. */
		heights: { value: DataArrayTexture | null };
		mask: { value: DataArrayTexture | null };
		/** Per window, finest first: columns and rows of its level, then its north-west tile. */
		grid: { value: Vector4[] };
		/** Per window: its chart, its layer, its level, and 1 while it is drawn. */
		window: { value: Vector4[] };
		/** Per map window: the point under the camera, in tiles from its north-west corner. */
		home: { value: Vector2[] };
		/** The point under the camera, in the mesh's own frame. */
		anchor: { value: Vector3 };
		/** Per window: a bit per slot, set where its tile is in. For a reader
		 *  that cannot afford a look at the mask each time. */
		loaded: { value: Int32Array };
		/** Most taps of the anisotropic filter, and a tile's side in pixels. */
		filter: { value: Vector2 };
	};
	/** Chart of the camera's own windows, kept near the line between two. */
	chart?: Chart;
	inflight: number;
	/** Fetches failed in a row, and the tiles they were for: not asked again. */
	failures: number;
	failed: Set<string>;
	/** The tile host could not serve this pyramid; the tiers stand alone. */
	dead: boolean;
	/** `performance.now()` of the last frame that wanted windows. */
	lastUsed: number;
}

/**
 * Fragment code shared by every shader that reads a chain: where the fragment
 * is on the charts, and how much of one window shows there. Guarded, since
 * two chains can be on one material.
 *
 * It has no struct: Firefox on an Adreno GPU keeps the floats of a struct at
 * half precision, and the place of a fragment near the camera then rounds to 0.
 */
export const TILE_CHAIN_GLSL = /* glsl */ `
#ifndef TILE_CHAIN
#define TILE_CHAIN

// A fragment on one chart is a mat3x2: its place, as a fraction of the
// chart, then what a screen pixel adds to that along x and along y.

// The cap of the hemisphere of dir, seen from above its pole: the place is
// from the chart's north-west corner. ddx and ddy are what a screen pixel
// adds to dir.
void tileCap( vec3 dir, vec3 ddx, vec3 ddy, out float side, out mat3x2 cap ) {
	side = dir.y < 0.0 ? - 1.0 : 1.0;
	float fold = 1.0 + side * dir.y;
	vec2 plane = vec2( dir.x, side * dir.z );
	float capScale = 0.5 / ( ${CAP_EDGE.toFixed(8)} * fold );
	cap = mat3x2(
		0.5 + plane * capScale,
		( vec2( ddx.x, side * ddx.z ) - plane * ( side * ddx.y / fold ) ) * capScale,
		( vec2( ddy.x, side * ddy.z ) - plane * ( side * ddy.y / fold ) ) * capScale
	);
}

// The point at + off on the map and on the cap of its own hemisphere, which
// side gives, each counted from at. A position on the sphere has seven
// digits, and a tile index of a patch takes them all. The offset keeps its own.
void tileChartsFrom( vec3 at, vec3 off, out mat3x2 map, out mat3x2 cap, out float side ) {
	vec3 pos = at + off;
	vec3 ox = dFdx( off );
	vec3 oy = dFdy( off );

	// The turn about the axis and the drop from the north pole, each as the
	// angle between at and the point.
	float flat2 = max( pos.x * pos.x + pos.z * pos.z, 1e-30 );
	float flat1 = sqrt( flat2 );
	float flat0 = sqrt( at.x * at.x + at.z * at.z );
	float turn = atan( at.z * off.x - at.x * off.z, at.x * pos.x + at.z * pos.z );
	float out1 = ( 2.0 * ( at.x * off.x + at.z * off.z ) + off.x * off.x + off.z * off.z ) / ( flat1 + flat0 );
	float drop = atan( out1 * at.y - off.y * flat0, pos.y * at.y + flat1 * flat0 );
	float east = 1.0 / ( 2.0 * PI * flat2 );
	float south = 1.0 / ( PI * dot( pos, pos ) );
	map = mat3x2(
		turn / ( 2.0 * PI ), drop / PI,
		( pos.z * ox.x - pos.x * ox.z ) * east, ( pos.y * ( pos.x * ox.x + pos.z * ox.z ) / flat1 - flat1 * ox.y ) * south,
		( pos.z * oy.x - pos.x * oy.z ) * east, ( pos.y * ( pos.x * oy.x + pos.z * oy.z ) / flat1 - flat1 * oy.y ) * south
	);

	float range = length( pos );
	vec3 dir = pos / range;
	vec3 ddx = ( ox - dir * dot( dir, ox ) ) / range;
	vec3 ddy = ( oy - dir * dot( dir, oy ) ) / range;
	tileCap( dir, ddx, ddy, side, cap );

	// The point on the cap, counted from at.
	float reach = length( at );
	float foldAt = max( reach + side * at.y, 1e-6 * reach );
	float grow = ( 2.0 * dot( at, off ) + dot( off, off ) ) / ( range + reach );
	vec2 planeAt = vec2( at.x, side * at.z );
	vec2 shift = vec2( off.x, side * off.z ) * foldAt - planeAt * ( grow + side * off.y );
	cap[ 0 ] = shift / ( ( range + side * pos.y ) * foldAt ) * ( 0.5 / ${CAP_EDGE.toFixed(8)} );
}

// Long and short half-axes of the footprint whose sides are fx and fy. The
// two sides alone would do where the stretch runs along the screen's axes;
// around a pole it runs every way, and each side then holds most of it.
void tileAxes( vec2 fx, vec2 fy, out vec2 major, out vec2 minor ) {
	float p = fx.x * fx.x + fy.x * fy.x;
	float q = fx.y * fx.y + fy.y * fy.y;
	float r = fx.x * fx.y + fy.x * fy.y;
	float det = fx.x * fy.y - fx.y * fy.x;
	float hi = 0.5 * ( p + q ) + sqrt( 0.25 * ( p - q ) * ( p - q ) + r * r );
	float lo = det * det / max( hi, 1e-30 );
	vec2 axis = p >= q ? vec2( hi - q, r ) : vec2( r, hi - p );
	float len = length( axis );
	axis = len > 0.0 ? axis / len : vec2( 1.0, 0.0 );
	major = axis * sqrt( hi );
	minor = vec2( - axis.y, axis.x ) * sqrt( lo );
}

// How much of a window shows at the fragment, before the mask of its tiles.
// home is the point that the charts count the map from, in tiles from the
// window's north-west corner. Gives the fragment's place in the window's
// texture, in tiles, and the axes of its footprint, in the window's pixels.
float tileWindowWeight( mat3x2 map, mat3x2 cap, float side, vec4 window, vec4 grid, vec2 home, vec2 tileFilter, out vec2 spot, out vec2 major, out vec2 minor ) {
	bool onMap = window.x < 0.5;
	// The other pole's cap.
	if ( ! onMap && ( window.x < 1.5 ) != ( side > 0.0 ) ) return 0.0;
	mat3x2 chart = onMap ? map : cap;
	vec2 dx = chart[ 1 ] * grid.xy * tileFilter.y;
	vec2 dy = chart[ 2 ] * grid.xy * tileFilter.y;

	// Level this fragment asks of the window, from the short axis of its
	// footprint in the window's pixels: the long axis is the anisotropic
	// filter's to cover, as far as its taps reach. The window fades in
	// over the level below its own, as a mipmap would.
	tileAxes( dx, dy, major, minor );
	float foot = max( length( minor ), length( major ) / tileFilter.x );
	float weight = clamp( 1.0 - log2( max( foot, 1e-6 ) ), 0.0, 1.0 );
	if ( weight <= 0.0 ) return 0.0;

	float rows = ${WINDOW_TILES.toFixed(1)};
	// Offset from the window's north-west corner, in tiles.
	vec2 rel = home + chart[ 0 ] * grid.xy;
	// A cap of a coarse level is narrower than the window: its edge is the window's.
	vec2 size = onMap ? vec2( rows ) : min( vec2( rows ), grid.xy - grid.zw );
	if ( onMap ) {
		// Half a pixel in from a pole of the map: past it the filter would
		// read the far row. The map's longitude wraps.
		rel.y = clamp( rel.y, 0.0005 - grid.w, grid.y - 0.0005 - grid.w );
		rel.x = mod( rel.x, grid.x );
	}
	if ( rel.x < 0.0 || rel.x > size.x || rel.y < 0.0 || rel.y > size.y ) return 0.0;
	// Distance to the window's edge, in tiles. A pole of the map is no
	// edge: nothing lies past it. Nor is the 180° meridian of a window that
	// goes all the way round.
	vec2 near = min( rel, size - rel );
	if ( onMap && grid.w < 0.5 ) near.y = rows - rel.y;
	if ( onMap && grid.w + rows > grid.y - 0.5 ) near.y = grid.w < 0.5 ? rows : rel.y;
	if ( onMap && grid.x < rows + 0.5 ) near.x = rows;
	// The texture repeats every window: a tile sits in the slot its own
	// column and row pick, north up.
	spot = rel + mod( grid.zw, rows );
	// A cap narrower than a window fades over as much of its own width.
	float feather = min( ${FEATHER_TILES.toFixed(2)}, min( size.x, size.y ) * ${(FEATHER_TILES / WINDOW_TILES).toFixed(4)} );
	return weight * smoothstep( 0.0, feather, min( near.x, near.y ) );
}

#endif
`;

export function createChain(kind: TileKind, spread = false): TileChain {
	return {
		kind,
		spread,
		uniforms: {
			map: { value: null },
			heights: { value: null },
			mask: { value: null },
			grid: { value: Array.from({ length: MAX_DRAWN }, () => new Vector4()) },
			// w 0: no window is drawn.
			window: { value: Array.from({ length: MAX_DRAWN }, () => new Vector4(0, 0, 0, 0)) },
			home: { value: Array.from({ length: MAX_DRAWN }, () => new Vector2()) },
			anchor: { value: new Vector3(1, 0, 0) },
			loaded: { value: new Int32Array(MAX_DRAWN) },
			filter: { value: new Vector2(1, 1) }
		},
		inflight: 0,
		failures: 0,
		failed: new Set(),
		dead: false,
		lastUsed: 0
	};
}

/** Point `to` at what `from` holds, so a second shader reads the same windows. */
export function bindChain(to: TileChain['uniforms'], from: TileChain['uniforms']): void {
	to.map.value = from.map.value;
	to.heights.value = from.heights.value;
	to.mask.value = from.mask.value;
	to.grid.value = from.grid.value;
	to.window.value = from.window.value;
	to.home.value = from.home.value;
	to.anchor.value = from.anchor.value;
	to.filter.value = from.filter.value;
}

function createPlane(kind: TileKind, tileSize: number, layers: number): DataArrayTexture {
	const size = tileSize * WINDOW_TILES;
	const texture = new DataArrayTexture(null, size, size, layers);
	// Storage only: the tiles are copied in as they arrive.
	texture.source.dataReady = false;
	texture.format = kind.format;
	texture.type = kind.type;
	texture.colorSpace = kind.colorSpace;
	texture.wrapS = texture.wrapT = RepeatWrapping;
	texture.magFilter = LinearFilter;
	// The renderer only passes anisotropy on with a mipmap filter. The texture
	// has one level, so this filter reads the same pixels as a linear one.
	texture.minFilter = LinearMipmapLinearFilter;
	texture.generateMipmaps = false;
	filterAnisotropic(texture);
	texture.needsUpdate = true;
	return texture;
}

function createTextures(
	kind: TileKind,
	tileSize: number,
	layers: number
): { texture: DataArrayTexture; heights?: DataArrayTexture; mask: DataArrayTexture } {
	const texture = createPlane(kind, tileSize, layers);
	const heights = kind.heights ? createPlane(kind, tileSize, layers) : undefined;
	const mask = new DataArrayTexture(
		new Uint8Array(SLOTS * layers),
		WINDOW_TILES,
		WINDOW_TILES,
		layers
	);
	mask.format = RedFormat;
	mask.type = UnsignedByteType;
	// Filtered, a reader can tell a tile whose neighbour is missing.
	mask.minFilter = mask.magFilter = LinearFilter;
	mask.wrapS = mask.wrapT = RepeatWrapping;
	mask.unpackAlignment = 1;
	mask.needsUpdate = true;
	return { texture, heights, mask };
}

function createStore(kind: TileKind, tileSize: number, layers: number): WindowStore {
	const free = Array.from({ length: layers }, (_, layer) => layer);
	return { kind, ...createTextures(kind, tileSize, layers), windows: [], free, tileSize };
}

const whole = new Box3();
const copyAt = new Vector3();

/** Give a store more layers, its windows kept where they are. False where
 *  the renderer cannot copy them: the store must then start over. */
function growStore(store: WindowStore, layers: number, renderer: WebGLRenderer): boolean {
	const old = store.texture;
	const depth = old.image.depth;
	const uploaded = renderer.properties.has(old);
	const renderable =
		store.kind.type !== FloatType || renderer.extensions.has('EXT_color_buffer_float');
	if (!uploaded || !renderable) return false;
	const { texture, heights, mask } = createTextures(store.kind, store.tileSize, layers);
	whole.min.set(0, 0, 0);
	whole.max.set(old.image.width, old.image.height, depth);
	renderer.copyTextureToTexture(old, texture, whole, copyAt.set(0, 0, 0));
	if (store.heights && heights) {
		renderer.copyTextureToTexture(store.heights, heights, whole, copyAt.set(0, 0, 0));
	}
	(mask.image.data as Uint8Array).set(store.mask.image.data as Uint8Array);
	old.dispose();
	store.heights?.dispose();
	store.mask.dispose();
	store.texture = texture;
	store.heights = heights;
	store.mask = mask;
	for (let layer = depth; layer < layers; layer++) store.free.push(layer);
	return true;
}

function setLoaded(store: WindowStore, layer: number, slot: number, loaded: boolean): void {
	(store.mask.image.data as Uint8Array)[layer * SLOTS + slot] = loaded ? 255 : 0;
	store.mask.needsUpdate = true;
	store.stale?.delete(layer * SLOTS + slot);
	store.patches = undefined;
}

/** Take `kind` in place, where it differs from the store's only in the height
 *  plane. The tiles that are in keep drawing. False for other texels. */
function swapHeights(store: WindowStore, kind: TileKind): boolean {
	const from = store.kind;
	if (
		from.format !== kind.format ||
		from.type !== kind.type ||
		from.colorSpace !== kind.colorSpace
	) {
		return false;
	}
	store.kind = kind;
	if (!kind.heights) {
		store.heights?.dispose();
		store.heights = undefined;
		store.stale = undefined;
	} else if (!store.heights) {
		store.heights = createPlane(kind, store.tileSize, store.texture.image.depth);
		const mask = store.mask.image.data as Uint8Array;
		store.stale = new Set();
		for (let i = 0; i < mask.length; i++) if (mask[i]) store.stale.add(i);
	}
	return true;
}

/** Whether every tile the chain holds has its heights in. */
export function chainHeightsIn(chain: TileChain): boolean {
	return !!chain.store?.heights && !chain.store.stale?.size;
}

function isLoaded(store: WindowStore, layer: number, slot: number): boolean {
	return (store.mask.image.data as Uint8Array)[layer * SLOTS + slot] !== 0;
}

/** Point a window at `placement`: slots whose tile changed go blank and wait. */
function retarget(
	store: WindowStore,
	win: TileWindow,
	placement: WindowPlacement,
	frame: number | string | undefined
): void {
	if (win.placement === placement && win.frame === frame) return;
	win.placement = placement;
	win.frame = frame;
	for (let slot = 0; slot < SLOTS; slot++) {
		const { x, y } = slotTile(placement, slot % WINDOW_TILES, Math.floor(slot / WINDOW_TILES));
		const key = `${frame ?? 0}/${win.chart}/${win.level}/${x}/${y}`;
		if (win.wanted[slot] === key) continue;
		win.wanted[slot] = key;
		setLoaded(store, win.layer, slot, false);
		const stale = win.pending.get(slot);
		if (stale) {
			stale.abort.abort();
			win.pending.delete(slot);
		}
	}
}

/** Give a window's layer back, blank. */
function release(store: WindowStore, win: TileWindow): void {
	for (const { abort } of win.pending.values()) abort.abort();
	win.pending.clear();
	for (let slot = 0; slot < SLOTS; slot++) setLoaded(store, win.layer, slot, false);
	store.free.push(win.layer);
}

/** The patch a tile past the pyramid's finest level belongs to. Such a level
 *  has tiles on the ground of its patches only. */
function patchOf(tiles: TilesBlock, win: TileWindow, tile: { x: number; y: number }) {
	if (win.level <= tiles.max_level) return undefined;
	return patchOfTile(tiles.patches, win.chart, win.level, tile.x, tile.y);
}

/** The list of tiles that a window's chart and frame have. */
function presenceOf(tiles: TilesBlock, win: TileWindow): PresenceLoad {
	return tilePresence(tiles, win.chart, win.frame);
}

/** What fills a slot: its tile, the ocean of a sparse pyramid, or nothing.
 *  Undefined while the list of tiles loads. */
function slotHolds(
	tiles: TilesBlock,
	win: TileWindow,
	presence: PresenceLoad,
	slot: number
): 'tile' | 'ocean' | 'none' | undefined {
	if (!win.placement) return 'none';
	const tile = slotTile(win.placement, slot % WINDOW_TILES, Math.floor(slot / WINDOW_TILES));
	if (!onChart(win.chart, win.level, tile.x, tile.y)) return 'none';
	if (win.level > tiles.max_level) return patchOf(tiles, win, tile) ? 'tile' : 'none';
	if (!presence.settled) return undefined;
	return presence.settled.has(win.level, tile.x, tile.y) ? 'tile' : 'ocean';
}

/** Whether every tile of the window is in, or will not come. */
function settled(
	chain: TileChain,
	store: WindowStore,
	tiles: TilesBlock,
	win: TileWindow
): boolean {
	const presence = presenceOf(tiles, win);
	if (presence.settled === null) return true;
	for (let slot = 0; slot < SLOTS; slot++) {
		const key = win.wanted[slot];
		if (!key) return false;
		if (isLoaded(store, win.layer, slot) || chain.failed.has(key)) continue;
		if (slotHolds(tiles, win, presence, slot) !== 'none') return false;
	}
	return true;
}

/** Put the ocean colour of a sparse pyramid in a slot, as open water. */
function fillOcean(
	store: WindowStore,
	colour: [number, number, number],
	win: TileWindow,
	slot: number,
	renderer: WebGLRenderer
): void {
	if (!store.ocean) {
		const size = store.tileSize;
		const data = new Uint8Array(size * size * 4);
		new Uint32Array(data.buffer).fill(new Uint32Array(new Uint8Array([...colour, 255]).buffer)[0]);
		store.ocean = new DataTexture(data, size, size, RGBAFormat, UnsignedByteType);
		store.ocean.colorSpace = SRGBColorSpace;
	}
	const sx = slot % WINDOW_TILES;
	const sy = Math.floor(slot / WINDOW_TILES);
	copyAt.set(sx * store.tileSize, (WINDOW_TILES - 1 - sy) * store.tileSize, win.layer);
	renderer.copyTextureToTexture(store.ocean, store.texture, null, copyAt);
	setLoaded(store, win.layer, slot, true);
}

const queue: { slot: number; far: number }[] = [];

/** Start fetches for the blank slots of one window, those nearest the chart
 *  point `(x, y)` first. */
function pump(
	chain: TileChain,
	store: WindowStore,
	tiles: TilesBlock,
	win: TileWindow,
	x: number,
	y: number,
	renderer: WebGLRenderer,
	invalidate: () => void
): void {
	const placement = win.placement;
	if (!placement) return;
	const presence = presenceOf(tiles, win);
	// Without its list, the host's 404s for the ocean would end the chain anyway.
	if (presence.settled === null) {
		chain.dead = true;
		return;
	}
	if (presence.settled === undefined) void presence.promise.then(invalidate, invalidate);
	const columns = chartColumns(win.chart, win.level);
	const cx = x * columns;
	const cy = y * chartRows(win.chart, win.level);

	queue.length = 0;
	for (let slot = 0; slot < SLOTS; slot++) {
		const key = win.wanted[slot];
		if (!key || win.pending.has(slot) || chain.failed.has(key)) continue;
		if (isLoaded(store, win.layer, slot) && !store.stale?.has(win.layer * SLOTS + slot)) continue;
		const holds = slotHolds(tiles, win, presence, slot);
		if (holds === 'ocean' && tiles.ocean) {
			fillOcean(store, tiles.ocean, win, slot, renderer);
			invalidate();
		}
		if (holds !== 'tile') continue;
		const tile = slotTile(placement, slot % WINDOW_TILES, Math.floor(slot / WINDOW_TILES));
		let dx = tile.x + 0.5 - cx;
		if (win.chart === MAP) dx -= columns * Math.round(dx / columns);
		queue.push({ slot, far: Math.hypot(dx, tile.y + 0.5 - cy) });
	}
	queue.sort((a, b) => a.far - b.far);

	for (const { slot } of queue) {
		if (chain.inflight >= MAX_INFLIGHT) return;
		const key = win.wanted[slot] as string;
		const sx = slot % WINDOW_TILES;
		const sy = Math.floor(slot / WINDOW_TILES);
		const tile = slotTile(placement, sx, sy);
		const abort = new AbortController();
		let timedOut = false;
		const timer = setTimeout(() => {
			timedOut = true;
			abort.abort();
		}, FETCH_TIMEOUT_S * 1000);
		win.pending.set(slot, { key, abort });
		chain.inflight++;
		const folder = CHART_FOLDER[win.chart];
		// A patch is built apart from its pyramid, and has its own cache token.
		// So have the tiles of the pyramid that it is drawn over.
		const version =
			patchOf(tiles, win, tile)?.version ??
			tileVersion(tiles, win.chart, win.level, tile.x, tile.y);
		const pyramid = { id: tiles.id, version };
		chain.kind
			.load(tileUrl(pyramid, folder, win.level, tile.x, tile.y, win.frame), abort.signal)
			.then((loaded) => {
				if (win.wanted[slot] === key && !abort.signal.aborted) {
					copyAt.set(sx * store.tileSize, (WINDOW_TILES - 1 - sy) * store.tileSize, win.layer);
					renderer.copyTextureToTexture(loaded.texture, store.texture, null, copyAt);
					if (store.heights && loaded.heights) {
						renderer.copyTextureToTexture(loaded.heights, store.heights, null, copyAt);
					}
					setLoaded(store, win.layer, slot, true);
					// A load from before the store took heights.
					if (store.heights && !loaded.heights)
						(store.stale ??= new Set()).add(win.layer * SLOTS + slot);
					chain.failures = 0;
					invalidate();
				}
				loaded.release();
			})
			.catch(() => {
				if (abort.signal.aborted && !timedOut) return;
				// The slot stays blank and the layer below shows through.
				chain.failed.add(key);
				if (++chain.failures >= MAX_FAILURES) chain.dead = true;
			})
			.finally(() => {
				clearTimeout(timer);
				chain.inflight--;
				if (win.pending.get(slot)?.key === key) win.pending.delete(slot);
			});
	}
}

function switchOff(chain: TileChain): void {
	for (const link of chain.uniforms.window.value) link.w = 0;
}

/** Free a chain's windows. Its uniforms stay, switched off. */
export function disposeChain(chain: TileChain): void {
	switchOff(chain);
	const store = chain.store;
	if (!store) return;
	for (const win of store.windows) for (const { abort } of win.pending.values()) abort.abort();
	store.texture.dispose();
	store.heights?.dispose();
	store.mask.dispose();
	store.ocean?.dispose();
	chain.store = undefined;
	chain.uniforms.map.value = null;
	chain.uniforms.heights.value = null;
	chain.uniforms.mask.value = null;
}

/** Free the windows of a chain that takes another pyramid, and forget what the
 *  host could not serve of the last one. */
export function reviveChain(chain: TileChain): void {
	disposeChain(chain);
	chain.failures = 0;
	chain.failed.clear();
	chain.dead = false;
}

/** Whether every tile of the windows the chain draws is in, or will not come.
 *  A chain that draws no window has nothing to wait for. */
export function chainSettled(chain: TileChain, tiles: TilesBlock): boolean {
	const store = chain.store;
	if (!store || chain.dead || chain.uniforms.window.value[0].w === 0) return true;
	return store.windows.every((win) => settled(chain, store, tiles, win));
}

const NO_PATCHES: readonly TilePatch[] = [];

/** The patches in the tiles that the chain draws. The same list as long as
 *  no tile comes or goes. */
export function shownPatches(chain: TileChain, tiles: TilesBlock): readonly TilePatch[] {
	const store = chain.store;
	if (!store || chain.uniforms.window.value[0].w === 0) return NO_PATCHES;
	if (store.patches) return store.patches;
	const found = new Set<TilePatch>();
	for (const { placement, layer, chart, level } of store.windows) {
		if (!placement) continue;
		for (let slot = 0; slot < SLOTS; slot++) {
			if (!isLoaded(store, layer, slot)) continue;
			const { x, y } = slotTile(placement, slot % WINDOW_TILES, Math.floor(slot / WINDOW_TILES));
			for (const patch of patchesInTile(tiles, chart, level, x, y)) found.add(patch);
		}
	}
	return (store.patches = [...found]);
}

/** A frame that draws no window: free them once that has lasted. */
export function restChain(chain: TileChain, now: number): void {
	switchOff(chain);
	if (now - chain.lastUsed > IDLE_DISPOSE_S * 1000) disposeChain(chain);
}

const inverse = new Matrix4();
const over = new Vector3();
const anchor = new Vector3();

/** Cosine of the angle from the point under the camera to the horizon of `bo`. */
export function horizonOf(bo: { radiusScene: number; cachedDist: number }): number {
	return Math.min(bo.radiusScene / bo.cachedDist, 1);
}

/** The point straight under the camera, as a direction in the frame of `mesh`.
 *  Shared: read it before the next call. */
export function pointUnderCamera(mesh: Object3D, camera: PerspectiveCamera): Vector3 {
	return over
		.copy(camera.position)
		.applyMatrix4(inverse.copy(mesh.matrixWorld).invert())
		.normalize();
}

/** The finest level that has a tile near `over`, the point the windows
 *  centre on: past the pyramid's own where a window of the camera's chart
 *  reaches a patch. */
export function finestLevelAt(
	chain: TileChain | undefined,
	tiles: TilesBlock,
	over: Vector3
): number {
	const chart = cameraChart(over, tiles, chain?.chart);
	const point = chartPoint(chart, over.x, over.y, over.z);
	return deepestLevel(tiles.max_level, tiles.patches, chart, point.x, point.y);
}

/** Windows a chain of `tiles` holds on a device that affords `limit`. Two
 *  places more than the pyramid has levels, patches included: for the caps
 *  that the map's windows do not show. */
export function chainLength(tiles: TilesBlock, limit: number, deep = true): number {
	let finest = tiles.max_level;
	if (deep && tiles.patches) {
		for (const patch of tiles.patches) finest = Math.max(finest, patch.max_level);
	}
	const levels = finest - FIRST_TILE_LEVEL + 1;
	return Math.min(limit, MAX_WINDOWS, levels + 2);
}

/**
 * Per-frame: keep the chain's windows on the ground in view. `over` is the
 * point they centre on (`groundInView`), as a direction in the body's frame,
 * and `level` the level the screen needs there. Up to `count` windows are held,
 * and one layer more for a window that changes chart. `radius` is that of the
 * mesh, in its own frame, and `horizon` is `horizonOf` the body. `frame` is that of a map with frames, from 1, or the id of
 * a cloud snapshot.
 */
export function updateChain(
	chain: TileChain,
	tiles: TilesBlock,
	count: number,
	level: number,
	over: Vector3,
	radius: number,
	horizon: number,
	frame: number | string | undefined,
	renderer: WebGLRenderer,
	invalidate: () => void
): void {
	const cap = over.y >= 0 ? NORTH : SOUTH;
	chain.chart = cameraChart(over, tiles, chain.chart);
	const under = chartPoint(chain.chart, over.x, over.y, over.z);
	const wide = tiles.patches?.filter((patch) => patch.min_level === undefined);
	const around =
		wide?.length === tiles.patches?.length
			? tiles.max_level
			: deepestLevel(tiles.max_level, wide, chain.chart, under.x, under.y);
	const links = windowChain(
		level,
		count,
		chain.chart,
		over.y,
		tiles.max_level,
		chain.spread,
		horizon,
		chain.store?.windows.map((win) => win.chart),
		around
	);
	chain.lastUsed = performance.now();

	// A layer is as large at every level, so a far body, which wants few
	// windows, starts with layers for those and a spare. Once it wants more,
	// the store takes all that `count` may want at once: a growth holds both
	// stores for a moment, and should come once.
	const held = chain.store;
	const full = count + 1;
	let layers = links.length + 1;
	const swapped = !held || held.kind === chain.kind || swapHeights(held, chain.kind);
	if (held && (!swapped || held.texture.image.depth > full)) disposeChain(chain);
	else if (held && held.texture.image.depth < layers && !growStore(held, full, renderer)) {
		disposeChain(chain);
		layers = full;
	}
	const store = (chain.store ??= createStore(chain.kind, tiles.tile_size, layers));
	chain.uniforms.map.value = store.texture;
	chain.uniforms.heights.value = store.heights ?? null;
	chain.uniforms.mask.value = store.mask;
	chain.uniforms.filter.value.set(
		Math.min(store.texture.anisotropy, renderer.capabilities.getMaxAnisotropy()),
		tiles.tile_size
	);
	// The same point near the mesh, with the digits the shader has: the place
	// of each window is counted from where the shader takes it to be.
	anchor.set(
		Math.fround(over.x * radius),
		Math.fround(over.y * radius),
		Math.fround(over.z * radius)
	);
	chain.uniforms.anchor.value.copy(anchor);
	const range = anchor.length();
	const homes = [MAP, NORTH, SOUTH].map((chart) =>
		chartPoint(chart as Chart, anchor.x / range, anchor.y / range, anchor.z / range)
	);

	const windowOf = (link: { chart: Chart; level: number }) =>
		store.windows.find((win) => win.chart === link.chart && win.level === link.level);

	// A window the chain dropped stays while the one that replaces it, the
	// same level on the chart the camera moved to, still loads.
	store.windows = store.windows.filter((win) => {
		win.rank = links.findIndex((link) => link.chart === win.chart && link.level === win.level);
		if (win.rank >= 0) return true;
		win.rank = links.length;
		const heir = links.find((link) => link.level === win.level);
		const heirWindow = heir && windowOf(heir);
		const near = win.chart === MAP || win.chart === cap;
		if (heir && near && !(heirWindow && settled(chain, store, tiles, heirWindow))) return true;
		release(store, win);
		return false;
	});

	// Coarsest first, to place and to load: it covers the most ground for the bytes.
	for (let i = links.length - 1; i >= 0; i--) {
		const link = links[i];
		let win = windowOf(link);
		if (!win) {
			const layer = store.free.pop();
			// Every layer is held: one frees when a window on its way out is replaced.
			if (layer === undefined) continue;
			win = { layer, ...link, rank: i, wanted: new Array(SLOTS), pending: new Map() };
			store.windows.push(win);
		}
		const point = chartPoint(link.chart, over.x, over.y, over.z);
		// Also on a new frame: the keys carry it, so every slot reloads.
		retarget(
			store,
			win,
			placeWindow(link.chart, link.level, point.x, point.y, win.placement),
			frame
		);
		pump(chain, store, tiles, win, point.x, point.y, renderer, invalidate);
	}

	// Finest first; at one level the chain's window over the one it replaces.
	store.windows.sort((a, b) => b.level - a.level || a.rank - b.rank);
	for (let i = 0; i < MAX_DRAWN; i++) {
		const win = store.windows[i];
		const link = chain.uniforms.window.value[i];
		if (!win?.placement) {
			link.w = 0;
			continue;
		}
		chain.uniforms.grid.value[i].set(
			chartColumns(win.chart, win.level),
			chartRows(win.chart, win.level),
			win.placement.tx0,
			win.placement.ty0
		);
		const home = homes[win.chart];
		const from = windowHome(win.placement, home.x, home.y);
		chain.uniforms.home.value[i].set(from.x, from.y);
		link.set(win.chart, win.layer, win.level, 1);
		let loaded = 0;
		for (let slot = 0; slot < SLOTS; slot++) {
			if (isLoaded(store, win.layer, slot)) loaded |= 1 << slot;
		}
		chain.uniforms.loaded.value[i] = loaded;
	}
}
