import { describe, expect, it, vi } from 'vitest';

vi.mock('$app/paths', () => ({
	resolve: (route: string, params: Record<string, string | undefined>) =>
		route
			.replace('[type]', params.type ?? '')
			.replace('[id]', params.id ?? '')
			.replace('[n]', params.n ?? '')
			.replace('[featureId]', params.featureId ?? '')
			.replace('/[[name]]', params.name ? `/${params.name}` : '')
}));

import { bodyHref, groupHref, planetHref, searchHitHref } from './page-href';
import { toHit } from '#lib/search/client.ts';

vi.mock('$app/env/public', () => ({
	PUBLIC_MEILI_URL: undefined,
	PUBLIC_MEILI_SEARCH_KEY: undefined,
	PUBLIC_TURNSTILE_SITEKEY: undefined
}));

describe('the page of a planet', () => {
	it('is /x/<host>/b/<n>/<name>', () => {
		expect(planetHref(27424668, 1, 'Proxima Cen b')).toBe('/x/27424668/b/1/Proxima%20Cen%20b');
		expect(planetHref(27424668, 1, '')).toBe('/x/27424668/b/1');
	});

	it('is where a body link to a planet goes, labels and search hits included', () => {
		expect(bodyHref('x-27424668-b-1', 'Proxima Cen b')).toBe('/x/27424668/b/1/Proxima%20Cen%20b');
		expect(bodyHref('x-27424668', 'Proxima Centauri')).toBe('/x/27424668/Proxima%20Centauri');
		const hit = toHit({
			id: 'x-20657986-b-1',
			kind: 'planet',
			name: 'Kepler-16 b',
			planet: { host_id: 'x-20657986', number: 1 }
		});
		expect(searchHitHref(hit, 'Kepler-16 b')).toBe('/x/20657986/b/1/Kepler-16%20b');
	});
});

describe('the page of a surface feature', () => {
	const hit = (feature_id: number | string, group?: string) =>
		toHit({
			id: 'f',
			kind: 'feature',
			name: 'x',
			feature: { body_id: 'naif-399', feature_id, group }
		});

	it('is /<type>/<body>/f/<id>/<name>', () => {
		expect(searchHitHref(hit(6163), 'Tycho')).toBe('/b/399/f/6163/Tycho');
		expect(searchHitHref(hit('mauna-kea'), 'Mauna Kea')).toBe('/b/399/f/mauna-kea/Mauna%20Kea');
	});

	it('is that of its group where it has one, with the camera on the feature', () => {
		expect(searchHitHref(hit('baikonur-lc1', 'site-baikonur'), 'LC1')).toBe(
			'/g/site-baikonur?focus=naif-399-f-baikonur-lc1'
		);
	});
});

describe('the name in an address', () => {
	it('leaves out the direction marks of the message', () => {
		expect(groupHref('const-ses', '\u200fSES')).toMatch(/\/SES$/);
	});
});
