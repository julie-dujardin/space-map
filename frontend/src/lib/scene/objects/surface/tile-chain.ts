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
	RGFormat,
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
import { TileRefused } from '#lib/fetch/tile-fetch.ts';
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
	tilesApart,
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
 * the ground as it is tall.
 *
 * What is drawn stays until what replaces it is in. A window that the chain no
 * longer wants holds its layer while the new ones load, as far as the layers
 * go (`retire`). A window that follows the camera moves once the tiles of its
 * new line are decoded (`follow`), and a tile of another frame draws until the
 * one due is in. Tiles fade in and out, with soft sides towards a tile that is
 * still to come.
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

/** Windows drawn at once: a layer each, the spare one included. */
export const MAX_DRAWN = MAX_WINDOWS + 1;

/** Tile fetches in flight per chain. */
const MAX_INFLIGHT = 6;

/** Milliseconds a tile takes to fade in, and to fade out. */
const FADE_IN_MS = 450;
const FADE_OUT_MS = 200;

/** Longest step of a fade: the first frame after a rest must not end it. */
const FADE_STEP_MS = 50;

/** Tiles by which a window may lag behind the camera while its next line
 *  loads. Past it, it moves with what is in. */
const MAX_LAG_TILES = 1;

/** Failed fetches after which the pyramid is given up for the session: the
 *  host is down or does not carry it, and the tiers are the fallback. */
const MAX_FAILURES = 4;

/** Seconds a tile may take at its first try. Each later try has twice as
 *  long, up to the limit: on a slow link a tile can need it. */
const FETCH_TIMEOUT_S = 30;
const MAX_TIMEOUT_S = 240;

/** Seconds until a tile that did not come is asked for again, doubled at each try. */
const RETRY_S = 2;
const MAX_RETRY_S = 60;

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
	/** Two frames do not fit side by side, as the clouds of two times: a new one
	 *  blanks the tiles of the last. */
	snapshots?: boolean;
	/** Fetch and decode one tile, south row first: the window is stored north up. */
	load(url: string, signal: AbortSignal): Promise<LoadedTile>;
}

/** A tile of a window, with the key of its picture: another frame has another. */
interface SlotTile {
	key: string;
	x: number;
	y: number;
}

/** One layer of the window texture: a window of one level of one chart. */
interface TileWindow {
	layer: number;
	chart: Chart;
	level: number;
	/** Where it is drawn. */
	placement?: WindowPlacement;
	/** Where it belongs, which it moves to once the tiles there are in. */
	target?: WindowPlacement;
	frame?: number | string;
	/** Place in the chain, finest first; Infinity for one the chain dropped. */
	rank: number;
	/** A dropped window that fades out, and then gives its layer back. */
	leaving: boolean;
	/** The tiles of `target` are in: those that it leaves behind fade out. */
	moving: boolean;
	/** Per slot, the tile of `target`. */
	wants: SlotTile[];
	/** Per slot, the tile whose picture it holds. */
	holds: (SlotTile | undefined)[];
	/** Per slot, how far its tile has faded in. */
	shown: Float32Array;
	/** The fetches in flight, by key. */
	pending: Map<string, AbortController>;
	/** Decoded tiles of `target` outside `placement`, by key. */
	staged: Map<string, LoadedTile>;
}

interface WindowStore {
	/** What its layers hold. */
	kind: TileKind;
	/** Every window, one layer each, and one layer to spare. */
	texture: DataArrayTexture;
	/** The height plane, layer for layer, of a kind with `heights`. */
	heights?: DataArrayTexture;
	/** Slots (`layer · SLOTS + slot`) that are in without their heights. They
	 *  draw, and load again. */
	stale?: Set<number>;
	/** Per layer, a row of slots per tile row. Red is 255 where the tile is in.
	 *  Green is how much of it shows, and 255 where none will come. */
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
	/** Windows of other texels, which take the place of `store` once they are in. */
	next?: WindowStore;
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
		/** The same for the tiles that have faded in. No shader reads it: it
		 *  tells a reader that bakes the windows when to do so again. */
		shown: { value: Int32Array };
		/** Most taps of the anisotropic filter, and a tile's side in pixels. */
		filter: { value: Vector2 };
	};
	/** Chart of the camera's own windows, kept near the line between two. */
	chart?: Chart;
	inflight: number;
	/** Fetches in a row that tell of a host that cannot serve the pyramid. */
	failures: number;
	/** The tiles that did not come, their tries, and when to ask again. */
	failed: Map<string, { tries: number; until: number }>;
	/** The host gave a tile: one that does not come is then the link's fault. */
	answered: boolean;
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

