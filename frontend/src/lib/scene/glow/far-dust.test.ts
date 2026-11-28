import { afterEach, describe, expect, it, vi } from 'vitest';
import { KIND_VOLUME } from '#lib/fetch/extrasolar/container.ts';
import { NestFormatError, type NestFarEntry } from '#lib/scene/dust/nest.ts';
import { READS_PER_CELL, fetchFarDust, glowDensityGlsl } from './far-dust';
import { glslFloat, glslVec3 } from '#lib/scene/dust/glsl.ts';

const net = vi.hoisted(() => ({ meta: null as unknown, file: vi.fn() }));

vi.mock('#lib/scene/dust/nest.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/scene/dust/nest.ts')>()),
	fetchNestMetadata: async () => net.meta
}));
vi.mock('#lib/fetch/extrasolar/files.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/fetch/extrasolar/files.ts')>()),
	fetchExtrasolarFile: net.file
}));

afterEach(() => net.file.mockReset());

const FAR: NestFarEntry = {
	centre_pc: [8277, 0, -21],
	half_extent_pc: [24000, 24000, 3000],
	z_map: 'asinh',
	z_scale_pc: 150,
	floor: 1e-6,
	top: 4.02e-4,
	high: { path: 'high/far.bin.gz', size: [4, 4, 2], bytes: 1 },
	low: { path: 'low/far.bin.gz', size: [2, 2, 2], bytes: 1 }
};
const LEVELS = [
	{
		half: [20000, 20000, 2000] as [number, number, number],
		floor: 1e-6,
		span: 1,
		size: [2, 2, 2] as [number, number, number]
	},
	{
		half: [3000, 3000, 3000] as [number, number, number],
		floor: 1e-6,
		span: 1,
		size: [2, 2, 2] as [number, number, number]
	}
];

describe('the far dust', () => {
	it('is refused where the host draws no nest', async () => {
		net.meta = null;
		await expect(fetchFarDust('high')).rejects.toThrow(NestFormatError);
		expect(net.file).not.toHaveBeenCalled();
	});

	it('comes under the dust prefix and the nest’s token, by tier', async () => {
		net.meta = { token: 'nest', far: FAR };
		net.file.mockResolvedValue({ kind: KIND_VOLUME, uint8: () => new Uint8Array(8) });
		const far = await fetchFarDust('low');
		expect(far?.codes).toHaveLength(8);
		expect(net.file).toHaveBeenCalledWith('low/far.bin.gz', 'nest', {
			prefix: 'dust',
			priority: 'low'
		});
	});

	it('is refused when the file or the block is not what the reader needs', async () => {
		net.meta = { token: 'nest', far: FAR };
		net.file.mockResolvedValue({ kind: KIND_VOLUME, uint8: () => new Uint8Array(7) });
		await expect(fetchFarDust('low')).rejects.toThrow(NestFormatError);
		net.meta = { token: 'nest', far: { ...FAR, top: 0 } };
		await expect(fetchFarDust('low')).rejects.toThrow(NestFormatError);
	});
});

describe('the glow’s dust', () => {
	it('is the nest’s alone without far dust', () => {
		const glsl = glowDensityGlsl(LEVELS, null);
		expect(glsl).not.toContain('farDensity');
		expect(glsl.match(/textureLod/g)).toHaveLength(2);
	});

	it('reads the far dust only where no level of the nest holds the point', () => {
		const glsl = glowDensityGlsl(LEVELS, FAR);
		expect(glsl).toContain('if (rest > 0.0) v += rest * farDensity(p);');
		expect(glsl).toContain(`* ${glslFloat(Math.log1p(FAR.top / FAR.floor))}) - 1.0)`);
		expect(glsl.match(/textureLod/g)).toHaveLength(3);
	});

	it('moves a level to the coarser one as the reads spread past its cells', () => {
		const glsl = glowDensityGlsl(LEVELS, FAR);
		// Level 1's cell is 3000 pc; level 0, the coarsest, is always whole.
		const cell = READS_PER_CELL * 3000;
		expect(glsl).toContain(
			`? 1.0 - smoothstep(${glslFloat(cell)}, ${glslFloat(2 * cell)}, spacing) : 1.0`
		);
		expect(glsl.indexOf('uLevel1')).toBeLessThan(glsl.indexOf('uLevel0'));
		expect(glsl.match(/smoothstep/g)).toHaveLength(1);
	});

	it('keeps a level whole where no coarser one holds the point', () => {
		const glsl = glowDensityGlsl(LEVELS, FAR);
		expect(glsl).toContain(
			`float w = all(lessThanEqual(a, ${glslVec3([20000, 20000, 2000])})) ? 1.0 - `
		);
	});
});
