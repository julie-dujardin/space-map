/**
 * The face-on maps of the model Galaxy (`data/.../galaxy/faceon.py`), and one
 * small R8 volume of the dust about the Sun, so phones that cannot hold the
 * glow's volumes draw it.
 */

import {
	Data3DTexture,
	DataTexture,
	LinearFilter,
	LinearMipmapLinearFilter,
	NoColorSpace,
	RGBAFormat,
	UnsignedByteType,
	ClampToEdgeWrapping,
	RedFormat,
	type WebGLRenderer
} from 'three';
import { gunzip } from '#lib/fetch/gz.ts';
import { tilesBase } from '#lib/fetch/data-base.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';
import { fetchStoredMetadata } from '#lib/scene/dust/nest.ts';
import type { GlowEmission } from '#lib/scene/glow/emission.ts';
import {
	CloudTextures,
	checkCloudMaps,
	fetchCloudMaps,
	halfCloud,
	type Cloud
} from '#lib/scene/glow/cloud-maps.ts';
import type { ModelFainter } from '#lib/scene/glow/model.ts';
import { GLOW_FORMATS, type GlowMetadata } from '#lib/scene/glow/volume.ts';
import { LINEAR_CODEC, logCodec, mipChain } from './mips';
import { decodePng } from './png';

type Vec3 = [number, number, number];

export const LITE_FORMAT = 3;
/** Under the glow's folder of the tile host, beside the volumes. */
export const LITE_PREFIX = 'glow/lite';

export type LiteSize = 1024 | 2048;

export interface LiteShape {
	r0_pc: number;
	z0_pc: number;
	thin_height_pc: number;
	thick_height_pc: number;
	young_sigma_pc: number;
	flare_start_pc: number;
	flare_slope: number;
	dust_height_pc: number;
	dust_arm_sigma_pc: number;
	bulge_scales_pc: [number, number, number];
	bulge_angle_rad: number;
	bar_angle_rad: number;
	bar_scales_pc: [number, number];
	bar_exponent: number;
	bar_out_pc: [number, number];
	bar_in_pc: [number, number];
	bar_height_pc: number;
	superthin_height_pc: number;
	bar_planform_integral: number;
	nsd_scales_pc: [number, number];
}

/** Each channel's name; one with a log range holds log codes, the rest are linear. */
type Channels = (string | null)[];

interface LiteTier {
	maps: Record<'a' | 'b' | 'c', { file: string; channels: Channels }>;
	log_ranges: Record<string, [number, number]>;
	volume: {
		file: string;
		size: [number, number, number];
		/** Mips in the file, fine first, as the GPU sizes them. */
		levels: number;
		floor: number;
		top: number;
	};
}

export interface LiteMetadata {
	format: number;
	token: string;
	distribution?: string;
	half_pc: number;
	frame: {
		rotation_to_icrs: [
			[number, number, number],
			[number, number, number],
			[number, number, number]
		];
	};
	warp_range_pc: number;
	thin_colour_lut: [number, number, number][];
	colours: Record<string, [number, number, number]>;
	lines_rgb: [number, number, number];
	/** Starlight that dust scatters: map c's `scatter` is J seen by the dust, the
	 *  glow's J colour table colours it (`emission.ts`). */
	scatter: {
		albedo: Vec3;
		tau_per_mag: number;
		colour: GlowEmission['scatter']['form']['colour'];
	};
	flux: Record<string, number>;
	clouds: {
		lmc: {
			centre_pc: Vec3;
			nodes: Vec3;
			across: Vec3;
			normal: Vec3;
			scale_pc: number;
			z0_pc: Vec3;
			reach_pc: number;
		};
		smc: {
			core_pc: Vec3;
			centre_pc: Vec3;
			toward: Vec3;
			sigma_pc: number;
			core_share: number;
			core_scale_pc: number;
			depth_pc: number;
		};
	};
	shape: LiteShape;
	tiers: Record<string, LiteTier>;
	dust_height_range_pc: number;
	/** Level 1 of the dust nest about the Sun, as column, height and spread. */
	local_dust: {
		file: string;
		half_pc: number;
		channels: Channels;
		log_ranges: Record<string, [number, number]>;
		height_range_pc: number;
	};
	/** Level 2 of the dust nest, a cube about the Sun, asinh in height. */
	local_volume: {
		half_pc: number;
		z_scale_pc: number;
	};
}

