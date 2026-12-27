/**
 * Locks the feature bucket-key shape so it stays in sync with
 * `feature_bucket_key` in `data/src/space_map_data/export/nomenclature/writer.py`.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { featureBucketKey, fetchFeatureGroup, localizeFeatures } from './details';

const pair = vi.hoisted(() => vi.fn());
vi.mock('#lib/fetch/bundle-pair.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/bundle-pair.ts')>()),
	fetchBundlePair: pair
}));
afterEach(() => vi.restoreAllMocks());

describe('featureBucketKey', () => {
	it('joins bodyId and featureId with a colon', () => {
		expect(featureBucketKey('naif-301', 1234)).toBe('naif-301:1234');
	});

	it('distinguishes different bodies', () => {
		expect(featureBucketKey('naif-301', 1)).not.toBe(featureBucketKey('naif-499', 1));
	});
});

describe('localizeFeatures', () => {
	const ref = (id: number, name: string) => ({
		name,
		primary_type: 'naif',
		primary_id: '301',
		secondary_type: 'feature',
		secondary_id: String(id)
	});

	it('names a feature by its name in the language, else by its global one', () => {
		const refs = localizeFeatures([ref(1, 'Aitken'), ref(2, 'Abel')], {
			feature_names: { '1': 'エイトケン' }
		});
		expect(refs.map((r) => r.name)).toEqual(['エイトケン', 'Abel']);
		expect(refs[0].secondary_id).toBe('1');
	});
});

describe('fetchFeatureGroup', () => {
	it('reads the group of a feature, and asks nothing for one of the IAU', async () => {
		pair.mockResolvedValueOnce({ global: { group: 'site-baikonur' }, localized: null });
		expect(await fetchFeatureGroup('naif-399', 'baikonur-lc1')).toBe('site-baikonur');
		pair.mockClear();
		expect(await fetchFeatureGroup('naif-301', 6163)).toBeUndefined();
		expect(pair).not.toHaveBeenCalled();
	});

	it('is undefined for a feature with its own page, and where the export does not load', async () => {
		pair.mockResolvedValueOnce({ global: {}, localized: null });
		expect(await fetchFeatureGroup('naif-399', 'mauna-kea')).toBeUndefined();
		const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
		pair.mockRejectedValueOnce(new Error('503'));
		expect(await fetchFeatureGroup('naif-399', 'mauna-kea')).toBeUndefined();
		expect(warn).toHaveBeenCalledOnce();
	});
});
