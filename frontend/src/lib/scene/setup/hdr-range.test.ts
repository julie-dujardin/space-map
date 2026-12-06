import { describe, expect, it } from 'vitest';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { installOutputHdrRange } from './hdr-range';

describe('installOutputHdrRange', () => {
	it('holds the scene read before the tone map', () => {
		const pass = new OutputPass();
		installOutputHdrRange(pass);
		const src = pass.material.fragmentShader;
		const declared = src.indexOf('vec3 hdrHeld(');
		const held = src.indexOf('gl_FragColor = vec4(hdrHeld(gl_FragColor.rgb), 1.0);');
		expect(declared).toBeGreaterThan(-1);
		expect(declared).toBeLessThan(src.indexOf('void main()'));
		expect(held).toBeGreaterThan(src.indexOf('texture2D( tDiffuse, vUv )'));
		expect(held).toBeLessThan(src.indexOf('ACESFilmicToneMapping('));
	});
});
