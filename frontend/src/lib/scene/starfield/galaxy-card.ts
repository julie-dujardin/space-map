/**
 * The level-2 card of a galaxy: its image (`docs/export-format/extrasolar.md`,
 * "Images") on a flat quad in its own plane, drawn when its half-light
 * diameter passes CARD_FROM_PX. A galaxy has a small card file, fetched
 * first, and a full-resolution map where that is finer, fetched once a
 * texel of the card spans MAP_FROM_TEXEL_PX: the card would be magnified.
 * The files are lossless WebP in the image tree that the galaxy tree's
 * `image` entry names.
 *
 * A file's bytes are codes, not colours: the decode takes them as stored,
 * with no colour conversion, and the file has no alpha to premultiply. A
 * browser that adds noise to canvas reads (Brave, Firefox with
 * `resistFingerprinting`) moves some codes.
 *
 * The card takes its light from the galaxy's sprite, from CARD_FROM_PX to
 * CARD_FULL_PX, so the total stays the same: the sprite's. Each texel draws its share of that total and its own colour
 * (`galaxyLight` of its rest g − r), so the colour and dimming at a distance
 * are the point's.
 *
 * A disc's image is face-on: its card lies in the plane of the shape row,
 * whose geometry the bake took, x on the image's position angle. A thin disc
 * is exact below about 75° of tilt from the camera, so the card hands its
 * light back to the sprite from DISC_VIEW_DEG. An edge-on image, or a
 * spheroid's, is the galaxy as seen from Earth: its card faces Earth, and
 * hands back from SKY_VIEW_DEG off Earth's line of sight, where the sprite
 * draws the spheroid's projection.
 *
 * A warped disc's image (format 2, with `rings`) is drawn on a polar mesh
 * clipped to the map, each vertex where the bake took its texel's light from
 * (`ringSheet`): in the plane of the rings at its radius, tilted to the
 * row's near side. A texel holds the light of the sky it covers through the
 * rings, and the mesh gives it that area on screen, so the fragment's
 * texels per pixel need no other factor.
 *
 * A disc with `dust` holds its face-on V extinction in blue, per unit of
 * disc area. Its light is as seen from Earth, so each texel is dimmed by the
 * dust layer's transmission toward the camera over that toward Earth (the
 * shader's `dustRatio`, the data code's `images.view_ratio`), both through
 * the drawn sheet's normal scaled to the sheet's area per unit of disc: from
 * Earth the depth is the measured one and the factor 1. That replaces the
 * row's tilt dimming, which would count the dust twice.
 */

import {
	AddEquation,
	BufferAttribute,
	BufferGeometry,
	ClampToEdgeWrapping,
	CustomBlending,
	DataTexture,
	DataUtils,
	DoubleSide,
	HalfFloatType,
	LinearFilter,
	LinearMipmapLinearFilter,
	Mesh,
	OneFactor,
	OneMinusDstColorFactor,
	RGBAFormat,
	RGFormat,
	ShaderMaterial,
	Vector2,
	Vector3,
	Vector4,
	type IUniform,
	type Object3D
} from 'three';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';
import {
	ExtrasolarStaleError,
	ExtrasolarStatusError,
	extrasolarAllowed,
	extrasolarPath,
	extrasolarPermanent,
	extrasolarUrl,
	type ExtrasolarCredit,
	type GalaxyImages
} from '#lib/fetch/extrasolar/files.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import { extractEmbeddedImageMetadata } from '#lib/fetch/objects/images.ts';
import { clampToFarGlsl } from '#lib/scene/setup/depth-mode.ts';
import { GALAXY_LIGHT_GLSL, NO_REST_COLOUR, TYPICAL_REST_GR } from './galaxy-light';
import { GALAXY_SHAPE_GLSL, galaxyViewTexture } from './galaxy-shape';
import {
	DOT_LIGHT,
	DOT_PX,
	galaxyLightUniforms,
	STAR_DOT_GLSL,
	STAR_FADE_GLSL,
	type StarUniforms
} from './material';
import { PC_SCENE, type Vec3 } from './tree';

/** Half-light diameter (CSS px) where the image loads. */
export const CARD_FETCH_PX = 16;
/** Half-light radii past which no card reaches: one farther off the view is not fetched. */
export const CARD_REACH = 8;
/** Where the card starts to take the sprite's light, and where it holds all of it. */
export const CARD_FROM_PX = 32;
export const CARD_FULL_PX = 48;
/** Tilt from the camera (deg) over which a disc's card hands back to the sprite. */
export const DISC_VIEW_DEG: readonly [number, number] = [70, 80];
/** Angle off Earth's line of sight (deg) over which an edge-on card hands back. */
export const SKY_VIEW_DEG: readonly [number, number] = [10, 25];
/** Fade-in of a card whose image just came. */
export const CARD_FADE_MS = 400;
/** CSS px a texel of the card spans where its map loads and takes over, and
 *  under which the card takes back. */
export const MAP_FROM_TEXEL_PX = 1;
export const MAP_UNTIL_TEXEL_PX = 0.5;
/** Images kept, and loads at once. */
const KEPT_IMAGES = 6;
const IMAGE_LOADS = 2;
/** An image unwanted for this long can go. */
const KEEP_MS = 2000;
/** Formats this client reads: 2 adds the rings of a warped disc. */
const FORMATS = [1, 2];
/** A warped card's mesh: its spokes, and its steps in radius between two
 *  rings that differ. The map is linear on a circle and inside or outside
 *  the rings, so only those steps bend it: on the rings of M 31 and M 33
 *  an edge's middle is within 0.3″ of the bake's map. */
export const WARP_SPOKES = 256;
export const WARP_STEPS = 4;
const ARCSEC = Math.PI / 648_000;
/** Gauss–Legendre points and weights on [0, 1] of `dustTransmission`, as
 *  the data code's `images.transmission` takes them: 8 hold it to 0.25 %
 *  for depths to 50. Symmetric about ½. */
const DUST_POINTS = [
	0.019855072, 0.101666761, 0.237233795, 0.408282679, 0.591717321, 0.762766205, 0.898333239,
	0.980144928
];
const DUST_WEIGHTS = [0.050614268, 0.111190517, 0.156853323, 0.181341892];
/** Optical depth per magnitude. */
const TAU_PER_MAG = Math.LN10 / 2.5;
/** The least |cos| of a line of sight to the dust layer (`dustRatio`). */
const DUST_LEAST_COS = 1e-3;

