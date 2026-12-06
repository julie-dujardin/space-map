import { describe, expect, it, vi } from 'vitest';
import * as files from './files';
import {
	fetchSkyCulture,
	fetchStarFigures,
	pickableCultures,
	pickedCulture,
	type ExtrasolarSkyCultures
} from './skycultures';

vi.mock('#lib/host.ts', async (original) => ({
	...(await original<typeof import('#lib/host.ts')>()),
	textureAllowed: (tier: string) => tier === 'open'
}));

const entry = (key: string, group: string | null, distribution = 'open') => ({
	key,
	name: key,
	group,
	labels: {},
	figures: 1,
	distribution,
	credit: { name: key, organisation: 'o', source: 's' }
});
const TABLE = {
	cultures: [
		entry('modern_iau', 'modern'),
		entry('chinese', 'eastern-asia'),
		entry('modern_st', null),
		entry('closed', 'eastern-asia', 'site-only')
	]
} as unknown as ExtrasolarSkyCultures;

describe('the cultures a reader may pick', () => {
	it('leaves out a culture with no group, and one the host may not serve', () => {
		expect(pickableCultures(TABLE).map((c) => c.key)).toEqual(['modern_iau', 'chinese']);
	});

	it('reads a stored key the list does not hold as the default', () => {
		const list = pickableCultures(TABLE);
		expect(pickedCulture(list, 'chinese')?.key).toBe('chinese');
		expect(pickedCulture(list, 'closed')?.key).toBe('modern_iau');
		expect(pickedCulture(list, 'modern_st')?.key).toBe('modern_iau');
	});
});

describe('the figures of a star', () => {
	const star = 2 * 64 + 5;
	const table = {
		...TABLE,
		token: 't',
		star_figures: 'skycultures/stars/{shard}.json.gz',
		star_shards: 64
	};
	const figure = { names: [{ english: 'Hunter' }] };

	it('reads one shard, and only the cultures a reader may pick', async () => {
		vi.spyOn(files, 'fetchExtrasolarMetadata').mockResolvedValue({
			skycultures: table
		} as never);
		const json = vi.spyOn(files, 'fetchExtrasolarJson').mockResolvedValue({
			token: 't',
			stars: { [star]: { chinese: [figure], modern_st: [figure], closed: [figure] } }
		} as never);
		const found = await fetchStarFigures(star);
		expect(json).toHaveBeenCalledWith('skycultures/stars/5.json.gz', 't');
		expect(found.cultures.map((c) => c.key)).toEqual(['chinese']);
		expect(found.figures.chinese).toEqual([figure]);
		expect((await fetchStarFigures(1)).cultures).toEqual([]);
	});
});

describe('the credits of a culture', () => {
	const catalogue = (name: string) => ({ name, kind: 'catalogue', organisation: 'o', source: 's' });
	const metadata = {
		credits: [catalogue('Gaia Data Release 4'), catalogue('Wikidata')],
		skycultures: {
			...TABLE,
			file: 'skycultures/{key}.json.gz',
			token: 't',
			credits: [
				{ ...catalogue('OpenNGC'), deep_sky: true },
				{ ...catalogue('HECATE'), organisation: 'Kovlakas et al. 2021', deep_sky: true },
				{ name: 'A paper', kind: 'paper', organisation: 'o', source: 'p', deep_sky: true },
				catalogue('Stellarium sky cultures')
			]
		}
	};
	const names = async (members: object[], figures?: object[]) => {
		vi.spyOn(files, 'fetchExtrasolarMetadata').mockResolvedValue(metadata as never);
		vi.spyOn(files, 'fetchExtrasolarJson').mockResolvedValue({
			members,
			figures: figures ?? [{ lines: [members.map((_, index) => index)] }]
		} as never);
		return (await fetchSkyCulture('chinese'))?.credits.map(({ name }) => name);
	};

	it('names the deep-sky catalogues only for a culture that draws such an object, and no paper', async () => {
		expect(await names([{ id: 1, position: [1, 0, 0] }])).toEqual([
			'chinese',
			'Gaia Data Release 4'
		]);
		expect(await names([{ ref: 'M44' }])).toEqual(['chinese', 'Gaia Data Release 4']);
		expect(await names([{ ref: 'M44', position: [1, 0, 0] }])).toEqual([
			'chinese',
			'Gaia Data Release 4',
			'OpenNGC',
			'HECATE'
		]);
	});

	it('names no deep-sky catalogue for a stand-in that no line or group reaches', async () => {
		const standIn = { ref: 'M44', position: [1, 0, 0] };
		const star = { id: 1, position: [0, 1, 0] };
		expect(await names([star, standIn], [{ lines: [[0]] }])).not.toContain('OpenNGC');
		expect(await names([star, standIn], [{ lines: [[0, 1]], ray_helper: true }])).not.toContain(
			'OpenNGC'
		);
		expect(await names([star, standIn], [{ lines: [], group: [1] }])).toContain('OpenNGC');
	});
});
