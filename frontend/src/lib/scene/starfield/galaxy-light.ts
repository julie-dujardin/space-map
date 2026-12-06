/**
 * The light of a galaxy as a camera sees it. The galaxy tree gives a rest-frame
 * V and g − r (`docs/export-format/extrasolar.md`). The redshift between the
 * galaxy and the camera reddens it and dims it by 5 log10(1 + z) + K_V, on top
 * of the comoving distance modulus. The colour is a black body at the
 * correlated colour temperature, as the export's `appearance.py` fits it:
 * 1e4 / CCT = 1.03014 + 1.23031 x + 0.12141 x² at z = 0.
 *
 * `galaxy-light.json` holds 1e4 / CCT and K_V over the rest g − r and the
 * comoving distance from the camera, measured on the 129 SEDs of Brown et al.
 * 2014 (`data/scripts/generate_galaxy_light_tables.py`). Past either span a
 * value keeps its edge, so past z 1.5 a galaxy reddens and dims no more.
 */

import {
	ClampToEdgeWrapping,
	DataTexture,
	DataUtils,
	HalfFloatType,
	LinearFilter,
	RGBAFormat
} from 'three';
import { planckianRgb } from './colour';
import table from './galaxy-light.json';

/** `restColour` of a row whose `colour` is NaN (no own or type g − r): it keeps
 *  its `starColour` and dims as a galaxy of TYPICAL_REST_GR. */
export const NO_REST_COLOUR = -10;
/** The atlas's median rest g − r, as the export takes it for a row with none. */
export const TYPICAL_REST_GR = table.typical_rest_gr;

const [GR_LO, GR_HI, GR_STEPS] = table.gr;
const [DC_LO, DC_HI, DC_STEPS] = table.dc_mpc;

/** The colour temperature (K) and the dimming (mag, past the comoving distance
 *  modulus) of a galaxy of rest g − r `gr` seen from `dcMpc` comoving. Linear in
 *  both, the edge value past either span. */
export function galaxyLight(gr: number, dcMpc = 0): { cct: number; dimming: number } {
	const x = Math.min(Math.max(((gr - GR_LO) / (GR_HI - GR_LO)) * (GR_STEPS - 1), 0), GR_STEPS - 1);
	const y = Math.min(
		Math.max(((dcMpc - DC_LO) / (DC_HI - DC_LO)) * (DC_STEPS - 1), 0),
		DC_STEPS - 1
	);
	const x0 = Math.min(Math.floor(x), GR_STEPS - 2);
	const y0 = Math.min(Math.floor(y), DC_STEPS - 2);
	const tx = x - x0;
	const ty = y - y0;
	const at = (values: number[]) => {
		const v = (i: number, j: number) => values[j * GR_STEPS + i];
		return (
			(1 - ty) * ((1 - tx) * v(x0, y0) + tx * v(x0 + 1, y0)) +
			ty * ((1 - tx) * v(x0, y0 + 1) + tx * v(x0 + 1, y0 + 1))
		);
	};
	const z = (1 - ty) * table.z[y0] + ty * table.z[y0 + 1];
	return { cct: 1e4 / at(table.inv_cct), dimming: 5 * Math.log10(1 + z) + at(table.k_v) };
}

const LUT_SIZE = 512;
/** RGB bytes at z = 0 by g − r over the table's span. */
let lut: Uint8Array | null = null;

/** RGB bytes of each galaxy's rest g − r at z = 0, written into `out` (3 per
 *  galaxy). One with none (NaN) is white, the neutral colour. */
export function galaxyColours(gr: Float32Array, out: Uint8Array): Uint8Array {
	if (!lut) {
		lut = new Uint8Array(3 * LUT_SIZE);
		const rgb: [number, number, number] = [0, 0, 0];
		for (let i = 0; i < LUT_SIZE; i++) {
			planckianRgb(galaxyLight(GR_LO + ((GR_HI - GR_LO) * i) / (LUT_SIZE - 1)).cct, rgb);
			for (let c = 0; c < 3; c++) lut[3 * i + c] = Math.round(rgb[c] * 255);
		}
	}
	const scale = (LUT_SIZE - 1) / (GR_HI - GR_LO);
	for (let i = 0; i < gr.length; i++) {
		if (Number.isNaN(gr[i])) {
			out.fill(255, 3 * i, 3 * i + 3);
			continue;
		}
		const at = 3 * Math.round(Math.min(Math.max((gr[i] - GR_LO) * scale, 0), LUT_SIZE - 1));
		out.set(lut.subarray(at, at + 3), 3 * i);
	}
	return out;
}

let texture: DataTexture | null = null;

/** The table as the vertex shader reads it (GALAXY_LIGHT_GLSL): linear RGB of
 *  the colour in rgb, the dimming in a. */
export function galaxyLightTexture(): DataTexture {
	if (texture) return texture;
	const data = new Uint16Array(4 * GR_STEPS * DC_STEPS);
	const rgb: [number, number, number] = [0, 0, 0];
	for (let j = 0; j < DC_STEPS; j++) {
		const z = table.z[j];
		for (let i = 0; i < GR_STEPS; i++) {
			const k = j * GR_STEPS + i;
			planckianRgb(1e4 / table.inv_cct[k], rgb);
			data[4 * k] = DataUtils.toHalfFloat(rgb[0]);
			data[4 * k + 1] = DataUtils.toHalfFloat(rgb[1]);
			data[4 * k + 2] = DataUtils.toHalfFloat(rgb[2]);
			data[4 * k + 3] = DataUtils.toHalfFloat(5 * Math.log10(1 + z) + table.k_v[k]);
		}
	}
	texture = new DataTexture(data, GR_STEPS, DC_STEPS, RGBAFormat, HalfFloatType);
	texture.minFilter = texture.magFilter = LinearFilter;
	texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
	texture.needsUpdate = true;
	return texture;
}

/** `galaxyLight(gr, dcMpc)` on the texture: texel centres span the table. */
export const GALAXY_LIGHT_GLSL = /* glsl */ `
vec4 galaxyLight(highp sampler2D light, float gr, float dcMpc) {
	vec2 at = vec2(
		clamp((gr - ${GR_LO.toFixed(4)}) / ${(GR_HI - GR_LO).toFixed(4)}, 0.0, 1.0) * ${(GR_STEPS - 1).toFixed(1)},
		clamp((dcMpc - ${DC_LO.toFixed(4)}) / ${(DC_HI - DC_LO).toFixed(4)}, 0.0, 1.0) * ${(DC_STEPS - 1).toFixed(1)}
	);
	return texture2D(light, (at + 0.5) / vec2(${GR_STEPS.toFixed(1)}, ${DC_STEPS.toFixed(1)}));
}
`;
