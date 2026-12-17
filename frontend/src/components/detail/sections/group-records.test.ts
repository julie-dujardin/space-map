import { describe, expect, it } from 'vitest';
import { recordReading } from './group-records';

const card = (record: string, value: number, family?: string) =>
	recordReading({ record, primary_id: 'x-1', name: 'A', value, family });

describe('recordReading', () => {
	it('gives each record its label and unit', () => {
		expect(card('nearest', 2.639)?.label).toBe('Nearest');
		expect(card('nearest', 2.639)?.reading.value).toMatch(/ly/);
		expect(card('hottest', 135400)?.reading.value).toMatch(/°C/);
		expect(card('most_massive', 1.398)?.reading.value).toMatch(/× Sun/);
		expect(card('shortest_orbit', 0.008)?.reading.value).toMatch(/^11\.5\s?min$/);
		expect(card('brightest_halpha', 1e-12)?.reading.value).toMatch(/W\/m²/);
	});

	it('gives a spin in ms under a second', () => {
		expect(card('fastest_spin', 0.001396)?.reading.value).toMatch(/^1\.4\s?ms$/);
		expect(card('slowest_spin', 75.89)?.reading.value).toMatch(/^75\.9\s?s$/);
	});

	it('says what the most massive compact object of a binary weighs', () => {
		const found = card('most_massive_compact', 10);
		expect(found?.label).toBe('Most massive');
		expect(found?.reading.definition).toBe('Mass of the compact object');
	});

	it('notes the family of the nearest member on the compact-object page', () => {
		const found = card('nearest', 152.5, 'black-hole');
		expect([found?.label, found?.note]).toEqual(['Nearest', 'Black hole']);
	});

	it('shows no card for a record it does not know', () => {
		expect(card('oldest', 1)).toBeNull();
	});
});
