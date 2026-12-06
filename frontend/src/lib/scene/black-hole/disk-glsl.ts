/**
 * The thin disk of a black hole in GLSL, for the fragment shader of the
 * hole's quad, after `BH_LENS_GLSL` and `BH_SHIFT_GLSL`. Lengths are in
 * Schwarzschild radii and the observer is static.
 *
 * - `bhDiskCrossing`: the inverse radius where a view ray meets the disk's
 *   plane, from the inverse radius table.
 * - `bhDiskShift`: the shift of the disk's light there, gravity and orbit.
 * - `bhDisk`: the disk's light and cover of a pixel.
 *
 * `tableCrossing`, `diskShift` (`disk-crossing.ts`) and `tableInverseRadius`
 * (`disk-table.ts`) are the same code on the CPU.
 *
 * The light is a black body's through the G band at the temperature seen,
 * `g · T`: `I_ν / ν³` is constant along a ray, so it is the Planck function
 * at the band's pivot, as for the star points (`blueshift.ts`). Its level is
 * on the star surfaces' scale: the Sun's photosphere at `SUN_HDR_MULTIPLIER`,
 * and gas at its G-band Planck ratio to it. `diskLevel` is `bhDiskLevel` on
 * the CPU.
 *
 * Adapted from black_hole_shader (https://github.com/ebruneton/black_hole_shader):
 * `bhDiskSpan` is `GetPhiUbFromEsquare`, `bhDiskCover` is `FilteredPulse`
 * and its use in `TraceRay`, and the shift is that of `SceneColor`.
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
import { SUN_TEFF } from '#lib/constants.ts';
import { glslFloat as f } from '#lib/scene/dust/glsl.ts';
import { SUN_HDR_MULTIPLIER } from '#lib/scene/objects/sun.ts';
import { BAND_X } from './blueshift.ts';
import { BAND_KELVIN } from './disk.ts';
import { DISK_E, DISK_TABLE_SIZE } from './disk-table.ts';

const SIZE = DISK_TABLE_SIZE;
/** Ends of `hc / λkT` that the light is worked out at: 290 K to 2e10 K. */
const X_MIN = 1e-6;
const X_MAX = 80;
/** Under this `e^x − 1` is its series: float32 loses the difference. */
const X_SERIES = 1e-2;
/** A star surface's level times `e^x − 1` of the Sun's photosphere. */
const LEVEL_SCALE = SUN_HDR_MULTIPLIER * Math.expm1(BAND_KELVIN / SUN_TEFF);
/** A quarter of the largest half float: the bloom adds up to 2.7 times a
 *  pixel's light to it, and past the format's end the tone mapping has no
 *  number. */
const LEVEL_MOST = 16376;

/** Light (linear HDR, before the colour) of gas seen at `x = hc / λkT`, in
 *  float32 as the shader works it out. */
export function diskLevel(x: number): number {
	const r = Math.fround;
	x = r(Math.min(Math.max(x, X_MIN), X_MAX));
	const body = x < X_SERIES ? r(x * r(1 + r(0.5 * x * r(1 + r(x / 3))))) : r(r(Math.exp(x)) - 1);
	return Math.min(r(r(LEVEL_SCALE) / body), LEVEL_MOST);
}

