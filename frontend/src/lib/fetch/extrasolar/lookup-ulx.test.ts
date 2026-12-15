import { describe, expect, it } from 'vitest';
import { makeStarBody } from '#lib/scene/focus/star-focus.ts';
import { Container, KIND_TILE } from './container';
import { ExtrasolarLookup, ULX_SLUG, hasDistance, homeRow, type LookupSource } from './lookup';
import { idOf, metadataTile, split, syntheticExport, table } from './__fixtures__/synthetic';
import { own } from './__fixtures__/export';
import { encode, tileInfoBytes } from './__fixtures__/writer';

// A ULX candidate, at home in table 12 (ULX), at its host's distance.
const ULX = idOf(0, 12);
const TOKEN = 'f'.repeat(16);

function source(): LookupSource {
	const { meta, payloads } = syntheticExport();
	meta.tables[ULX_SLUG] = table(ULX_SLUG, 12, TOKEN);
	const files: Record<string, Uint8Array> = {
		...payloads,
		'metadata/0/0.bin.gz': metadataTile(meta.tables.metadata.token, [
			{
				id: ULX,
				name: '2CXO J140313.9+541810',
				class: 'ultraluminous X-ray source',
				mask: 1 << 12,
				object: false
			}
		]),
		'ulx/split.bin.gz': split(TOKEN),
		'ulx/0/0.bin.gz': encode(
			KIND_TILE,
			TOKEN,
			1,
			[
				{ name: 'id', type: 'id', values: [ULX] },
				{ name: 'class_basis', type: 'dict', values: ['candidate'] },
				{ name: 'ra', type: 'float64', values: [210.808215960462] },
				{ name: 'dec', type: 'float64', values: [54.3028215158464] },
				{ name: 'adopted_distance', type: 'float64', values: [6752590] },
				{ name: 'adopted_method', type: 'dict', values: ['galaxy'] }
			],
			tileInfoBytes(0, 0, 12)
		)
	};
	return {
		metadata: async () => meta,
		file: async (path) => new Container(own(files[path])),
		allowed: () => true
	};
}

describe('a ULX candidate', () => {
	it('reads its ULX row, and is placed at the distance of its host', async () => {
		const lookup = new ExtrasolarLookup(source());
		const result = await lookup.lookup(String(ULX));
		expect(result.kind).toBe('live');
		if (result.kind !== 'live') return;
		const { record } = result;
		expect(record.home).toBe(ULX_SLUG);
		expect(homeRow(record)?.text('class_basis')).toBe('candidate');
		expect(hasDistance(record)).toBe(true);
		expect(await lookup.tableNumber(ULX_SLUG)).toBe(12);
		expect(await lookup.tableNumber('no-such-table')).toBeNull();
	});

	it('has a place but no point, radius or light of its own', async () => {
		const result = await new ExtrasolarLookup(source()).lookup(String(ULX));
		if (result.kind !== 'live') throw new Error(result.kind);
		const { extrasolar } = makeStarBody(result.record, null);
		const scene = extrasolar!.scene!;
		expect(Math.hypot(...scene)).toBeGreaterThan(0);
		expect([extrasolar!.tree, extrasolar!.radiusKm, extrasolar!.absMag]).toEqual([
			null,
			null,
			null
		]);
	});
});