// How much of a tile shows, from the green of the mask, filtered. Nothing does
// along a side or at a corner that it shares with a tile still to come.
float tileShown( float mask ) {
	return smoothstep( 0.75, 1.0, mask );
}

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
			shown: { value: new Int32Array(MAX_DRAWN) },
			filter: { value: new Vector2(1, 1) }
		},
		inflight: 0,
		failures: 0,
		failed: new Map(),
		answered: false,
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
		new Uint8Array(2 * SLOTS * layers),
		WINDOW_TILES,
		WINDOW_TILES,
		layers
	);
	mask.format = RGFormat;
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

function setMask(
	store: WindowStore,
	layer: number,
	slot: number,
	channel: 0 | 1,
	to: number
): void {
	const data = store.mask.image.data as Uint8Array;
	const at = 2 * (layer * SLOTS + slot) + channel;
	if (data[at] === to) return;
	data[at] = to;
	store.mask.needsUpdate = true;
}

function isLoaded(store: WindowStore, layer: number, slot: number): boolean {
	return (store.mask.image.data as Uint8Array)[2 * (layer * SLOTS + slot)] !== 0;
}

/** Say what picture a slot holds now; undefined blanks it. */
function setHeld(
	store: WindowStore,
	win: TileWindow,
	slot: number,
	tile: SlotTile | undefined
): void {
	win.holds[slot] = tile;
	if (!tile) win.shown[slot] = 0;
	setMask(store, win.layer, slot, 0, tile ? 255 : 0);
	store.stale?.delete(win.layer * SLOTS + slot);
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
		store.stale = new Set();
		for (const { layer } of store.windows) {
			for (let slot = 0; slot < SLOTS; slot++) {
				if (isLoaded(store, layer, slot)) store.stale.add(layer * SLOTS + slot);
			}
		}
	}
	return true;
}

/** Whether every tile the chain holds has its heights in. */
export function chainHeightsIn(chain: TileChain): boolean {
	return !!chain.store?.heights && !chain.store.stale?.size;
}

function sameGround(a: SlotTile | undefined, b: SlotTile | undefined): boolean {
	return !!a && !!b && a.x === b.x && a.y === b.y;
}

/** End the loads of a window, and free the tiles that wait to go in it. Only
 *  those that `keep` does not name. */
function dropLoads(win: TileWindow, keep?: ReadonlySet<string>): void {
	for (const [key, abort] of win.pending) {
		if (keep?.has(key)) continue;
		abort.abort();
		win.pending.delete(key);
	}
	for (const [key, loaded] of win.staged) {
		if (keep?.has(key)) continue;
		loaded.release();
		win.staged.delete(key);
	}
}

/** Say where a window belongs, and the frame of its tiles there. */
function aim(
	store: WindowStore,
	win: TileWindow,
	target: WindowPlacement,
	frame: number | string | undefined
): void {
	if (win.target === target && win.frame === frame) return;
	if (store.kind.snapshots && win.frame !== frame) {
		for (let slot = 0; slot < SLOTS; slot++) setHeld(store, win, slot, undefined);
	}
	win.target = target;
	win.frame = frame;
	win.moving = false;
	for (let slot = 0; slot < SLOTS; slot++) {
		const { x, y } = slotTile(target, slot % WINDOW_TILES, Math.floor(slot / WINDOW_TILES));
		win.wants[slot] = { key: `${frame ?? 0}/${win.chart}/${win.level}/${x}/${y}`, x, y };
	}
	dropLoads(win, new Set(win.wants.map((want) => want.key)));
}

