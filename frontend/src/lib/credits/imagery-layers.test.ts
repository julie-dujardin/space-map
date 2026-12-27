import { expect, it } from 'vitest';
import { rowQualifier } from './imagery-layers';

it('names the map of a layer in place of the surface', () => {
	expect(rowQualifier('surface', undefined)).toBe('surface');
	expect(rowQualifier('surface', undefined, { kind: 'relief', name: 'elevation' })).toBe(
		'Elevation'
	);
	expect(rowQualifier(undefined, undefined)).toBeUndefined();
});
