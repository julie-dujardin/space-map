/**
 * The march of the light Galaxy. The disc's vertical profiles are integrated
 * across each segment in closed form, so its thin layers hold with a handful
 * of steps. The bulge has no closed form, and the clouds about the Sun lie at
 * several heights, so each has steps of its own, merged in order with the
 * disc's. Light within a segment comes through part of the segment's own dust,
 * and the dust scatters starlight as the volume glow's does (`emission.ts`).
 */

import { glslFloat as f, glslVec3 } from '#lib/scene/dust/glsl.ts';
import { K_RGB, MAG_LN } from '#lib/scene/dust/extinction.ts';
import { cloudLightGlsl } from '#lib/scene/glow/cloud-maps.ts';
import { GLOW_CUT_MAG } from '#lib/scene/starfield/band.ts';
import type { LiteMaps } from './data';

/** Flux per sr from flux per pc³ along a ray in pc: (10 pc)². */
const AT_TEN_PC = 100;
/** Slab and cylinder that hold the disc and the bulge's sphere (pc). */
export const SLAB_HALF_PC = 5_000;
const BULGE_REACH_PC = 5_000;

/** Steps through each Magellanic Cloud. */
const CLOUD_STEPS = 16;
/** The local volume's steps pack into the ray's chord through this slab
 *  (|z| < pc): it holds nine tenths of the volume's dust. One step each
 *  takes the chord above and below. */
const VOLUME_SLAB_PC = 400;
/** The local volume hands over to the maps across this band inside its
 *  inscribed circle (pc): a square's edge would show from above. */
const VOLUME_EDGE_PC = 300;
/** Where the local volume's steps stop growing in proportion to distance (pc). */
const VOLUME_SPACING_PC = 100;

export interface LiteSteps {
	disc: number;
	bulge: number;
	/** Dust-only steps through the local volume. */
	volume: number;
}

/** The target covers the part of the screen `uBox` names: its centre and
 *  half size in the screen's device coordinates. */
export const LITE_VERTEX = /* glsl */ `
uniform highp mat3 uRayAxes;
uniform highp vec4 uLens;
uniform highp vec4 uBox;
varying highp vec3 vRay;
void main() {
	gl_Position = vec4(position.xy, 0.0, 1.0);
	vec2 screen = uBox.xy + position.xy * uBox.zw;
	vRay = uRayAxes * vec3((screen + uLens.zw) * uLens.xy, -1.0);
}
`;

/** A byte target's encoding: `log2(1 + light / floor) / span`. */
export const BYTE_FLOOR = 0.01;
export const BYTE_SPAN = Math.log2(1 + 6e4 / BYTE_FLOOR);