/** The local volume, its mips baked as the maps' are made on load. */
export interface LiteVolume {
	texture: Data3DTexture;
	mips: Uint8Array[];
	floor: number;
	top: number;
}

export interface LiteMaps {
	meta: LiteMetadata;
	size: LiteSize;
	a: DataTexture;
	b: DataTexture;
	c: DataTexture;
	local: DataTexture;
	volume: LiteVolume;
	thinLut: DataTexture;
	ranges: Record<string, [number, number]>;
	/** The Clouds' maps of a glow of format 3, at half size; null where the
	 *  analytic Clouds of `meta.clouds` draw. */
	clouds: LiteClouds | null;
}

export interface LiteClouds {
	clouds: Cloud[];
	fainter: ModelFainter;
	/** Made by `uploadLiteMaps`. */
	textures: CloudTextures | null;
}

/** The glow's Cloud maps where it is of format 3. The glow is another export:
 *  any failure of it, a stale token included, leaves the analytic Clouds. */
async function fetchLiteClouds(): Promise<LiteClouds | null> {
	try {
		const glow = await fetchStoredMetadata<GlowMetadata>('glow', GLOW_FORMATS);
		if (glow?.format !== 3 || !glow.model) return null;
		checkCloudMaps(glow.clouds ?? {});
		const clouds = await fetchCloudMaps(glow.token, glow.clouds!);
		return { clouds: clouds.map(halfCloud), fainter: glow.model.fainter, textures: null };
	} catch (err) {
		console.warn('[lite galaxy] the Clouds’ maps did not load, the analytic Clouds draw:', err);
		return null;
	}
}

async function loadMap(
	url: string,
	channels: Channels,
	ranges: Record<string, [number, number]>
): Promise<DataTexture> {
	const res = await fetchWithTimeout(url);
	if (!res.ok) throw new Error(`${url}: ${res.status}`);
	const base = await decodePng(new Uint8Array(await res.arrayBuffer()));
	const codecs = channels.map((name) =>
		name && ranges[name] ? logCodec(ranges[name]) : LINEAR_CODEC
	);
	const t = new DataTexture(base.data, base.width, base.height, RGBAFormat, UnsignedByteType);
	t.mipmaps = mipChain(base, codecs);
	t.colorSpace = NoColorSpace;
	t.generateMipmaps = false;
	t.minFilter = LinearMipmapLinearFilter;
	t.magFilter = LinearFilter;
	t.wrapS = t.wrapT = ClampToEdgeWrapping;
	t.needsUpdate = true;
	return t;
}

function lutTexture(rows: [number, number, number][]): DataTexture {
	const data = new Uint8Array(rows.length * 4);
	rows.forEach((c, i) => {
		data.set([...c.map((v) => Math.round(v * 255)), 255], i * 4);
	});
	const t = new DataTexture(data, rows.length, 1, RGBAFormat, UnsignedByteType);
	t.colorSpace = NoColorSpace;
	t.minFilter = t.magFilter = LinearFilter;
	t.wrapS = t.wrapT = ClampToEdgeWrapping;
	t.needsUpdate = true;
	return t;
}

async function loadVolume(url: string, entry: LiteTier['volume']): Promise<LiteVolume> {
	const res = await fetchWithTimeout(url);
	if (!res.ok) throw new Error(`${url}: ${res.status}`);
	const bytes = new Uint8Array(await gunzip(res).arrayBuffer());
	const mips: Uint8Array[] = [];
	let at = 0;
	let [x, y, z] = entry.size;
	for (let k = 0; k < entry.levels; k++) {
		mips.push(bytes.subarray(at, at + x * y * z));
		at += x * y * z;
		[x, y, z] = [Math.max(x >> 1, 1), Math.max(y >> 1, 1), Math.max(z >> 1, 1)];
	}
	if (at !== bytes.length) throw new Error(`${url}: ${bytes.length} bytes, not ${at}`);
	const texture = new Data3DTexture(mips[0], ...entry.size);
	texture.format = RedFormat;
	texture.type = UnsignedByteType;
	texture.colorSpace = NoColorSpace;
	texture.unpackAlignment = 1;
	// Three allocates the whole chain; `uploadLiteMaps` fills it.
	texture.generateMipmaps = true;
	texture.minFilter = LinearMipmapLinearFilter;
	texture.magFilter = LinearFilter;
	texture.wrapS = texture.wrapT = texture.wrapR = ClampToEdgeWrapping;
	texture.needsUpdate = true;
	return { texture, mips, floor: entry.floor, top: entry.top };
}

