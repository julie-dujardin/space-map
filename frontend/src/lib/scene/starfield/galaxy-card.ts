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
 * CARD_FULL_PX, so the total stays the same: the sprite's, which follows the
 * catalogue flux. Each texel draws its share of that total and its own colour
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
	extrasolarPath,
	extrasolarPermanent,
	extrasolarUrl,
	type ExtrasolarCredit
} from '#lib/fetch/extrasolar/files.ts';
import { RetryBackoff } from '#lib/fetch/retry-backoff.ts';
import { extractEmbeddedImageMetadata } from '#lib/fetch/objects/images.ts';
import { clampToFarGlsl } from '#lib/scene/setup/depth-mode.ts';
import { GALAXY_LIGHT_GLSL, NO_REST_COLOUR, TYPICAL_REST_GR } from './galaxy-light';
import { GALAXY_SHAPE_GLSL } from './galaxy-shape';
import { DOT_LIGHT, DOT_PX, STAR_DOT_GLSL, STAR_FADE_GLSL, type StarUniforms } from './material';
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
const FORMAT = 1;
const ARCSEC = Math.PI / 648_000;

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
	light: { log_range: [number, number] };
	colour: { range: [number, number] };
	distribution: string;
	/** The survey of the pixels: its name, credit line, licence and terms page. */
	source: string;
	credit: string;
	license: string;
	credit_url: string;
}

/** A decoded image: light per texel (V, of the image's flux unit) and rest
 *  g − r, row 0 at −y. */
export interface CardPixels {
	meta: CardMeta;
	light: Float32Array;
	colour: Float32Array;
}