/** The metadata inside an image. */
export interface CardMeta {
	format: number;
	token: string;
	id: number;
	/** `card`: the small file; `map`: the full resolution. */
	kind: 'card' | 'map';
	/** `disc`: face-on, x on the major axis. `sky`: as seen from Earth, x on the
	 *  major axis and y on the minor. */
	frame: 'disc' | 'sky';
	/** Texels across x and y. */
	size: [number, number];
	/** A card's map's size; null where the card is the map. */
	map_size?: [number, number] | null;
	half_arcsec: [number, number];
	position_angle: number;
	/** Null for a spheroid. */
	inclination: number | null;
	rings?: Rings;
	rings_reference_arcsec?: number;
	/** The work the rings are from: its credit, licence and page. */
	rings_credit?: CardWork;
	light: { log_range: [number, number] };
	colour: { range: [number, number] };
	dust?: CardDust;
	distribution: string;
	/** The survey of the pixels: its name, credit line, licence and terms page. */
	source: string;
	credit: string;
	license: string;
	credit_url: string;
}

/** A work that a card's data is from: its credit, licence and page. */
export interface CardWork {
	credit: string;
	license: string;
	credit_url: string;
}

/** A warped disc's tilted rings: radius (arcsec in the disc), position
 *  angle and inclination (deg) each, by radius. */
export type Rings = [number, number, number][];

/** A disc's own dust: blue is face-on A_V = hi (blue / 255)², hi =
 *  `range[1]`; the layer's scale height is `height_ratio` of the stars'. */
export interface CardDust {
	height_ratio: number;
	range: [number, number];
	/** Each work of the dust map. */
	credits: CardWork[];
}

/** A decoded image: light per texel (V, of the image's flux unit), rest
 *  g − r and, with dust, face-on A_V; row 0 at −y. */
export interface CardPixels {
	meta: CardMeta;
	light: Float32Array;
	colour: Float32Array;
	dust: Float32Array | null;
}

export interface CardImage {
	meta: CardMeta;
	/** Half float: the light over the brightest texel's, then it times the
	 *  rest g − r and, with dust (RGBA), times the face-on A_V, so a mip's
	 *  colour and dust are weighted by light. RG without dust. */
	texture: DataTexture;
	/** Sum of the texture's light over the base level. */
	sum: number;
	bytes: number;
}

/** An image file that no client of this format can read. */
export class CardFormatError extends Error {
	constructor(message: string, options?: ErrorOptions) {
		super(message, options);
		this.name = 'CardFormatError';
	}
}

/** A 2D context to read pixels back from. It is off the page where the
 *  browser can make one; Safari before 16.4 can not. */
function readbackContext(
	width: number,
	height: number
): OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D | null {
	if (typeof OffscreenCanvas !== 'undefined') {
		const context = new OffscreenCanvas(width, height).getContext('2d', {
			willReadFrequently: true
		});
		if (context) return context;
	}
	const canvas = document.createElement('canvas');
	canvas.width = width;
	canvas.height = height;
	return canvas.getContext('2d', { willReadFrequently: true });
}

/** The RGBA bytes of a WebP file as stored. */
async function decodeWebp(
	bytes: Uint8Array
): Promise<{ data: Uint8ClampedArray; width: number; height: number }> {
	const bitmap = await createImageBitmap(new Blob([bytes as BlobPart], { type: 'image/webp' }), {
		premultiplyAlpha: 'none',
		colorSpaceConversion: 'none'
	});
	try {
		const { width, height } = bitmap;
		const context = readbackContext(width, height);
		if (!context) throw new Error('no 2d canvas');
		context.globalCompositeOperation = 'copy';
		context.drawImage(bitmap, 0, 0);
		return { data: context.getImageData(0, 0, width, height).data, width, height };
	} finally {
		bitmap.close();
	}
}

/** Decode an image file. */
export async function decodeCard(bytes: Uint8Array): Promise<CardPixels> {
	const meta = extractEmbeddedImageMetadata<CardMeta>(bytes);
	if (!meta || !FORMATS.includes(meta.format))
		throw new CardFormatError(`image format ${meta?.format}, not ${FORMATS.join(' or ')}`);
	const { data, width, height } = await decodeWebp(bytes).catch((err: unknown) => {
		throw new CardFormatError('not a WebP image', { cause: err });
	});
	if (width !== meta.size[0] || height !== meta.size[1]) {
		throw new CardFormatError(`image of ${width} × ${height}, metadata ${meta.size.join(' × ')}`);
	}
	const [lo, hi] = meta.light.log_range;
	const [c0, c1] = meta.colour.range;
	const light = new Float32Array(width * height);
	const colour = new Float32Array(width * height);
	const deepest = meta.dust?.range[1];
	const dust = deepest === undefined ? null : new Float32Array(width * height);
	for (let i = 0; i < light.length; i++) {
		const code = data[4 * i];
		light[i] = code > 0 ? 10 ** (lo + ((code - 1) / 254) * (hi - lo)) : 0;
		colour[i] = c0 + (data[4 * i + 1] / 255) * (c1 - c0);
		if (dust) dust[i] = deepest! * (data[4 * i + 2] / 255) ** 2;
	}
	return { meta, light, colour, dust };
}

/** Box weights from `n` texels to `max(n >> 1, 1)`, each over r = n / m of
 *  them, so that every texel counts and the centre holds. */
function boxWeights(n: number): { start: number; weights: number[] }[] {
	const m = Math.max(n >> 1, 1);
	const r = n / m;
	const out = [];
	for (let i = 0; i < m; i++) {
		const a = i * r;
		const b = (i + 1) * r;
		const start = Math.floor(a);
		const weights = [];
		for (let j = start; j < Math.ceil(b - 1e-9); j++) {
			weights.push((Math.min(b, j + 1) - Math.max(a, j)) / r);
		}
		out.push({ start, weights });
	}
	return out;
}

/** A level of `n` interleaved channels, reduced to its next mip by area. */
function nextMip(level: Float32Array, width: number, height: number, n: number) {
	const xs = boxWeights(width);
	const ys = boxWeights(height);
	const w = xs.length;
	const h = ys.length;
	const across = new Float32Array(n * w * height);
	for (let y = 0; y < height; y++) {
		xs.forEach(({ start, weights }, x) => {
			for (let c = 0; c < n; c++) {
				let total = 0;
				weights.forEach((k, j) => (total += k * level[n * (y * width + start + j) + c]));
				across[n * (y * w + x) + c] = total;
			}
		});
	}
	const next = new Float32Array(n * w * h);
	ys.forEach(({ start, weights }, y) => {
		for (let x = 0; x < w; x++) {
			for (let c = 0; c < n; c++) {
				let total = 0;
				weights.forEach((k, j) => (total += k * across[n * ((start + j) * w + x) + c]));
				next[n * (y * w + x) + c] = total;
			}
		}
	});
	return { next, w, h };
}