/** Drop a texture's pixels once on the GPU: a restored context loads them again. */
function dropPixels(t: DataTexture | Data3DTexture): void {
	const { width, height, depth } = t.image as { width: number; height: number; depth?: number };
	t.mipmaps = [];
	t.image = { data: null, width, height, depth } as unknown as typeof t.image;
}

/** Upload the maps and the volume, whose baked mips go over the GPU's, and
 *  free their pixels: on a phone they would double the maps' memory. */
export function uploadLiteMaps(renderer: WebGLRenderer, maps: LiteMaps): void {
	for (const t of [maps.a, maps.b, maps.c, maps.local]) {
		renderer.initTexture(t);
		dropPixels(t);
	}
	const { volume } = maps;
	renderer.initTexture(volume.texture);
	const gl = renderer.getContext() as WebGL2RenderingContext;
	const handle = (renderer.properties.get(volume.texture) as { __webglTexture?: WebGLTexture })
		.__webglTexture;
	if (handle) {
		renderer.state.bindTexture(gl.TEXTURE_3D, handle);
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
		let [x, y, z] = [
			volume.texture.image.width,
			volume.texture.image.height,
			volume.texture.image.depth
		];
		for (let k = 1; k < volume.mips.length; k++) {
			[x, y, z] = [Math.max(x >> 1, 1), Math.max(y >> 1, 1), Math.max(z >> 1, 1)];
			gl.texSubImage3D(
				gl.TEXTURE_3D,
				k,
				0,
				0,
				0,
				x,
				y,
				z,
				gl.RED,
				gl.UNSIGNED_BYTE,
				volume.mips[k]
			);
		}
		gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
		renderer.state.unbindTexture();
	}
	volume.mips = [];
	dropPixels(volume.texture);
	if (maps.clouds) {
		const textures = new CloudTextures(renderer, maps.clouds.clouds);
		textures.finish();
		maps.clouds.textures = textures;
		for (const cloud of maps.clouds.clouds) cloud.texels = new Uint16Array(0);
	}
}

export const fetchLiteMetadata = (): Promise<LiteMetadata | null> =>
	fetchStoredMetadata<LiteMetadata>(LITE_PREFIX, LITE_FORMAT);

/** The maps of one size, or null where the metadata lists none. The files
 *  are asked for with the session's token: a deploy since reads them with
 *  the old metadata, a rare case a reload mends. */
export async function fetchLiteMaps(meta: LiteMetadata, size: LiteSize): Promise<LiteMaps | null> {
	const tier = meta.tiers[String(size)];
	if (!tier) return null;
	const base = `${tilesBase()}/v1/${LITE_PREFIX}`;
	const url = (file: string) => `${base}/${file}?v=${meta.token}`;
	const map = (entry: { file: string; channels: Channels }) =>
		loadMap(url(entry.file), entry.channels, tier.log_ranges);
	const [a, b, c, local, volume, clouds] = await Promise.all([
		map(tier.maps.a),
		map(tier.maps.b),
		map(tier.maps.c),
		loadMap(url(meta.local_dust.file), meta.local_dust.channels, meta.local_dust.log_ranges),
		loadVolume(url(tier.volume.file), tier.volume),
		fetchLiteClouds()
	]);
	return {
		meta,
		size,
		a,
		b,
		c,
		local,
		volume,
		thinLut: lutTexture(meta.thin_colour_lut),
		ranges: tier.log_ranges,
		clouds
	};
}

export function disposeLiteMaps(maps: LiteMaps): void {
	maps.a.dispose();
	maps.b.dispose();
	maps.c.dispose();
	maps.local.dispose();
	maps.volume.texture.dispose();
	maps.thinLut.dispose();
	maps.clouds?.textures?.dispose();
}
