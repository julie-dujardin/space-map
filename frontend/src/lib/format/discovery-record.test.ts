import { describe, expect, it } from 'vitest';
import type { GlobalObjectData, LocalizedObjectData } from '#lib/fetch/objects/object-data.ts';
import { discoveryRecord } from './discovery-record.ts';

const record = (global: Partial<GlobalObjectData>, localized: Partial<LocalizedObjectData> = {}) =>
	discoveryRecord(global as GlobalObjectData, localized as LocalizedObjectData);

const kaichi = { date: '2011-08-04', site: { name: 'Haleakala' }, discoverers: 'Pan-STARRS 1' };

describe('discoveryRecord', () => {
	it("takes the MPC's record for a numbered asteroid without a Wikidata item", () => {
		expect(record({ mpc_discovery: kaichi, sbdb: { first_obs: '2004-03-15' } })).toEqual({
			discovered: '2011-08-04',
			firstObserved: undefined,
			discoverers: 'Pan-STARRS 1',
			severalDiscoverers: false,
			site: [{ name: 'Haleakala' }]
		});
	});

	it("keeps Wikidata's links beside the MPC's date", () => {
		const piazzi = [{ name: 'Giuseppe Piazzi' }];
		const found = record(
			{
				mpc_discovery: { date: '1801-01-01', site: { name: 'Palermo' }, discoverers: 'G. Piazzi' },
				wikidata: { discovery_date: ['+1801-01-02T00:00:00Z'] }
			},
			{ discoverers: piazzi }
		);
		expect(found).toMatchObject({
			discovered: '1801-01-01',
			discoverers: piazzi,
			site: [{ name: 'Palermo' }]
		});
	});

	it("takes the MPC's site over Wikidata's, which fills in where the MPC has none", () => {
		const wise = [{ name: 'Wise Observatory' }];
		const keck = { ...kaichi, site: { name: 'Mauna Kea' } };
		expect(record({ mpc_discovery: keck }, { discovery_site: wise }).site).toEqual([keck.site]);
		expect(record({}, { discovery_site: wise }).site).toBe(wise);
	});

	it('leaves out a site that the MPC gives the same text as the discoverer', () => {
		const survey = {
			mpc_discovery: { date: '2010-02-01', site: { name: 'WISE' }, discoverers: 'WISE' }
		};
		const wikidata = {
			discoverers: [{ name: 'Wide-field Infrared Survey Explorer' }],
			discovery_site: [{ name: 'Wise Observatory' }]
		};
		expect(record(survey)).toMatchObject({ discoverers: 'WISE', site: undefined });
		expect(record(survey, wikidata).site).toBeUndefined();
	});

	it('keeps such a site where it links to the page of an observatory', () => {
		const page = { primary_type: 'naif', primary_id: '399', secondary_type: 'feature' };
		const site = { name: 'La Silla', ...page, secondary_id: 'la-silla' };
		const found = { date: '2010-02-01', site, discoverers: 'La Silla' };
		expect(record({ mpc_discovery: found }).site).toEqual([site]);
	});

	it('gives the first observation only where no discovery is known', () => {
		expect(record({ sbdb: { first_obs: '2020-05-01' } })).toMatchObject({
			discovered: undefined,
			firstObserved: '2020-05-01'
		});
		const comet = {
			sbdb: { first_obs: '1995-07-01' },
			wikidata: { discovery_date: ['1995-07-23'] }
		};
		expect(record(comet)).toMatchObject({ discovered: '1995-07-23', firstObserved: undefined });
	});

	it("takes a moon's year from JPL and an asteroid moon's record from Johnston", () => {
		expect(record({ discovery_year: 1877 }).discovered).toBe('1877');
		const johnston = {
			page: 'https://example.org/',
			discovery_date: '2001-08-29',
			discoverers: 'M. E. Brown and J. L. Margot',
			discovery_facility: 'Keck'
		};
		expect(record({ johnston })).toMatchObject({
			discovered: '2001-08-29',
			discoverers: johnston.discoverers,
			severalDiscoverers: true,
			site: 'Keck'
		});
	});

	it('counts the people of the MPC text', () => {
		const several = (discoverers: string) =>
			record({ mpc_discovery: { ...kaichi, discoverers } }).severalDiscoverers;
		expect(several('E. W. Elst, G. Pizarro')).toBe(true);
		expect(several('E. W. Elst')).toBe(false);
		expect(several('Research and Education Collaborative Occultation Network')).toBe(false);
		expect(several('ATLAS-HKO, Haleaka')).toBe(false);
	});
});
