/**
 * The volumetric clouds' average over frames. A pass of their march takes a few
 * samples a ray, each somewhere else in its step, so it is grainy alone. Each
 * new pass blends into the average of the last ones, which is first moved to
 * where its cloud is for the camera now, by the cloud's distance. What the
 * average holds must be near what the new pass shows around the texel, or cloud
 * that is gone (behind a ridge, a new weather map) would trail.
 */
import {
	GLSL3,
	HalfFloatType,
	LinearFilter,
	Matrix3,
	type Mesh,
	NoBlending,
	OrthographicCamera,
	RGBAFormat,
	Scene,
	ShaderMaterial,
	type TextureDataType,
	Vector3,
	Vector4,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { FULLSCREEN_VERTEX, fullscreen } from './fullscreen';

/** Spreads of the new pass around a texel within which the average must be. */
const CLIP_SPREAD = 1.25;

const FRAGMENT = /* glsl */ `
precision highp float;
precision highp int;
layout( location = 0 ) out highp vec4 outColor;
layout( location = 1 ) out highp vec4 outDepth;
uniform sampler2D uNewColor;
uniform highp sampler2D uNewDepth;
uniform sampler2D uPastColor;
uniform highp sampler2D uPastDepth;
uniform float uMost;
uniform mat3 uRayAxes;
uniform mat3 uToBody;
uniform vec4 uLens;
uniform mat3 uPastView;
uniform vec4 uPastLens;
uniform vec3 uMove;

void main() {
	ivec2 cell = ivec2( gl_FragCoord.xy );
	ivec2 size = textureSize( uNewColor, 0 );
	vec4 color = texelFetch( uNewColor, cell, 0 );
	vec2 depth = texelFetch( uNewDepth, cell, 0 ).rb;
	outColor = color;
	outDepth = vec4( depth.x, 1.0, depth.y, 0.0 );
	if ( uMost <= 0.0 ) return;

	vec4 mean = vec4( 0.0 );
	vec4 square = vec4( 0.0 );
	vec2 depths = vec2( 0.0 );
	vec2 kms = vec2( 1e9, 0.0 );
	for ( int y = - 1; y <= 1; y ++ ) {
		for ( int x = - 1; x <= 1; x ++ ) {
			ivec2 at = clamp( cell + ivec2( x, y ), ivec2( 0 ), size - 1 );
			vec4 c = texelFetch( uNewColor, at, 0 );
			mean += c / 9.0;
			square += c * c / 9.0;
			vec2 z = texelFetch( uNewDepth, at, 0 ).rb;
			depths += z / 9.0;
			if ( z.y > 0.01 ) kms = vec2( min( kms.x, z.x / z.y ), max( kms.y, z.x / z.y ) );
		}
	}

	// The cloud's distance (km), from the average where the new pass missed it.
	vec2 uv = gl_FragCoord.xy / vec2( size );
	if ( depths.y < 0.01 ) depths = texture( uPastDepth, uv ).rb;
	if ( depths.y < 0.002 ) return;
	float km = depths.x / depths.y;
	vec3 ray = normalize( uRayAxes * vec3( ( uv * 2.0 - 1.0 + uLens.zw ) * uLens.xy, - 1.0 ) );
	vec3 view = uPastView * ( uToBody * ray * km + uMove );
	if ( view.z >= 0.0 ) return;
	vec2 pastUv = 0.5 + 0.5 * ( view.xy / ( - view.z * uPastLens.xy ) - uPastLens.zw );
	if ( any( lessThan( pastUv, vec2( 0.0 ) ) ) || any( greaterThan( pastUv, vec2( 1.0 ) ) ) ) return;

	vec4 past = texture( uPastColor, pastUv );
	vec3 pastDepth = texture( uPastDepth, pastUv ).rgb;
	vec4 spread = ${CLIP_SPREAD.toFixed(2)} * sqrt( max( square - mean * mean, 0.0 ) );
	vec4 kept = clamp( past, mean - spread, mean + spread );
	// The distance follows the camera's move, within those around too: near and far
	// cloud can look the same, and a wrong distance puts cloud behind a ridge.
	float keptKm = pastDepth.b > 1e-4 ? pastDepth.r / pastDepth.b * km / max( length( view ), 1e-3 ) : km;
	if ( kms.x <= kms.y ) keptKm = clamp( keptKm, kms.x, kms.y );
	float count = min( pastDepth.g, uMost ) + 1.0;
	vec4 blend = mix( kept, color, 1.0 / count );
	float keptAlpha = clamp( pastDepth.b, mean.a - spread.a, mean.a + spread.a );
	vec2 blendDepth = mix( vec2( keptKm, 1.0 ) * keptAlpha, depth, 1.0 / count );
	// A NaN would stay in the average for good.
	float sum = dot( blend, vec4( 1.0 ) ) + blendDepth.x;
	if ( isnan( sum ) || isinf( sum ) ) return;
	outColor = blend;
	outDepth = vec4( blendDepth.x, count, blendDepth.y, 0.0 );
}
`;

/** A camera over the clouds: the march's uniforms of the same names. */
export interface CloudView {
	uRayAxes: { value: Matrix3 };
	uToBody: { value: Matrix3 };
	uLens: { value: Vector4 };
	uCamQ: { value: Vector3 };
}

/** A target of the clouds: colour, then (distance in km times the alpha, passes
 *  that the average holds, alpha). A distance is that product over this alpha: the
 *  colour's is a half float, whose rounding puts a low cloud 1500 km away under
 *  the sea. */
export function cloudTarget(
	width: number,
	height: number,
	depthType: TextureDataType
): WebGLRenderTarget {
	const target = new WebGLRenderTarget(width, height, {
		count: 2,
		format: RGBAFormat,
		type: HalfFloatType,
		depthBuffer: false,
		generateMipmaps: false,
		minFilter: LinearFilter,
		magFilter: LinearFilter
	});
	// Half floats round a distance of 2000 km by 0.5 km.
	target.textures[1].type = depthType;
	return target;
}

export class CloudHistory {
	private readonly renderer: WebGLRenderer;
	private readonly view: CloudView;
	private readonly depthType: TextureDataType;
	private readonly material: ShaderMaterial;
	private readonly mesh: Mesh;
	private readonly scene = new Scene();
	private readonly quadCamera = new OrthographicCamera();
	private now: WebGLRenderTarget | null = null;
	private past: WebGLRenderTarget | null = null;
	private valid = false;
	private readonly pastCamQ = new Vector3();

	constructor(renderer: WebGLRenderer, view: CloudView, depthType: TextureDataType) {
		this.renderer = renderer;
		this.view = view;
		this.depthType = depthType;
		this.material = new ShaderMaterial({
			glslVersion: GLSL3,
			vertexShader: FULLSCREEN_VERTEX,
			fragmentShader: FRAGMENT,
			uniforms: {
				uNewColor: { value: null },
				uNewDepth: { value: null },
				uPastColor: { value: null },
				uPastDepth: { value: null },
				uMost: { value: 0 },
				uRayAxes: view.uRayAxes,
				uToBody: view.uToBody,
				uLens: view.uLens,
				uPastView: { value: new Matrix3() },
				uPastLens: { value: new Vector4() },
				uMove: { value: new Vector3() }
			},
			blending: NoBlending,
			depthTest: false,
			depthWrite: false
		});
		this.mesh = fullscreen(this.material);
		this.scene.add(this.mesh);
	}

	/** The average with the pass `drawn` in it, which weighs at least 1 in `most + 1`. */
	add(drawn: WebGLRenderTarget, most: number): WebGLRenderTarget {
		const { width, height } = drawn;
		const past = this.now;
		let now = this.past;
		if (now?.width !== width || now.height !== height) {
			now?.dispose();
			now = cloudTarget(width, height, this.depthType);
		}
		const u = this.material.uniforms;
		[u.uNewColor.value, u.uNewDepth.value] = drawn.textures;
		[u.uPastColor.value, u.uPastDepth.value] = past?.textures ?? [null, null];
		u.uMost.value = this.valid ? most : 0;
		const camQ = this.view.uCamQ.value;
		(u.uMove.value as Vector3).subVectors(camQ, this.pastCamQ);

		const renderer = this.renderer;
		const prevTarget = renderer.getRenderTarget();
		const prevAutoClear = renderer.autoClear;
		renderer.autoClear = false;
		renderer.setRenderTarget(now);
		renderer.render(this.scene, this.quadCamera);
		renderer.setRenderTarget(prevTarget);
		renderer.autoClear = prevAutoClear;

		this.pastCamQ.copy(camQ);
		(u.uPastView.value as Matrix3)
			.multiplyMatrices(u.uToBody.value as Matrix3, u.uRayAxes.value as Matrix3)
			.invert();
		(u.uPastLens.value as Vector4).copy(u.uLens.value as Vector4);
		this.past = past;
		this.now = now;
		this.valid = true;
		return now;
	}

	/** Forget the average: the next pass starts another. */
	clear(): void {
		this.valid = false;
	}

	dispose(): void {
		this.now?.dispose();
		this.past?.dispose();
		this.material.dispose();
		this.mesh.geometry.dispose();
	}
}