/** The texture of decoded pixels, its mips the means of the level above. */
export function cardImage(pixels: CardPixels): CardImage {
	const { meta, light, colour, dust } = pixels;
	let [width, height] = meta.size;
	const n = dust ? 4 : 2;
	let brightest = 0;
	for (const v of light) brightest = Math.max(brightest, v);
	let level = new Float32Array(n * width * height);
	let sum = 0;
	for (let i = 0; i < light.length; i++) {
		const f = brightest > 0 ? light[i] / brightest : 0;
		level[n * i] = f;
		level[n * i + 1] = f * colour[i];
		if (dust) level[n * i + 2] = f * dust[i];
		sum += f;
	}
	const mipmaps = [];
	let bytes = 0;
	for (;;) {
		const half = new Uint16Array(level.length);
		for (let i = 0; i < level.length; i++) half[i] = DataUtils.toHalfFloat(level[i]);
		mipmaps.push({ data: half, width, height });
		bytes += half.byteLength;
		if (width === 1 && height === 1) break;
		const { next, w, h } = nextMip(level, width, height, n);
		level = next;
		width = w;
		height = h;
	}
	const base = mipmaps[0];
	const format = dust ? RGBAFormat : RGFormat;
	const texture = new DataTexture(base.data, base.width, base.height, format, HalfFloatType);
	texture.mipmaps = mipmaps;
	texture.generateMipmaps = false;
	texture.minFilter = LinearMipmapLinearFilter;
	texture.magFilter = LinearFilter;
	texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
	texture.flipY = false;
	texture.needsUpdate = true;
	return { meta, texture, sum, bytes };
}

/** A galaxy row as its card needs it, in the frame of its node's mesh (tree
 *  units from the node's origin). */
export interface CardRow {
	origin: Vec3;
	centre: Vec3;
	mag: number;
	restColour: number;
	/** The shape row's normal (tree axes; an elliptical's major axis) and, in
	 *  w, the bulge share where the tilt dims the light, else −1. */
	tilt: [number, number, number, number];
	elliptical: boolean;
	radiusPc: number;
}

/** The axes a card's vertices and their normals are given on (tree units),
 *  and its normal. A flat card's vertices are ±1 on x and y, half its size,
 *  its z the normal (a sky card's 0); a warped disc's are arcsec east,
 *  north and away from Earth (`ringSheet`). `near` is the row's near side,
 *  +1 where the disc at the sky's minor axis (PA + 90°) is the nearer. */
export interface CardAxes {
	x: Vec3;
	y: Vec3;
	z: Vec3;
	normal: Vec3;
	near: number;
}

const cross = (a: Vec3, b: Vec3): Vec3 => [
	a[1] * b[2] - a[2] * b[1],
	a[2] * b[0] - a[0] * b[2],
	a[0] * b[1] - a[1] * b[0]
];
const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const scaled = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
const unit = (a: Vec3): Vec3 => scaled(a, 1 / Math.hypot(...a));

/** Whether a card is drawn through its rings. */
const warped = (meta: CardMeta, elliptical: boolean) =>
	meta.frame === 'disc' && !elliptical && !!meta.rings?.length;

/** The dust that dims a card's texels: a disc's, not an elliptical's. */
const cardDust = (meta: CardMeta, elliptical: boolean) =>
	meta.frame === 'disc' && !elliptical ? meta.dust : undefined;

/**
 * The axes of a card at `at` (tree units from the barycentre) for a row. A
 * disc's card lies in the plane of the row's `normal`, as `structure.py`
 * builds it: x the image's position angle on the sky, brought into that
 * plane, and y the normal × x. A sky card, and an elliptical's (whose
 * vector is no normal), faces Earth. A warped disc's vertices are on the
 * sky's axes; its normal stays the row's, the plane of its inner disc.
 */
export function cardAxes(meta: CardMeta, at: Vec3, normal: Vec3, elliptical: boolean): CardAxes {
	const distance = Math.hypot(...at);
	const sight = scaled(at, 1 / distance);
	const pole: Vec3 = Math.abs(sight[2]) < 1 - 1e-12 ? [0, 0, 1] : [1, 0, 0];
	const north = unit(cross(cross(sight, pole), sight));
	const east = cross(north, sight);
	const pa = meta.position_angle * (Math.PI / 180);
	const major: Vec3 = [0, 1, 2].map(
		(k) => Math.cos(pa) * north[k] + Math.sin(pa) * east[k]
	) as Vec3;
	const minor: Vec3 = [0, 1, 2].map(
		(k) => -Math.sin(pa) * north[k] + Math.cos(pa) * east[k]
	) as Vec3;
	const half = meta.half_arcsec.map((h) => h * ARCSEC * distance);
	const none: Vec3 = [0, 0, 0];
	if (meta.frame === 'sky' || elliptical) {
		return {
			x: scaled(major, half[0]),
			y: scaled(minor, half[1]),
			z: none,
			normal: scaled(sight, -1),
			near: 1
		};
	}
	const n = unit(normal);
	// `structure.orientation`: n = −cos i · sight − near · sin i · minor.
	const near = dot(n, minor) > 0 ? -1 : 1;
	if (warped(meta, elliptical)) {
		const k = ARCSEC * distance;
		return { x: scaled(east, k), y: scaled(north, k), z: scaled(sight, k), normal: n, near };
	}
	const x = unit([0, 1, 2].map((k) => major[k] - dot(major, n) * n[k]) as Vec3);
	return { x: scaled(x, half[0]), y: scaled(cross(n, x), half[1]), z: n, normal: n, near };
}

/** A point of a warped disc's sheet and the sheet's normal there. */
export interface SheetPoint {
	point: Vec3;
	/** ∂point/∂x × ∂point/∂y: its length is the sheet's area per unit of disc. */
	normal: Vec3;
}

