import { describe, expect, it } from 'vitest';
import { glslFloat, glslVec3 } from '#lib/scene/dust/glsl.ts';
import { armsGlsl, type GlowArms } from './arms';

const ARMS: GlowArms = {
	size: 2,
	codes: new Uint8Array(8),
	half_pc: 20_000,
	range: [-6, -1],
	warp_range_pc: 2_000,
	colour: [0.7, 0.8, 1],
	r0_pc: 8_277,
	z0_pc: 21,
	sigma_pc: 20,
	flare_start_pc: 7_000,
	flare_slope: 0.036
};

describe('the young arms in the march', () => {
	const glsl = armsGlsl(ARMS);

	it('draws nothing where the place gives no lift', () => {
		expect(glsl).toContain('if (uYoung <= 0.0) return vec3(0.0);');
	});

	it('reads the map about the Galactic centre', () => {
		expect(glsl).toContain(`p.xy + d.xy * toPlane - vec2(${glslFloat(8_277)}, 0.0)`);
		expect(glsl).toContain(`g * ${glslFloat(0.5 / 20_000)} + 0.5`);
	});

	it('decodes a code over the range from its first to its last', () => {
		expect(glsl).toContain(`max(code.r - 1.0, 0.0) * ${glslFloat(5 / 254)}`);
	});

	it('takes the mean of the layer across the step', () => {
		expect(glsl).toContain('float reach = 0.5 * abs(d.z) * ds;');
		expect(glsl).toContain(`${glslVec3([0.7, 0.8, 1])} * (uYoung * surface * across)`);
	});
});
