import { describe, expect, it } from 'vitest';
import { entryFigures, systemMemberNames } from './member-link';

describe('systemMemberNames', () => {
	const members = [
		{ name: 'Jupiter', id: 'naif-5', system_name: 'Jupiter system' },
		{ name: 'Mars', id: 'naif-4', system_name: 'Mars system' }
	];

	it('names each system by its page, in the language where it has a name', () => {
		const localized = {
			notable_member_names: { 'naif-5': 'Юпитер', 'naif-4': 'Марс' },
			member_system_names: { 'naif-5': 'Система Юпитера' }
		};
		expect(systemMemberNames(members, localized)).toEqual({
			'naif-5': 'Система Юпитера',
			'naif-4': 'Mars system'
		});
		expect(systemMemberNames(members, null)).toEqual({
			'naif-5': 'Jupiter system',
			'naif-4': 'Mars system'
		});
	});

	it('keeps the planet names of an export without system names', () => {
		const old = members.map(({ name, id }) => ({ name, id }));
		expect(systemMemberNames(old, { notable_member_names: { 'naif-5': 'Юпитер' } })).toEqual({
			'naif-5': 'Юпитер',
			'naif-4': 'Mars'
		});
	});
});

const ISOLATES = new RegExp('[\\u2066-\\u2069]', 'g');
const plain = (s: string | undefined) => s?.replace(ISOLATES, '').replace(/\u00a0/g, ' ');

describe('entryFigures', () => {
	it('gives a diameter its comparison', () => {
		const { diameter } = entryFigures({ name: 'Ganymede', diameter_km: 5268.2 });
		expect(plain(diameter?.value)).toBe('5,268 km');
		expect(plain(diameter?.tooltip)).toBe("41% of Earth's");
	});

	it('gives a body too small for the ladder its diameter alone', () => {
		const { diameter } = entryFigures({ name: 'Dactyl', diameter_km: 1.4 });
		expect(plain(diameter?.value)).toBe('1.4 km');
		expect(diameter?.tooltip).toBeUndefined();
	});

	it('gives the year of its date, whichever name the file has for it', () => {
		const year = (entry: object) => entryFigures({ name: 'x', ...entry }).year;
		expect(year({ date: '1801-01-01' })).toBe('1801');
		expect(year({ first_obs: '1847-08-13' })).toBe('1847');
		expect(year({ date: '-0466-01-01' })).toBe('467 BC');
		expect(year({ date: '1995' })).toBe('1995');
		expect(year({})).toBeUndefined();
	});
});
