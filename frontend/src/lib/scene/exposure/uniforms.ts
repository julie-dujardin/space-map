/**
 * The exposure uniforms that custom shaders share. A material spreads
 * `EXPOSURE_UNIFORMS` into its uniforms and declares them with
 * `EXPOSURE_GLSL`. The renderer sets them at the start of each frame.
 *
 * With `uPhysical` true a shader writes its luminance (cd/m²) times
 * `uExposure`. With it false the shader keeps its display level.
 */

import type { IUniform } from 'three';
import { NIGHT_EXPOSURE } from './units';

export interface ExposureUniforms {
	/** The `physicalExposure` setting. */
	uPhysical: IUniform<boolean>;
	/** Exposure of the frame (m²/cd). */
	uExposure: IUniform<number>;
}

export const EXPOSURE_UNIFORMS: ExposureUniforms = {
	uPhysical: { value: false },
	uExposure: { value: NIGHT_EXPOSURE }
};

export const EXPOSURE_GLSL = /* glsl */ `
uniform bool uPhysical;
uniform float uExposure;
`;

/** Rec. 709 luminance weights, as the meter reads a pixel. */
export const LUMA_GLSL = 'vec3(0.2126, 0.7152, 0.0722)';