/**
 * The sheet of a warped card through `rings`: where its disc point (x, y)
 * (arcsec, x on the major axis) lies, as the bake's `images.ring_map` took
 * its light from there, in arcsec east, north and away from Earth. At disc
 * radius R the point is in the plane of the rings at R (position angle and
 * inclination linear in R between rings, held past the last), whose side at
 * the sky's minor axis is the nearer where `near` is +1. The rate along R
 * is the one of `ring_map`'s ring segment, so the normal's component along
 * Earth's line is the bake's sky area per unit of disc.
 */
export function ringSheet(rings: Rings, near: number): (x: number, y: number) => SheetPoint {
	const r = rings.map((ring) => ring[0]);
	const t = rings.map((ring) => ring[1] * (Math.PI / 180));
	const i = rings.map((ring) => ring[2] * (Math.PI / 180));
	const last = rings.length - 1;
	return (x, y) => {
		const radius = Math.hypot(x, y);
		let k = 0;
		while (k + 1 < last && r[k + 1] <= radius) k++;
		const span = r[k + 1] - r[k];
		const along = Math.min(Math.max((radius - r[k]) / span, 0), 1);
		const inside = radius < r[last];
		const turn = inside ? (t[k + 1] - t[k]) / span : 0;
		const bend = inside ? (i[k + 1] - i[k]) / span : 0;
		const pa = t[k] + along * (t[k + 1] - t[k]);
		const tilt = i[k] + along * (i[k + 1] - i[k]);
		const [st, ct, si, ci] = [Math.sin(pa), Math.cos(pa), Math.sin(tilt), Math.cos(tilt)];
		// How the point moves with R at a fixed (x, y), as the rings turn and tilt.
		const outward: Vec3 = [
			turn * (x * ct - y * ci * st) - y * si * bend * ct,
			-turn * (x * st + y * ci * ct) + y * si * bend * st,
			-near * y * ci * bend
		];
		const [ux, uy] = radius > 0 ? [x / radius, y / radius] : [0, 0];
		const dx: Vec3 = [st + outward[0] * ux, ct + outward[1] * ux, outward[2] * ux];
		const dy: Vec3 = [
			ci * ct + outward[0] * uy,
			-ci * st + outward[1] * uy,
			-near * si + outward[2] * uy
		];
		return {
			point: [x * st + y * ci * ct, x * ct - y * ci * st, -near * y * si],
			normal: cross(dx, dy)
		};
	};
}

/** The radii of a warped card's mesh: its rings', WARP_STEPS between two
 *  that differ, up to `corner`, the map's. */
function warpRadii(rings: Rings, corner: number): number[] {
	const out: number[] = [];
	for (let k = 1; k < rings.length && rings[k - 1][0] < corner; k++) {
		const [[r0, pa0, i0], [r1, pa1, i1]] = [rings[k - 1], rings[k]];
		const steps = pa0 === pa1 && i0 === i1 ? 1 : WARP_STEPS;
		for (let s = 1; s <= steps && out.at(-1) !== corner; s++) {
			out.push(Math.min(r0 + ((r1 - r0) * s) / steps, corner));
		}
	}
	if (out.at(-1) !== corner) out.push(corner);
	return out;
}

type Point2 = [number, number];

/** The part of a convex polygon of disc points with |x| ≤ hx and |y| ≤ hy. */
function clipToMap(polygon: Point2[], hx: number, hy: number): Point2[] {
	let out = polygon;
	for (const [axis, sign, limit] of [
		[0, 1, hx],
		[0, -1, hx],
		[1, 1, hy],
		[1, -1, hy]
	]) {
		const given = out;
		out = [];
		given.forEach((a, k) => {
			const b = given[(k + 1) % given.length];
			const [inA, inB] = [limit - sign * a[axis], limit - sign * b[axis]];
			if (inA >= 0) out.push(a);
			if (inA * inB < 0) {
				const t = inA / (inA - inB);
				out.push([a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]);
			}
		});
	}
	return out;
}

/** A warped disc's mesh: WARP_SPOKES spokes over `warpRadii`, clipped to
 *  the map, each vertex on `ringSheet`, with its normal if `normals`. */
function warpedGeometry(meta: CardMeta, near: number, normals: boolean): BufferGeometry {
	const rings = meta.rings!;
	const [hx, hy] = meta.half_arcsec;
	const radii = warpRadii(rings, Math.hypot(hx, hy));
	const sheet = ringSheet(rings, near);
	const position: number[] = [];
	const normal: number[] = [];
	const uv: number[] = [];
	const index: number[] = [];
	const add = ([x, y]: Point2) => {
		const { point, normal: n } = sheet(x, y);
		position.push(...point);
		if (normals) normal.push(...n);
		uv.push(0.5 + x / (2 * hx), 0.5 + y / (2 * hy));
		return uv.length / 2 - 1;
	};
	// A node is its radius's index (−1 the centre) and its spoke.
	const at = ([k, j]: Point2): Point2 => {
		const r = k < 0 ? 0 : radii[k];
		const angle = (2 * Math.PI * j) / WARP_SPOKES;
		return [r * Math.cos(angle), r * Math.sin(angle)];
	};
	const nodes = new Map<number, number>();
	const node = (n: Point2) => {
		const key = n[0] < 0 ? -1 : n[0] * WARP_SPOKES + (n[1] % WARP_SPOKES);
		let id = nodes.get(key);
		if (id === undefined) nodes.set(key, (id = add(at(n))));
		return id;
	};
	const triangle = (...corners: Point2[]) => {
		const points = corners.map(at);
		if (points.every(([x, y]) => Math.abs(x) <= hx && Math.abs(y) <= hy)) {
			index.push(...corners.map(node));
			return;
		}
		const ids = clipToMap(points, hx, hy).map(add);
		for (let m = 1; m + 1 < ids.length; m++) index.push(ids[0], ids[m], ids[m + 1]);
	};
	for (let j = 0; j < WARP_SPOKES; j++) {
		triangle([-1, 0], [0, j], [0, j + 1]);
		for (let k = 0; k + 1 < radii.length; k++) {
			triangle([k, j], [k, j + 1], [k + 1, j]);
			triangle([k + 1, j], [k, j + 1], [k + 1, j + 1]);
		}
	}
	const geometry = new BufferGeometry();
	geometry.setAttribute('position', new BufferAttribute(new Float32Array(position), 3));
	if (normals) geometry.setAttribute('normal', new BufferAttribute(new Float32Array(normal), 3));
	geometry.setAttribute('uv', new BufferAttribute(new Float32Array(uv), 2));
	geometry.setIndex(index);
	return geometry;
}

