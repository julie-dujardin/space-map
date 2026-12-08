import { describe, expect, it } from 'vitest';
import { familiesOf, familyLinks } from './families';
import type { ExtrasolarFamily } from './files';
import { EXTENDED_SLUG } from './lookup';
import { decodeShape, nebulaRow } from './nebulae';
import { pointSourceRecord, tableRow } from './__fixtures__/record';

/** A NEBS payload as the export writes it (`shapes/format.py`, `encode`). */
function nebs(header: object, n: number, floats: number[], version = 1): ArrayBuffer {
	let text = new TextEncoder().encode(JSON.stringify(header));
	const padded = new Uint8Array(Math.ceil(text.length / 4) * 4).fill(32);
	padded.set(text);
	text = padded;
	const out = new ArrayBuffer(12 + text.length + 4 * floats.length);
	const view = new DataView(out);
	new Uint8Array(out, 0, 4).set(new TextEncoder().encode('NEBS'));
	view.setUint16(4, version, true);
	view.setUint32(8, text.length, true);
	new Uint8Array(out, 12, text.length).set(text);
	new Float32Array(out, 12 + text.length).set(floats);
	return out;
}

const HEADER = {
	token: 't',
	kind: 'measured',
	source: 'Martin et al. 2021',
	bands: [
		{ id: 'halpha', lines: ['halpha'], total: { flux_cgs: 1e-9, observed: true, citation: 'c' } },
		{ id: 'sii', lines: ['sii_6716', 'sii_6731'], total: null }
	],
	role: 'coarse',
	regions: [{ region: 3, file: 'crab-3', coarse: [0, 1] }],
	reference_distance_pc: 2000,
	depth_scales_with_distance: false,
	centre: { icrs_deg: [83.6, 22.0] },
	gaussians: 2
};

describe('a 3D shape file', () => {
	it('gives its header and its Gaussians: centres, covariances, then shares', () => {
		const floats = [1, 2, 3, 4, 5, 6, ...Array(12).fill(0.5), 0.25, 0, 0.75, 1];
		const shape = decodeShape(nebs(HEADER, 2, floats));
		expect(shape.header).toMatchObject({
			role: 'coarse',
			regions: [{ region: 3, file: 'crab-3', coarse: [0, 1] }],
			referenceDistancePc: 2000,
			depthScalesWithDistance: false,
			centreIcrsDeg: [83.6, 22.0],
			gaussians: 2,
			brightness: null,
			lacks: []
		});
		expect([...shape.centres]).toEqual([1, 2, 3, 4, 5, 6]);
		expect(shape.covariances).toHaveLength(12);
		expect([...shape.shares]).toEqual([0.25, 0, 0.75, 1]);
	});

	it('is refused when its length does not fit its count', () => {
		expect(() => decodeShape(nebs(HEADER, 2, [1, 2, 3]))).toThrow(/bytes for 2 Gaussians/);
		expect(() => decodeShape(new TextEncoder().encode('JUNKxxxxxxxx').buffer)).toThrow(
			/not a shape/
		);
	});

	it('is refused in a layout this reader does not know', () => {
		const floats = [1, 2, 3, 4, 5, 6, ...Array(12).fill(0.5), 0.25, 0, 0.75, 1];
		expect(() => decodeShape(nebs(HEADER, 2, floats, 2))).toThrow(/version 2/);
	});
});

describe('the Extended row of a nebula', () => {
	const FAMILIES: ExtrasolarFamily[] = [
		{ slug: 'planetary', wikidata: [], parents: [], published: 3, estimated: 0 },
		{ slug: 'bipolar', wikidata: [], parents: ['planetary'], published: 1, estimated: 0 }
	];

	it('reads its families from the nebula_families column', () => {
		const families = 0b11n;
		const row = tableRow(EXTENDED_SLUG, 10, [
			{ name: 'nebula_families', type: 'uint64', values: [families] },
			// The export computes it for every nebula.
			{ name: 'citations', type: 'list', values: [0] }
		]);
		const record = {
			...pointSourceRecord([]),
			rows: new Map([[EXTENDED_SLUG, row]]),
			home: EXTENDED_SLUG
		};
		const nebula = nebulaRow(record)!;
		expect(nebula.families).toBe(families);
		const published = familiesOf(nebula.families, FAMILIES);
		expect(familyLinks('nebula_family', published, [], FAMILIES)).toEqual([
			{ type: 'nebula_family', slug: 'nebula-bipolar', estimated: false }
		]);
	});
});
