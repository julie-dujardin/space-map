import {
	BufferAttribute,
	BufferGeometry,
	ClampToEdgeWrapping,
	Data3DTexture,
	DataTexture,
	DataUtils,
	GLSL3,
	HalfFloatType,
	LinearFilter,
	Mesh,
	OrthographicCamera,
	RGBAFormat,
	RedFormat,
	RepeatWrapping,
	Scene,
	ShaderMaterial,
	UnsignedByteType,
	WebGL3DRenderTarget,
	type WebGLRenderer
} from 'three';

/**
 * The tiling 3D noise that erodes the volumetric clouds, made once on the GPU.
 *
 * - Base, 128³ RGBA: R is Perlin-Worley (Perlin noise cut by the Worley
 *   noise), G, B and A are Worley noise at 4, 8 and 16 cells a side. A
 *   sample takes R cut by the sum of the others (Schneider 2015).
 * - Detail, 32³ RGBA: R, G and B are Worley noise at 2, 4 and 8 cells a side.
 *
 * The hash is integer arithmetic, so every GPU makes the same volume. The
 * volumes have no mipmaps: the march fades each octave out where its
 * samples stand for too wide a place to resolve it.
 *
 * The march keeps a texel's mean opacity with two figures of these volumes:
 * the normal scores of the base's cloud value ({@link cloudValue}), so that a
 * sum of octaves can be made uniform, and the mean of the detail. They are
 * constants here, from a CPU copy of the generator (`noise-table.mjs` in the
 * `cloud-close` handoff). A change to the generator needs them made again.
 */

export const BASE_NOISE_SIZE = 128;
export const DETAIL_NOISE_SIZE = 32;
/** Normal scores of the base's cloud value, filtered as the march reads it, at
 *  `SCORE_SIZE` values evenly spaced from `SCORE_LO` over `SCORE_SPAN`. */
const SCORES = [
	-3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.5, -3.4945,
	-3.4945, -3.4677, -3.4677, -3.4677, -3.4431, -3.4431, -3.3995, -3.3995, -3.3995, -3.38, -3.38,
	-3.38, -3.38, -3.38, -3.38, -3.38, -3.38, -3.3616, -3.3616, -3.3443, -3.3279, -3.3279, -3.3279,
	-3.3124, -3.2836, -3.2836, -3.2836, -3.2573, -3.2573, -3.2449, -3.2449, -3.2216, -3.1999, -3.1895,
	-3.1514, -3.0865, -3.0326, -3.0264, -3.0144, -3.0144, -2.9862, -2.9652, -2.9454, -2.9268, -2.8964,
	-2.8571, -2.8286, -2.7991, -2.7777, -2.7575, -2.7383, -2.7151, -2.6863, -2.6595, -2.6406, -2.6305,
	-2.6168, -2.5837, -2.5664, -2.5403, -2.5203, -2.5041, -2.4928, -2.4618, -2.4391, -2.4187, -2.4027,
	-2.3862, -2.3672, -2.353, -2.3325, -2.3112, -2.2865, -2.2705, -2.241, -2.2177, -2.1852, -2.1652,
	-2.146, -2.1228, -2.0984, -2.0784, -2.0545, -2.0269, -1.9989, -1.9719, -1.9492, -1.9291, -1.9085,
	-1.8876, -1.8658, -1.8451, -1.8206, -1.7971, -1.7727, -1.7465, -1.7209, -1.6992, -1.6763, -1.6479,
	-1.6214, -1.5914, -1.5602, -1.529, -1.5021, -1.4766, -1.4466, -1.4184, -1.3876, -1.3608, -1.3332,
	-1.3062, -1.2778, -1.2471, -1.2149, -1.1816, -1.1522, -1.1226, -1.094, -1.07, -1.0416, -1.0114,
	-0.9791, -0.9526, -0.9225, -0.8954, -0.8641, -0.8341, -0.8039, -0.7711, -0.7434, -0.7169, -0.6871,
	-0.6561, -0.6262, -0.5956, -0.5686, -0.539, -0.5103, -0.4793, -0.4486, -0.4193, -0.3925, -0.364,
	-0.3367, -0.3074, -0.2758, -0.2446, -0.216, -0.1827, -0.1496, -0.1177, -0.0865, -0.0503, -0.0138,
	0.0211, 0.0564, 0.0914, 0.1257, 0.1622, 0.1954, 0.2288, 0.2638, 0.2982, 0.3318, 0.3661, 0.4005,
	0.433, 0.4682, 0.5036, 0.538, 0.5766, 0.615, 0.652, 0.6869, 0.7221, 0.7619, 0.7968, 0.8351,
	0.8708, 0.9107, 0.95, 0.9881, 1.027, 1.0627, 1.1011, 1.1372, 1.1734, 1.2126, 1.2535, 1.2881,
	1.3235, 1.3697, 1.4135, 1.4507, 1.4936, 1.541, 1.5861, 1.628, 1.6725, 1.7116, 1.7491, 1.7961,
	1.8389, 1.8839, 1.9274, 1.9632, 2.0082, 2.0504, 2.0916, 2.1342, 2.1832, 2.2273, 2.2632, 2.2995,
	2.3421, 2.3682, 2.3982, 2.4379, 2.4683, 2.5188, 2.575, 2.6366, 2.6863, 2.741, 2.8119, 2.8762,
	2.9503, 3.0086, 3.0452, 3.0793, 3.1173, 3.1605, 3.233, 3.2836, 3.3279, 3.3995, 3.4431, 3.4677,
	3.5, 3.5
];
export const SCORE_SIZE = SCORES.length;
const SCORE_LO = 0.5655644739183461;
const SCORE_SPAN = 0.33027485766348563;
/** Mean of the detail's value. */
const DETAIL_MEAN = 0.48129772111481633;