export interface CardImage {
	meta: CardMeta;
	/** RG half float: the light over the brightest texel's, and it times the
	 *  rest g − r, so a mip's colour is weighted by light. */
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
	if (!meta || meta.format !== FORMAT)
		throw new CardFormatError(`image format ${meta?.format}, not ${FORMAT}`);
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
	for (let i = 0; i < light.length; i++) {
		const code = data[4 * i];
		light[i] = code > 0 ? 10 ** (lo + ((code - 1) / 254) * (hi - lo)) : 0;
		colour[i] = c0 + (data[4 * i + 1] / 255) * (c1 - c0);
	}
	return { meta, light, colour };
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

/** A level of two interleaved channels, reduced to its next mip by area. */
function nextMip(level: Float32Array, width: number, height: number) {
	const xs = boxWeights(width);
	const ys = boxWeights(height);
	const w = xs.length;
	const h = ys.length;
	const across = new Float32Array(2 * w * height);
	for (let y = 0; y < height; y++) {
		xs.forEach(({ start, weights }, x) => {
			for (let c = 0; c < 2; c++) {
				let total = 0;
				weights.forEach((k, j) => (total += k * level[2 * (y * width + start + j) + c]));
				across[2 * (y * w + x) + c] = total;
			}
		});
	}
	const next = new Float32Array(2 * w * h);
	ys.forEach(({ start, weights }, y) => {
		for (let x = 0; x < w; x++) {
			for (let c = 0; c < 2; c++) {
				let total = 0;
				weights.forEach((k, j) => (total += k * across[2 * ((start + j) * w + x) + c]));
				next[2 * (y * w + x) + c] = total;
			}
		}
	});
	return { next, w, h };
}

/** The texture of decoded pixels, its mips the means of the level above. */
export function cardImage(pixels: CardPixels): CardImage {
	const { meta, light, colour } = pixels;
	let [width, height] = meta.size;
	let brightest = 0;
	for (const v of light) brightest = Math.max(brightest, v);
	let level = new Float32Array(2 * width * height);
	let sum = 0;
	for (let i = 0; i < light.length; i++) {
		const f = brightest > 0 ? light[i] / brightest : 0;
		level[2 * i] = f;
		level[2 * i + 1] = f * colour[i];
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
		const { next, w, h } = nextMip(level, width, height);
		level = next;
		width = w;
		height = h;
	}
	const base = mipmaps[0];
	const texture = new DataTexture(base.data, base.width, base.height, RGFormat, HalfFloatType);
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

/** Axes of a card (tree units, half its size) and its normal. */
export interface CardAxes {
	x: Vec3;
	y: Vec3;
	normal: Vec3;
}

const cross = (a: Vec3, b: Vec3): Vec3 => [
	a[1] * b[2] - a[2] * b[1],
	a[2] * b[0] - a[0] * b[2],
	a[0] * b[1] - a[1] * b[0]
];
const dot = (a: Vec3, b: Vec3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const scaled = (a: Vec3, k: number): Vec3 => [a[0] * k, a[1] * k, a[2] * k];
const unit = (a: Vec3): Vec3 => scaled(a, 1 / Math.hypot(...a));

/**
 * The axes of a card at `at` (tree units from the barycentre) for a row. A
 * disc's card lies in the plane of the row's `normal`, as `structure.py`
 * builds it: x the image's position angle on the sky, brought into that
 * plane, and y the normal × x. A sky card, and an elliptical's (whose
 * vector is no normal), faces Earth.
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
	if (meta.frame === 'sky' || elliptical) {
		return { x: scaled(major, half[0]), y: scaled(minor, half[1]), normal: scaled(sight, -1) };
	}
	const n = unit(normal);
	const x = unit([0, 1, 2].map((k) => major[k] - dot(major, n) * n[k]) as Vec3);
	return { x: scaled(x, half[0]), y: scaled(cross(n, x), half[1]), normal: n };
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
uniform vec3 uAxisX;
uniform vec3 uAxisY;
uniform float uMag;
uniform float uRestColour;
uniform float uRadiusPc;
uniform vec4 uTilt;
varying vec2 vUv;
flat varying float vLight;
flat varying float vDcMpc;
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
	vLight = share * starEnergy(above) * ${STAR_FADE_GLSL} * uFade * uGain
		* 0.25 * fullPx * fullPx * ${DOT_LIGHT.toFixed(6)} * galaxySpriteGrowth(px);
	vDcMpc = uRedshift ? pc * 1e-6 : 0.0;
	vUv = position.xy * 0.5 + 0.5;
	gl_Position = projectionMatrix * modelViewMatrix * vec4(uCentre + position.x * uAxisX + position.y * uAxisY, 1.0);
	// SwiftShader interpolates wrongly at a clip w of ~1e13. One positive
	// number for all four corners keeps the projection and its perspective.
	gl_Position /= d;
	${clampToFarGlsl()}
}
`;

const FRAGMENT = /* glsl */ `
uniform highp sampler2D uMap;
uniform highp sampler2D uGalaxyLight;
uniform vec2 uSize;
uniform float uSum;
varying vec2 vUv;
flat varying float vLight;
flat varying float vDcMpc;
${GALAXY_LIGHT_GLSL}

void main() {
	// Texels of the base level per device px², before any discard.
	vec2 t = vUv * uSize;
	vec2 dx = dFdx(t);
	vec2 dy = dFdy(t);
	float texels = abs(dx.x * dy.y - dx.y * dy.x);
	vec2 s = texture2D(uMap, vUv).rg;
	if (s.r <= 0.0) discard;
	float light = vLight * s.r / uSum * texels;
	gl_FragColor = vec4(galaxyLight(uGalaxyLight, s.g / s.r, vDcMpc).rgb * light, 1.0);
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

/** The image tree: its directory under `v1`, the path patterns (with `{id}`)
 *  of the cards and the maps, and the images' token. */
export interface CardTree {
	tree: string;
	card: string;
	map: string;
	token: string;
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

	constructor(
		private readonly images: CardTree,
		private readonly host: CardHost,
		private readonly shared: StarUniforms
	) {}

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

	/** The credits of the images that cards drew in the frame of `nowMs`. The
	 *  array stays the same while they do, so a store can take it each frame. */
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
		mesh.removeFromParent();
		mesh.geometry.dispose();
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
			entry.image?.texture.dispose();
			if (entry.image) this.host.addBytes(-entry.image.bytes);
		}
		this.entries.clear();
	}

	/** Draw `entry`'s image on a slot's mesh, its quad sized to the image. */
	private show(slot: CardSlot, entry: Entry, row: CardRow, at: Vec3): void {
		const image = entry.image!;
		if (slot.shown) slot.shown.users--;
		entry.users++;
		slot.shown = entry;
		slot.axes = cardAxes(image.meta, at, row.tilt.slice(0, 3) as Vec3, row.elliptical);
		const u = slot.mesh!.material.uniforms;
		u.uMap.value = image.texture;
		(u.uSize.value as Vector2).set(...image.meta.size);
		u.uSum.value = image.sum;
		(u.uAxisX.value as Vector3).set(...slot.axes.x);
		(u.uAxisY.value as Vector3).set(...slot.axes.y);
	}

	/** An image's entry, loading it if it is not yet asked for. */
	private want(kind: 'card' | 'map', id: number, nowMs: number): Entry | null {
		const key = `${kind}:${id}`;
		let entry = this.entries.get(key);
		if (!entry) {
			if (this.loads >= IMAGE_LOADS || this.host.stale || this.retries.waiting(key)) return null;
			entry = {
				image: null,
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

	private mesh(row: CardRow, own: CardUniforms): CardMesh {
		const geometry = new BufferGeometry();
		geometry.setAttribute(
			'position',
			new BufferAttribute(new Float32Array([-1, -1, 0, 1, -1, 0, -1, 1, 0, 1, 1, 0]), 3)
		);
		geometry.setIndex([0, 1, 2, 2, 1, 3]);
		const s = this.shared;
		const material = new ShaderMaterial({
			uniforms: {
				uLimit: s.uLimit,
				uPixelRatio: s.uPixelRatio,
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
				uMag: { value: row.mag },
				uRestColour: { value: row.restColour },
				uRadiusPc: { value: row.radiusPc },
				uTilt: { value: new Vector4(...row.tilt) },
				uMap: { value: null },
				uSize: { value: new Vector2() },
				uSum: { value: 1 }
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
		const mesh = new Mesh(geometry, material);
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