/** The mesh of a card: a quad, or a warped disc's through its rings
 *  (`ringSheet`), each vertex with the texture coordinate of its texel and,
 *  for a card that its dust dims (`cardDust`), the sheet's normal there, on
 *  the card's axes. */
export function cardGeometry(meta: CardMeta, axes: CardAxes, elliptical: boolean): BufferGeometry {
	const normals = !!cardDust(meta, elliptical);
	if (warped(meta, elliptical)) return warpedGeometry(meta, axes.near, normals);
	const geometry = new BufferGeometry();
	geometry.setAttribute(
		'position',
		new BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, -1, 1, 0, 1, 1, 0]), 3)
	);
	if (normals) {
		geometry.setAttribute(
			'normal',
			new BufferAttribute(new Float32Array([0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1]), 3)
		);
	}
	geometry.setAttribute('uv', new BufferAttribute(new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), 2));
	geometry.setIndex([0, 1, 2, 2, 1, 3]);
	return geometry;
}

const smoothstep = (a: number, b: number, x: number) => {
	const t = Math.min(Math.max((x - a) / (b - a), 0), 1);
	return t * t * (3 - 2 * t);
};

/** Share of a galaxy's light in its card at half-light diameter `px`, seen
 *  along `sight` (unit, camera to galaxy) with the card's `axes`, `sinceMs`
 *  after its image came. Earth's line of sight is `earth` (unit). */
export function cardShare(
	frame: CardMeta['frame'],
	px: number,
	sight: Vec3,
	axes: CardAxes,
	earth: Vec3,
	sinceMs: number
): number {
	const size = smoothstep(CARD_FROM_PX, CARD_FULL_PX, px);
	const deg = (c: number) => (Math.acos(Math.min(Math.max(c, -1), 1)) * 180) / Math.PI;
	const view =
		frame === 'sky'
			? 1 - smoothstep(SKY_VIEW_DEG[0], SKY_VIEW_DEG[1], deg(dot(sight, earth)))
			: 1 - smoothstep(DISC_VIEW_DEG[0], DISC_VIEW_DEG[1], deg(Math.abs(dot(sight, axes.normal))));
	return size * view * smoothstep(0, 1, sinceMs / CARD_FADE_MS);
}

/** The points of the shader's `dustTransmission` for a layer of
 *  `heightRatio`: u^(1/ζ), the share of the column over a star at
 *  e^(−|z|/h) = u, times 2. */
export function dustNodes(heightRatio: number): number[] {
	return DUST_POINTS.map((u) => u ** (1 / heightRatio));
}

/**
 * `dustTransmission`: the share of a disc's light that leaves its dust along
 * a line of V optical depth `depth` (face-on over |cos| to the normal). Stars
 * and dust fall off exponentially with height, the dust's scale height ζ of
 * the stars'; a star with node s (`uDustNodes`) has s/2 of the column in
 * front on the near side, 1 − s/2 on the far side. `dustRatio`: the factor
 * on a texel's light from the camera, its transmission there over Earth's,
 * with |cos| as |sheet · line|: `sheet` is the sheet's normal as long as its
 * area per unit of disc, which the bake's face-on A_V is per. The code calls
 * no vector operator, so a test runs it as JavaScript.
 */
const DUST_GLSL = /* glsl */ `
uniform float uDustNodes[8];

float dustTransmission(float depth) {
	return 0.5 * (${DUST_POINTS.map(
		(_, k) =>
			`${DUST_WEIGHTS[Math.min(k, 7 - k)].toFixed(9)} * (exp(-0.5 * depth * uDustNodes[${k}])` +
			` + exp(depth * (0.5 * uDustNodes[${k}] - 1.0)))`
	).join('\n\t\t+ ')});
}

float dustRatio(float tau, vec3 sheet, vec3 toCamera, vec3 toEarth) {
	float camera = max(abs(dot(sheet, normalize(toCamera))), ${DUST_LEAST_COS.toExponential()});
	float earth = max(abs(dot(sheet, normalize(toEarth))), ${DUST_LEAST_COS.toExponential()});
	return dustTransmission(tau / camera) / dustTransmission(tau / earth);
}
`;

// Built per material: the far clamp follows the depth mode, set after this module loads.
const vertexShader = (): string => /* glsl */ `
uniform float uLimit;
uniform float uPixelRatio;
uniform float uGain;
uniform float uFade;
uniform float uShapeShare;
uniform float uFloor;
uniform float uCardShare;
uniform bool uRedshift;
uniform highp sampler2D uGalaxyLight;
uniform highp vec3 uStarBase;
uniform vec2 uViewportPx;
uniform vec3 uCentre;
uniform float uTexelsPerArea;
uniform vec3 uAxisX;
uniform vec3 uAxisY;
uniform vec3 uAxisZ;
uniform float uMag;
uniform float uRestColour;
uniform float uRadiusPc;
uniform vec4 uTilt;
centroid varying vec2 vUv;
flat varying float vLight;
flat varying float vFaceDensity;
flat varying float vDcMpc;
#ifdef DUST
centroid varying vec3 vView;
centroid varying vec3 vEarth;
centroid varying vec3 vNormal;
centroid varying float vArea;
#endif
${GALAXY_LIGHT_GLSL}
${GALAXY_SHAPE_GLSL}
${STAR_DOT_GLSL}

void main() {
	gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
	vec4 mv = modelViewMatrix * vec4(uCentre, 1.0);
	float d = length(mv.xyz);
	float pc = d / ${PC_SCENE.toFixed(4)};
	float m = uMag + 5.0 * log2(max(pc, 1e-9)) * 0.30103 - 5.0;
	if (uRedshift) {
		bool own = uRestColour > ${(NO_REST_COLOUR + 1).toFixed(1)};
		m += galaxyLight(uGalaxyLight, own ? uRestColour : ${TYPICAL_REST_GR.toFixed(3)}, pc * 1e-6).a;
	}
	float pxPerRad = projectionMatrix[1][1] * 0.5 * uViewportPx.y;
	float px = 2.0 * uRadiusPc / pc * pxPerRad / uPixelRatio;
	if (uTilt.w >= 0.0) {
		vec3 axis = normalize(mat3(modelViewMatrix) * uTilt.xyz);
		float cEarth = dot(normalize(uTilt.xyz), normalize(uStarBase + uCentre));
		m += uShapeShare * (tiltAttenuation(dot(axis, mv.xyz / d), uTilt.w) - tiltAttenuation(cEarth, uTilt.w));
	}
	float above = max(uLimit - m, uFloor);
	float share = uShapeShare * uCardShare;
	if (above <= 0.0 || share <= 0.0) return;
	// The sprite's light (device px², of 1), as galaxy-sprite.ts draws it.
	float fullPx = ${DOT_PX.toFixed(2)} * uPixelRatio;
	vLight = share * galaxyEnergy(above, px) * ${STAR_FADE_GLSL} * uFade * uGain
		* 0.25 * fullPx * fullPx * ${DOT_LIGHT.toFixed(6)};
	vDcMpc = uRedshift ? pc * 1e-6 : 0.0;
	vUv = uv;
	float unitsPerPixel = d / (pxPerRad * length(modelViewMatrix[0].xyz));
	vFaceDensity = uTexelsPerArea * unitsPerPixel * unitsPerPixel;
	vec3 offset = position.x * uAxisX + position.y * uAxisY + position.z * uAxisZ;
	gl_Position = projectionMatrix * modelViewMatrix * vec4(uCentre + offset, 1.0);
	// SwiftShader interpolates wrongly at a clip w of ~1e13. One positive
	// number for every vertex keeps the projection and its perspective.
	gl_Position /= d;
#ifdef DUST
	// Lines from the point to the camera and to Earth (the tree's origin), in d.
	vView = (modelViewMatrix * vec4(uCentre + offset, 1.0)).xyz / d;
	vEarth = mat3(modelViewMatrix) * (-uStarBase - uCentre - offset) / d;
	vec3 sheet = normal.x * uAxisX + normal.y * uAxisY + normal.z * uAxisZ;
	vNormal = normalize(mat3(modelViewMatrix) * sheet);
	// The sheet's area per unit of disc: 1 on a quad, |∂/∂x × ∂/∂y| through rings.
	vArea = length(normal);
#endif
	${clampToFarGlsl()}
}
`;

