import {
	ClampToEdgeWrapping,
	LinearFilter,
	NoColorSpace,
	RedFormat,
	RepeatWrapping,
	RGBAFormat,
	ShaderMaterial,
	Texture,
	UnsignedByteType,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { FullScreenQuad } from 'three/addons/postprocessing/Pass.js';
import { versionedUrl } from '#lib/fetch/data-base.ts';
import { STACK_GUTTER, webpSize } from './cloud-stack';

/**
 * The picture of the layers of the weather model for a snapshot
 * (docs/export-format/textures.md, *Cloud overlay*): twelve grey fields, each
 * half as high as the picture is wide, with the gutter of the tiles between
 * two. The renderer packs them four by four into three RGBA textures,
 * equirectangular, south row first as the tiers:
 *
 * - heights: base, lower top, upper base, ceiling, over `height_km`;
 * - covers: low, mid, high, convective, over 1;
 * - winds: east and north at 700 hPa, then at 300 hPa, as the bytes are:
 *   `wind_ms · (255 v − 127) / 127` m/s.
 *
 * The picture is decoded once, shrunk to the width asked for, and uploaded
 * once: a lossless WebP cannot be decoded in parts.
 */

/** The fields of the picture, in its order. A picture of other fields is not read. */
export const MODEL_FIELDS = [
	'base',
	'lower_top',
	'upper_base',
	'ceiling',
	'low',
	'mid',
	'high',
	'convective',
	'u700',
	'v700',
	'u300',
	'v300'
];

/** Fields in a packed texture, and the packed textures. */
const GROUP = 4;
const GROUPS = MODEL_FIELDS.length / GROUP;

/** The `model` block of a cloud bundle. */
export interface CloudModelMeta {
	frames: string[];
	coverage: [string, string][];
	fields: string[];
	height_km: number;
	wind_ms: number;
}

/** The packed fields of one snapshot. */
export interface CloudModel {
	frame: string;
	/** The width asked for. */
	width: number;
	/** Heights, covers and winds: see the module comment. */
	maps: WebGLRenderTarget[];
	heightKm: number;
	windMs: number;
}

/**
 * Where the fields lie in a picture `width` × `height`, as shares of its height
 * from its first row: field `k` from `k · stride` to `k · stride + field`. A
 * picture of other rows is not one of the model's.
 */
export function modelLayout(width: number, height: number): { stride: number; field: number } {
	const rows = width / 2;
	const stride = rows + STACK_GUTTER;
	if ((MODEL_FIELDS.length - 1) * stride + rows !== height) {
		throw new Error(`not a cloud model picture: ${width} × ${height}`);
	}
	return { stride: stride / height, field: rows / height };
}

/** One snapshot in ms, from its `YYYYMMDDHH` id. */
function slotMs(id: string): number {
	return Date.UTC(+id.slice(0, 4), +id.slice(4, 6) - 1, +id.slice(6, 8), +id.slice(8, 10));
}

/** Hours a snapshot holds for. */
const SLOT_MS = 3 * 60 * 60 * 1000;

/**
 * The model's snapshot for the satellite's snapshot `frame`: the last one at
 * or before it, inside a run of the coverage. None outside: another day's
 * weather does not fit the satellite's.
 */
export function modelFrameFor(frame: string, meta: CloudModelMeta): string | undefined {
	const t = slotMs(frame);
	const run = meta.coverage.find(([a, b]) => t >= slotMs(a) && t < slotMs(b) + SLOT_MS);
	if (!run) return undefined;
	let best: string | undefined;
	for (const f of meta.frames) if (slotMs(f) <= t && f >= run[0] && f <= run[1]) best = f;
	return best;
}

/** Whether the renderer can read the picture of `meta`. */
export function modelReadable(meta: CloudModelMeta | undefined): meta is CloudModelMeta {
	return (
		!!meta &&
		meta.fields.length === MODEL_FIELDS.length &&
		meta.fields.every((f, i) => f === MODEL_FIELDS[i])
	);
}

const PACK_FRAGMENT = /* glsl */ `
uniform sampler2D uPicture;
// Shares of the picture's height: the stride from one field to the next, a
// field, half a row of the decoded picture. The first row is the north of field 0.
uniform float uStride;
uniform float uField;
uniform float uHalfRow;
uniform float uGroup;
varying vec2 vUv;
float field( float i ) {
	float north = ( ${GROUP}.0 * uGroup + i ) * uStride;
	// South row first.
	float t = clamp( north + ( 1.0 - vUv.y ) * uField, north + uHalfRow, north + uField - uHalfRow );
	return texture2D( uPicture, vec2( vUv.x, t ) ).r;
}
void main() {
	gl_FragColor = vec4( field( 0.0 ), field( 1.0 ), field( 2.0 ), field( 3.0 ) );
}
`;

/** Pack the decoded picture's fields four by four into RGBA textures on the GPU,
 *  as wide as the picture. `layout` is the file's ({@link modelLayout}). */
function packGroups(
	renderer: WebGLRenderer,
	picture: ImageBitmap,
	layout: { stride: number; field: number }
): WebGLRenderTarget[] {
	const width = picture.width;
	const source = new Texture(picture);
	source.flipY = false;
	source.format = RedFormat;
	source.colorSpace = NoColorSpace;
	source.minFilter = source.magFilter = LinearFilter;
	source.generateMipmaps = false;
	source.needsUpdate = true;
	const material = new ShaderMaterial({
		vertexShader:
			'varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4( position.xy, 0.0, 1.0 ); }',
		fragmentShader: PACK_FRAGMENT,
		uniforms: {
			uPicture: { value: source },
			uStride: { value: layout.stride },
			uField: { value: layout.field },
			uHalfRow: { value: 0.5 / picture.height },
			uGroup: { value: 0 }
		},
		depthTest: false,
		depthWrite: false
	});
	const quad = new FullScreenQuad(material);
	const before = renderer.getRenderTarget();
	const maps: WebGLRenderTarget[] = [];
	for (let group = 0; group < GROUPS; group++) {
		const target = new WebGLRenderTarget(width, Math.round(layout.field * picture.height), {
			format: RGBAFormat,
			type: UnsignedByteType,
			colorSpace: NoColorSpace,
			depthBuffer: false,
			generateMipmaps: false,
			minFilter: LinearFilter,
			magFilter: LinearFilter,
			wrapS: RepeatWrapping,
			wrapT: ClampToEdgeWrapping
		});
		material.uniforms.uGroup.value = group;
		renderer.setRenderTarget(target);
		quad.render(renderer);
		maps.push(target);
	}
	renderer.setRenderTarget(before);
	source.dispose();
	quad.dispose();
	material.dispose();
	return maps;
}

/** Fetch, decode and pack the model's picture of `frame`, `width` wide at most. */
export async function fetchCloudModel(
	id: string,
	meta: CloudModelMeta,
	frame: string,
	renderer: WebGLRenderer,
	width: number
): Promise<CloudModel> {
	const response = await fetch(versionedUrl(`/v1/textures/${id}/model_${frame}.webp`, 'textures'));
	if (!response.ok) throw new Error(`HTTP ${response.status}`);
	const blob = await response.blob();
	const size = webpSize(new Uint8Array(await blob.slice(0, 30).arrayBuffer()));
	const layout = modelLayout(size.width, size.height);
	// The whole picture is one texture: its height within the GPU's limit.
	const most = Math.floor((renderer.capabilities.maxTextureSize * size.width) / size.height);
	const w = Math.min(width, size.width, most);
	const picture = await createImageBitmap(blob, {
		premultiplyAlpha: 'none',
		colorSpaceConversion: 'none',
		...(w < size.width && {
			resizeWidth: w,
			resizeHeight: Math.round((size.height * w) / size.width),
			resizeQuality: 'high'
		})
	});
	try {
		return {
			frame,
			width,
			maps: packGroups(renderer, picture, layout),
			heightKm: meta.height_km,
			windMs: meta.wind_ms
		};
	} finally {
		picture.close();
	}
}

export function disposeCloudModel(model: CloudModel | undefined): void {
	for (const map of model?.maps ?? []) map.dispose();
}
