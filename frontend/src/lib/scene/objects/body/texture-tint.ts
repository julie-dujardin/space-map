import { Color, RedFormat, type Texture } from 'three';

/**
 * Base colour that turns a *grayscale* surface map into local albedo over the
 * body's measured hue (`data.color`, from export/small_body_color.py): the
 * texture carries spatial detail, the tint carries chroma. Reduced to pure
 * chromaticity (luminance 1) so multiplying preserves each texel's brightness
 * instead of double-counting it. Already-coloured maps (Mimas) and neutral
 * tints (the Moon) collapse to white → plain map. Memoised on the Texture, so
 * the sphere and shape-model paths (sharing one Texture) analyse pixels once.
 */
export function tintBaseColor(texture: Texture, tintHex?: string): Color {
	const cache = texture.userData as { tintBase?: Color; tintKey?: string };
	const key = tintHex ?? '';
	if (cache.tintBase && cache.tintKey === key) return cache.tintBase;
	const base = computeTintBase(texture.image, tintHex);
	cache.tintBase = base;
	cache.tintKey = key;
	return base;
}

/** Factors on the sRGB red, green and blue of a picture. */
export type Gain = readonly [number, number, number];

/**
 * {@link tintBaseColor} for a map drawn in 2D: a flat map and a globe give the
 * ground one hue. An sRGB value is close to a power of the light, so a factor on
 * the light is a factor on the value. Undefined for a map that keeps its colours.
 */
export function mapGain(image: CanvasImageSource, tintHex?: string): Gain | undefined {
	const base = computeTintBase(image, tintHex);
	if (base.equals(new Color(0xffffff))) return undefined;
	const { r, g, b } = base;
	return [r ** (1 / 2.4), g ** (1 / 2.4), b ** (1 / 2.4)];
}

/** Means of a whole-globe map in the linear working space. */
export interface MapMeans {
	/** Mean of the colour times the alpha: the light the map adds over what is under it. */
	color: Color;
	/** Mean of the alpha. */
	cover: number;
}

/**
 * {@link MapMeans} of a whole-globe map, with each row weighted by the cosine
 * of its latitude. A red-only map is a cloud cover: white, with the opacity in
 * red. Null while the image is not readable. Memoised on the Texture for its
 * current image.
 */
export function mapMeans(texture: Texture): MapMeans | null {
	const cache = texture.userData as { means?: MapMeans | null; meansImage?: unknown };
	if (cache.meansImage !== texture.image) {
		cache.means = computeMeans(texture);
		cache.meansImage = texture.image;
	}
	return cache.means ?? null;
}

function computeMeans(texture: Texture): MapMeans | null {
	const data = samplePixels(texture.image);
	if (!data) return null;
	const color = new Color(0, 0, 0);
	const texel = new Color(1, 1, 1);
	const grey = texture.format === RedFormat;
	let cover = 0;
	let weightSum = 0;
	for (let row = 0; row < SAMPLE_H; row++) {
		const weight = Math.sin((Math.PI * (row + 0.5)) / SAMPLE_H);
		for (let i = row * SAMPLE_W * 4; i < (row + 1) * SAMPLE_W * 4; i += 4) {
			const alpha = data[grey ? i : i + 3] / 255;
			if (!grey) {
				texel.setRGB(data[i] / 255, data[i + 1] / 255, data[i + 2] / 255, texture.colorSpace);
			}
			color.r += weight * alpha * texel.r;
			color.g += weight * alpha * texel.g;
			color.b += weight * alpha * texel.b;
			cover += weight * alpha;
		}
		weightSum += weight * SAMPLE_W;
	}
	return { color: color.multiplyScalar(1 / weightSum), cover: cover / weightSum };
}

/** Size of the sample grid. Only means are read from it, so it is small. */
const SAMPLE_W = 32;
const SAMPLE_H = 16;
/** Mean sRGB chroma above which a map is treated as coloured and left as-is.
 *  Grayscale maps (Eros, Bennu, Phobos) read ≤0.0003; the faintest coloured
 *  map (the Moon) reads ~0.033 — this sits in the gap between them. */
const GRAY_CHROMA_THRESHOLD = 0.01;
/** Below this linear luminance the tint is effectively black; its chromaticity
 *  is numerically unstable, so leave the map untinted. */
const MIN_TINT_LUMINANCE = 0.001;

function computeTintBase(image: unknown, tintHex?: string): Color {
	const white = new Color(0xffffff);
	if (!tintHex) return white;
	const chroma = meanChroma(image);
	if (chroma === null || chroma > GRAY_CHROMA_THRESHOLD) return white;
	// Color(hex) reads sRGB and stores linear working-space components.
	const tint = new Color(tintHex);
	const lum = 0.2126 * tint.r + 0.7152 * tint.g + 0.0722 * tint.b;
	if (lum < MIN_TINT_LUMINANCE) return white;
	// Normalise to luminance 1: multiplying a grayscale texel keeps its
	// brightness and injects only the hue.
	return new Color().setRGB(tint.r / lum, tint.g / lum, tint.b / lum);
}

/** Mean per-pixel chroma (max−min of RGB, 0..1) of the sample grid, or null
 *  if unreadable. */
function meanChroma(image: unknown): number | null {
	const data = samplePixels(image);
	if (!data) return null;
	let sum = 0;
	const n = data.length / 4;
	for (let i = 0; i < data.length; i += 4) {
		const r = data[i] / 255;
		const gg = data[i + 1] / 255;
		const b = data[i + 2] / 255;
		sum += Math.max(r, gg, b) - Math.min(r, gg, b);
	}
	return sum / n;
}

/** RGBA bytes of a downscaled copy of the picture, or null if unreadable
 *  (undecoded, or a tainted canvas). */
function samplePixels(image: unknown): Uint8ClampedArray | null {
	const img = image as CanvasImageSource & { width?: number; height?: number };
	if (!img || !img.width || !img.height) return null;
	const canvas = document.createElement('canvas');
	canvas.width = SAMPLE_W;
	canvas.height = SAMPLE_H;
	const g = canvas.getContext('2d', { willReadFrequently: true });
	if (!g) return null;
	g.drawImage(img, 0, 0, SAMPLE_W, SAMPLE_H);
	try {
		return g.getImageData(0, 0, SAMPLE_W, SAMPLE_H).data;
	} catch {
		return null; // tainted canvas
	}
}