export function liteFragment(maps: LiteMaps, steps: LiteSteps, byteTarget = false): string {
	const { meta, ranges } = maps;
	const s = meta.shape;
	const c = meta.colours;
	const fl = meta.flux;
	const { lmc, smc } = meta.clouds;
	const lr = meta.local_dust.log_ranges;
	const lv = meta.local_volume;
	const vol = maps.volume;
	const sc = meta.scatter;
	const tint = sc.colour;
	const scatterK = sc.albedo.map((a, i) => a * K_RGB[i] * sc.tau_per_mag);
	const maps3 = maps.clouds;
	// The maps' Clouds, as the volume glow marches them; else the analytic ones.
	// Past the disc its dust dims them.
	const cloudsLight = maps3
		? `cloudLight(o, d, jc, span.y > span.x ? span.y : 1e30, trans, -log(max(trans.g, 1e-30)) / ${f(MAG_LN * K_RGB[1])}, ${f(GLOW_CUT_MAG)})`
		: `(lmcLight(o, d, jc) + smcLight(o, d, jc)) * mix(vec3(1.0), trans, span.y > span.x && dot(LMC_C - o, d) > span.y ? 1.0 : 0.0)`;
	const lrange = (name: string) => `vec2(${f(lr[name][0])}, ${f(lr[name][1] - lr[name][0])})`;
	const range = (name: string) =>
		`vec2(${f(ranges[name][0])}, ${f(ranges[name][1] - ranges[name][0])})`;
	return /* glsl */ `
precision highp float;
uniform sampler2D uA;
uniform sampler2D uB;
uniform sampler2D uC;
uniform sampler2D uLocal;
uniform highp sampler3D uVolume;
// Share of the local volume's dust where it holds the point, by the camera's
// place: from far its clouds would stand as a patch in the model's dust.
uniform float uVolumeDust;
// Share of the model's dust over the nest's: the nest's spokes from the Sun
// show from far.
uniform float uModelDust;
uniform sampler2D uThinLut;
uniform highp vec3 uCam;
uniform float uDustK;
uniform float uNear;
uniform float uSpacing;
uniform float uYoungGain;
// Angle of a target texel (rad), for the width a sample stands for.
uniform float uPixelAngle;
uniform float uDustGain;
uniform float uHiiGain;
uniform float uCentreGain;
uniform float uOldGain;
uniform float uDetail;
uniform sampler2D uNoise;
// Share of the Magellanic Clouds' light: from far the galaxy tree draws them.
uniform float uClouds;
varying highp vec3 vRay;

#define DISC_STEPS ${steps.disc}
${
	byteTarget
		? `#define BYTE_TARGET
const float BYTE_FLOOR = ${f(BYTE_FLOOR)};
const float BYTE_SPAN = ${f(BYTE_SPAN)};`
		: ''
}
#define BULGE_STEPS ${steps.bulge}
#define VOLUME_STEPS ${steps.volume}
const float R0 = ${f(s.r0_pc)};
const float Z0 = ${f(s.z0_pc)};
const float HALF = ${f(meta.half_pc)};
const float SLAB = ${f(SLAB_HALF_PC)};
const float BULGE_R = ${f(BULGE_REACH_PC)};
const float WARP = ${f(meta.warp_range_pc)};
const vec2 R_THIN = ${range('thin')};
const vec2 R_YOUNG = ${range('young')};
const vec2 R_THICK = ${range('thick')};
const vec2 R_DUST = ${range('dust')};
const vec2 R_SPREAD = ${range('dust_spread')};
const float DUST_HEIGHT = ${f(meta.dust_height_range_pc)};
const float LOCAL_HALF = ${f(meta.local_dust.half_pc)};
const float LOCAL_TEXEL = ${f((2 * meta.local_dust.half_pc) / maps.local.image.width)};
const float LOCAL_HEIGHT = ${f(meta.local_dust.height_range_pc)};
const vec2 L_DUST = ${lrange('dust')};
const vec2 L_SPREAD = ${lrange('dust_spread')};
const float TAU_PER_MAG = 0.921034;
const float V_HALF = ${f(lv.half_pc)};
const float V_ZS = ${f(lv.z_scale_pc)};
const float V_ZSPAN = ${f(Math.asinh(lv.half_pc / lv.z_scale_pc))};
const float V_TEXEL = ${f((2 * lv.half_pc) / vol.texture.image.width)};
const float V_FLOOR = ${f(vol.floor)};
const float V_LOG = ${f(Math.log1p(vol.top / vol.floor))};
const float V_SLAB = ${f(VOLUME_SLAB_PC)};
const float V_EDGE = ${f(VOLUME_EDGE_PC)};
const float V_SPACING = ${f(VOLUME_SPACING_PC)};
const vec2 R_DDISC = ${range('dust_disc')};
const vec2 R_DARMS = ${range('dust_arms')};
const vec2 R_HII = ${range('hii')};
const vec2 R_SCATTER = ${range('scatter')};
const vec3 SCATTER_K = ${glslVec3(scatterK)};
#define TINT_RADII ${tint.radii}
const vec3 TINT[${tint.radii * tint.distances}] = vec3[](${tint.rgb.flat().map(glslVec3).join(', ')});
const vec3 C_LINES = ${glslVec3(meta.lines_rgb)};
const vec3 K_RGB = ${glslVec3(K_RGB)};
const vec3 C_THICK = ${glslVec3(c.thick)};
const vec3 C_YOUNG = ${glslVec3(c.young)};
const vec3 C_CENTRE = ${glslVec3(c.bulge)};
const float F_BULGE = ${f(fl.bulge)};
const float F_BAR = ${f(fl.bar / s.bar_planform_integral)};
const float F_SUPER = ${f(fl.superthin / s.bar_planform_integral)};
const float F_NSD = ${f(fl.nsd / (4 * Math.PI * s.nsd_scales_pc[0] ** 2))};
const vec3 BULGE_S = ${glslVec3(s.bulge_scales_pc)};
const float BULGE_NORM = ${f(1 / (8 * Math.PI * s.bulge_scales_pc[0] * s.bulge_scales_pc[1] * s.bulge_scales_pc[2]))};
const vec2 BULGE_CS = vec2(${f(Math.cos(s.bulge_angle_rad))}, ${f(Math.sin(s.bulge_angle_rad))});
const vec2 BAR_CS = vec2(${f(Math.cos(s.bar_angle_rad))}, ${f(Math.sin(s.bar_angle_rad))});
const vec2 BAR_S = vec2(${f(s.bar_scales_pc[0])}, ${f(s.bar_scales_pc[1])});
const float BAR_N = ${f(s.bar_exponent)};
const vec2 BAR_OUT = vec2(${f(s.bar_out_pc[0])}, ${f(s.bar_out_pc[1])});
const vec2 BAR_IN = vec2(${f(s.bar_in_pc[0])}, ${f(s.bar_in_pc[1])});
const float H_THIN = ${f(s.thin_height_pc)};
const float H_THICK = ${f(s.thick_height_pc)};
const float H_BAR = ${f(s.bar_height_pc)};
const float H_SUPER = ${f(s.superthin_height_pc)};
const vec2 NSD_S = vec2(${f(s.nsd_scales_pc[0])}, ${f(s.nsd_scales_pc[1])});
const float YOUNG_SIGMA = ${f(s.young_sigma_pc)};
const float FLARE_START = ${f(s.flare_start_pc)};
const float FLARE_SLOPE = ${f(s.flare_slope)};
const float DUST_H = ${f(s.dust_height_pc)};
const float DUST_ARM_SIGMA = ${f(s.dust_arm_sigma_pc)};
const float AT_TEN_PC = ${f(AT_TEN_PC)};
#define CLOUD_STEPS ${CLOUD_STEPS}
${maps3 ? cloudLightGlsl(maps3.clouds, CLOUD_STEPS, maps3.fainter) : ''}
const vec3 LMC_C = ${glslVec3(lmc.centre_pc)};
const vec3 LMC_NODES = ${glslVec3(lmc.nodes)};
const vec3 LMC_ACROSS = ${glslVec3(lmc.across)};
const vec3 LMC_NORMAL = ${glslVec3(lmc.normal)};
const float LMC_SCALE = ${f(lmc.scale_pc)};
const vec3 LMC_Z0 = ${glslVec3(lmc.z0_pc)};
const float LMC_REACH = ${f(lmc.reach_pc)};
const vec3 LMC_LIGHT = ${glslVec3(c.lmc.map((v) => (v * fl.lmc) / (2 * Math.PI * lmc.scale_pc ** 2)))};
const vec3 SMC_CORE = ${glslVec3(smc.core_pc)};
const vec3 SMC_C = ${glslVec3(smc.centre_pc)};
const vec3 SMC_U = ${glslVec3(smc.toward)};
const float SMC_SIGMA = ${f(smc.sigma_pc)};
const float SMC_DEPTH = ${f(smc.depth_pc)};
const float SMC_A = ${f(smc.core_scale_pc)};
const vec3 SMC_CORE_LIGHT = ${glslVec3(c.smc.map((v) => (v * fl.smc * smc.core_share) / (8 * Math.PI * smc.core_scale_pc ** 3)))};
const vec3 SMC_DEBRIS_LIGHT = ${glslVec3(c.smc.map((v) => (v * fl.smc * (1 - smc.core_share)) / ((2 * Math.PI) ** 1.5 * smc.depth_pc * smc.sigma_pc ** 2)))};
const float MAP_TEXEL = ${f((2 * meta.half_pc) / maps.size)};
const float LUT_SIZE = ${f(maps.thinLut.image.width)};

float decode(float code, vec2 r) {
	float v = code * 255.0;
	if (v < 1.0) return v * exp2(r.x * 3.321928);
	return exp2((r.x + (v - 1.0) / 254.0 * r.y) * 3.321928);
}

float erfApprox(float x) {
	float x2 = x * x;
	float a = 0.147;
	float t = x2 * (1.2732395 + a * x2) / (1.0 + a * x2);
	return sign(x) * sqrt(1.0 - exp(-t));
}

// Integrals across a segment, in pc, of profiles of the height above the
// plane, from z0 to z1 over a path of length ds. Each profile is the
// normalised one, so a surface density times it is the column.
float expAcross(float z0, float z1, float ds, float h) {
	float dz = z1 - z0;
	if (abs(dz) < 0.1 * h) {
		float z = 0.5 * (z0 + z1);
		return exp(-abs(z) / h) / (2.0 * h) * ds;
	}
	float F1 = 0.5 * sign(z1) * (1.0 - exp(-abs(z1) / h));
	float F0 = 0.5 * sign(z0) * (1.0 - exp(-abs(z0) / h));
	return max((F1 - F0) / dz, 0.0) * ds;
}

float gaussAcross(float z0, float z1, float ds, float sigma) {
	float dz = z1 - z0;
	if (abs(dz) < 0.1 * sigma) {
		float z = 0.5 * (z0 + z1) / sigma;
		return exp(-0.5 * z * z) / (2.5066283 * sigma) * ds;
	}
	float k = 0.70710678 / sigma;
	return max(0.5 * (erfApprox(z1 * k) - erfApprox(z0 * k)) / dz, 0.0) * ds;
}

// sech² with a peak of 1: the dust disc's mid-plane density is the peak.
float sech2Across(float z0, float z1, float ds, float h) {
	float dz = z1 - z0;
	if (abs(dz) < 0.1 * h) {
		float c = cosh(clamp(0.5 * (z0 + z1) / h, -20.0, 20.0));
		return ds / (c * c);
	}
	return max(h * (tanh(clamp(z1 / h, -20.0, 20.0)) - tanh(clamp(z0 / h, -20.0, 20.0))) / dz, 0.0) * ds;
}

// The J colour table by radius from the centre and distance from the Sun,
// bilinear and clamped as the volume glow's texture reads it.
vec3 scatterTint(float R, float fromSun) {
	float a = clamp(R * ${f(1 / tint.r_max_pc)}, 0.0, 1.0) * ${(tint.radii - 1).toFixed(1)};
	float b = clamp(log(1.0 + fromSun * ${f(1 / tint.d_scale_pc)}) * ${f(1 / Math.log1p(tint.d_max_pc / tint.d_scale_pc))}, 0.0, 1.0) * ${(tint.distances - 1).toFixed(1)};
	int i = min(int(a), TINT_RADII - 2);
	int j = min(int(b), ${tint.distances - 2});
	int k = j * TINT_RADII + i;
	float fa = a - float(i);
	vec3 near = mix(TINT[k], TINT[k + 1], fa);
	vec3 far = mix(TINT[k + TINT_RADII], TINT[k + TINT_RADII + 1], fa);
	return mix(near, far, b - float(j));
}

float flare(float R) {
	return FLARE_SLOPE * max(R - FLARE_START, 0.0);
}

float barCut(float t) {
	return t > 0.0 ? exp(-min(t, 30.0) * min(t, 30.0)) : 1.0;
}

vec2 barFrame(float X, float y, vec2 cs) {
	return vec2(-X * cs.x + y * cs.y, X * cs.y + y * cs.x);
}

float bulgeAt(vec3 p) {
	float X = p.x - R0;
	vec2 b = barFrame(X, p.y, BULGE_CS);
	vec3 q = vec3(b, p.z + Z0) / BULGE_S;
	return F_BULGE * BULGE_NORM * exp(-length(q));
}

float barPlanform(float X, float y, float R) {
	vec2 b = abs(barFrame(X, y, BAR_CS)) / BAR_S;
	float r = pow(pow(b.x, BAR_N) + pow(b.y, BAR_N), 1.0 / BAR_N);
	return exp(-r) * barCut((R - BAR_OUT.x) / BAR_OUT.y) * barCut((BAR_IN.x - R) / BAR_IN.y);
}

// Ray against |z + Z0| < SLAB and R < HALF: the span of t inside, or empty.
vec2 discSpan(vec3 o, vec3 d) {
	vec2 span = vec2(0.0, 1e9);
	float oz = o.z + Z0;
	if (abs(d.z) > 1e-9) {
		float a = (-SLAB - oz) / d.z;
		float b = (SLAB - oz) / d.z;
		span = vec2(max(span.x, min(a, b)), min(span.y, max(a, b)));
	} else if (abs(oz) > SLAB) return vec2(1.0, 0.0);
	vec2 ox = vec2(o.x - R0, o.y);
	vec2 dx = d.xy;
	float A = dot(dx, dx);
	float B = dot(ox, dx);
	float C = dot(ox, ox) - HALF * HALF;
	if (A < 1e-12) {
		if (C > 0.0) return vec2(1.0, 0.0);
	} else {
		float disc = B * B - A * C;
		if (disc < 0.0) return vec2(1.0, 0.0);
		float q = sqrt(disc);
		span = vec2(max(span.x, (-B - q) / A), min(span.y, (-B + q) / A));
	}
	return span;
}

// Ray against a box about the Sun: the span of t inside, or empty.
vec2 boxSpan(vec3 o, vec3 d, vec3 half_) {
	vec3 inv = (vec3(greaterThanEqual(d, vec3(0.0))) * 2.0 - 1.0) / max(abs(d), vec3(1e-9));
	vec3 a = (-half_ - o) * inv;
	vec3 b = (half_ - o) * inv;
	vec3 lo = min(a, b);
	vec3 hi = max(a, b);
	return vec2(max(max(lo.x, lo.y), max(lo.z, 0.0)), min(min(hi.x, hi.y), hi.z));
}

vec2 sphereSpan(vec3 o, vec3 d, vec3 centre, float r) {
	vec3 oc = o - centre;
	float b = dot(oc, d);
	float c = dot(oc, oc) - r * r;
	float disc = b * b - c;
	if (disc < 0.0) return vec2(1.0, 0.0);
	float q = sqrt(disc);
	return vec2(max(-b - q, 0.0), -b + q);
}

float discT(vec2 span, float u) {
	float a = max(span.x, uSpacing);
	float d = span.y - span.x;
	return span.x + a * (pow(1.0 + d / a, u) - 1.0);
}

float noise(vec2 p) {
	return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715))));
}

vec3 light;
vec3 trans;

// The local volume's share of the dust over the maps', by place.
float volumeShare(vec3 p) {
	float side = clamp((V_HALF - length(p.xy)) / V_EDGE, 0.0, 1.0);
	return uVolumeDust * side * step(abs(p.z), V_HALF);
}

// Mip level by the width a sample stands for, never by screen derivatives:
// neighbouring rays can take very different steps.
float lodFor(float width, float texel) {
	return max(log2(max(width, 1e-6) / texel), 0.0);
}

// The local volume's steps, packed where its dust is.
vec2 vChord;
vec2 vSlab;
int vm;
float vt;
float vNext;
float vA;
float vRatio;
float vGrowth;

float volumeNext() {
	vm++;
	if (vm <= VOLUME_STEPS) {
		float t = vSlab.x + vA * (vGrowth - 1.0);
		vGrowth *= vRatio;
		return t;
	}
	if (vm == VOLUME_STEPS + 1) return vSlab.y;
	if (vm == VOLUME_STEPS + 2) return vChord.y;
	return 1e30;
}

void volumeStart(vec3 o, vec3 d, vec2 span, float j) {
	vChord = uVolumeDust > 0.0 ? boxSpan(o, d, vec3(V_HALF)) : vec2(1.0, 0.0);
	vChord = vec2(max(vChord.x, span.x), min(vChord.y, span.y));
	vSlab = boxSpan(o, d, vec3(V_HALF, V_HALF, V_SLAB));
	vSlab = vec2(max(vSlab.x, vChord.x), min(vSlab.y, vChord.y));
	if (vSlab.y <= vSlab.x) vSlab = vec2(vChord.y);
	vA = max(vSlab.x, V_SPACING);
	vRatio = pow(1.0 + (vSlab.y - vSlab.x) / vA, 1.0 / float(VOLUME_STEPS));
	vGrowth = pow(vRatio, j);
	vm = 0;
	vt = vChord.x;
	vNext = vChord.y > vChord.x ? vSlab.x : 1e30;
}

// The local volume's dust up to until. It holds no light: the disc's
// segments keep theirs, and take the maps' dust where the volume's share is short.
void volumeUntil(vec3 o, vec3 d, float until) {
	float a0 = 0.0;
	for (int q = 0; q < VOLUME_STEPS + 3; q++) {
		if (vNext > until) break;
		float ds = vNext - vt;
		float t = 0.5 * (vt + vNext);
		vec3 p = o + d * t;
		vec3 uvw = vec3(p.xy / (2.0 * V_HALF) + 0.5, asinh(p.z / V_ZS) / (2.0 * V_ZSPAN) + 0.5);
		float code = textureLod(uVolume, uvw, lodFor(t * uPixelAngle, V_TEXEL)).r;
		a0 += (exp(code * V_LOG) - 1.0) * volumeShare(p) * ds;
		vt = vNext;
		vNext = volumeNext();
	}
	if (a0 > 0.0) trans *= exp(-K_RGB * (TAU_PER_MAG * uDustGain * V_FLOOR * a0));
}

void segment(vec3 o, vec3 d, float t0, float t1) {
	float ds = t1 - t0;
	if (ds <= 0.0) return;
	vec3 p0 = o + d * t0;
	vec3 p1 = o + d * t1;
	// The maps are read where the segment crosses the plane, or at its end
	// nearest it: the thin layers' light and dust are there, and a read at
	// the middle of a slanted segment would smear them along the ray.
	vec3 pmid = 0.5 * (p0 + p1);
	float dzSeg = p1.z - p0.z;
	float toPlane = abs(dzSeg) > 1e-3 ? clamp(-(p0.z + Z0) / dzSeg, 0.0, 1.0) : 0.5;
	vec3 pm = mix(p0, p1, toPlane);
	float X = pm.x - R0;
	float R = length(vec2(X, pm.y));
	vec2 uv = vec2(X, pm.y) / (2.0 * HALF) + 0.5;
	// A slanted ray crosses the old disc over this much of the map: the read
	// filters over it, or over the pixel if that is wider.
	float across = min(ds, 2.0 * H_THIN / max(abs(d.z), 1e-3)) * length(d.xy);
	float width = max(0.5 * (t0 + t1) * uPixelAngle, 0.25 * across);
	float lod = lodFor(width, MAP_TEXEL);
	vec4 a = textureLod(uA, uv, lod);
	vec4 b = textureLod(uB, uv, lod);
	float warp = (a.a * 2.0 - 1.0) * WARP;
	float z0 = p0.z + Z0 - warp;
	float z1 = p1.z + Z0 - warp;
	float Z0g = p0.z + Z0;
	float Z1g = p1.z + Z0;
	vec3 thinCol = textureLod(uThinLut, vec2((R / HALF * (LUT_SIZE - 1.0) + 0.5) / LUT_SIZE, 0.5), 0.0).rgb;
	float sigmaY = YOUNG_SIGMA + flare(R);
	// Detail past the model's own, mean about 1: clumps of young light and
	// filaments of dust, fixed in the Galaxy's frame. On log-spiral axes of
	// the arms' 12° pitch, so it stretches along them as dust and young stars do.
	float clumps = 1.0;
	float lanes = 1.0;
	if (uDetail > 0.0) {
		float rr = max(R, 300.0);
		float lnR = log(rr);
		float psi = atan(pm.y, -X) / 6.2831853 - lnR * 0.7488;
		vec2 spiral = vec2(psi * 6.0, lnR * 4.0);
		// A tile is R / 4 across the arms and 2πR / 6 along them: the finer
		// axis sets the lod, or the noise aliases across the arms.
		float lod1 = lodFor(width, 0.25 * rr / 256.0);
		vec4 n1 = textureLod(uNoise, spiral, lod1);
		vec4 n2 = textureLod(uNoise, spiral * 4.0 + 0.37, lodFor(width, 0.25 * rr / 1024.0));
		// Filtered out, the noise tends to its mean, where the exp's mean is
		// under 1: the detail fades as it goes, so the light keeps its mean.
		float k = uDetail * (1.0 - smoothstep(3.0, 6.0, lod1));
		clumps = exp(k * (2.2 * (n1.r + 0.6 * n2.r) - 1.76 - 0.5 * k));
		lanes = exp(k * (2.4 * (n1.g + 0.7 * n2.g) - 2.04 - 0.5 * k));
	}
	float young = gaussAcross(z0, z1, ds, sigmaY);
	vec3 col = uOldGain * (thinCol * decode(a.r, R_THIN) * expAcross(z0, z1, ds, H_THIN)
		+ C_THICK * decode(a.b, R_THICK) * expAcross(z0, z1, ds, H_THICK))
		+ C_YOUNG * (uYoungGain * clumps * decode(a.g, R_YOUNG) * young)
		+ C_LINES * (uHiiGain * decode(b.b, R_HII) * young);
	float centre = 0.0;
	if (R < BULGE_R) {
		float plan = barPlanform(X, pm.y, R);
		centre = bulgeAt(pmid) * ds
			+ plan * (F_BAR * expAcross(Z0g, Z1g, ds, H_BAR) + F_SUPER * expAcross(Z0g, Z1g, ds, H_SUPER))
			+ F_NSD * exp(-R / NSD_S.x) * 2.0 * expAcross(Z0g, Z1g, ds, NSD_S.y);
	}
	col += C_CENTRE * (uCentreGain * centre);
	// The nest's dust: level 1 near the Sun, finer than the whole map.
	vec2 sun = pm.xy;
	float localW = clamp((LOCAL_HALF - max(abs(sun.x), abs(sun.y))) / 300.0, 0.0, 1.0);
	float nest = 0.0;
	if (uModelDust < 1.0) {
		float column = decode(b.r, R_DUST);
		float mean = (b.g * 2.0 - 1.0) * DUST_HEIGHT;
		float spread = decode(b.a, R_SPREAD);
		if (localW > 0.0) {
			vec4 l = textureLod(uLocal, sun / (2.0 * LOCAL_HALF) + 0.5, lodFor(width, LOCAL_TEXEL));
			column = mix(column, decode(l.r, L_DUST), localW);
			mean = mix(mean, (l.g * 2.0 - 1.0) * LOCAL_HEIGHT, localW);
			spread = mix(spread, decode(l.b, L_SPREAD), localW);
		}
		nest = column * gaussAcross(p0.z - mean, p1.z - mean, ds, spread);
	}
	vec4 cm = textureLod(uC, uv, lod);
	float model = 0.0;
	if (uModelDust > 0.0) {
		model = uDustK * (decode(cm.r, R_DDISC) * sech2Across(z0, z1, ds, DUST_H + flare(R))
			+ decode(cm.g, R_DARMS) * 2.5066283 * (DUST_ARM_SIGMA + flare(R))
				* gaussAcross(z0, z1, ds, DUST_ARM_SIGMA + flare(R)));
	}
	float dust = mix(nest, model, uModelDust) * mix(1.0, lanes, uModelDust)
		* (1.0 - volumeShare(pm));
	// Starlight this dust scatters, by its A0 before the look's lift.
	col += SCATTER_K * scatterTint(R, length(pm)) * (decode(cm.b, R_SCATTER) * dust);
	vec3 tau = K_RGB * (TAU_PER_MAG * uDustGain * dust);
	vec3 through = exp(-tau);
	vec3 mixed = mix(vec3(1.0) - 0.5 * tau, (vec3(1.0) - through) / max(tau, vec3(1e-6)), step(vec3(1e-3), tau));
	light += trans * col * mixed;
	trans *= through;
}

// The LMC, integrated across each step in height as the disc is, so its thin
// disc holds with few steps.
vec3 lmcLight(vec3 o, vec3 d, float j) {
	vec2 span = sphereSpan(o, d, LMC_C, LMC_REACH);
	if (span.y <= span.x) return vec3(0.0);
	float sum = 0.0;
	float t = span.x;
	for (int n = 0; n <= CLOUD_STEPS; n++) {
		float next = n < CLOUD_STEPS ? mix(span.x, span.y, (float(n) + j) / float(CLOUD_STEPS)) : span.y;
		float ds = next - t;
		vec3 p0 = o + d * t - LMC_C;
		vec3 p1 = o + d * next - LMC_C;
		vec3 pm = 0.5 * (p0 + p1);
		float rho = length(vec2(dot(pm, LMC_NODES), dot(pm, LMC_ACROSS)));
		float z0 = LMC_Z0.x + (LMC_Z0.y - LMC_Z0.x) * rho / LMC_Z0.z;
		sum += step(rho, LMC_REACH) * exp(-rho / LMC_SCALE) * sech2Across(dot(p0, LMC_NORMAL), dot(p1, LMC_NORMAL), ds, z0) / (2.0 * z0);
		t = next;
	}
	return LMC_LIGHT * sum;
}

// The SMC: only its core takes steps; the debris's Gaussian integrates in
// closed form.
vec3 smcLight(vec3 o, vec3 d, float j) {
	vec3 out3 = vec3(0.0);
	vec2 span = sphereSpan(o, d, SMC_CORE, 6.0 * SMC_A);
	if (span.y > span.x) {
		float sum = 0.0;
		float ds = (span.y - span.x) / float(CLOUD_STEPS);
		for (int n = 0; n < CLOUD_STEPS; n++) {
			vec3 p = o + d * (span.x + (float(n) + j) * ds);
			sum += exp(-length(p - SMC_CORE) / SMC_A) * ds;
		}
		out3 += SMC_CORE_LIGHT * sum;
	}
	vec3 q = o - SMC_C;
	float iu = 1.0 / (SMC_DEPTH * SMC_DEPTH) - 1.0 / (SMC_SIGMA * SMC_SIGMA);
	float is = 1.0 / (SMC_SIGMA * SMC_SIGMA);
	float du = dot(d, SMC_U);
	float qu = dot(q, SMC_U);
	float a = is + iu * du * du;
	float b = is * dot(q, d) + iu * qu * du;
	float c = is * dot(q, q) + iu * qu * qu;
	float e = -0.5 * (c - b * b / a);
	if (e > -40.0) {
		float k = b / sqrt(2.0 * a);
		out3 += SMC_DEBRIS_LIGHT * sqrt(1.5707963 / a) * exp(e) * (1.0 - erfApprox(k));
	}
	return out3;
}

void main() {
	vec3 d = normalize(vRay);
	vec3 o = uCam;
	light = vec3(0.0);
	trans = vec3(1.0);
	vec2 span = discSpan(o, d);
	span.x = max(span.x, uNear);
	if (span.y > span.x) {
		vec2 bs = sphereSpan(o, d, vec3(R0, 0.0, -Z0), BULGE_R);
		bs = vec2(max(bs.x, span.x), min(bs.y, span.y));
		bool bulge = bs.y > bs.x;
		float j = noise(gl_FragCoord.xy);
		volumeStart(o, d, span, j);
		int i = 0;
		int k = bulge ? 0 : BULGE_STEPS;
		float tNext = discT(span, j / float(DISC_STEPS));
		float bNext = bulge ? mix(bs.x, bs.y, j / float(BULGE_STEPS)) : 1e30;
		float t = span.x;
		for (int n = 0; n < DISC_STEPS + BULGE_STEPS + 1; n++) {
			float next;
			if (tNext <= bNext) {
				next = tNext;
				i++;
				tNext = i < DISC_STEPS ? discT(span, (float(i) + j) / float(DISC_STEPS)) : (i == DISC_STEPS ? span.y : 1e30);
			} else {
				next = bNext;
				k++;
				bNext = k < BULGE_STEPS ? mix(bs.x, bs.y, (float(k) + j) / float(BULGE_STEPS)) : 1e30;
			}
			if (next >= 1e29) break;
			// The volume's dust to the segment's middle dims its light.
			volumeUntil(o, d, 0.5 * (t + next));
			segment(o, d, t, next);
			t = next;
			if (max(trans.r, max(trans.g, trans.b)) < 1e-3) break;
		}
	}
	float cloudShare = 0.0;
	if (uClouds > 0.0) {
		float jc = noise(gl_FragCoord.yx);
		vec3 clouds = uClouds * ${cloudsLight};
		light += clouds;
		cloudShare = dot(clouds, vec3(1.0)) / max(dot(light, vec3(1.0)), 1e-30);
	}
	vec3 sb = min(light * AT_TEN_PC, vec3(6e4));
#ifdef BYTE_TARGET
	// A target of bytes holds the light's log, about 6% a code.
	sb = log2(1.0 + sb / BYTE_FLOOR) / BYTE_SPAN;
#endif
	// Alpha: the Clouds' share of the light, which the point's law leaves out.
	gl_FragColor = vec4(sb, cloudShare);
}
`;
}
