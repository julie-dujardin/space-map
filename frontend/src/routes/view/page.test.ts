import { beforeEach, describe, expect, it, vi } from 'vitest';

const detail = vi.hoisted(() => vi.fn());
const pano = vi.hoisted(() => ({ time: '2020-01-01T00:00:00Z' }));

vi.mock('#lib/fetch/panoramas.ts', () => ({
	fetchPanoramaIndex: async () => ['naif-499', 'naif-301'].map((id) => ({ id, missions: [] }))
}));
vi.mock('#lib/fetch/objects/object-data.ts', () => ({
	fetchObjectDetail: detail,
	isViewable: () => true
}));
vi.mock('#lib/fetch/objects/physical.ts', () => ({ meanRadiusKm: () => 1 }));
vi.mock('#lib/panorama/traverses.ts', () => ({
	traverseCrewNames: async () => new Map(),
	traversesOf: (entries: unknown[]) => (entries.length ? [{ mission: 'm', entries }] : [])
}));

/** What each body answers: its panorama count, or null for a failed load. */
function answer(counts: Record<string, number | null>) {
	detail.mockImplementation(async (id: string) => {
		const n = counts[id];
		if (n === null) throw new Error('503');
		return { global: { id, panoramas: Array(n).fill(pano) }, localized: null };
	});
}

describe('the panorama gallery', () => {
	let open: () => Promise<{ bodies: { id: string }[] }>;
	const worlds = async () => (await open()).bodies.map((body) => body.id);

	beforeEach(async () => {
		vi.resetModules();
		const { load } = await import('./+page');
		open = () => (load({ fetch } as never) as { gallery: ReturnType<typeof open> }).gallery;
	});

	it('fails where a body did not load and the others have nothing to show', async () => {
		answer({ 'naif-499': null, 'naif-301': 0 });
		await expect(open()).rejects.toThrow();
		answer({ 'naif-499': 1, 'naif-301': 0 });
		expect(await worlds()).toEqual(['naif-499']);
	});

	it('reads the index again after a visit that lacked a body', async () => {
		answer({ 'naif-499': null, 'naif-301': 1 });
		expect(await worlds()).toEqual(['naif-301']);
		answer({ 'naif-499': 1, 'naif-301': 1 });
		expect(await worlds()).toEqual(['naif-499', 'naif-301']);
	});

	it('keeps a whole gallery, an empty one too', async () => {
		answer({ 'naif-499': 0, 'naif-301': 0 });
		expect(await worlds()).toEqual([]);
		detail.mockClear();
		await open();
		expect(detail).not.toHaveBeenCalled();
	});
});
