import { expect, it } from 'vitest';
import { layerHint, layerMapName, layerMeasure, scaleEndLabel } from './surface-map';

it('names a layer and an end of a scale, and an unknown one by its slug', () => {
	expect(layerMapName({ name: 'rock-abundance' })).toBe('Rock abundance');
	expect(layerMapName({ name: 'crater-age' })).toBe('Crater age');
	expect(scaleEndLabel('bright')).toBe('Bright');
	expect(scaleEndLabel('very-old')).toBe('Very old');
});

it('titles a legend by what it measures, else by the name of the layer', () => {
	expect(layerMeasure('thorium')).toBe('Thorium abundance');
	expect(layerHint('thorium')).toMatch(/^amount of/);
	expect(layerMeasure('elevation')).toBe('Elevation');
	expect(layerMeasure('crater-age')).toBe('Crater age');
	expect(layerHint('crater-age')).toBeUndefined();
});
