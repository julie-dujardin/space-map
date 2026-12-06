/**
 * The black hole lens in GLSL, for vertex and fragment shaders alike. Lengths
 * are in Schwarzschild radii and the observer is static.
 *
 * - `bhMargin`: over 0 where a view ray escapes. No texture read.
 * - `bhBend`: the bend of a view ray, from the deflection table.
 * - `bhOrbit`: where the observer is on the view ray's orbit about the hole.
 * - `bhLens`: both, from vectors, with the direction the ray has far away.
 * - `bhShadowCover`: the share of a pixel that the shadow hides.
 *
 * `tableBend`, `tableOrbit` and `lensMargin` (`deflection-table.ts`) are the
 * same code on the CPU.
 *
 * Adapted from black_hole_shader (https://github.com/ebruneton/black_hole_shader):
 * `bhTableColumn` and the row coordinates in `bhBend` come from
 * `GetRayDeflectionTextureUFromEsquare` and
 * `GetRayDeflectionTextureVFromEsquareAndU`, the closed form in `bhApsis` from
 * `GetUapsisFromEsquare`, and the use of the apsis row from `TraceRay`.
 *
 * Copyright (c) 2020 Eric Bruneton
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 *
 * 1. Redistributions of source code must retain the above copyright notice, this
 * list of conditions and the following disclaimer.
 *
 * 2. Redistributions in binary form must reproduce the above copyright notice,
 * this list of conditions and the following disclaimer in the documentation
 * and/or other materials provided with the distribution.
 *
 * 3. Neither the name of the copyright holder nor the names of its contributors
 * may be used to endorse or promote products derived from this software without
 * specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
 * AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
 * DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
 * FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 * DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
 * SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
 * CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
 * OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */
import { glslFloat as f } from '#lib/scene/dust/glsl.ts';
import { DEFLECTION_SIZE, DEFLECTION_STEEP } from './deflection-table.ts';
import { MU, NEAREST_OBSERVER } from './geodesic.ts';

const SIZE = DEFLECTION_SIZE;
const ROOT_OUT = Math.sqrt(2 / 3);
const ROOT_IN = Math.sqrt(1 / 3);

