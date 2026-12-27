import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { unixMsToJD } from '#lib/time/jd.ts';
import { ObjectType } from '#lib/types/objects.ts';
import type { BodyObjects } from '../../types';
import { loadBodyLabel, nextTier, tierRank, textureFrameForJd } from './textures';

/** The label of a promoted body takes its name after the build. */

const { starPageName, setLabelName } = vi.hoisted(() => ({
	starPageName: vi.fn(),
	setLabelName: vi.fn()
}));
vi.mock('#lib/fetch/extrasolar/star-name.ts', () => ({ starPageName }));
vi.mock('../../label/factory', () => ({
	getLabelVariant: () => 'major',
	hasLargeLabel: () => true,
	setLabelName
}));

function starLabel(name: string | null, locale = 'en') {
	configureHost({
		locale: () => locale,
		bodyHref: (id: string, n: string) => `/x/${id}/${n}`
	});
	const element = { href: '/x/x-7' };
	const record = { id: 7 };
	const bo = {
		label: { element },
		body: {
			data: { id: 'x-7', name, objectType: ObjectType.EXTRASOLAR },
			extrasolar: { record }
		}
	} as unknown as BodyObjects;
	return { bo, element, record };
}

afterEach(() => vi.resetAllMocks());

describe('the label of a star', () => {
	it('takes the composed name of a system with no name, in its link too', async () => {
		const { bo, element, record } = starLabel(null);
		starPageName.mockResolvedValue('HIP 1234');
		await loadBodyLabel(bo);
		expect(starPageName).toHaveBeenCalledWith(record);
		expect(setLabelName).toHaveBeenCalledWith(bo, 'HIP 1234', 'major', true);
		expect(bo.body.data.name).toBe('HIP 1234');
		expect(element.href).toBe('/x/x-7/HIP 1234');
	});

	it('keeps the name it has in English, with no fetch', async () => {
		const { bo } = starLabel('Sirius');
		await loadBodyLabel(bo);
		expect(starPageName).not.toHaveBeenCalled();
	});

	it('takes the name in the reader language, and keeps its link', async () => {
		const { bo, element } = starLabel('Sirius', 'fr');
		starPageName.mockResolvedValue('Sirius (fr)');
		await loadBodyLabel(bo);
		expect(bo.body.data.name).toBe('Sirius (fr)');
		expect(element.href).toBe('/x/x-7');
	});

	it('stays as it is when no name loads', async () => {
		const { bo } = starLabel(null);
		starPageName.mockRejectedValue(new Error('no file'));
		await loadBodyLabel(bo);
		expect(setLabelName).not.toHaveBeenCalled();
		expect(bo.body.data.name).toBeNull();
	});
});

describe('nextTier', () => {
	const tiers = ['low', 'medium', 'high'];

	it('starts a map from its low tier, however close the camera is', () => {
		expect(nextTier(undefined, tierRank('high'), tiers)).toBe('low');
	});

	it('goes straight to the tier asked for after it', () => {
		expect(nextTier('low', tierRank('high'), tiers)).toBe('high');
	});
});

describe('textureFrameForJd', () => {
	/** Julian date of noon UTC on the first of `month` (1-based) of 2026. */
	const jdOf = (month: number) => unixMsToJD(Date.UTC(2026, month - 1, 1, 12));

	it('picks the month of a monthly map', () => {
		expect(textureFrameForJd(jdOf(1), 12)).toBe(1);
		expect(textureFrameForJd(jdOf(12), 12)).toBe(12);
	});

	it('picks the quarter of a map with four frames', () => {
		expect([1, 3, 4, 6, 7, 9, 10, 12].map((m) => textureFrameForJd(jdOf(m), 4))).toEqual([
			1, 1, 2, 2, 3, 3, 4, 4
		]);
	});

	it('has no frame for a single-frame map', () => {
		expect(textureFrameForJd(jdOf(5), undefined)).toBeUndefined();
		expect(textureFrameForJd(jdOf(5), 1)).toBeUndefined();
	});
});