/** The base's cloud value of a texel: Perlin-Worley cut by the Worley octaves. */
export function cloudValue(r: number, g: number, b: number, a: number): number {
	const low = 0.625 * g + 0.25 * b + 0.125 * a - 1;
	return (r - low) / (1 - low);
}

/** The detail's value of a texel. */
export function detailValue(r: number, g: number, b: number): number {
	return 0.625 * r + 0.25 * g + 0.125 * b;
}

/** GLSL of {@link cloudValue} and {@link detailValue}, on texels. */
export const NOISE_VALUE_GLSL = /* glsl */ `
float cloudValue( vec4 n ) {
	float low = 0.625 * n.g + 0.25 * n.b + 0.125 * n.a - 1.0;
	return ( n.r - low ) / ( 1.0 - low );
}

float detailValue( vec4 n ) {
	return 0.625 * n.r + 0.25 * n.g + 0.125 * n.b;
}
`;

const VERTEX = /* glsl */ `
void main() {
	gl_Position = vec4( position.xy, 0.0, 1.0 );
}
`;

const FRAGMENT = /* glsl */ `
uniform float uSize;
uniform float uLayer;
uniform int uKind;
layout( location = 0 ) out highp vec4 outNoise;

uvec3 pcg3d( uvec3 v ) {
	v = v * 1664525u + 1013904223u;
	v.x += v.y * v.z;
	v.y += v.z * v.x;
	v.z += v.x * v.y;
	v ^= v >> 16u;
	v.x += v.y * v.z;
	v.y += v.z * v.x;
	v.z += v.x * v.y;
	return v;
}

vec3 hash3( ivec3 cell, int seed ) {
	uvec3 h = pcg3d( uvec3( cell + ivec3( 0, 0, seed * 1031 ) ) );
	return vec3( h & 0xffffffu ) / 16777216.0;
}

// c is never under -1. GLSL leaves % of a negative number undefined.
ivec3 wrapCell( ivec3 c, int period ) {
	return ( c + period ) % period;
}

// 1 at a feature point, falling to 0 one cell away; tiles with period cells.
float worley( vec3 p, int period, int seed ) {
	ivec3 base = ivec3( floor( p ) );
	vec3 f = fract( p );
	float best = 1.0;
	for ( int z = -1; z <= 1; z ++ )
	for ( int y = -1; y <= 1; y ++ )
	for ( int x = -1; x <= 1; x ++ ) {
		ivec3 o = ivec3( x, y, z );
		vec3 feature = vec3( o ) + hash3( wrapCell( base + o, period ), seed );
		best = min( best, dot( feature - f, feature - f ) );
	}
	return 1.0 - clamp( sqrt( best ), 0.0, 1.0 );
}

float worleyFbm( vec3 uvw, int cells, int seed ) {
	return worley( uvw * float( cells ), cells, seed ) * 0.625 +
		worley( uvw * float( 2 * cells ), 2 * cells, seed + 1 ) * 0.25 +
		worley( uvw * float( 4 * cells ), 4 * cells, seed + 2 ) * 0.125;
}

// Gradient noise in about [-1, 1]; tiles with period cells.
float perlin( vec3 p, int period ) {
	ivec3 i0 = ivec3( floor( p ) );
	vec3 f = fract( p );
	vec3 u = f * f * f * ( f * ( f * 6.0 - 15.0 ) + 10.0 );
	float corners[ 8 ];
	for ( int k = 0; k < 8; k ++ ) {
		ivec3 o = ivec3( k & 1, ( k >> 1 ) & 1, ( k >> 2 ) & 1 );
		vec3 g = normalize( hash3( wrapCell( i0 + o, period ), 7 ) * 2.0 - 1.0 + 1e-4 );
		corners[ k ] = dot( g, f - vec3( o ) );
	}
	return mix(
		mix( mix( corners[ 0 ], corners[ 1 ], u.x ), mix( corners[ 2 ], corners[ 3 ], u.x ), u.y ),
		mix( mix( corners[ 4 ], corners[ 5 ], u.x ), mix( corners[ 6 ], corners[ 7 ], u.x ), u.y ),
		u.z
	);
}

float perlinFbm( vec3 uvw, int cells ) {
	float sum = 0.0;
	float amp = 1.0;
	float norm = 0.0;
	for ( int i = 0; i < 4; i ++ ) {
		int c = cells << i;
		sum += amp * perlin( uvw * float( c ), c );
		norm += amp;
		amp *= 0.5;
	}
	return sum / norm;
}

float remap( float v, float lo, float hi, float a, float b ) {
	return a + ( v - lo ) / ( hi - lo ) * ( b - a );
}

void main() {
	vec3 uvw = vec3( gl_FragCoord.xy, uLayer + 0.5 ) / uSize;
	if ( uKind == 0 ) {
		float p = clamp( perlinFbm( uvw, 4 ) * 0.5 + 0.5, 0.0, 1.0 );
		float w4 = worleyFbm( uvw, 4, 1 );
		float perlinWorley = clamp( remap( p, w4 - 1.0, 1.0, 0.0, 1.0 ), 0.0, 1.0 );
		outNoise = vec4( perlinWorley, w4, worleyFbm( uvw, 8, 11 ), worleyFbm( uvw, 16, 21 ) );
	} else {
		outNoise = vec4( worleyFbm( uvw, 2, 31 ), worleyFbm( uvw, 4, 41 ), worleyFbm( uvw, 8, 51 ), 1.0 );
	}
}
`;

