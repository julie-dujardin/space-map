/**
 * The glow behind a black hole, as the hole quad draws it
 * (`black-hole/hole-quad.ts`): the screen value of the glow in the far
 * direction of each bent ray.
 *
 * The frame's target holds the glow of the directions in view. A far
 * direction in view reads it at its own place on the screen, through the
 * composite's blur: where the lens moves nothing, the value is the
 * composite's own pixel, so the lensed sky joins the plain one with no seam.
 * A far direction out of view reads an all-sky map of the glow from the
 * camera's place, while the renderer holds one (`AroundMap`). While it holds
 * none, the view's edge on the way to it stands in for the sky past it.
 *
 * The lens keeps surface brightness. The static observer's blueshift `g`
 * does not: `I_ν / ν³` is constant along a ray, so the light of a black body
 * at `T` is a black body's at `gT`. As for a star's flux (`blueshift.ts`),
 * the light takes the colour at `gT` and the ratio of the Planck functions
 * in the G band, before the exposure. The glow's largest channel stands for
 * its G light, as a star's colour does. Under `SHIFT_FLOOR` nothing shifts.
 *
 * The glow's regions, held in a target of their own (`held-regions.ts`), are
 * read along the same ray and blended over it as they draw. Out of view they
 * have no map, and they fade at the view's edge.
 */

import type { IUniform, Matrix3, Texture, Vector4 } from 'three';
import type { DrawnSky } from '#lib/scene/black-hole/background.ts';
import { SHIFT_FLOOR } from '#lib/scene/black-hole/blueshift.ts';
import { glslFloat as f } from '#lib/scene/dust/glsl.ts';
import { octUvGlsl } from '#lib/scene/dust/octahedral.ts';
import { BLUR_SIDE, GLOW_ORDER } from './composite';
import { HELD_REGIONS_GLSL } from './held-regions';
import { LOOK_GLSL } from './look';

/** Past the view's edge, in the view's half-widths: the target's edge texels
 *  stand in there, with a falling share. */
export const EDGE_BAND = 0.03;
/** A byte target's encoding (`galaxy-lite/shader.ts`). */
export interface ByteCode {
	floor: number;
	span: number;
}

/** The all-sky map of a glow: octahedral on the glow's own axes. */
export interface AroundMap {
	/** The map, null while the glow holds none. */
	map: IUniform<Texture | null>;
	size: number;
	/** View axes to the map's. */
	axes: Matrix3;
}

/**
 * The two bilinear reads that stand for the blur's three along one axis, for
 * a sample `frac` of a texel past a texel's centre. `offset`: where each
 * reads, in texels from that centre. `weight`: its share of the sum.
 */
export function blurTaps(frac: number): { offset: [number, number]; weight: [number, number] } {
	// The three reads weigh the four texels about the sample BLUR_SIDE·(1 − frac),
	// BLUR_SIDE·frac + 1 − frac, frac + BLUR_SIDE·(1 − frac) and BLUR_SIDE·frac.
	const low = BLUR_SIDE + 1 - frac;
	const high = BLUR_SIDE + frac;
	const sum = 1 + 2 * BLUR_SIDE;
	return {
		offset: [(BLUR_SIDE * frac + (1 - frac)) / low - 1, 1 + (BLUR_SIDE * frac) / high],
		weight: [low / sum, high / sum]
	};
}

/** The share of a far direction that the screen target gives, by its place
 *  `x`, `y` on the view (−1 to 1 across it) and whether it is before the
 *  camera. */
export function viewShare(x: number, y: number, ahead: boolean): number {
	if (!ahead) return 0;
	const over = Math.max(Math.abs(x) - 1, Math.abs(y) - 1, 0);
	const t = Math.min(Math.max(1 - over / EDGE_BAND, 0), 1);
	return t * t * (3 - 2 * t);
}

/**
 * `uniforms`: the composite's own objects, so the lensed sky follows what
 * it shows: `uMap` (the frame's target), `uExposure`, `uShare`, the look's
 * `uCurve`, `uLift` and `uSoften`, and `uLens` (the view's rays, as
 * `ViewRays.lens`). `around`: null for a glow that never has the map.
 * `bytes`: the target holds the light's log. `held`: the glow's regions as
 * `HeldRegions.map` holds them, which take the lens with it; null for none.
 */
