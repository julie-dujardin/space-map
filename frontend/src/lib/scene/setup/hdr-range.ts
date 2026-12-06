import type { OutputPass } from 'three/addons/postprocessing/OutputPass.js';

/** Most light a reader takes from the scene target, under the largest half float. */
export const HDR_MOST = 60000;

/**
 * `hdrHeld` brings a texel of the scene target into the range a reader can
 * use. A value past the half-float range is stored as infinity, and a blend
 * over it gives NaN. NaN fails every comparison, so it takes the last branch.
 * The code is valid GLSL ES 1.00, which the output pass compiles as.
 */
export const HDR_HELD_GLSL = /* glsl */ `
	float hdrHeldChannel(float c) {
		if (c >= 0.0) return min(c, ${HDR_MOST.toFixed(1)});
		if (c < 0.0) return 0.0;
		return ${HDR_MOST.toFixed(1)};
	}
	vec3 hdrHeld(vec3 c) {
		return vec3(hdrHeldChannel(c.r), hdrHeldChannel(c.g), hdrHeldChannel(c.b));
	}
`;

const OUTPUT_READ = 'gl_FragColor = texture2D( tDiffuse, vUv );';

/** Make the output pass read the scene through `hdrHeld`: the tone map gives
 *  NaN for infinity. It writes alpha 1: the scene alpha is the weight of the
 *  meter, and the canvas blends with the page by its alpha. */
export function installOutputHdrRange(pass: OutputPass): void {
	const shader = pass.material.fragmentShader;
	if (!shader.includes(OUTPUT_READ)) throw new Error('output pass: scene read not found');
	pass.material.fragmentShader = shader
		.replace('varying vec2 vUv;', `varying vec2 vUv;\n${HDR_HELD_GLSL}`)
		.replace(OUTPUT_READ, `${OUTPUT_READ}\ngl_FragColor = vec4(hdrHeld(gl_FragColor.rgb), 1.0);`);
}
