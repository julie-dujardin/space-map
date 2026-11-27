import { afterEach, describe, expect, it, vi } from 'vitest';
import { KIND_VOLUME } from '#lib/fetch/extrasolar/container.ts';
import { NestFormatError } from '#lib/scene/dust/nest.ts';
import {
	checkModel,
	fainterAxis,
	fetchModelVolume,
	modelColours,
	modelFainter,
	modelGlsl,
	modelReach,
	type GlowModel
} from './model';
import { glslFloat } from '#lib/scene/dust/glsl.ts';

const fetchFile = vi.hoisted(() => vi.fn());

vi.mock('#lib/fetch/extrasolar/files.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/fetch/extrasolar/files.ts')>()),
	fetchExtrasolarFile: fetchFile
}));

afterEach(() => fetchFile.mockReset());

const rows = (n: number) =>
	Array.from({ length: n }, () => [0.3, 0.3, 0.4] as [number, number, number]);

/** The served block's shape, at a small size. */
const MODEL: GlowModel = {
	model: true,
	texture_scale: 16384,
	centre_pc: [8277, 0, -21],
	boxes: {
		inner: { half_extent_pc: [24000, 24000, 3000], z_map: 'asinh', z_scale_pc: 150 },
		outer: { half_extent_pc: [64000, 64000, 64000], z_map: 'linear', z_scale_pc: 0 }
	},
	tiers: {
		high: {
			inner: { size: [4, 4, 2], path: 'high/model-inner.bin.gz', bytes: 1 },
			outer: { size: [2, 2, 2], path: 'high/model-outer.bin.gz', bytes: 1 }
		},
		low: {
			inner: { size: [2, 2, 2], path: 'low/model-inner.bin.gz', bytes: 1 },
			outer: { size: [2, 2, 2], path: 'low/model-outer.bin.gz', bytes: 1 }
		}
	},
	colour: {
		radius_step_pc: 1000,
		radii: 31,
		height_step_pc: 1000,
		heights: 2,
		reach_pc: 30000,
		shells_pc: [45000, 55000],
		rgb: rows(65)
	},
	fainter: {
		magnitudes: [-20, -19.5, -19],
		share: [
			[1, 1, 1],
			[0.9, 0.95, 0.99],
			[0.5, 0.6, 0.7]
		]
	},
	far_side_arms: 1
};

describe('the model block', () => {
	it('is read when it is whole', () => {
		expect(() => checkModel(MODEL)).not.toThrow();
	});

	it('is a format error, not a TypeError, without its fainter table', () => {
		const without: Partial<GlowModel> = { ...MODEL };
		delete without.fainter;
		expect(() => checkModel(without as GlowModel)).toThrow(NestFormatError);
	});

	it('is a format error when the march could not read it', () => {
		const colour = { ...MODEL.colour, rgb: rows(64) };
		expect(() => checkModel({ ...MODEL, colour })).toThrow(NestFormatError);
		const inner = { ...MODEL.boxes.inner, z_scale_pc: 0 };
		expect(() => checkModel({ ...MODEL, boxes: { ...MODEL.boxes, inner } })).toThrow(
			NestFormatError
		);
		const fainter = { ...MODEL.fainter, share: MODEL.fainter.share.slice(1) };
		expect(() => checkModel({ ...MODEL, fainter })).toThrow(NestFormatError);
		const short = {
			...MODEL.fainter,
			share: [
				[1, 1, 1],
				[0.9, 0.95],
				[0.5, 0.6, 0.7]
			]
		};
		expect(() => checkModel({ ...MODEL, fainter: short as GlowModel['fainter'] })).toThrow(
			NestFormatError
		);
		expect(() => checkModel({ ...MODEL, texture_scale: 0 })).toThrow(NestFormatError);
	});
});