/** Give a window's layer back, blank. */
function release(store: WindowStore, win: TileWindow): void {
	dropLoads(win);
	for (let slot = 0; slot < SLOTS; slot++) {
		setHeld(store, win, slot, undefined);
		setMask(store, win.layer, slot, 1, 0);
	}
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

/** What fills the ground of a tile: its picture, the ocean of a sparse
 *  pyramid, or nothing. Undefined while the list of tiles loads. */
function groundHolds(
	tiles: TilesBlock,
	win: TileWindow,
	presence: PresenceLoad,
	tile: { x: number; y: number }
): 'tile' | 'ocean' | 'none' | undefined {
	if (!onChart(win.chart, win.level, tile.x, tile.y)) return 'none';
	if (win.level > tiles.max_level) return patchOf(tiles, win, tile) ? 'tile' : 'none';
	if (!presence.settled) return undefined;
	return presence.settled.has(win.level, tile.x, tile.y) ? 'tile' : 'ocean';
}

/** Whether a tile did not come, and its time to be asked for again has not. */
function setAside(chain: TileChain, key: string): boolean {
	const failed = chain.failed.get(key);
	return !!failed && performance.now() < failed.until;
}

/** Whether every tile of the window is in, or will not come for now. */
function settled(
	chain: TileChain,
	store: WindowStore,
	tiles: TilesBlock,
	win: TileWindow
): boolean {
	const presence = presenceOf(tiles, win);
	if (presence.settled === null) return true;
	if (!win.target || win.placement !== win.target) return false;
	for (let slot = 0; slot < SLOTS; slot++) {
		const want = win.wants[slot];
		if (win.holds[slot]?.key === want.key || setAside(chain, want.key)) continue;
		if (groundHolds(tiles, win, presence, want) !== 'none') return false;
	}
	return true;
}

/** Whether the window is settled, and its tiles have faded in. */
function arrived(
	chain: TileChain,
	store: WindowStore,
	tiles: TilesBlock,
	win: TileWindow
): boolean {
	return (
		settled(chain, store, tiles, win) &&
		win.holds.every((held, slot) => !held || win.shown[slot] === 1)
	);
}

function slotCorner(store: WindowStore, win: TileWindow, slot: number): Vector3 {
	const row = WINDOW_TILES - 1 - Math.floor(slot / WINDOW_TILES);
	const size = store.tileSize;
	return copyAt.set((slot % WINDOW_TILES) * size, row * size, win.layer);
}

/** Copy a tile into its slot, and free it. */
function putTile(
	store: WindowStore,
	win: TileWindow,
	slot: number,
	loaded: LoadedTile,
	renderer: WebGLRenderer
): void {
	const at = slotCorner(store, win, slot);
	renderer.copyTextureToTexture(loaded.texture, store.texture, null, at);
	if (store.heights && loaded.heights) {
		renderer.copyTextureToTexture(loaded.heights, store.heights, null, at);
	}
	setHeld(store, win, slot, win.wants[slot]);
	// A load from before the store took heights.
	if (store.heights && !loaded.heights) {
		(store.stale ??= new Set()).add(win.layer * SLOTS + slot);
	}
	loaded.release();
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
	renderer.copyTextureToTexture(store.ocean, store.texture, null, slotCorner(store, win, slot));
	setHeld(store, win, slot, win.wants[slot]);
}

/** The tile that a slot draws: that of `target` once the window is there. */
function drawnTile(win: TileWindow, slot: number): { x: number; y: number } | undefined {
	if (!win.placement || win.placement === win.target) return win.wants[slot];
	return slotTile(win.placement, slot % WINDOW_TILES, Math.floor(slot / WINDOW_TILES));
}

/** Whether a tile of `target` has its slot in the window as it is drawn. */
function hasSlot(win: TileWindow, slot: number): boolean {
	const drawn = drawnTile(win, slot);
	const want = win.wants[slot];
	return !!drawn && drawn.x === want.x && drawn.y === want.y;
}

/**
 * Move a window to where it belongs: once the tiles that come into it are
 * decoded and those they replace have faded out, or at once where it lags too
 * far behind or has nothing to lose.
 */
function follow(
	chain: TileChain,
	store: WindowStore,
	tiles: TilesBlock,
	win: TileWindow,
	renderer: WebGLRenderer,
	invalidate: () => void
): void {
	const target = win.target!;
	if (win.placement !== target) {
		const presence = presenceOf(tiles, win);
		let gone = true;
		let ready = true;
		for (let slot = 0; slot < SLOTS; slot++) {
			if (hasSlot(win, slot)) continue;
			const want = win.wants[slot];
			if (win.holds[slot] && win.shown[slot] > 0) gone = false;
			if (win.staged.has(want.key) || setAside(chain, want.key)) continue;
			const holds = groundHolds(tiles, win, presence, want);
			if (holds === 'tile' || holds === undefined) ready = false;
		}
		win.moving = ready;
		const lags = !win.placement || tilesApart(win.placement, target) > MAX_LAG_TILES;
		if (!gone && !lags) return;
		win.placement = target;
		win.moving = false;
		for (let slot = 0; slot < SLOTS; slot++) {
			if (win.holds[slot] && !sameGround(win.holds[slot], win.wants[slot])) {
				setHeld(store, win, slot, undefined);
			}
		}
	}
	// One a frame: each is an upload of megabytes.
	for (let slot = 0; slot < SLOTS; slot++) {
		const { key } = win.wants[slot];
		const loaded = win.staged.get(key);
		if (!loaded) continue;
		win.staged.delete(key);
		putTile(store, win, slot, loaded, renderer);
		invalidate();
		return;
	}
}

/** Take the fades of a window `ms` further. False once they are at their ends. */
function fade(store: WindowStore, tiles: TilesBlock, win: TileWindow, ms: number): boolean {
	const presence = presenceOf(tiles, win);
	let busy = false;
	for (let slot = 0; slot < SLOTS; slot++) {
		if (!win.holds[slot]) {
			const tile = drawnTile(win, slot);
			const none = !!tile && groundHolds(tiles, win, presence, tile) === 'none';
			setMask(store, win.layer, slot, 1, none ? 255 : 0);
			continue;
		}
		const out = win.leaving || (win.moving && !hasSlot(win, slot));
		const from = win.shown[slot];
		const to = out ? Math.max(from - ms / FADE_OUT_MS, 0) : Math.min(from + ms / FADE_IN_MS, 1);
		win.shown[slot] = to;
		if (to !== from) busy = true;
		setMask(store, win.layer, slot, 1, Math.round(255 * (1 - (1 - to) ** 2)));
	}
	return busy;
}

/** A tile did not come: set it aside for a while, or for good where the host
 *  refused it. */
function fail(
	chain: TileChain,
	key: string,
	err: unknown,
	timedOut: boolean,
	invalidate: () => void
): void {
	const tries = (chain.failed.get(key)?.tries ?? 0) + 1;
	const refused = err instanceof TileRefused;
	const wait = Math.min(RETRY_S * 2 ** (tries - 1), MAX_RETRY_S) * 1000;
	chain.failed.set(key, { tries, until: refused ? Infinity : performance.now() + wait });
	// A first time-out can be a slow link with many tiles to share it.
	const hostFails = refused || (!chain.answered && (!timedOut || tries > 1));
	if (hostFails && ++chain.failures >= MAX_FAILURES) chain.dead = true;
	// An idle scene draws no frame that would ask again.
	if (!refused) setTimeout(invalidate, wait);
	invalidate();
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
		const want = win.wants[slot];
		if (win.pending.has(want.key) || win.staged.has(want.key)) continue;
		const stale = store.stale?.has(win.layer * SLOTS + slot);
		if (win.holds[slot]?.key === want.key && !stale) continue;
		if (setAside(chain, want.key)) {
			// No picture of this frame will come to take the old one's place.
			const refused = chain.failed.get(want.key)!.until === Infinity;
			if (refused && !stale && win.holds[slot] && hasSlot(win, slot)) {
				setHeld(store, win, slot, undefined);
				invalidate();
			}
			continue;
		}
		const holds = groundHolds(tiles, win, presence, want);
		if (holds === 'ocean' && tiles.ocean && hasSlot(win, slot)) {
			fillOcean(store, tiles.ocean, win, slot, renderer);
			invalidate();
		}
		if (holds !== 'tile') continue;
		let dx = want.x + 0.5 - cx;
		if (win.chart === MAP) dx -= columns * Math.round(dx / columns);
		queue.push({ slot, far: Math.hypot(dx, want.y + 0.5 - cy) });
	}
	queue.sort((a, b) => a.far - b.far);

	for (const { slot } of queue) {
		if (chain.inflight >= MAX_INFLIGHT) return;
		const want = win.wants[slot];
		const { key } = want;
		const abort = new AbortController();
		let timedOut = false;
		const allowed = FETCH_TIMEOUT_S * 2 ** (chain.failed.get(key)?.tries ?? 0);
		const timer = setTimeout(
			() => {
				timedOut = true;
				abort.abort();
			},
			Math.min(allowed, MAX_TIMEOUT_S) * 1000
		);
		win.pending.set(key, abort);
		chain.inflight++;
		const folder = CHART_FOLDER[win.chart];
		// A patch is built apart from its pyramid, and has its own cache token.
		// So have the tiles of the pyramid that it is drawn over.
		const version =
			patchOf(tiles, win, want)?.version ??
			tileVersion(tiles, win.chart, win.level, want.x, want.y);
		const pyramid = { id: tiles.id, version };
		store.kind
			.load(tileUrl(pyramid, folder, win.level, want.x, want.y, win.frame), abort.signal)
			.then((loaded) => {
				// A decode outlives its abort, and the slot may be another tile's by now.
				if (win.pending.get(key) !== abort) {
					loaded.release();
					return;
				}
				chain.answered = true;
				chain.failures = 0;
				chain.failed.delete(key);
				if (hasSlot(win, slot)) putTile(store, win, slot, loaded, renderer);
				else win.staged.set(key, loaded);
				invalidate();
			})
			.catch((err) => {
				// The slot keeps what it has, or the layer below shows through.
				if (win.pending.get(key) === abort) fail(chain, key, err, timedOut, invalidate);
			})
			.finally(() => {
				clearTimeout(timer);
				chain.inflight--;
				if (win.pending.get(key) === abort) win.pending.delete(key);
			});
	}
}

