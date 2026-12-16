import { readFileSync } from 'node:fs';
import { DataUtils } from 'three';
import { describe, expect, it } from 'vitest';
import { Container, nodeInfo } from '#lib/fetch/extrasolar/container.ts';
import { gunzip } from '#lib/fetch/gz.ts';
import expected from '#lib/fetch/extrasolar/__fixtures__/expected.json';
import { DUST_VIEW, DUST_VIEWS } from './__fixtures__/dust-ratio';
import { glslFunctions } from './__fixtures__/glsl';
import {
	GALAXY_SHAPE_GLSL,
	POINT_CONTRAST,
	SPRITE_GROWTH_POWER,
	TYPE_ELLIPTICAL,
	HAS_IMAGE,
	galaxyViewTexture,
	shapeRows,
	spriteGrowth,
	spriteShare,
	tiltAttenuation
} from './galaxy-shape';
import { CONTRAST } from './material';

async function fixture(name: string): Promise<Container> {
	const bytes = readFileSync(
		new URL(`../../fetch/extrasolar/__fixtures__/${name}`, import.meta.url)
	);
	return new Container(await gunzip(new Response(bytes)).arrayBuffer());
}

describe('the handover from point to sprite', () => {
	it('starts at 1 px and ends at 2 px of half-light diameter, smooth between', () => {
		expect(spriteShare(0.5)).toBe(0);
		expect(spriteShare(1)).toBe(0);
		expect(spriteShare(1.5)).toBeCloseTo(0.5, 12);
		expect(spriteShare(2)).toBe(1);
		expect(spriteShare(40)).toBe(1);
	});

	it('grows the light past 2 px so that it goes as the flux', () => {
		expect(SPRITE_GROWTH_POWER).toBe(2 * (1 - CONTRAST));
		expect(POINT_CONTRAST).toBe(CONTRAST);
		expect(spriteGrowth(1)).toBe(1);
		expect(spriteGrowth(2)).toBe(1);
		expect(spriteGrowth(8)).toBeCloseTo(2, 12);
	});
});

describe("a dusty disc's tilt", () => {
	it('dims nothing face-on, and most edge-on', () => {
		expect(tiltAttenuation(1, 0.2)).toBeCloseTo(0, 12);
		expect(tiltAttenuation(-1, 0.2)).toBeCloseTo(0, 12);
		const edge = tiltAttenuation(0, 0.2);
		// Driver et al. 2008: about a magnitude for a disc edge-on in V.
		expect(edge).toBeGreaterThan(0.9);
		expect(edge).toBeLessThan(1.4);
		expect(tiltAttenuation(0.5, 0.2)).toBeGreaterThan(0);
		expect(tiltAttenuation(0.5, 0.2)).toBeLessThan(edge);
	});
});

describe("a card's view table", () => {
	type Vec3 = [number, number, number];
	const views = galaxyViewTexture(DUST_VIEWS);
	const { data, width } = views.image as { data: Float32Array; width: number };
	const sampler = (x: number, y: number) => [data[y * width + x], 0, 0, 1];
	// The shader's functions as they ship.
	const shader = glslFunctions<{
		galaxyDustView(views: typeof sampler, slot: number, n: Vec3, camera: Vec3, earth: Vec3): number;
		galaxyTilt(views: typeof sampler, tilt: number[], axis: Vec3, sight: Vec3, earth: Vec3): number;
	}>(GALAXY_SHAPE_GLSL);
	const minus = (a: Vec3) => a.map((x) => -x) as Vec3;

	it('reads the magnitude that the data code reads, on any axes', () => {
		for (const [slot, ...rest] of DUST_VIEW) {
			const [n, camera, earth] = [0, 3, 6].map((k) => rest.slice(k, k + 3) as Vec3);
			// A float texture of mag holds the millimag to 1e-4.
			expect(shader.galaxyDustView(sampler, slot, n, camera, earth)).toBeCloseTo(rest[9], 4);
		}
	});

	it('dims nothing from Earth', () => {
		// The cases from Earth, each card's own normal (not the face-on one).
		const earthward = DUST_VIEW.filter(
			(v) => [1, 2, 3].every((k) => v[3 + k] === v[6 + k]) && v[1] !== v[4]
		);
		expect(earthward.length).toBe(4);
		for (const [slot, ...rest] of earthward) {
			const [n, earth] = [0, 6].map((k) => rest.slice(k, k + 3) as Vec3);
			expect(Math.abs(shader.galaxyDustView(sampler, slot, n, earth, earth))).toBeLessThan(5e-4);
		}
	});

	it('takes a row’s table from its tilt w, over the point law’s contrast', () => {
		for (const [slot, ...rest] of DUST_VIEW) {
			const [n, camera, earth] = [0, 3, 6].map((k) => rest.slice(k, k + 3) as Vec3);
			// The int16 attribute normalized: w = −(slot + 1) / 32767 (`shapeRows`).
			const tilt = [...n, -(slot + 1) / 32767];
			const mag = shader.galaxyTilt(sampler, tilt, n, minus(camera), minus(earth));
			expect(mag).toBeCloseTo(rest[9] / POINT_CONTRAST, 4);
		}
	});

	it('takes Driver’s dust for a bulge share in w, and none at −1', () => {
		const n: Vec3 = [0, 0, 1];
		const [sight, earth]: Vec3[] = [
			[0.6, 0, -0.8],
			[0, 0, -1]
		];
		const driver = tiltAttenuation(-0.8, 0.3) - tiltAttenuation(-1, 0.3);
		expect(shader.galaxyTilt(sampler, [...n, 0.3], n, sight, earth)).toBeCloseTo(driver, 5);
		expect(shader.galaxyTilt(sampler, [...n, -1], n, sight, earth)).toBe(0);
	});

	it('lays out its tables by ID, a flat one on every azimuth', () => {
		const { data, width, height } = views.image as {
			data: Float32Array;
			width: number;
			height: number;
		};
		expect([width, height]).toEqual([16 * 24, 25]);
		// Slot 0 is ID 7's, flat; slot 1 ID 12's.
		expect(data[24 * width + 23]).toBeCloseTo(DUST_VIEWS['7'][24][0] / 1000, 6);
		expect(data[24 * width + 24 + 5]).toBeCloseTo(DUST_VIEWS['12'][24][5] / 1000, 6);
	});
});

