import { beforeEach, describe, expect, it, vi } from 'vitest';

const { fetchLabels, fetchPageName } = vi.hoisted(() => ({
	fetchLabels: vi.fn(),
	fetchPageName: vi.fn()
}));
vi.mock('#lib/fetch/position/labels.ts', () => ({ fetchLabels }));
vi.mock('#lib/state/page-name.ts', () => ({ fetchPageName }));

const MARS = 'naif-499';
const PLANET = 'x-1-b-1';

let askNames: typeof import('./names.svelte').askNames;
let nameOf: typeof import('./names.svelte').nameOf;

beforeEach(async () => {
	vi.resetModules();
	fetchLabels.mockReset().mockResolvedValue(new Map([[MARS, { name: 'Mars', isMinor: false }]]));
	fetchPageName.mockReset().mockResolvedValue('Janssen');
	({ askNames, nameOf } = await import('./names.svelte'));
});

describe('askNames', () => {
	it('takes a name from the labels, with no page read', async () => {
		askNames([MARS]);
		await vi.waitFor(() => expect(nameOf(MARS)).toBe('Mars'));
		expect(fetchPageName).not.toHaveBeenCalled();
	});

	it('reads the page of a subject with no label only', async () => {
		askNames([MARS, PLANET, 'group:grail']);
		await vi.waitFor(() => expect(nameOf('group:grail')).toBe('Janssen'));
		expect(nameOf(PLANET)).toBe('Janssen');
		expect(fetchPageName.mock.calls).toEqual([
			[{ kind: 'body', id: PLANET }],
			[{ kind: 'group', slug: 'grail' }]
		]);
	});

	it('asks again after the labels fail', async () => {
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		fetchLabels.mockRejectedValueOnce(new Error('offline'));
		askNames([MARS]);
		await vi.waitFor(() => expect(console.warn).toHaveBeenCalled());
		askNames([MARS]);
		await vi.waitFor(() => expect(nameOf(MARS)).toBe('Mars'));
		expect(fetchPageName).not.toHaveBeenCalled();
	});
});
