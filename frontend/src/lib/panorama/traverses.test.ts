import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchPanoramaIndex } from '#lib/fetch/panoramas.ts';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import { crewName } from './traverses';

vi.mock('#lib/fetch/panoramas.ts', () => ({ fetchPanoramaIndex: vi.fn() }));
vi.mock('#lib/fetch/objects/object-data.ts', async (original) => ({
	...(await original<typeof import('#lib/fetch/objects/object-data.ts')>()),
	fetchObjectDetail: vi.fn()
}));

const APOLLO = { name: 'Apollo 11', primary_type: 'group', primary_id: 'mission-apollo-11' };

function page(global: object, localized: object | null = null): void {
	vi.mocked(fetchObjectDetail).mockResolvedValue({ global, localized } as never);
}

beforeEach(() => {
	const missions = [{ mission: 'apollo11', probe: 'probe-1' }, { mission: 'lunokhod1' }];
	vi.mocked(fetchPanoramaIndex).mockResolvedValue([{ id: 'naif-301', missions }] as never);
});

describe('the name of a traverse', () => {
	it('is that of the mission, not of the stage that stayed', async () => {
		page({ name: 'Apollo 11 LM Eagle Descent Stage', part_of_mission: APOLLO });
		expect(await crewName('naif-301', 'apollo11')).toBe('Apollo 11');
	});

	it("is the mission's in the reader's language", async () => {
		page({ part_of_mission: APOLLO }, { link_names: { 'mission-apollo-11': 'Аполлон-11' } });
		expect(await crewName('naif-301', 'apollo11')).toBe('Аполлон-11');
	});

	it('is that of Huygens, not of Cassini–Huygens', async () => {
		const missions = [{ mission: 'huygens', probe: 'probe-89915392' }];
		vi.mocked(fetchPanoramaIndex).mockResolvedValue([{ id: 'naif-606', missions }] as never);
		page({ name: 'Huygens', part_of_mission: { ...APOLLO, name: 'Cassini–Huygens' } });
		expect(await crewName('naif-606', 'huygens')).toBe('Huygens');
	});

	it('is that of the craft where the mission has no page', async () => {
		page({ name: 'Curiosity' });
		expect(await crewName('naif-301', 'apollo11')).toBe('Curiosity');
	});

	it('is unknown for a traverse with no craft on record', async () => {
		expect(await crewName('naif-301', 'lunokhod1')).toBeUndefined();
	});
});
