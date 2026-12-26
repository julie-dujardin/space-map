import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchGroupDetail } from '#lib/fetch/groups/details.ts';
import { fetchPanoramaIndex } from '#lib/fetch/panoramas.ts';
import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
import { traverseName } from './traverses';

vi.mock('#lib/fetch/panoramas.ts', () => ({ fetchPanoramaIndex: vi.fn() }));
vi.mock('#lib/fetch/groups/details.ts', () => ({ fetchGroupDetail: vi.fn() }));
vi.mock('#lib/fetch/objects/object-data.ts', async (original) => ({
	...(await original<typeof import('#lib/fetch/objects/object-data.ts')>()),
	fetchObjectDetail: vi.fn()
}));

const PROBES: Record<string, unknown> = {
	'probe-1': { global: { name: 'Huygens' }, localized: null }
};
const MISSIONS: Record<string, unknown> = {
	'mission-apollo-11': { global: {}, localized: { name: 'Аполлон-11' } }
};

beforeEach(() => {
	const missions = [
		{ mission: 'apollo11', page: 'mission-apollo-11' },
		{ mission: 'huygens', page: 'probe-1' },
		{ mission: 'lunokhod1' }
	];
	vi.mocked(fetchPanoramaIndex).mockResolvedValue([{ id: 'body', missions }] as never);
	vi.mocked(fetchObjectDetail).mockImplementation(async (id) => PROBES[id] as never);
	vi.mocked(fetchGroupDetail).mockImplementation(async (slug) => MISSIONS[slug] as never);
});

describe('the name of a traverse', () => {
	it("is that of its mission's page, in the reader's language", async () => {
		expect(await traverseName('body', 'apollo11')).toBe('Аполлон-11');
	});

	it("is that of its probe's page", async () => {
		expect(await traverseName('body', 'huygens')).toBe('Huygens');
	});

	it('is unknown for a traverse with no page', async () => {
		expect(await traverseName('body', 'lunokhod1')).toBeUndefined();
	});
});
