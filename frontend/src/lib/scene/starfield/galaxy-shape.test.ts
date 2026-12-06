import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { Container, nodeInfo } from '#lib/fetch/extrasolar/container.ts';
import { gunzip } from '#lib/fetch/gz.ts';
import expected from '#lib/fetch/extrasolar/__fixtures__/expected.json';
import {
	SPRITE_GROWTH_POWER,
	TYPE_ELLIPTICAL,
	HAS_IMAGE,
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
	});
});
