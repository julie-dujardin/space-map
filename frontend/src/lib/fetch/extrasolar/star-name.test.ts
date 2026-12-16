import { describe, expect, it, vi } from 'vitest';
import {
	COMPANION,
	POINT,
	PULSAR,
	binaryPulsarPoint,
	heldRecord
} from './__fixtures__/binary-pulsar';
import type { ExtrasolarRecord } from './lookup';
import { starPageName } from './star-name';

const records = new Map<number, () => ExtrasolarRecord>([[POINT, binaryPulsarPoint]]);

vi.mock('#lib/fetch/objects/object-data.ts', () => ({
	fetchObjectDetail: async () => null
}));

vi.mock('./lookup', async (importOriginal) => {
	const actual = await importOriginal<typeof import('./lookup')>();
	return {
		...actual,
		extrasolarLookup: {
			live: async (id: number) => {
				const record = records.get(Number(id));
				return record ? { kind: 'live', record: record() } : { kind: 'missing', reason: 'no-row' };
			}
		}
	};
});

/** A held star of the point with the class `cls`. */
function held(cls: string): ExtrasolarRecord {
	const record = heldRecord(COMPANION);
	return { ...record, metadata: { ...record.metadata, class: cls } };
}

describe('the name of a central black hole', () => {
	it("is its galaxy's name with an asterisk where it has none", async () => {
		const record = heldRecord(COMPANION);
		const hole = {
			...record,
			home: 'black-hole-mass',
			metadata: { ...record.metadata, name: null, class: 'black hole', parent: POINT },
			rows: new Map()
		} as ExtrasolarRecord;
		expect(await starPageName(hole)).toBe('PSR J1012+5307*');
		expect(await starPageName({ ...hole, metadata: { ...hole.metadata, name: 'Sgr A*' } })).toBe(
			'Sgr A*'
		);
	});
});

describe('the name of a held compact object', () => {
	it("names a pulsar by its point's timing row", async () => {
		expect(await starPageName(heldRecord(PULSAR))).toBe('PSR J1012+5307');
	});

	it('names any other by its node and its class', async () => {
		expect(await starPageName(held('black hole'))).toBe('PSR J1012+5307 black hole');
		expect(await starPageName(held('neutron star'))).toBe('PSR J1012+5307 neutron star');
		expect(await starPageName(held('white dwarf'))).toBe('PSR J1012+5307 white dwarf');
		expect(await starPageName(held('compact object'))).toBe('PSR J1012+5307 compact object');
	});

	it('names a pulsar by its node and its class where the node has no timing', async () => {
		const point = binaryPulsarPoint();
		const rows = new Map([...point.rows].filter(([slug]) => slug !== 'pulsar-timing'));
		records.set(POINT, () => ({ ...point, rows }));
		try {
			expect(await starPageName(heldRecord(PULSAR))).toBe('PSR J1012+5307 pulsar');
		} finally {
			records.set(POINT, binaryPulsarPoint);
		}
	});

	it('names an unnamed star by its role in an X-ray binary or a binary pulsar', async () => {
		const star = (sources: string[]) => {
			const record = heldRecord(COMPANION, sources);
			return { ...record, metadata: { ...record.metadata, class: 'star' } };
		};
		expect(await starPageName(star(['fortin-lmxb']))).toBe('PSR J1012+5307 donor star');
		expect(await starPageName(star(['atnf-psrcat']))).toBe('PSR J1012+5307 companion star');
		expect(await starPageName(star(['msc']))).toBe('');
	});

	it('gives a star with a home of its own no such name', async () => {
		const record = { ...held('black hole'), home: 'point-source' };
		expect(await starPageName(record)).toBe('');
	});

	it('gives a held star of class star no such name', async () => {
		expect(await starPageName(held('star'))).toBe('');
	});

	it('gives a star its own timing name, with PSR before a J or B name', async () => {
		const point = binaryPulsarPoint();
		const record = { ...point, metadata: { ...point.metadata, name: null } };
		expect(await starPageName(record)).toBe('PSR J1012+5307');
	});
});