const FRAGMENT = /* glsl */ `
uniform highp sampler2D uMap;
uniform highp sampler2D uGalaxyLight;
uniform vec2 uSize;
uniform float uSum;
centroid varying vec2 vUv;
flat varying float vLight;
flat varying float vFaceDensity;
flat varying float vDcMpc;
${GALAXY_LIGHT_GLSL}
#ifdef DUST
centroid varying vec3 vView;
centroid varying vec3 vEarth;
centroid varying vec3 vNormal;
centroid varying float vArea;
${DUST_GLSL}
#endif

void main() {
	// Texels of the base level per device px², before any discard.
	vec2 t = vUv * uSize;
	vec2 dx = dFdx(t);
	vec2 dy = dFdy(t);
	// A fold cannot concentrate more light than a disc of finite thickness.
	float face = vFaceDensity / (gl_FragCoord.w * gl_FragCoord.w);
	float texels = min(abs(dx.x * dy.y - dx.y * dy.x), face / 0.02);
	// The mip whose texel is that area, so the sample is its mean: the GPU's
	// own pick, from the footprint's longest side, averages too wide on a fold.
	vec4 s = textureLod(uMap, vUv, max(0.5 * log2(texels), 0.0));
	if (s.r <= 0.0) discard;
	float light = vLight * s.r / uSum * texels;
#ifdef DUST
	float tau = s.b / s.r * ${TAU_PER_MAG.toFixed(9)};
	light *= dustRatio(tau, normalize(vNormal) * vArea, vView, vEarth);
#endif
	// Far over white, which a core reaches: summed with others in a half-float
	// target it overflows to inf and shows black.
	gl_FragColor = vec4(min(galaxyLight(uGalaxyLight, s.g / s.r, vDcMpc).rgb * light, vec3(256.0)), 1.0);
}
`;

/** The uniforms a card takes from its galaxy's point; an exact galaxy's
 *  also its gain. */
export interface CardUniforms {
	uFade: IUniform<number>;
	uShapeShare: IUniform<number>;
	uFloor: IUniform<number>;
	uGain?: IUniform<number>;
}

export type CardMesh = Mesh<BufferGeometry, ShaderMaterial>;

/** A mesh's geometry until `show` gives it its image's. */
const NO_GEOMETRY = new BufferGeometry();

/** A galaxy row's card, as it loads and draws. */
export interface CardSlot {
	id: number | null;
	idState: 'idle' | 'loading' | 'failed';
	mesh: CardMesh | null;
	axes: CardAxes | null;
	/** The image the mesh draws: its card, or its map once in. */
	shown: Entry | null;
	/** When its card came, for the fade-in. */
	readyMs: number;
}

export function cardSlot(): CardSlot {
	return { id: null, idState: 'idle', mesh: null, axes: null, shown: null, readyMs: 0 };
}

interface Entry {
	image: CardImage | null;
	/** The mesh of its image, made at its first show. An entry is one
	 *  galaxy's, so one row's: its axes' near side never changes. */
	geometry: BufferGeometry | null;
	state: 'loading' | 'loaded' | 'failed';
	wantedMs: number;
	/** The last frame a card drew it. */
	drawnMs: number;
	abort: AbortController | null;
	/** Meshes that draw it: it is never swept while one does. */
	users: number;
}

interface CardHost {
	stale: boolean;
	markDirty(): void;
	addBytes(bytes: number): void;
}

/**
 * The cards of one galaxy tree: the images it loads and keeps, by galaxy ID
 * and kind, and the card of each row that a caller holds in a `CardSlot`.
 */
export class GalaxyCards {
	private readonly entries = new Map<string, Entry>();
	private loads = 0;
	private readonly retries = new RetryBackoff<string>(() => this.host.markDirty());
	private drawnCredits: readonly ExtrasolarCredit[] = [];
	private drawnKey = '';

	/** The tree's view tables, which the rows' sprites and points read. */
	private readonly views: DataTexture | null;

	constructor(
		private readonly images: GalaxyImages,
		private readonly host: CardHost,
		private readonly shared: StarUniforms
	) {
		this.views = images.dust ? galaxyViewTexture(images.dust) : null;
		shared.uGalaxyViews.value = this.views;
	}