describe('the model volumes', () => {
	it('come under the glow prefix and the glow’s token, one per box', async () => {
		fetchFile.mockImplementation(async (path: string) => ({
			kind: KIND_VOLUME,
			uint16: () => new Uint16Array(path.includes('inner') ? 32 : 8)
		}));
		const volume = await fetchModelVolume('0123456789abcdef', MODEL, 'high');
		expect(volume.inner.size).toEqual([4, 4, 2]);
		expect(volume.inner.data).toHaveLength(32);
		expect(volume.outer.data).toHaveLength(8);
		expect(fetchFile).toHaveBeenCalledWith('high/model-inner.bin.gz', '0123456789abcdef', {
			prefix: 'glow',
			priority: 'low'
		});
	});

	it('are refused when a file is not a volume or holds another count of texels', async () => {
		fetchFile.mockResolvedValue({ kind: 3, uint16: () => new Uint16Array(32) });
		await expect(fetchModelVolume('t', MODEL, 'high')).rejects.toThrow(NestFormatError);
		fetchFile.mockResolvedValue({ kind: KIND_VOLUME, uint16: () => new Uint16Array(7) });
		await expect(fetchModelVolume('t', MODEL, 'low')).rejects.toThrow(NestFormatError);
	});
});

describe('the fainter table', () => {
	it('has its first magnitude and its step as its axis', () => {
		expect(fainterAxis(MODEL.fainter)).toEqual({ first: -20, step: 0.5 });
		const axis = fainterAxis({ ...MODEL.fainter, magnitudes: [-5, -4.9, -4.8] });
		expect(axis.first).toBe(-5);
		expect(axis.step).toBeCloseTo(0.1, 12);
	});

	it('is a format error when its magnitudes are not evenly spaced, or are one', () => {
		expect(() => fainterAxis({ ...MODEL.fainter, magnitudes: [-20, -19.5, -18.5] })).toThrow(
			NestFormatError
		);
		expect(() => fainterAxis({ ...MODEL.fainter, magnitudes: [-20] })).toThrow(NestFormatError);
	});

	it('packs one vec3 a row', () => {
		expect(Array.from(modelFainter(MODEL))).toEqual(
			[1, 1, 1, 0.9, 0.95, 0.99, 0.5, 0.6, 0.7].map((x) => Math.fround(x))
		);
	});
});

describe('the march’s model code', () => {
	it('reads the boxes as the format says, in flux per pc³', () => {
		const glsl = modelGlsl(MODEL);
		expect(glsl).toContain('uniform vec3 uModelColour[65];');
		// The inner box maps height through asinh, the outer one linearly.
		expect(glsl).toContain(`asinh(g.z / 150.0) * ${glslFloat(0.5 / Math.asinh(20))}`);
		expect(glsl).toContain(`g.z * ${glslFloat(0.5 / 64000)}`);
		expect(glsl).toContain(`L * ${glslFloat(1 / 16384)} * modelColour(g)`);
		// The shells past the reach: two edges, rows 62 to 64.
		expect(glsl.match(/k \+= r >= /g)).toHaveLength(2);
		expect(glsl).toContain('uModelColour[62 + k]');
		// Each fetch sits in a branch of its own.
		expect(glsl.match(/textureLod/g)).toHaveLength(2);
		expect(glsl).not.toMatch(/\?[^;]*textureLod/);
	});

	it('reads the fainter share at a cut between two rows, held at the ends', () => {
		const glsl = modelGlsl(MODEL);
		expect(glsl).toContain('uniform vec3 uFainter[3];');
		expect(glsl).toContain('clamp((cut + 20.0) * 2.0, 0.0, 1.999)');
	});

	it('packs the colour table as one vec3 a row', () => {
		expect(modelColours(MODEL)).toHaveLength(65 * 3);
	});
});

describe('the model’s reach', () => {
	it('is the far corner of the outer box from the Sun', () => {
		expect(modelReach(MODEL)).toBeCloseTo(Math.hypot(72277, 64000, 64021), 6);
	});
});
