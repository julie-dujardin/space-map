import { describe, expect, it } from 'vitest';
import { dwarfOfMass } from './dwarf';

describe('dwarfOfMass', () => {
	it('reads the dwarf sequence between its rows', () => {
		expect(dwarfOfMass(1)).toEqual({ teff: 5770, absG: 4.635 });
		const m0 = dwarfOfMass(0.555);
		expect(m0.teff).toBeCloseTo((3850 + 3770) / 2, 9);
		expect(m0.absG).toBeCloseTo((8.16 + 8.44) / 2, 9);
	});

	it('holds the ends of the table, with a G from V above B3V', () => {
		expect(dwarfOfMass(100)).toEqual({ teff: 44900, absG: -5.821 });
		expect(dwarfOfMass(0.01)).toEqual({ teff: 2060, absG: 17.3 });
	});
});