	/**
	 * One frame of a row's card: its ID and card load once its half-light
	 * diameter passes CARD_FETCH_PX, its mesh draws once both are in, its map
	 * loads and takes over once a card texel spans MAP_FROM_TEXEL_PX, and it
	 * is dropped below CARD_FETCH_PX. `parent` is the row's sprite mesh, whose
	 * frame the card takes. Returns the share of the row's light in the card,
	 * which its sprite leaves. `cam` and `row` are in tree units of `scale`
	 * pc.
	 */
	update(
		slot: CardSlot,
		row: CardRow,
		rowId: () => Promise<number>,
		parent: Object3D,
		own: CardUniforms,
		cam: Vec3,
		scale: number,
		pixelRad: number,
		nowMs: number
	): number {
		const at: Vec3 = [0, 1, 2].map((k) => row.origin[k] + row.centre[k]) as Vec3;
		const toward: Vec3 = [0, 1, 2].map((k) => at[k] - cam[k]) as Vec3;
		const distance = Math.hypot(...toward);
		const px = (2 * row.radiusPc) / (distance * scale) / pixelRad;
		if (px < CARD_FETCH_PX) {
			this.drop(slot);
			return 0;
		}
		if (slot.id === null) {
			if (!this.allowed(null)) return 0;
			if (slot.idState === 'idle') {
				slot.idState = 'loading';
				rowId()
					.then((id) => {
						slot.id = id;
						slot.idState = 'idle';
					})
					.catch((err: unknown) => {
						slot.idState = 'failed';
						console.warn('[starfield] no ID for a galaxy card:', err);
					})
					.finally(() => this.host.markDirty());
			}
			return 0;
		}
		if (!this.allowed(slot.id)) return 0;
		const card = this.want('card', slot.id, nowMs);
		if (!card?.image) return 0;
		const meta = card.image.meta;
		// CSS px of a card texel: past MAP_FROM_TEXEL_PX the card is magnified.
		const texelRad = ((2 * meta.half_arcsec[0]) / meta.size[0]) * ARCSEC;
		const texelPx = (texelRad * Math.hypot(...at)) / distance / pixelRad;
		const map =
			meta.map_size && texelPx >= MAP_FROM_TEXEL_PX
				? this.want('map', slot.id, nowMs)
				: meta.map_size && texelPx >= MAP_UNTIL_TEXEL_PX
					? this.held('map', slot.id, nowMs)
					: null;
		const shown = map?.image ? map : card;
		if (!slot.mesh) {
			slot.mesh = this.mesh(row, own);
			parent.add(slot.mesh);
			slot.readyMs = nowMs;
		}
		if (slot.shown !== shown) this.show(slot, shown, row, at);
		const share = cardShare(
			meta.frame,
			px,
			unit(toward),
			slot.axes!,
			unit(at),
			nowMs - slot.readyMs
		);
		slot.mesh.material.uniforms.uCardShare.value = share;
		slot.mesh.visible = share > 0;
		if (share > 0) shown.drawnMs = nowMs;
		return share;
	}

	/** Whether this host may show the images of galaxy `id`; with `id` null,
	 *  whether it may show any galaxy's. */
	private allowed(id: number | null): boolean {
		const { tiers, distribution } = this.images;
		// An export without `tiers` gates every card on its strictest tier.
		if (!tiers) return extrasolarAllowed({ distribution });
		return id === null || extrasolarAllowed({ distribution: tiers[id] });
	}

	/** The texel (arcsec) of the finest image of galaxy `id` that this host
	 *  may show, known before it loads; null where it is 0.6″ or none. */
	texelArcsec(id: number): number | null {
		return this.allowed(id) ? (this.images.texels?.[id] ?? null) : null;
	}

	/** The credits of the images that cards drew in the frame of `nowMs`:
	 *  each one's survey, the works of its dust map, and the work of a warped
	 *  card's rings. The array stays the same while they do, so a store can
	 *  take it each frame. */
	credits(nowMs: number): readonly ExtrasolarCredit[] {
		const found = new Map<string, ExtrasolarCredit>();
		for (const entry of this.entries.values()) {
			const meta = entry.image?.meta;
			if (!meta || entry.drawnMs !== nowMs) continue;
			found.set(meta.credit_url, {
				name: meta.source,
				kind: 'catalogue',
				organisation: meta.credit,
				source: meta.credit_url,
				license: meta.license
			});
			const works = meta.rings_credit ? [meta.rings_credit] : [];
			// Works can share a terms page: the credit tells them apart.
			for (const work of [...(meta.dust?.credits ?? []), ...works]) {
				found.set(`${work.credit} ${work.credit_url}`, {
					name: work.credit,
					kind: 'catalogue',
					organisation: work.credit,
					source: work.credit_url,
					license: work.license
				});
			}
		}
		const key = [...found.keys()].sort().join('\n');
		if (key !== this.drawnKey) {
			this.drawnKey = key;
			this.drawnCredits = [...found.values()];
		}
		return this.drawnCredits;
	}

	/** Keep a slot's card from drawing this frame, and from the credits. */
	hide(slot: CardSlot): void {
		if (slot.mesh) slot.mesh.visible = false;
		if (slot.shown) slot.shown.drawnMs = -1;
	}

	/** Remove a slot's mesh; its images stay for a while. */
	drop(slot: CardSlot): void {
		const mesh = slot.mesh;
		if (!mesh) return;
		// Its geometry is its image's entry's.
		mesh.removeFromParent();
		mesh.material.dispose();
		if (slot.shown) slot.shown.users--;
		slot.mesh = null;
		slot.axes = null;
		slot.shown = null;
	}

	/** Forget the images past KEPT_IMAGES that no mesh draws and none wanted
	 *  for KEEP_MS. */
	sweep(nowMs: number): void {
		if (this.entries.size <= KEPT_IMAGES) return;
		const old = [...this.entries].filter(([, e]) => e.users === 0 && nowMs - e.wantedMs > KEEP_MS);
		old.sort((a, b) => a[1].wantedMs - b[1].wantedMs);
		for (const [key, entry] of old.slice(0, this.entries.size - KEPT_IMAGES)) {
			entry.abort?.abort();
			entry.geometry?.dispose();
			if (entry.image) {
				entry.image.texture.dispose();
				this.host.addBytes(-entry.image.bytes);
			}
			this.entries.delete(key);
		}
	}

	dispose(): void {
		for (const entry of this.entries.values()) {
			entry.abort?.abort();
			entry.geometry?.dispose();
			entry.image?.texture.dispose();
			if (entry.image) this.host.addBytes(-entry.image.bytes);
		}
		this.entries.clear();
		if (this.shared.uGalaxyViews.value === this.views) this.shared.uGalaxyViews.value = null;
		this.views?.dispose();
	}

