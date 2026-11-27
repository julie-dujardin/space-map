/**
 * Model light of the whole Galaxy (`docs/export-format/glow.md`, "Model light"):
 * smooth light of the expected stars, with no stars of its own. It sits in two
 * boxes about the Galactic centre, one R16F channel coloured by a table, so a
 * sample reads it with one fetch.
 *
 * The stars brighter than the cut draw as dots, so the glow takes the share of
 * the light in stars fainter than it, from the catalogue's column at the Sun.
 * That share is the same everywhere, so where the catalogue is deep and where
 * it is thin the glow is the same.
 */

import { KIND_VOLUME } from '#lib/fetch/extrasolar/container.ts';
import { fetchExtrasolarFile } from '#lib/fetch/extrasolar/files.ts';
import { NestFormatError } from '#lib/scene/dust/nest.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import type { GlowTier } from './volume';
import { glslFloat, glslVec3 } from '#lib/scene/dust/glsl.ts';

export interface ModelBox {
	half_extent_pc: Vec3;
	z_map: 'asinh' | 'linear';
	z_scale_pc: number;
}

export interface ModelFile {
	size: Vec3;
	path: string;
	bytes: number;
}

export interface ModelColour {
	radius_step_pc: number;
	radii: number;
	height_step_pc: number;
	heights: number;
	reach_pc: number;
	shells_pc: number[];
	rgb: [number, number, number][];
}

/** Share of the light per channel in stars fainter than each magnitude, which
 *  are evenly spaced. */
export interface ModelFainter {
	magnitudes: number[];
	share: [number, number, number][];
}

export interface GlowModel {
	model: boolean;
	texture_scale: number;
	centre_pc: Vec3;
	boxes: { inner: ModelBox; outer: ModelBox };
	tiers: Record<GlowTier, { inner: ModelFile; outer: ModelFile }>;
	colour: ModelColour;
	fainter: ModelFainter;
	far_side_arms: number;
}

/** One tier of the model in memory: uint16 half floats, x fastest. */
export interface ModelVolume {
	inner: { size: Vec3; data: Uint16Array };
	outer: { size: Vec3; data: Uint16Array };
}

const isSize = (v: unknown): boolean =>
	Array.isArray(v) && v.length === 3 && v.every((x) => Number.isInteger(x) && x > 0);

/** The first magnitude of the fainter table and its step. The march finds an
 *  entry from its index, so the magnitudes must be evenly spaced. */
export function fainterAxis(fainter: ModelFainter): { first: number; step: number } {
	const m = fainter.magnitudes;
	const first = m[0];
	const step = (m[m.length - 1] - first) / (m.length - 1);
	if (!(step > 0) || m.some((x, i) => Math.abs(x - (first + i * step)) > 1e-6 * step)) {
		throw new NestFormatError('glow metadata.json: the fainter table is not evenly spaced');
	}
	return { first, step };
}

/** A block the march cannot read is a format error, so the load ends there. */
export function checkModel(model: GlowModel): void {
	const fail = (what: string) => {
		throw new NestFormatError(`glow metadata.json: model ${what}`);
	};
	const { colour, boxes, tiers } = model;
	// A missing table must end the load, not throw a TypeError that is retried.
	const fainter = model.fainter as Partial<ModelFainter> | undefined;
	const isRow = (row: unknown) => Array.isArray(row) && row.length === 3;
	if (
		!Array.isArray(fainter?.magnitudes) ||
		!Array.isArray(fainter.share) ||
		fainter.share.length !== fainter.magnitudes.length ||
		!fainter.share.every(isRow)
	) {
		fail('fainter');
	}
	if (!(model.texture_scale > 0)) fail('texture_scale');
	if (colour.radii < 2 || colour.heights < 2) fail('colour grid');
	if (colour.rgb.length !== colour.radii * colour.heights + colour.shells_pc.length + 1) {
		fail('colour rows');
	}
	for (const box of [boxes.inner, boxes.outer]) {
		if (!box.half_extent_pc.every((x) => x > 0)) fail('box');
		if (box.z_map === 'asinh' ? !(box.z_scale_pc > 0) : box.z_map !== 'linear') fail('z map');
	}
	for (const tier of Object.values(tiers)) {
		if (!isSize(tier.inner.size) || !isSize(tier.outer.size)) fail('size');
	}
	fainterAxis(model.fainter);
}

async function fetchBox(token: string, file: ModelFile): Promise<Uint16Array> {
	const container = await fetchExtrasolarFile(file.path, token, {
		prefix: 'glow',
		priority: 'low'
	});
	if (container.kind !== KIND_VOLUME) {
		throw new NestFormatError(`glow ${file.path}: kind ${container.kind}, not a volume`);
	}
	const data = container.uint16('texels');
	const [nx, ny, nz] = file.size;
	if (data.length !== nx * ny * nz) throw new NestFormatError(`glow ${file.path}: texel count`);
	return data;
}

