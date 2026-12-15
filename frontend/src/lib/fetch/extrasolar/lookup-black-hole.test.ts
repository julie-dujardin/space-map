import { describe, expect, it } from 'vitest';
import { Container, KIND_TILE } from './container';
import { ExtrasolarLookup, homeRow, type LookupSource } from './lookup';
import { idOf, metadataTile, split, syntheticExport, table } from './__fixtures__/synthetic';
import { own } from './__fixtures__/export';
import { encode, tileInfoBytes } from './__fixtures__/writer';

// The central black hole of a galaxy, at home in table 11 (Black-hole mass).
const HOLE = idOf(0, 11);
const TOKEN = 'e'.repeat(16);

function source(): LookupSource {
	const { meta, payloads } = syntheticExport();
	meta.tables['black-hole-mass'] = table('black-hole-mass', 11, TOKEN);
	const files: Record<string, Uint8Array> = {
		...payloads,
		'metadata/0/0.bin.gz': metadataTile(meta.tables.metadata.token, [
			{ id: HOLE, name: 'Sgr A*', class: 'black hole', mask: 1 << 11, object: true }
		]),
		'black-hole-mass/split.bin.gz': split(TOKEN),
		'black-hole-mass/0/0.bin.gz': encode(
			KIND_TILE,
			TOKEN,
			1,
			[
				{ name: 'id', type: 'id', values: [HOLE] },
				{ name: 'class_basis', type: 'dict', values: ['confirmed'] },
				{ name: 'mass_method', type: 'dict', values: ['orbits'] },
				{ name: 'mass', type: 'float32', values: [4.297e6] },
				{ name: 'ra', type: 'float64', values: [266.4168] },
				{ name: 'dec', type: 'float64', values: [-29.0078] },
				{ name: 'adopted_distance', type: 'float64', values: [8277] },
				{ name: 'adopted_method', type: 'dict', values: ['host'] }
			],
			tileInfoBytes(0, 0, 11)
		)
	};
	return {
		metadata: async () => meta,
		file: async (path) => new Container(own(files[path])),
		allowed: () => true
	};
}

describe('a central black hole', () => {
	it('reads its Metadata row and its Black-hole mass row', async () => {
		const result = await new ExtrasolarLookup(source()).lookup(String(HOLE));
		expect(result.kind).toBe('live');
		if (result.kind !== 'live') return;
		const { record } = result;
		expect(record.metadata.name).toBe('Sgr A*');
		expect(record.metadata.class).toBe('black hole');
		expect(record.home).toBe('black-hole-mass');
		const row = homeRow(record);
		expect(row?.number('mass')).toBeCloseTo(4.297e6, -2);
		expect(row?.number('adopted_distance')).toBe(8277);
		expect(row?.text('mass_method')).toBe('orbits');
	});
});