function switchOff(chain: TileChain): void {
	for (const link of chain.uniforms.window.value) link.w = 0;
}

function disposeStore(store: WindowStore | undefined): void {
	if (!store) return;
	for (const win of store.windows) dropLoads(win);
	store.texture.dispose();
	store.heights?.dispose();
	store.mask.dispose();
	store.ocean?.dispose();
}

/** Free a chain's windows. Its uniforms stay, switched off. */
export function disposeChain(chain: TileChain): void {
	switchOff(chain);
	disposeStore(chain.store);
	disposeStore(chain.next);
	chain.store = undefined;
	chain.next = undefined;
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
	chain.answered = false;
	chain.dead = false;
}

/** Whether the chain is at rest: every tile of its windows is in, or will not
 *  come for now, and nothing fades.
 *  A chain that draws no window has nothing to wait for. */
export function chainSettled(chain: TileChain, tiles: TilesBlock): boolean {
	const store = chain.store;
	if (!store || chain.dead || chain.uniforms.window.value[0].w === 0) return true;
	if (chain.next) return false;
	return store.windows.every((win) => win.rank !== Infinity && arrived(chain, store, tiles, win));
}

const NO_PATCHES: readonly TilePatch[] = [];

/** The patches in the tiles that the chain draws. The same list as long as
 *  no tile comes or goes. */