export async function fetchModelVolume(
	token: string,
	model: GlowModel,
	tier: GlowTier
): Promise<ModelVolume> {
	const { inner, outer } = model.tiers[tier];
	const [a, b] = await Promise.all([fetchBox(token, inner), fetchBox(token, outer)]);
	return { inner: { size: inner.size, data: a }, outer: { size: outer.size, data: b } };
}

/** The colour table as the march's uniform. */
export function modelColours(model: GlowModel): Float32Array {
	return new Float32Array(model.colour.rgb.flat());
}

/** Distance (pc) from the Sun to the far corner of the outer box: past it the
 *  model holds no light. */
export function modelReach(model: GlowModel): number {
	const half = model.boxes.outer.half_extent_pc;
	return Math.hypot(...model.centre_pc.map((c, i) => Math.abs(c) + half[i]));
}

/** The fainter table as the march's uniform. */
export function modelFainter(model: GlowModel): Float32Array {
	return new Float32Array(model.fainter.share.flat());
}

/** Texture coordinate of `g` (pc from the centre) in a box, as GLSL. */
function boxUvw(box: ModelBox): string {
	const [hx, hy, hz] = box.half_extent_pc;
	const w =
		box.z_map === 'asinh'
			? `asinh(g.z / ${glslFloat(box.z_scale_pc)}) * ${glslFloat(0.5 / Math.asinh(hz / box.z_scale_pc))}`
			: `g.z * ${glslFloat(0.5 / hz)}`;
	return `vec3(g.x * ${glslFloat(0.5 / hx)}, g.y * ${glslFloat(0.5 / hy)}, ${w}) + 0.5`;
}

/**
 * GLSL of `modelLight(p)`, the model's light at p (pc from the Sun) per
 * channel, and `fainter(cut)`, the share of it per channel in stars fainter
 * than the absolute magnitude `cut`.
 */
export function modelGlsl(model: GlowModel): string {
	const { colour, boxes, fainter } = model;
	const { radii, heights } = colour;
	const plane = radii * heights;
	const shells = colour.shells_pc
		.map((edge) => `k += r >= ${glslFloat(edge)} ? 1 : 0;`)
		.join('\n\t\t');
	const axis = fainterAxis(fainter);
	const entries = fainter.magnitudes.length;
	return /* glsl */ `
uniform highp sampler3D uModelInner;
uniform highp sampler3D uModelOuter;
uniform vec3 uModelColour[${colour.rgb.length}];
uniform vec3 uFainter[${entries}];

vec3 modelColour(highp vec3 g) {
	float r = length(g);
	if (r >= ${glslFloat(colour.reach_pc)}) {
		int k = 0;
		${shells}
		return uModelColour[${plane} + k];
	}
	float a = clamp(length(g.xy) * ${glslFloat(1 / colour.radius_step_pc)}, 0.0, ${(radii - 1.001).toFixed(3)});
	float b = clamp(abs(g.z) * ${glslFloat(1 / colour.height_step_pc)}, 0.0, ${(heights - 1.001).toFixed(3)});
	int i = int(a);
	int j = int(b) * ${radii} + i;
	vec3 low = mix(uModelColour[j], uModelColour[j + 1], a - float(i));
	vec3 high = mix(uModelColour[j + ${radii}], uModelColour[j + ${radii + 1}], a - float(i));
	return mix(low, high, fract(b));
}

// The model's light at p per channel: flux of M = 0 at 10 pc per pc^3.
vec3 modelLight(highp vec3 p) {
	highp vec3 g = p - ${glslVec3(model.centre_pc)};
	highp vec3 a = abs(g);
	float L = 0.0;
	if (all(lessThanEqual(a, ${glslVec3(boxes.inner.half_extent_pc)}))) {
		L = textureLod(uModelInner, ${boxUvw(boxes.inner)}, 0.0).r;
	} else if (all(lessThanEqual(a, ${glslVec3(boxes.outer.half_extent_pc)}))) {
		L = textureLod(uModelOuter, ${boxUvw(boxes.outer)}, 0.0).r;
	}
	return L * ${glslFloat(1 / model.texture_scale)} * modelColour(g);
}

vec3 fainter(float cut) {
	float at = clamp((cut + ${glslFloat(-axis.first)}) * ${glslFloat(1 / axis.step)}, 0.0, ${(entries - 1.001).toFixed(3)});
	int i = int(at);
	return mix(uFainter[i], uFainter[i + 1], at - float(i));
}
`;
}