	/** Draw `entry`'s image on a slot's mesh, its mesh sized to the image. */
	private show(slot: CardSlot, entry: Entry, row: CardRow, at: Vec3): void {
		const image = entry.image!;
		const mesh = slot.mesh!;
		if (slot.shown) slot.shown.users--;
		entry.users++;
		slot.shown = entry;
		slot.axes = cardAxes(image.meta, at, row.tilt.slice(0, 3) as Vec3, row.elliptical);
		entry.geometry ??= cardGeometry(image.meta, slot.axes, row.elliptical);
		mesh.geometry = entry.geometry;
		const u = mesh.material.uniforms;
		u.uMap.value = image.texture;
		(u.uSize.value as Vector2).set(...image.meta.size);
		const { size, half_arcsec: half } = image.meta;
		const unit = 2 * ARCSEC * Math.hypot(...at);
		u.uTexelsPerArea.value = (size[0] * size[1]) / (half[0] * half[1] * unit * unit);
		u.uSum.value = image.sum;
		(u.uAxisX.value as Vector3).set(...slot.axes.x);
		(u.uAxisY.value as Vector3).set(...slot.axes.y);
		(u.uAxisZ.value as Vector3).set(...slot.axes.z);
		// The texels' own dust takes the place of the row's tilt dimming.
		const dust = cardDust(image.meta, row.elliptical);
		(u.uTilt.value as Vector4).w = dust ? -1 : row.tilt[3];
		if (dust) u.uDustNodes.value = dustNodes(dust.height_ratio);
		const defines = mesh.material.defines;
		if ('DUST' in defines !== !!dust) {
			if (dust) defines.DUST = '';
			else delete defines.DUST;
			mesh.material.needsUpdate = true;
		}
	}

	/** An image's entry, loading it if it is not yet asked for. */
	private want(kind: 'card' | 'map', id: number, nowMs: number): Entry | null {
		const key = `${kind}:${id}`;
		let entry = this.entries.get(key);
		if (!entry) {
			if (this.loads >= IMAGE_LOADS || this.host.stale || this.retries.waiting(key)) return null;
			entry = {
				image: null,
				geometry: null,
				state: 'loading',
				wantedMs: nowMs,
				drawnMs: -1,
				abort: new AbortController(),
				users: 0
			};
			this.entries.set(key, entry);
			this.load(key, this.images[kind], id, entry);
		}
		entry.wantedMs = nowMs;
		return entry;
	}

	/** An image's entry if it is already in, without loading it. */
	private held(kind: 'card' | 'map', id: number, nowMs: number): Entry | null {
		const entry = this.entries.get(`${kind}:${id}`) ?? null;
		if (entry) entry.wantedMs = nowMs;
		return entry;
	}

	/** Load an image. A failure that asking again can pass drops its entry,
	 *  so that `want` loads it again after a backoff; any other stays failed. */
	private load(key: string, pattern: string, id: number, entry: Entry): void {
		this.loads++;
		const abort = entry.abort!;
		this.retries.trying(key);
		const { tree, token } = this.images;
		const path = extrasolarPath(pattern, { id });
		const url = extrasolarUrl(path, token, tree);
		fetchWithTimeout(url, { signal: abort.signal, priority: 'low' })
			.then(async (res) => {
				if (!res.ok) throw new ExtrasolarStatusError(url, res.status);
				const pixels = await decodeCard(new Uint8Array(await res.arrayBuffer()));
				if (pixels.meta.token !== token) {
					throw new ExtrasolarStaleError(path, pixels.meta.token, token);
				}
				// A sweep or a dispose let it go while it decoded.
				if (abort.signal.aborted) return;
				this.retries.clear(key);
				entry.image = cardImage(pixels);
				entry.state = 'loaded';
				this.host.addBytes(entry.image.bytes);
			})
			.catch((err: unknown) => {
				entry.state = 'failed';
				if (abort.signal.aborted) return;
				// An image of another bake is only this galaxy's loss: the sprite
				// draws it until an export names that bake's token.
				if (!extrasolarPermanent(err) && !(err instanceof CardFormatError)) {
					this.retries.fail(key);
					if (this.entries.get(key) === entry) this.entries.delete(key);
				}
				console.warn(`[starfield] image of galaxy ${id} did not load:`, err);
			})
			.finally(() => {
				this.loads--;
				entry.abort = null;
				this.host.markDirty();
			});
	}

	/** A slot's mesh; `show` gives it the geometry of its image. */
	private mesh(row: CardRow, own: CardUniforms): CardMesh {
		const s = this.shared;
		const material = new ShaderMaterial({
			uniforms: {
				uLimit: s.uLimit,
				uPixelRatio: s.uPixelRatio,
				...galaxyLightUniforms,
				uGain: s.uGain,
				uRedshift: s.uRedshift,
				uGalaxyLight: s.uGalaxyLight,
				uViewportPx: s.uViewportPx,
				...own,
				uCardShare: { value: 0 },
				uStarBase: { value: new Vector3(...row.origin) },
				uCentre: { value: new Vector3(...row.centre) },
				uAxisX: { value: new Vector3() },
				uAxisY: { value: new Vector3() },
				uAxisZ: { value: new Vector3() },
				uMag: { value: row.mag },
				uRestColour: { value: row.restColour },
				uRadiusPc: { value: row.radiusPc },
				uTilt: { value: new Vector4(...row.tilt) },
				uMap: { value: null },
				uTexelsPerArea: { value: 1 },
				uSize: { value: new Vector2() },
				uSum: { value: 1 },
				uDustNodes: { value: dustNodes(1) }
			},
			vertexShader: vertexShader(),
			fragmentShader: FRAGMENT,
			// Screen blending, as the points and sprites.
			blending: CustomBlending,
			blendEquation: AddEquation,
			blendSrc: OneMinusDstColorFactor,
			blendDst: OneFactor,
			side: DoubleSide,
			transparent: true,
			depthTest: true,
			depthWrite: false
		});
		const mesh = new Mesh(NO_GEOMETRY, material);
		mesh.frustumCulled = false;
		mesh.matrixAutoUpdate = false;
		mesh.name = 'galaxy-card';
		return mesh;
	}
}

/** The vertex and fragment shaders, for a compile check. */
export const GALAXY_CARD_SHADERS = {
	get vertex(): string {
		return vertexShader();
	},
	fragment: FRAGMENT
};
