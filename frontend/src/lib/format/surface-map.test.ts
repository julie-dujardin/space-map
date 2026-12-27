import { expect, it } from 'vitest';
import { layerHint, layerMapName, layerMeasure, scaleEndLabel } from './surface-map';

it('names a layer and an end of a scale, and an unknown one by its slug', () => {
	expect(layerMapName({ name: 'rock-abundance' })).toBe('Rock abundance');
	expect(layerMapName({ name: 'crater-age' })).toBe('Crater age');
	expect(scaleEndLabel('bright')).toBe('Bright');
	expect(scaleEndLabel('stronger')).toBe('Stronger');
	expect(scaleEndLabel('weathered')).toBe('Weathered');
	expect(scaleEndLabel('very-old')).toBe('Very old');
});

it('titles a legend by what it measures, else by the name of the layer', () => {
	expect(layerMeasure('thorium')).toBe('Thorium abundance');
	expect(layerHint('thorium')).toMatch(/^amount of/);
	expect(layerMeasure('methane-band-saturn')).toBe('Methane band');
	expect(layerHint('near-infrared-uranus')).toMatch(/October 2026/);
	expect(layerMeasure('core-magnetic-field')).toBe('Magnetic field');
	expect(layerHint('core-magnetic-field')).toMatch(/in 2025/);
	expect(layerMeasure('water-ice-charon')).toBe('Water ice');
	expect(layerHint('water-ice-charon')).toMatch(/all of Charon/);
	expect(layerMapName({ name: 'iron-detailed' })).toBe('Iron (detailed)');
	expect(layerMeasure('iron-detailed')).toBe(layerMeasure('iron'));
	expect(layerHint('plagioclase')).toMatch(/among the four minerals/);
	expect(layerMeasure('sea-floor-age')).toBe('Sea-floor age');
	expect(layerMeasure('crater-age')).toBe('Crater age');
	expect(layerHint('crater-age')).toBeUndefined();
});
