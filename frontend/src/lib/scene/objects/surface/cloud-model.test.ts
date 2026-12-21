import { describe, expect, it } from 'vitest';
import {
	MODEL_FIELDS,
	modelFrameFor,
	modelLayout,
	modelReadable,
	type CloudModelMeta
} from './cloud-model';

const meta: CloudModelMeta = {
	frames: ['2026121912', '2026121915', '2026121918', '2026122000'],
	coverage: [
		['2026121912', '2026121918'],
		['2026122000', '2026122000']
	],
	fields: [...MODEL_FIELDS],
	height_km: 20,
	wind_ms: 100
};

describe('cloud model', () => {
	it('finds each field in the decoded picture at any width', () => {
		const layout = modelLayout(2048, 12640);
		// The file: fields of 1024 rows, 32 rows of gutter between two.
		for (const k of [0, 3, 4, 11]) {
			expect(k * layout.stride * 12640).toBeCloseTo(k * 1056, 6);
			expect((k * layout.stride + layout.field) * 12640).toBeCloseTo(k * 1056 + 1024, 6);
		}
		// Decoded 1024 wide: half the rows, the gutters too, so a field starts every 528 rows.
		const rows = Math.round((12640 * 1024) / 2048);
		for (const k of [0, 3, 4, 11]) {
			expect(k * layout.stride * rows).toBeCloseTo(k * 528, 6);
			expect(layout.field * rows).toBeCloseTo(512, 6);
		}
		expect(() => modelLayout(2048, 12000)).toThrow();
	});

	it("takes the last snapshot at or before the satellite's, inside a run", () => {
		expect(modelFrameFor('2026121912', meta)).toBe('2026121912');
		expect(modelFrameFor('2026121918', meta)).toBe('2026121918');
		expect(modelFrameFor('2026121921', meta)).toBeUndefined();
		expect(modelFrameFor('2026121909', meta)).toBeUndefined();
		expect(modelFrameFor('2026122000', meta)).toBe('2026122000');
		const sparse = { ...meta, frames: ['2026121912'] };
		expect(modelFrameFor('2026121915', sparse)).toBe('2026121912');
	});

	it('reads only a picture of its own fields', () => {
		expect(modelReadable(meta)).toBe(true);
		expect(modelReadable(undefined)).toBe(false);
		expect(modelReadable({ ...meta, fields: [...MODEL_FIELDS].reverse() })).toBe(false);
		expect(modelReadable({ ...meta, fields: MODEL_FIELDS.slice(0, 8) })).toBe(false);
	});
});