export interface CloudNoise {
	base: Data3DTexture;
	detail: Data3DTexture;
	/** Normal scores of the base's cloud value: R, linear, over `scoreRange`. */
	scores: DataTexture;
	/** The least cloud value and the span of the table. */
	scoreRange: [number, number];
	/** Mean of the detail's value. */
	detailMean: number;
	dispose(): void;
}

/** The normal-score table and its range, for a test. */
export const NOISE_TABLE = {
	scores: SCORES,
	lo: SCORE_LO,
	span: SCORE_SPAN,
	detailMean: DETAIL_MEAN
};

function scoreTexture(scores: readonly number[]): DataTexture {
	const half = new Uint16Array(scores.length);
	for (let i = 0; i < scores.length; i++) half[i] = DataUtils.toHalfFloat(scores[i]);
	const texture = new DataTexture(half, scores.length, 1, RedFormat, HalfFloatType);
	texture.minFilter = texture.magFilter = LinearFilter;
	texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
	texture.needsUpdate = true;
	return texture;
}

function makeTarget(size: number): WebGL3DRenderTarget {
	const target = new WebGL3DRenderTarget(size, size, size, {
		format: RGBAFormat,
		type: UnsignedByteType,
		depthBuffer: false,
		generateMipmaps: false
	});
	const texture = target.texture;
	texture.wrapS = texture.wrapT = texture.wrapR = RepeatWrapping;
	texture.minFilter = texture.magFilter = LinearFilter;
	return target;
}

/** Make both volumes. Leaves the renderer's target as it found it. */
export function makeCloudNoise(renderer: WebGLRenderer): CloudNoise {
	const geometry = new BufferGeometry();
	geometry.setAttribute(
		'position',
		new BufferAttribute(new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0]), 3)
	);
	const material = new ShaderMaterial({
		glslVersion: GLSL3,
		vertexShader: VERTEX,
		fragmentShader: FRAGMENT,
		uniforms: { uSize: { value: 0 }, uLayer: { value: 0 }, uKind: { value: 0 } },
		depthTest: false,
		depthWrite: false
	});
	const quad = new Mesh(geometry, material);
	quad.frustumCulled = false;
	const scene = new Scene();
	scene.add(quad);
	const camera = new OrthographicCamera();

	const prevTarget = renderer.getRenderTarget();
	const prevFace = renderer.getActiveCubeFace();
	const prevLevel = renderer.getActiveMipmapLevel();
	const prevAutoClear = renderer.autoClear;
	renderer.autoClear = false;
	const targets = [BASE_NOISE_SIZE, DETAIL_NOISE_SIZE].map((size, kind) => {
		const target = makeTarget(size);
		material.uniforms.uSize.value = size;
		material.uniforms.uKind.value = kind;
		for (let layer = 0; layer < size; layer++) {
			material.uniforms.uLayer.value = layer;
			renderer.setRenderTarget(target, layer);
			renderer.render(scene, camera);
		}
		return target;
	});
	const scores = scoreTexture(SCORES);
	renderer.setRenderTarget(prevTarget, prevFace, prevLevel);
	renderer.autoClear = prevAutoClear;
	geometry.dispose();
	material.dispose();

	const [base, detail] = targets;
	return {
		base: base.texture,
		detail: detail.texture,
		scores,
		scoreRange: [SCORE_LO, SCORE_SPAN],
		detailMean: DETAIL_MEAN,
		dispose() {
			base.dispose();
			detail.dispose();
			scores.dispose();
		}
	};
}