export function shownPatches(chain: TileChain, tiles: TilesBlock): readonly TilePatch[] {
	const store = chain.store;
	if (!store || chain.uniforms.window.value[0].w === 0) return NO_PATCHES;
	if (store.patches) return store.patches;
	const found = new Set<TilePatch>();
	for (const { holds, chart, level } of store.windows) {
		for (const tile of holds) {
			if (!tile) continue;
			for (const patch of patchesInTile(tiles, chart, level, tile.x, tile.y)) found.add(patch);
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

/** The windows that have all their tiles, as far as those come. */
function wholeOf(chain: TileChain, store: WindowStore, tiles: TilesBlock): TileWindow[] {
	return store.windows.filter((win) => settled(chain, store, tiles, win));
}

/** The finest level of `windows`, 0 without any. */
function finestOf(windows: readonly TileWindow[]): number {
	return windows.reduce((finest, win) => Math.max(finest, win.level), 0);
}

/** Of the windows that the chain dropped, the one that stands in for the new
 *  ones best: whole if one is, and then the finest. */
function bestOf(
	chain: TileChain,
	store: WindowStore,
	tiles: TilesBlock,
	dropped: readonly TileWindow[]
): TileWindow | undefined {
	const score = (win: TileWindow): number => {
		const held = win.holds.filter(Boolean).length;
		return (settled(chain, store, tiles, win) ? SLOTS + 1 : held) * 64 + win.level;
	};
	return dropped.reduce<TileWindow | undefined>(
		(best, win) => (!best || score(win) > score(best) ? win : best),
		undefined
	);
}

/**
 * Rank the windows by the chain's `links`, and let go of those it dropped: all
 * of them once the chain is in, and before that only as many as the links
 * without a window need layers. The coarsest go first, and the best one stays
 * until a finer one is in.
 *
 * Some go at once: a window that the one of its level on another chart
 * replaced, one finer than the screen's `level`, which weighs nothing, and one on
 * the other pole's `cap`.
 */
function retire(
	chain: TileChain,
	store: WindowStore,
	tiles: TilesBlock,
	links: readonly { chart: Chart; level: number }[],
	level: number,
	cap: Chart,
	frame: number | string | undefined
): void {
	const windowOf = (link: { chart: Chart; level: number }) =>
		store.windows.find((win) => win.chart === link.chart && win.level === link.level);
	const inChain = links.map(windowOf);
	const isIn = (win: TileWindow | undefined) => !!win && arrived(chain, store, tiles, win);
	const replaced: TileWindow[] = [];
	const dropped: TileWindow[] = [];

	store.windows = store.windows.filter((win) => {
		const rank = inChain.indexOf(win);
		if (rank >= 0) {
			win.rank = rank;
			win.leaving = false;
			return true;
		}
		if (win.rank !== Infinity) dropLoads(win);
		win.rank = Infinity;
		const heir = links.findIndex((link) => link.level === win.level);
		const past =
			(win.chart !== MAP && win.chart !== cap) ||
			(!!store.kind.snapshots && win.frame !== frame) ||
			(heir >= 0 ? isIn(inChain[heir]) : win.level > level);
		if (past || (win.leaving && win.shown.every((shown) => shown === 0))) {
			release(store, win);
			return false;
		}
		if (!win.leaving) (heir >= 0 ? replaced : dropped).push(win);
		return true;
	});

	const missing = inChain.filter((win) => !win).length;
	if (!missing && inChain.every(isIn)) {
		for (const win of dropped) win.leaving = true;
		return;
	}
	const due = store.windows.filter((win) => win.leaving).length;
	let short = missing - store.free.length - due;
	const best = bestOf(chain, store, tiles, dropped);
	const spare = dropped.filter((win) => win !== best).sort((a, b) => a.level - b.level);
	if (best && inChain.some((win) => isIn(win) && win!.level > best.level)) spare.push(best);
	for (const win of spare) if (short-- > 0) win.leaving = true;
	// No layer will come free by itself: the links that have a window are in.
	const stuck = missing > 0 && !store.free.length && !store.windows.some((win) => win.leaving);
	if (stuck && inChain.every((win) => !win || isIn(win))) {
		const last = best ?? replaced[0];
		if (last) last.leaving = true;
	}
}

/**
 * Per-frame: keep the chain's windows on the ground in view. `over` is the
 * point they centre on (`groundInView`), as a direction in the body's frame,
 * and `level` the level the screen needs there. Up to `count` windows are held,
 * and one layer more for a window on its way out. `radius` is that of the mesh,
 * in its own frame, and `horizon` is `horizonOf` the body. `frame` is that of a
 * map with frames, from 1, or the id of a cloud snapshot.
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
		(chain.next ?? chain.store)?.windows
			.filter((win) => win.rank !== Infinity)
			.map((win) => win.chart),
		around
	);
	const now = performance.now();
	const passed = Math.min(now - chain.lastUsed, FADE_STEP_MS);
	chain.lastUsed = now;

	// A layer is as large at every level, so a far body, which wants few
	// windows, starts with layers for those and a spare. Once it wants more,
	// the store takes all that `count` may want at once: a growth holds both
	// stores for a moment, and should come once.
	const full = count + 1;
	if (chain.store && chain.store.texture.image.depth > full) disposeChain(chain);
	if (chain.store && !swapHeights(chain.store, chain.kind)) {
		// Other texels: the windows that hold them load beside those drawn.
		if (chain.next && chain.next.kind !== chain.kind) {
			disposeStore(chain.next);
			chain.next = undefined;
		}
		chain.next ??= createStore(chain.kind, tiles.tile_size, full);
	} else if (chain.next) {
		disposeStore(chain.next);
		chain.next = undefined;
	}
	let layers = links.length + 1;
	const held = chain.store;
	if (
		held &&
		!chain.next &&
		held.texture.image.depth < layers &&
		!growStore(held, full, renderer)
	) {
		disposeChain(chain);
		layers = full;
	}
	let store = (chain.store ??= createStore(chain.kind, tiles.tile_size, layers));
	const filling = chain.next ?? store;
	retire(chain, filling, tiles, links, level, cap, frame);

	// Coarsest first, to place and to load: it covers the most ground for the bytes.
	for (let i = links.length - 1; i >= 0; i--) {
		const link = links[i];
		let win = filling.windows.find((one) => one.rank === i);
		if (!win) {
			const layer = filling.free.pop();
			// Every layer is held: see `retire`.
			if (layer === undefined) continue;
			win = {
				layer,
				...link,
				rank: i,
				leaving: false,
				moving: false,
				wants: [],
				holds: new Array(SLOTS).fill(undefined),
				shown: new Float32Array(SLOTS),
				pending: new Map(),
				staged: new Map()
			};
			filling.windows.push(win);
		}
		const point = chartPoint(link.chart, over.x, over.y, over.z);
		aim(filling, win, placeWindow(link.chart, link.level, point.x, point.y, win.target), frame);
		follow(chain, filling, tiles, win, renderer, invalidate);
		pump(chain, filling, tiles, win, point.x, point.y, renderer, invalidate);
	}
	for (const win of filling.windows) if (fade(filling, tiles, win, passed)) invalidate();

	if (chain.next) {
		const isIn = filling.windows.filter((win) => arrived(chain, filling, tiles, win));
		const drawn = store.windows.some((win) => win.holds.some(Boolean));
		const asFine = finestOf(isIn) >= finestOf(wholeOf(chain, store, tiles));
		if (isIn.length === links.length || (asFine && (isIn.length > 0 || !drawn))) {
			disposeStore(store);
			chain.store = store = filling;
			chain.next = undefined;
		}
	}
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
		let shown = 0;
		for (let slot = 0; slot < SLOTS; slot++) {
			if (win.holds[slot]) loaded |= 1 << slot;
			if (win.shown[slot] === 1) shown |= 1 << slot;
		}
		chain.uniforms.loaded.value[i] = loaded;
		chain.uniforms.shown.value[i] = shown;
	}
}