export function lensedGlow(
	uniforms: Record<string, IUniform>,
	around: AroundMap | null = null,
	bytes: ByteCode | null = null,
	held: IUniform<Texture | null> | null = null
): DrawnSky {
	const { uMap, uExposure, uShare, uCurve, uLift, uSoften, uLens } = uniforms;
	const aroundHeld = { value: 0 };
	return {
		renderOrder: GLOW_ORDER.lensed,
		uniforms: {
			uMap,
			uExposure,
			uShare,
			uCurve,
			uLift,
			uSoften,
			uLens: uLens as IUniform<Vector4>,
			...(around
				? { uGlowAround: around.map, uGlowAxes: { value: around.axes }, uGlowHeld: aroundHeld }
				: {}),
			...(held ? { uHeldRegions: held } : {})
		},
		update: around
			? () => {
					aroundHeld.value = around.map.value ? 1 : 0;
				}
			: undefined,
		glsl: /* glsl */ `
			uniform highp sampler2D uMap;
			uniform highp float uExposure;
			uniform highp float uShare;
			uniform highp vec4 uLens;
			${LOOK_GLSL}
			${held ? HELD_REGIONS_GLSL : ''}
			${
				around
					? /* glsl */ `
						uniform highp sampler2D uGlowAround;
						uniform highp mat3 uGlowAxes;
						uniform float uGlowHeld;
						${octUvGlsl(around.size, 'bhGlowOctUv')}`
					: ''
			}

			// The target at uv through the composite's blur: per axis, each read
			// takes two texels at the ratio of their weights (blurTaps).
			highp vec3 bhGlowScreen(highp vec2 uv) {
				highp vec2 size = vec2(textureSize(uMap, 0));
				highp vec2 at = uv * size - 0.5;
				highp vec2 centre = floor(at);
				highp vec2 frac = at - centre;
				highp vec2 low = ${f(BLUR_SIDE)} + 1.0 - frac;
				highp vec2 high = ${f(BLUR_SIDE)} + frac;
				highp vec2 a = (centre + 0.5 + (${f(BLUR_SIDE)} * frac + 1.0 - frac) / low - 1.0) / size;
				highp vec2 b = (centre + 1.5 + ${f(BLUR_SIDE)} * frac / high) / size;
				highp vec3 sum = low.x * low.y * textureLod(uMap, a, 0.0).rgb
					+ high.x * low.y * textureLod(uMap, vec2(b.x, a.y), 0.0).rgb
					+ low.x * high.y * textureLod(uMap, vec2(a.x, b.y), 0.0).rgb
					+ high.x * high.y * textureLod(uMap, b, 0.0).rgb;
				sum *= ${f(1 / (1 + 2 * BLUR_SIDE) ** 2)};
				${bytes ? `sum = ${f(bytes.floor)} * (exp2(sum * ${f(bytes.span)}) - 1.0);` : ''}
				return sum;
			}

			// The view's edge for a place q past it, along the line from the
			// view's centre: no step between the edges.
			highp vec3 bhGlowEdge(highp vec2 q) {
				return bhGlowScreen(q / max(max(abs(q.x), abs(q.y)), 1.0) * 0.5 + 0.5);
			}

			vec3 bhBackground(vec3 dir, float shift) {
				highp vec3 view = mat3(viewMatrix) * dir;
				highp vec2 q = view.xy / (max(-view.z, 1e-6) * uLens.xy) - uLens.zw;
				// viewShare.
				highp vec2 over = max(abs(q) - 1.0, 0.0);
				float seen = 0.0;
				if (view.z < 0.0) seen = clamp(1.0 - max(over.x, over.y) / ${f(EDGE_BAND)}, 0.0, 1.0);
				seen *= seen * (3.0 - 2.0 * seen);
				${
					around
						? /* glsl */ `
							highp vec3 light = vec3(0.0);
							if (uGlowHeld > 0.5) {
								if (seen > 0.0) light = seen * bhGlowScreen(q * 0.5 + 0.5);
								if (seen < 1.0) {
									light += (1.0 - seen)
										* textureLod(uGlowAround, bhGlowOctUv(normalize(uGlowAxes * view)), 0.0).rgb;
								}
							} else {
								light = bhGlowEdge(q);
							}`
						: /* glsl */ `highp vec3 light = bhGlowEdge(q);`
				}
				highp float peak = max(light.r, max(light.g, light.b));
				if (shift > ${f(SHIFT_FLOOR)} && peak > 0.0) {
					vec4 shifted = bhBlueshift(light / peak, shift);
					light = shifted.rgb * (peak * shifted.a);
				}
				vec3 shown = lookShown(light * uExposure) * uShare;
				${held ? 'shown = bhRegionsOver(shown, q, seen, shift);' : ''}
				return shown;
			}
		`
	};
}
