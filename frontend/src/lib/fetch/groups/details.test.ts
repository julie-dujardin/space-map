import { describe, expect, it } from 'vitest';
import { leadMemberId, type GlobalGroupData } from './details';

describe('leadMemberId', () => {
	const group = (g: Partial<GlobalGroupData>, ...ids: string[]) =>
		leadMemberId({
			slug: 'g',
			type: 'star_family',
			applies_to: 'star',
			member_count: ids.length,
			notable_members: ids.map((id) => ({ id, name: id })),
			...g
		});

	it('leads a mission with its primary probe', () => {
		const primary = { primary_type: 'object', primary_id: 'probe-2' } as const;
		expect(group({ type: 'mission', primary }, 'probe-1', 'probe-2')).toBe('probe-2');
	});

	it('leads a group outside the Solar System with its best-known member', () => {
		expect(group({}, 'x-21420965', 'x-1638535506')).toBe('x-21420965');
	});

	it('has no lead where the Solar System has the best-known member', () => {
		expect(group({}, 'naif-10', 'x-27424668')).toBeUndefined();
		expect(group({})).toBeUndefined();
	});

	it('has no lead for a constellation figure', () => {
		expect(group({ type: 'sky_constellation' }, 'x-22821649')).toBeUndefined();
	});
});