export const BH_LENS_GLSL = /* glsl */ `
const float BH_MU = ${f(MU)};
const float BH_PHOTON_SPHERE = ${f(2 / 3)};

// The table's value: a float, or a half float and what it left out.
float bhTableRead(highp sampler2D table, vec2 at) {
	vec2 texel = textureLod(table, at, 0.0).rg;
	return texel.r + texel.g;
}

// Distance of a column from the middle of the table. w: the ratio of e² and
// BH_MU that is under 1.
float bhTableColumn(float w) {
	// The series holds where float32 rounds 1 - w.
	float l = w < 0.01 ? w * (1.0 + w * (0.5 + w / 3.0)) : -log(max(1.0 - w, 1e-12));
	return (0.5 + ${f(SIZE - 2)} * min(sqrt(l / ${f(DEFLECTION_STEEP)}), 0.5)) / ${f(SIZE)};
}

float bhTableRow(float v) {
	return (0.5 + ${f(SIZE - 1)} * v) / ${f(SIZE)};
}

// Inverse radius of the nearest point of a ray with e² <= BH_MU.
float bhApsis(float e2) {
	float e = sqrt(e2);
	// float32 loses the closed form's small result.
	if (e2 < 0.01) {
		return e * (1.0 + e * (0.5 + e * (0.625 + e * (1.0 + e * (1.8046875 + e * (3.5 + e * 7.1220703125))))));
	}
	return 1.0 / 3.0 + (2.0 / 3.0) * sin(asin(min(2.0 * e2 / BH_MU - 1.0, 1.0)) / 3.0);
}

// Over 0 where the view ray escapes, 0 on the shadow's edge. Bounded and
// smooth across the view, so its screen derivative gives the edge's cover.
// u: 1 / r of the observer. sinPsi, cosPsi: of the angle from the ray to the
// hole's centre.
float bhMargin(float u, float sinPsi, float cosPsi) {
	float barrier = u * u * (1.0 - u);
	float outside = u < BH_PHOTON_SPHERE ? BH_MU - barrier : barrier - BH_MU;
	// (BH_MU - e²) · sin²ψ for an inbound ray above the photon sphere.
	return outside * sinPsi * sinPsi - cosPsi * abs(cosPsi) * barrier;
}

// Bend (rad) of a view ray toward the hole. A captured ray gets the bend of
// the shadow's edge, or 0 inbound under the photon sphere.
float bhBend(highp sampler2D table, float u, float sinPsi, float cosPsi) {
	float k = sqrt(1.0 - u);
	// The static observer's angle against the straight line of the table.
	float frame = atan(
		sinPsi * cosPsi * u / (1.0 + k), max(sinPsi * sinPsi + k * cosPsi * cosPsi, 1e-30));
	float raw = u * u * (1.0 - u) / max(sinPsi * sinPsi, 1e-24);
	bool inbound = cosPsi > 0.0;
	if (u < BH_PHOTON_SPHERE && (inbound || raw < BH_MU)) {
		float e2 = min(raw, BH_MU);
		float x = 0.5 - bhTableColumn(e2 / BH_MU);
		float ua = bhApsis(e2);
		float rho = min(u / ua, 1.0);
		// 1 - rho, from cosPsi: the difference itself is rounding near the apsis.
		float under = cosPsi * cosPsi * (1.0 - u)
			/ max((1.0 + rho) * (1.0 - u) - sinPsi * sinPsi * ua, 1e-6);
		float v = 1.0 - sqrt(clamp(under, 0.0, 1.0));
		float here = bhTableRead(table, vec2(x, bhTableRow(v)));
		float turn = here;
		if (inbound) turn = 2.0 * bhTableRead(table, vec2(x, bhTableRow(1.0))) - here;
		return turn * sqrt(e2) - frame;
	}
	if (inbound) return 0.0;
	float e2 = max(raw, BH_MU);
	float x = 0.5 + bhTableColumn(BH_MU / e2);
	float offset = u < BH_PHOTON_SPHERE ? -sqrt(BH_PHOTON_SPHERE - u) : sqrt(u - BH_PHOTON_SPHERE);
	float v = (${f(ROOT_OUT)} + offset) / ${f(ROOT_OUT + ROOT_IN)};
	return bhTableRead(table, vec2(x, bhTableRow(v))) - frame;
}

// The view ray on its orbit about the hole, as a ray that comes from far away.
// x: e². y: the angle about the hole that the ray has swept when it reaches
// the observer. z: that angle at its apsis, 1e9 for a ray that ends in the
// hole. w: the sense of the view ray along the orbit: 1 inward, -1 outward, 0
// for a ray that stays under the photon sphere.
vec4 bhOrbit(highp sampler2D table, float u, float sinPsi, float cosPsi) {
	float raw = u * u * (1.0 - u) / max(sinPsi * sinPsi, 1e-24);
	float sense = cosPsi > 0.0 ? 1.0 : -1.0;
	// What a straight line has swept: the table holds the rest.
	float own = atan(u, sqrt(raw) * abs(cosPsi));
	if (raw < BH_MU) {
		if (u >= BH_PHOTON_SPHERE) return vec4(raw, 0.0, 1e9, 0.0);
		float x = 0.5 - bhTableColumn(raw / BH_MU);
		float ua = bhApsis(raw);
		float rho = min(u / ua, 1.0);
		float under = cosPsi * cosPsi * (1.0 - u)
			/ max((1.0 + rho) * (1.0 - u) - sinPsi * sinPsi * ua, 1e-6);
		float v = 1.0 - sqrt(clamp(under, 0.0, 1.0));
		float e = sqrt(raw);
		float apsis = 1e9;
		if (sense > 0.0) {
			apsis = bhTableRead(table, vec2(x, bhTableRow(1.0))) * e + ${f(Math.PI / 2)};
		}
		return vec4(raw, bhTableRead(table, vec2(x, bhTableRow(v))) * e + own, apsis, sense);
	}
	float x = 0.5 + bhTableColumn(BH_MU / raw);
	float offset = u < BH_PHOTON_SPHERE ? -sqrt(BH_PHOTON_SPHERE - u) : sqrt(u - BH_PHOTON_SPHERE);
	float v = (${f(ROOT_OUT)} + offset) / ${f(ROOT_OUT + ROOT_IN)};
	return vec4(raw, bhTableRead(table, vec2(x, bhTableRow(v))) + own, 1e9, sense);
}

// (u, sin ψ, cos ψ) of the view ray hole + off of an observer at the origin.
// hole: the hole's centre; off: from the centre to a point on the ray. Both
// keep their precision when the ray passes far closer to the hole than the
// observer is. u stays under 1: no static observer is at the horizon.
vec3 bhView(vec3 hole, vec3 off) {
	float range = length(hole);
	float reach = max(length(hole + off) * range, 1e-30);
	return vec3(
		1.0 / max(range, ${f(NEAREST_OBSERVER)}), length(cross(off, hole)) / reach, dot(hole + off, hole) / reach);
}

// The view ray hole + off, as bhView takes it. Returns bhMargin. escape: the
// unit direction of the ray far from the hole, or of the shadow's edge when
// captured.
float bhLens(highp sampler2D table, vec3 hole, vec3 off, out vec3 escape) {
	vec3 view = bhView(hole, off);
	vec3 dir = normalize(hole + off);
	vec3 axis = cross(off, hole);
	float bend = bhBend(table, view.x, view.y, view.z);
	// Unit, in the ray's plane, toward the hole. 0 on a radial ray, which does not bend.
	vec3 inward = cross(axis / max(length(axis), 1e-30), dir);
	escape = cos(bend) * dir + sin(bend) * inward;
	return bhMargin(view.x, view.y, view.z);
}

// Share of a pixel that the shadow hides. hole, off: the view ray through the
// pixel's centre, as bhView takes it. pixel: the pixel's width, rad. A shadow
// under one pixel in radius is drawn one pixel in radius and fainter by the
// ratio of the areas, so it hides the light of its own area.
float bhShadowCover(vec3 hole, vec3 off, float pixel) {
	vec3 view = bhView(hole, off);
	float sinEdge = min(sqrt(view.x * view.x * (1.0 - view.x) / BH_MU), 1.0);
	float cosEdge = sqrt(1.0 - sinEdge * sinEdge);
	// Angle from the edge out to the ray, from bhMargin = ±BH_MU · (sin²ψ - sin²edge).
	// A ray that leaves from above the photon sphere gets a lower bound.
	float outside = view.x < BH_PHOTON_SPHERE && view.z < 0.0
		? cosEdge - view.z
		: bhMargin(view.x, view.y, view.z)
			/ max(BH_MU * (view.y + sinEdge) * 0.5 * (abs(view.z) + cosEdge), 1e-30);
	// Under the photon sphere the shadow is most of the sky.
	float radius = view.x < BH_PHOTON_SPHERE ? sinEdge / pixel : 1.0;
	float drawn = max(radius, 1.0);
	float share = radius / drawn;
	return clamp(0.5 + drawn - radius - outside / pixel, 0.0, 1.0) * share * share;
}
`;