describe("a gx node's shapes", () => {
	it('reads the shape ranges of the node and of its children', async () => {
		const info = nodeInfo(await fixture('shape-node.bin.gz'));
		expect(info.shapeRange).toBe(expected.shape.shape_range);
		expect([...info.childShapeRange]).toEqual(expected.shape.child_shape_range);
		const plain = nodeInfo(await fixture('node.bin.gz'));
		expect(plain.shapeRange).toBe(0);
		expect([...plain.childShapeRange]).toEqual(new Array(8).fill(0));
	});

	it('decodes the rows that the export wrote', async () => {
		const rows = shapeRows(await fixture('shape.bin.gz'));
		const want = expected.shape;
		expect(rows.rows).toBe(want.radius_pc.length);
		expect(rows.shaped).toBe(want.radius_pc.filter((r) => r !== null).length);
		want.radius_pc.forEach((r, i) => {
			if (r === null) {
				expect(rows.radiusPc[i]).toBe(0);
				return;
			}
			expect(Math.abs(rows.radiusPc[i] / r - 1)).toBeLessThan(1e-6);
			for (let c = 0; c < 3; c++) {
				expect(rows.tilt[4 * i + c] / 32767).toBeCloseTo(want.normal[i][c], 4);
			}
			expect(rows.thickness[i]).toBeCloseTo(want.thickness[i] / 255, 6);
			expect(rows.bulge[i]).toBeCloseTo(want.bulge[i] / 255, 6);
			expect(rows.bulgeIndex[i]).toBeCloseTo(2 ** (want.bulge_index[i] / 32 - 3), 6);
			expect(rows.bulgeRatio[i]).toBeCloseTo(2 ** (want.bulge_ratio[i] / 32 - 6), 6);
		});
		expect([...rows.type]).toEqual(want.type);
		// Bit 7: the galaxy has an image.
		expect(rows.imaged).toEqual(
			want.flags.flatMap((f, i) => ((f & HAS_IMAGE) !== 0 && want.radius_pc[i] !== null ? [i] : []))
		);
		// M 51 carries its own bulge of Salo et al. 2015: B/T 0.128, n 0.995, Re / h 0.257.
		expect(rows.bulge[0]).toBeCloseTo(0.128, 2);
		expect(rows.bulgeIndex[0]).toBeCloseTo(0.995, 1);
		expect(Math.abs(rows.bulgeRatio[0] / 0.2568 - 1)).toBeLessThan(0.011);
		// Bits 2 and 6: its B/T, n and Re / h are the model's.
		expect(want.flags[0] & (4 | 64)).toBe(4 | 64);
		// M 51 (Sbc) and NGC 891 and M 31 (Sb, so Sbc) dim by their tilt; the elliptical does not.
		expect(rows.tilt[3]).toBe(Math.round(rows.bulge[0] * 32767));
		expect(rows.type[3]).toBe(TYPE_ELLIPTICAL);
		expect(rows.tilt[4 * 3 + 3]).toBe(-32767);
		// M 31's card has the first view table, which its tilt takes in place of Driver's.
		expect(want.dust_view).toEqual([0, 0, 1, 0, 0]);
		expect(rows.tilt[4 * 2 + 3]).toBe(-1);
	});

	it('gives an elliptical no view table, as its card takes no dust', () => {
		// An elliptical and an Sc, each with a table.
		const one = DataUtils.toHalfFloat(1);
		const columns: Record<string, ArrayLike<number>> = {
			radius: Uint16Array.of(one, one),
			normal_u: Int16Array.of(0, 0),
			normal_v: Int16Array.of(0, 0),
			type: Uint8Array.of(TYPE_ELLIPTICAL, 4),
			dust_view: Uint16Array.of(1, 2)
		};
		const column = (name: string) => columns[name] ?? new Uint8Array(2);
		const file = {
			rows: 2,
			buffer: new ArrayBuffer(0),
			has: (name: string) => name in columns,
			float16Bits: column,
			int16: column,
			uint8: column,
			uint16: column
		} as unknown as Container;
		const rows = shapeRows(file);
		expect(rows.tilt[3]).toBe(-32767);
		expect(rows.tilt[4 + 3]).toBe(-2);
	});
});
