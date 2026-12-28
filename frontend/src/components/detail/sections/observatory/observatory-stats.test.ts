import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ActivityFile } from '#lib/fetch/activity.ts';
import type { ObservatoryIndex, ObservatoryPlace } from '#lib/fetch/nomenclature/observatories.ts';
import { observatoryStats, observatoryTypeStats } from './observatory-stats.ts';

const asteroids = { n: 250814, by_year: { '2005': 250814 }, found_by: [] };

function index(place: Partial<ObservatoryPlace>): ObservatoryIndex {
	return {
		places: { here: { name: 'Here', type: 'observatory', ...place } },
		objects: { 'probe-1': 'Juno', 'probe-2': 'Voyager 1' },
		signals: { since: '2024-12-03', until: '2026-12-28' }
	};
}

const cards = (place: Partial<ObservatoryPlace>, detail = {}, feed: ActivityFile | null = null) =>
	observatoryStats('here', detail, index(place), feed).map((s) => [s.label, s.value, s.note]);

describe('observatoryStats', () => {
	it('qualifies each count of a site and keeps the year it opened', () => {
		expect(
			cards({
				asteroids,
				comets: { n: 38, names: ['Bok', 'Spacewatch'] },
				exoplanets: [{ id: 'x-1', year: 2006 }],
				opened: 1958
			})
		).toEqual([
			['Asteroids', '250,814', 'numbered'],
			['Comets', '38', 'named Bok, Spacewatch'],
			['Opened', '1958', undefined]
		]);
	});

	it('says when a site closed before when it opened', () => {
		expect(cards({ opened: 1905, closed: 1972 })).toEqual([['Closed', '1972', 'opened 1905']]);
	});

	it('names what gathers the light, and calls a possible lens an aperture', () => {
		const label = (kind: 'optical' | 'radio', aperture_m: number) =>
			cards({ type: 'telescope' }, { kind, aperture_m })[0][0];
		expect(label('optical', 4)).toBe('Mirror');
		expect(label('optical', 0.91)).toBe('Aperture');
		expect(label('radio', 70)).toBe('Dish');
	});

	it('shows the size and dates of a telescope without the index', () => {
		const detail = { kind: 'optical', aperture_m: 4, first_light: '1973-02-27' } as const;
		expect(observatoryStats('here', detail, null, null).map((s) => s.label)).toEqual([
			'Mirror',
			'First light'
		]);
	});

	describe('of a dish', () => {
		beforeEach(() => void vi.useFakeTimers({ now: new Date('2026-12-28T12:00:00Z') }));
		afterEach(() => void vi.useRealTimers());

		const signals = {
			by_month: { '2025-09': 32 },
			last: '2025-09-10',
			spacecraft: [
				{ id: 'probe-1', days: 93 },
				{ id: 'probe-2', days: 161 }
			]
		};
		const feed = (at: string, dish = 'here') =>
			({
				generated_at: '2026-12-28T06:01:00Z',
				objects: { 'probe-1': { seen: { dsn: { code: 'JNO', last_contact: at, dish } } } }
			}) as unknown as ActivityFile;
		const detail = { kind: 'radio', aperture_m: 70 } as const;
		const second = (f: ActivityFile | null) => cards({ type: 'telescope', signals }, detail, f)[1];

		it('names the spacecraft it listens to now', () => {
			expect(second(feed('2026-12-28T11:55:00Z')).slice(0, 2)).toEqual(['Listening to', 'Juno']);
		});

		it('is not live on a feed that stopped', () => {
			expect(second(feed('2026-12-28T06:00:00Z'))[0]).toBe('Last signal');
		});

		it('falls back to the last signal of the record', () => {
			for (const f of [null, feed('2026-12-28T11:55:00Z', 'dss-43')])
				expect(second(f).slice(0, 2)).toEqual(['Last signal', 'Sep 10, 2025']);
		});

		it('counts the spacecraft since the record began', () => {
			expect(cards({ type: 'telescope', signals }, detail)[2]).toEqual([
				'Spacecraft',
				'2',
				'since 2024'
			]);
		});
	});
});

it('counts the places of a type and their countries', () => {
	const place = (type: ObservatoryPlace['type'], rest = {}) => ({ name: 'A', type, ...rest });
	const places = {
		a: place('observatory', { country: 'US' }),
		b: place('observatory', { country: 'CL' }),
		c: place('telescope', { parent: 'a' }),
		d: place('telescope', { parent: 'a' }),
		e: place('telescope', { country: 'DE' })
	};
	const values = (type: ObservatoryPlace['type']) =>
		observatoryTypeStats(type, { places, objects: {} }).map((s) => [s.label, s.value]);
	expect(values('observatory')).toEqual([
		['Observatories', '2'],
		['Countries', '2'],
		['Telescopes', '3']
	]);
	expect(values('telescope')).toEqual([
		['Telescopes', '3'],
		['Countries', '2']
	]);
});
