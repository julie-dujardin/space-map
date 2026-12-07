import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { extrasolarLookup } from '#lib/fetch/extrasolar/lookup.ts';
import { VIRGO, virgoRecord } from '#lib/fetch/extrasolar/__fixtures__/places.ts';
import { placePage } from './star-system.svelte.ts';

vi.mock('#lib/fetch/extrasolar/star-name.ts', () => ({
	starPageName: async () => 'Virgo Cluster'
}));

const live = () => vi.spyOn(extrasolarLookup, 'live');
const VIRGO_PAGE = { id: VIRGO, name: 'Virgo Cluster', urlName: 'Virgo Cluster', home: false };

describe('the page of the place that holds an object', () => {
	beforeEach(() => vi.spyOn(extrasolarLookup, 'homeGalaxy').mockResolvedValue(null));
	afterEach(() => vi.restoreAllMocks());

	it('is named by its page', async () => {
		live().mockResolvedValue({ kind: 'live', record: virgoRecord() });
		expect(await placePage(VIRGO, async () => {})).toEqual(VIRGO_PAGE);
	});

	it('loads once more after a failure', async () => {
		const spy = live()
			.mockRejectedValueOnce(new Error('offline'))
			.mockResolvedValue({ kind: 'live', record: virgoRecord() });
		const pause = vi.fn(async () => {});
		expect(await placePage(VIRGO, pause)).toEqual(VIRGO_PAGE);
		expect(pause).toHaveBeenCalledOnce();
		expect(spy).toHaveBeenCalledTimes(2);
	});

	it('goes by its ID when it fails twice, so the breadcrumb still climbs', async () => {
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		const spy = live().mockRejectedValue(new Error('offline'));
		expect(await placePage(VIRGO, async () => {})).toEqual({
			id: VIRGO,
			name: String(VIRGO),
			urlName: '',
			home: false
		});
		expect(spy).toHaveBeenCalledTimes(2);
	});

	it('is none where the export has no live ID for it', async () => {
		live().mockResolvedValue({ kind: 'missing', reason: 'id' });
		expect(await placePage(VIRGO, async () => {})).toBeNull();
	});
});
