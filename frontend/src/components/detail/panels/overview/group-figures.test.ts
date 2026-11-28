import { describe, expect, it } from 'vitest';
import { propertyFigure } from './group-figures';

const INVISIBLES = new RegExp('[\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('\\u00a0', 'g');
const plain = (text: string | undefined) => text?.replace(INVISIBLES, '').replace(NO_BREAK, ' ');

describe('propertyFigure', () => {
	it('gives a field its definition and its comparison with Earth', () => {
		const figure = propertyFigure(
			{ name: 'Jupiter', activity: { magnetism: { kind: 'dynamo', surface_field_t: 4.2e-4 } } },
			'magnetic-fields'
		);
		expect(plain(figure?.value)).toBe('420 µT');
		expect(plain(figure?.tooltip)).toMatch(/^Surface magnetic field strength — .+ Earth/);
	});

	it('gives a pressure its level and its comparison with Earth', () => {
		const figure = propertyFigure(
			{ name: 'Mars', atmosphere_pressure: { pa: 636, level: 'surface' } },
			'atmospheres'
		);
		expect(plain(figure?.value)).toBe('≈ 636 Pa');
		expect(figure?.tooltip).toContain(' — ');
	});

	it('gives no figure where there is none to show, so the row reads unknown', () => {
		const vacuum = { name: 'Mercury', atmosphere_pressure: { pa: 0, level: 'surface' } };
		expect(propertyFigure(vacuum, 'atmospheres')).toBeUndefined();
		const dark = { name: 'Ceres', radiation: { modelled_surface_dose: { sv_per_day: 0 } } };
		expect(propertyFigure(dark as never, 'radiation')).toBeUndefined();
	});
});
