/**
 * The coarse dust past the nest's box (`docs/export-format/dust.md`, block
 * `far`): layer 4's shape about the Galactic centre, so the dust lane does not
 * stop where the Sun-centred nest ends. Only the glow reads it, and only where
 * no level of the nest holds the point, so nothing seen from the Sun changes.
 */

import { KIND_VOLUME } from '#lib/fetch/extrasolar/container.ts';
import { fetchExtrasolarFile } from '#lib/fetch/extrasolar/files.ts';
import { levelReadGlsl, type LevelShape } from '#lib/scene/dust/march.ts';
import {
	NestFormatError,
	fetchNestMetadata,
	type NestFarEntry,
	type NestTier
} from '#lib/scene/dust/nest.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { glslFloat, glslVec3 } from '#lib/scene/dust/glsl.ts';

export type FarDustEntry = NestFarEntry;

/** The volume in memory, R8 codes, x fastest. */
export interface FarDust {
	entry: FarDustEntry;
	size: Vec3;
	codes: Uint8Array;
}

function check(entry: FarDustEntry): void {
	const ok =
		entry.half_extent_pc.every((x) => x > 0) &&
		entry.floor > 0 &&
		entry.top > entry.floor &&
		(entry.z_map === 'asinh' ? entry.z_scale_pc > 0 : entry.z_map === 'linear');
	if (!ok) throw new NestFormatError('dust metadata.json: far');
}

/** The far dust of the nest that draws. */
export async function fetchFarDust(tier: NestTier): Promise<FarDust> {
	const meta = await fetchNestMetadata();
	// The glow loads only once the nest draws.
	if (!meta) throw new NestFormatError('dust metadata.json: no nest for the far dust');
	const entry = meta.far;
	check(entry);
	const file = entry[tier];
	const container = await fetchExtrasolarFile(file.path, meta.token, {
		prefix: 'dust',
		priority: 'low'
	});
	if (container.kind !== KIND_VOLUME) {
		throw new NestFormatError(`dust ${file.path}: kind ${container.kind}, not a volume`);
	}
	const codes = container.uint8('codes');
	if (codes.length !== file.size[0] * file.size[1] * file.size[2]) {
		throw new NestFormatError(`dust ${file.path}: texel count`);
	}
	return { entry, size: file.size, codes };
}

/** Spacing of the reads along the ray, in cells of a level, past which they
 *  move to the next coarser level, all of the way at twice that. A coarser cell
 *  holds the mean of the finer ones, so a step much longer than a cloud takes
 *  its share of it, not all or none, which flickers as the camera moves. */
export const READS_PER_CELL = 4;

/**
 * GLSL of `glowDensity(p, spacing)`: the nest's density where a level holds `p`,
 * else the far dust's, from the finest level whose cells are not much finer
 * than `spacing` (pc), the distance between reads along the ray. Without far
 * dust it is the nest's alone.
 */
export function glowDensityGlsl(levels: readonly LevelShape[], far: FarDustEntry | null): string {
	const reads = levels
		.map((level, i) => {
			const cell = Math.max(...level.half.map((h, k) => (2 * h) / level.size[k]));
			// A level keeps all of a point no coarser one holds.
			const coarser = levels
				.slice(0, i)
				.map((c) => `all(lessThanEqual(a, ${glslVec3(c.half)}))`)
				.join(' || ');
			const keep =
				i === 0
					? '1.0'
					: `${coarser} ? 1.0 - smoothstep(${glslFloat(READS_PER_CELL * cell)}, ${glslFloat(2 * READS_PER_CELL * cell)}, spacing) : 1.0`;
			return `if (rest > 0.0 && all(lessThanEqual(a, ${glslVec3(level.half)}))) {
		float w = ${keep};
		if (w > 0.0) v += rest * w * ${levelReadGlsl(level, i)};
		rest *= 1.0 - w;
	}`;
		})
		.reverse()
		.join('\n\t');
	const tail = far ? 'if (rest > 0.0) v += rest * farDensity(p);' : '';
	return /* glsl */ `
${far ? farDensityGlsl(far) : ''}
highp float glowDensity(highp vec3 p, float spacing) {
	highp vec3 a = abs(p);
	float v = 0.0;
	float rest = 1.0;
	${reads}
	${tail}
	return v;
}
`;
}

function farDensityGlsl(far: FarDustEntry): string {
	const [hx, hy, hz] = far.half_extent_pc;
	const w =
		far.z_map === 'asinh'
			? `asinh(g.z / ${glslFloat(far.z_scale_pc)}) * ${glslFloat(0.5 / Math.asinh(hz / far.z_scale_pc))}`
			: `g.z * ${glslFloat(0.5 / hz)}`;
	return /* glsl */ `
uniform highp sampler3D uFar;
highp float farDensity(highp vec3 p) {
	highp vec3 g = p - ${glslVec3(far.centre_pc)};
	if (any(greaterThan(abs(g), ${glslVec3(far.half_extent_pc)}))) return 0.0;
	highp vec3 uvw = vec3(g.x * ${glslFloat(0.5 / hx)}, g.y * ${glslFloat(0.5 / hy)}, ${w}) + 0.5;
	return ${glslFloat(far.floor)} * (exp(textureLod(uFar, uvw, 0.0).r * ${glslFloat(Math.log1p(far.top / far.floor))}) - 1.0);
}
`;
}