export const BH_DISK_GLSL = /* glsl */ `
uniform highp sampler2D uDiskTable;
// The spin axis, view axes.
uniform vec3 uDiskAxis;
// Inverse radius of the inner edge and of the outer one.
uniform vec2 uDiskEdge;
// x: hc/λk over the temperature scale. y: 1 for one temperature all over,
// 0 for the thin disk's profile. z: the share of the disk that draws.
uniform vec3 uDiskLight;
// The star points' gain.
uniform float uDiskGain;

// Upper end of the table's rows for a ray.
float bhDiskSpan(float e2) {
	return (1.0 + e2) / (1.0 / 3.0 + 2.0 * e2 * sqrt(e2));
}

// Inverse radius of the ray e² where it has swept phi from far away. Past
// the table's end it holds the end's value, inside 3 radii; under phi = 0,
// where the ray has left, it goes on below 0.
float bhDiskRadius(highp sampler2D disk, float e2, float phi) {
	float e = sqrt(e2);
	float span = bhDiskSpan(e2);
	float at = clamp(phi, 0.0, span);
	vec2 cell = vec2(e / (e + ${f(DISK_E)}), at / span);
	float u = e * sin(at) * bhTableRead(disk, (0.5 + ${f(SIZE - 1)} * cell) / ${f(SIZE)});
	return phi < 0.0 ? e * max(phi, -1.0) : u;
}

// Inverse radius where the view ray has turned by turn about the hole.
// orbit: of bhOrbit. Over 1/3 or under 0 where it meets no disk there.
float bhDiskCrossing(highp sampler2D disk, vec4 orbit, float turn) {
	float phi = orbit.y + orbit.w * turn;
	if (orbit.w > 0.0 && phi > orbit.z) phi = 2.0 * orbit.z - phi;
	float u = bhDiskRadius(disk, orbit.x, phi);
	return orbit.w == 0.0 ? 1.0 : u;
}

// Share of the pixel inside the disk. u: the inverse radius at its centre.
float bhDiskCover(float u) {
	float width = max(fwidth(u), 1e-12);
	float low = u - 0.5 * width;
	return max(min(low + width, uDiskEdge.x) - max(low, uDiskEdge.y), 0.0) / width;
}

// Frequency seen over frequency sent, for gas on a circular orbit at u.
// observer: the observer's inverse radius. spin: cosine of the angle from
// the spin axis to the axis that the view ray turns about.
float bhDiskShift(float observer, float e2, float u, float spin) {
	return sqrt(1.0 - 1.5 * u) / (sqrt(1.0 - observer) * (1.0 + sqrt(0.5 * u * u * u / e2) * spin));
}

// Light (HDR, before the colour) of gas seen at x = hc/λkT.
float bhDiskLevel(float x) {
	x = clamp(x, ${f(X_MIN)}, ${f(X_MAX)});
	float body = x < ${f(X_SERIES)} ? x * (1.0 + 0.5 * x * (1.0 + x / 3.0)) : exp(x) - 1.0;
	return min(${f(LEVEL_SCALE)} / body, ${f(LEVEL_MOST)});
}

// Linear HDR light of the disk at u.
vec3 bhDiskGlow(float observer, float e2, float u, float spin) {
	float profile = 1.0;
	// A steady thin disk with no torque at 3 radii.
	if (uDiskLight.y < 0.5) profile = pow(max(u * u * u * (1.0 - sqrt(3.0 * u)), 0.0), 0.25);
	float x = uDiskLight.x / max(bhDiskShift(observer, e2, u, spin) * profile, 1e-20);
	return bhPlanckRgb(x * ${f(1 / BAND_X)}) * bhDiskLevel(x);
}

// The view ray against the disk's plane, as bhView takes the ray. x: the
// angle about the hole from the observer to the plane, on the side the ray
// leaves by. y: the spin of bhDiskShift. outward, side: unit vectors of the
// ray's plane, from the hole to the observer and across.
vec2 bhDiskPlane(vec3 hole, vec3 off, out vec3 outward, out vec3 side) {
	outward = -normalize(hole);
	vec3 about = cross(outward, off);
	about /= max(length(about), 1e-30);
	side = cross(about, outward);
	float nx = dot(uDiskAxis, outward);
	return vec2(
		atan(abs(nx) + 1e-30, -dot(uDiskAxis, side) * (nx >= 0.0 ? 1.0 : -1.0)),
		dot(uDiskAxis, about));
}

// The disk in the pixel of the view ray hole + off. rgb: its light, times
// its cover. a: its cover. range: the distance from the observer of what
// covers most.
vec4 bhDisk(highp sampler2D deflection, vec3 hole, vec3 off, out float range) {
	vec3 view = bhView(hole, off);
	vec4 orbit = bhOrbit(deflection, view.x, view.y, view.z);
	vec3 outward;
	vec3 side;
	vec2 plane = bhDiskPlane(hole, off, outward, side);
	vec3 toward = cos(plane.x) * outward + sin(plane.x) * side;
	float first = bhDiskCrossing(uDiskTable, orbit, plane.x);
	float cover = bhDiskCover(first);
	float at = clamp(first, uDiskEdge.y, uDiskEdge.x);
	vec3 light = bhDiskGlow(view.x, orbit.x, at, plane.y) * cover;
	range = length(hole + toward / at);
	#if BH_DISK_ORDERS > 1
		// Light that went around the hole: the plane's other side.
		float second = bhDiskCrossing(uDiskTable, orbit, plane.x + ${f(Math.PI)});
		float under = bhDiskCover(second) * (1.0 - cover);
		at = clamp(second, uDiskEdge.y, uDiskEdge.x);
		light += bhDiskGlow(view.x, orbit.x, at, plane.y) * under;
		if (under > cover) range = length(hole - toward / at);
		cover += under;
	#endif
	return vec4(light * uDiskGain, cover) * uDiskLight.z;
}
`;
