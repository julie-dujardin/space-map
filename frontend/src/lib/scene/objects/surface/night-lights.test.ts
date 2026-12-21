import {
	MeshStandardMaterial,
	ShaderChunk,
	Texture,
	type WebGLProgramParametersWithUniforms,
	type WebGLRenderer
} from 'three';
import { describe, expect, it } from 'vitest';
import { NIGHT_HUE, NIGHT_LIGHT_GLSL, attachEmissiveTexture } from './night-lights';

/** The edges of every `smoothstep` in `glsl`. */
const edges = (glsl: string) =>
	[...glsl.matchAll(/smoothstep\(\s*([-\d.]+),\s*([-\d.]+),/g)].map((m) => [m[1], m[2]]);

describe('night lights', () => {
	it('cut the clouds’ lights at the terminator where the ground’s are cut', () => {
		const material = new MeshStandardMaterial();
		attachEmissiveTexture(material, new Texture(), 'night');
		const shader = {
			uniforms: {},
			vertexShader: ShaderChunk.meshphysical_vert,
			fragmentShader: ShaderChunk.meshphysical_frag
		} as unknown as WebGLProgramParametersWithUniforms;
		material.onBeforeCompile(shader, {} as WebGLRenderer);
		const ground = edges(shader.fragmentShader);
		expect(ground).toHaveLength(1);
		expect(edges(NIGHT_LIGHT_GLSL)).toEqual(ground);
	});

	it('light the clouds in a warm hue of unit luminance', () => {
		const [r, g, b] = NIGHT_HUE;
		expect(0.2126 * r + 0.7152 * g + 0.0722 * b).toBeCloseTo(1, 2);
		expect(r).toBeGreaterThan(g);
		expect(g).toBeGreaterThan(b);
	});
});
