import {
	DepthTexture,
	DoubleSide,
	GreaterEqualCompare,
	type Group,
	LessEqualCompare,
	LinearFilter,
	type Material,
	Matrix4,
	Mesh,
	MeshBasicMaterial,
	type MeshStandardMaterial,
	OrthographicCamera,
	type PerspectiveCamera,
	RedFormat,
	Scene,
	UnsignedIntType,
	Vector2,
	Vector3,
	Vector4,
	WebGLRenderTarget,
	type WebGLRenderer
} from 'three';
import {
	CASCADES,
	type Cascade,
	depthRange,
	lightTurn,
	planCascades
} from '#lib/scene/lod/shadow-cascades.ts';
import { isReversedDepth } from '#lib/scene/setup/depth-mode.ts';
import { chainShaderHook } from '#lib/scene/shaders/program-cache-key.ts';

/**
 * The shadows that the buildings of a launch site cast, on the ground of Earth
 * and on what stands there. They take the direct light alone.
 *
 * The depth maps are in the frame of the site, in metres: a position of the
 * scene's own frame is good to half a metre at the ground of Earth. For the
 * same reason a fragment finds its place from its view position.
 *
 * The four maps are the quarters of one texture: the ground's shader has few
 * samplers left. With the windows of its night lights and the map of the cloud
 * volume it has 16, all that many devices take: a material with the define
 * `SAMPLERS_SHORT` takes no shadow while it has the volume's.
 */

/** Radians that the Sun moves by before the maps are drawn again: at the tip of
 *  a shadow a kilometre long, 30 cm. */
const SUN_STEP = 3e-4;
/** Sine of the Sun's height at which the shadows are gone, and are whole. */
const GONE = 0.004;
const WHOLE = 0.02;

const PARS = /* glsl */ `
#if ! defined( SAMPLERS_SHORT ) || ! defined( CLOUD_SHADOW_VOLUME )
#define SITE_SHADOW
uniform highp sampler2DShadow uSiteShadowMap;
uniform highp mat4 uSiteShadowFrom;
// Middle, side and texel of each map, in metres.
uniform highp vec4 uSiteShadowSquares[ ${CASCADES} ];
// From the z of the light to the depth in the maps.
uniform highp vec2 uSiteShadowDepth;
uniform float uSiteShadowSize;
uniform float uSiteShadowShare;
// Up, over the axes of the light.
uniform vec3 uSiteShadowUp;
// What of the direct light on level ground stands for the sky's.
uniform vec3 uSiteShadowSky;

float siteShadowTap( vec2 corner, vec2 at, vec3 place, vec2 middle, vec2 slope, float texel ) {
	float z = place.z + dot( slope, ( at - middle ) * texel );
	float depth = clamp( z * uSiteShadowDepth.x + uSiteShadowDepth.y, 0.0, 1.0 );
	return textureLod( uSiteShadowMap, vec3( ( corner + at ) / ( 2.0 * uSiteShadowSize ), depth ), 0.0 );
}

// The light at a place of map i, over a tent three texels wide. slope is the
// rise of the lit surface to the Sun, over the plane of the map.
float siteShadowIn( int i, vec3 place, vec2 slope ) {
	vec4 square = uSiteShadowSquares[ i ];
	vec2 middle = ( ( place.xy - square.xy ) / square.z + 0.5 ) * uSiteShadowSize;
	vec2 corner = vec2( float( i % 2 ), float( i / 2 ) ) * uSiteShadowSize;
	vec2 base = floor( middle + 0.5 );
	vec2 part = middle + 0.5 - base;
	vec2 w0 = 3.0 - 2.0 * part;
	vec2 w1 = 1.0 + 2.0 * part;
	vec2 a = base - 1.5 + ( 2.0 - part ) / w0;
	vec2 b = base + 0.5 + part / w1;
	return (
		w0.x * w0.y * siteShadowTap( corner, a, place, middle, slope, square.w ) +
		w1.x * w0.y * siteShadowTap( corner, vec2( b.x, a.y ), place, middle, slope, square.w ) +
		w0.x * w1.y * siteShadowTap( corner, vec2( a.x, b.y ), place, middle, slope, square.w ) +
		w1.x * w1.y * siteShadowTap( corner, b, place, middle, slope, square.w )
	) / 16.0;
}

// Parts of the diffuse (rgb) and the specular (a) direct light that the
// buildings let through to the fragment.
vec4 siteShadowLight() {
	if ( uSiteShadowShare <= 0.0 ) return vec4( 1.0 );
	vec3 place = ( uSiteShadowFrom * vec4( - vViewPosition, 1.0 ) ).xyz;
	// Of the surface itself: the normal of the light is that of its relief.
	vec3 way = cross( mat3( uSiteShadowFrom ) * dFdx( vViewPosition ), mat3( uSiteShadowFrom ) * dFdy( vViewPosition ) );
	way /= max( length( way ), 1e-20 );
	if ( way.z < 0.0 ) way = - way;
	vec2 slope = - way.xy / max( way.z, 0.1 );
	float lost = 0.0;
	float left = 1.0;
	for ( int i = 0; i < ${CASCADES}; i ++ ) {
		vec4 square = uSiteShadowSquares[ i ];
		vec2 off = abs( place.xy - square.xy ) * 2.0 / square.z;
		float edge = max( off.x, off.y );
		if ( edge < 1.0 ) {
			float part = left * min( ( 1.0 - edge ) * 10.0, 1.0 );
			// Off the surface, by more where the light grazes it.
			vec3 from = place + way * square.w * 1.5 * length( way.xy );
			from.z += 0.5 * square.w;
			lost += part * ( 1.0 - siteShadowIn( i, from, slope ) );
			left -= part;
			if ( left <= 0.001 ) break;
		}
	}
	return 1.0 - uSiteShadowShare * lost * vec4( 1.0 - uSiteShadowSky * max( dot( way, uSiteShadowUp ), 0.0 ), 1.0 );
}
#endif
`;

/** What the shadows of a frame are drawn from. */
export interface SiteShadowView {
	/** Edge of each map in pixels. */
	size: number;
	/** From the site's metres to the world. */
	site: Matrix4;
	/** The Sun and the camera's place in the frame of the site, in metres. */
	sun: Vector3;
	eye: Vector3;
	/** Part of the direct light on level ground that stands for the sky's, and
	 *  so stays in a shadow. */
	sky: Vector3;
	camera: PerspectiveCamera;
	/** Metres from the camera to the nearest thing. */
	nearest: number;
	/** The tiles that draw: {@link shadowCasters} of each, and its box. */
	tiles: { casters: Mesh[]; box: number[] }[];
	/** What takes the shadows. */
	materials: MeshStandardMaterial[];
}

/** Bound while there are no maps: a shadow sampler without a depth texture makes
 *  the draw fail, and three's own stand-in is never uploaded. */
const blank = new DepthTexture(1, 1);
blank.compareFunction = LessEqualCompare;
blank.minFilter = blank.magFilter = LinearFilter;
blank.needsUpdate = true;

const solid = new MeshBasicMaterial({ colorWrite: false, side: DoubleSide });

/** Twins of the meshes of a loaded tile that cast, for the maps alone. `tile`
 *  must not be in the site yet. */
export function shadowCasters(tile: Group): Mesh[] {
	const out: Mesh[] = [];
	tile.updateMatrixWorld(true);
	tile.traverse((node) => {
		if (!(node instanceof Mesh) || !node.castShadow) return;
		const { map, alphaTest } = node.material as MeshStandardMaterial;
		const material = alphaTest
			? new MeshBasicMaterial({ map, alphaTest, colorWrite: false, side: DoubleSide })
			: solid;
		const twin = new Mesh(node.geometry, material);
		twin.matrixAutoUpdate = false;
		twin.matrix.copy(node.matrixWorld);
		out.push(twin);
	});
	return out;
}

/** Free what {@link shadowCasters} made; the shapes are the tile's. */
export function freeCasters(casters: Mesh[]): void {
	for (const { material } of casters) if (material !== solid) (material as Material).dispose();
}

export class SiteShadow {
	#target: WebGLRenderTarget | null = null;
	readonly #scene = new Scene();
	readonly #light = new OrthographicCamera();
	readonly #hooked = new WeakSet<Material>();
	/** What the maps hold. */
	#casters: Mesh[] = [];
	#drawn: (Cascade | null)[] = [];
	readonly #sun = new Vector3();
	/** The z of the light that its rays start at. */
	#high = 0;
	readonly #turn = new Matrix4();
	readonly #eye = new Vector3();
	readonly #ahead = new Vector3();
	readonly #toLight = new Matrix4();
	readonly #uniforms = {
		uSiteShadowMap: { value: blank },
		uSiteShadowFrom: { value: new Matrix4() },
		uSiteShadowSquares: { value: Array.from({ length: CASCADES }, () => new Vector4(0, 0, 1, 1)) },
		uSiteShadowDepth: { value: new Vector2() },
		uSiteShadowSize: { value: 1 },
		uSiteShadowShare: { value: 0 },
		uSiteShadowUp: { value: new Vector3() },
		uSiteShadowSky: { value: new Vector3() }
	};

	/** Draw the maps that no longer fit `view`, and shade its materials. */
	update(renderer: WebGLRenderer, view: SiteShadowView): void {
		const { sun, camera, size } = view;
		for (const material of view.materials) this.#hook(material);
		const risen = Math.min(Math.max((sun.y - GONE) / (WHOLE - GONE), 0), 1);
		const casters = view.tiles.flatMap((tile) => tile.casters);
		const share = casters.length ? risen : 0;
		if (!share) {
			this.rest();
			return;
		}
		this.#uniforms.uSiteShadowShare.value = share;

		if (this.#target?.width !== size * 2) this.#resize(size);
		const same =
			casters.length === this.#casters.length &&
			casters.every((caster, i) => caster === this.#casters[i]);
		if (!same || this.#sun.distanceTo(sun) > SUN_STEP) {
			this.#sun.copy(sun);
			lightTurn(sun, this.#turn);
			this.#casters = casters;
			this.#drawn = [];
			this.#scene.clear();
			if (casters.length) this.#scene.add(...casters);
			this.#range(view.tiles.map((tile) => tile.box));
		}

		this.#toLight.copy(this.#turn).transpose();
		this.#uniforms.uSiteShadowUp.value.set(0, 1, 0).applyMatrix4(this.#toLight);
		this.#uniforms.uSiteShadowSky.value.copy(view.sky);
		this.#eye.copy(view.eye).applyMatrix4(this.#toLight);
		const from = this.#uniforms.uSiteShadowFrom.value
			.multiplyMatrices(camera.matrixWorldInverse, view.site)
			.invert()
			.premultiply(this.#toLight);
		this.#ahead.set(0, 0, -1).transformDirection(from);
		const high = Math.tan((camera.fov * Math.PI) / 360);
		const spread = high * Math.hypot(1, camera.aspect);
		this.#draw(renderer, planCascades(this.#eye, this.#ahead, spread, view.nearest), size);
	}

	/** Free the maps: no shadows until the next update. The shaders keep the hook. */
	rest(): void {
		this.#uniforms.uSiteShadowShare.value = 0;
		this.#uniforms.uSiteShadowMap.value = blank;
		this.#target?.depthTexture?.dispose();
		this.#target?.dispose();
		this.#target = null;
		this.#scene.clear();
		this.#casters = [];
		this.#drawn = [];
	}

	#hook(material: MeshStandardMaterial): void {
		if (this.#hooked.has(material)) return;
		this.#hooked.add(material);
		chainShaderHook(material, 'siteShadow', (shader) => {
			Object.assign(shader.uniforms, this.#uniforms);
			shader.fragmentShader = shader.fragmentShader
				.replace('#include <map_pars_fragment>', `#include <map_pars_fragment>\n${PARS}`)
				.replace(
					'#include <lights_fragment_end>',
					`#include <lights_fragment_end>
					#ifdef SITE_SHADOW
					vec4 siteLight = siteShadowLight();
					reflectedLight.directDiffuse *= siteLight.rgb;
					reflectedLight.directSpecular *= siteLight.a;
					#endif`
				);
		});
	}

	#resize(size: number): void {
		this.#target?.depthTexture?.dispose();
		this.#target?.dispose();
		const depthTexture = new DepthTexture(size * 2, size * 2, UnsignedIntType);
		depthTexture.compareFunction = isReversedDepth() ? GreaterEqualCompare : LessEqualCompare;
		depthTexture.minFilter = depthTexture.magFilter = LinearFilter;
		// three wants a picture beside the depth: the smallest there is.
		this.#target = new WebGLRenderTarget(size * 2, size * 2, { format: RedFormat, depthTexture });
		this.#target.scissorTest = true;
		this.#uniforms.uSiteShadowMap.value = depthTexture;
		this.#uniforms.uSiteShadowSize.value = size;
		this.#drawn = [];
	}

	/** Set the depths that the maps span: those of all casters, in view or not. */
	#range(boxes: number[][]): void {
		const { low, high } = depthRange(boxes, this.#sun);
		this.#high = high;
		this.#light.near = 0;
		this.#light.far = high - low;
		this.#light.quaternion.setFromRotationMatrix(this.#turn);
		const scale = (isReversedDepth() ? 1 : -1) / (high - low);
		this.#uniforms.uSiteShadowDepth.value.set(scale, -(isReversedDepth() ? low : high) * scale);
	}

	#draw(renderer: WebGLRenderer, cascades: Cascade[], size: number): void {
		const target = this.#target!;
		const light = this.#light;
		const { autoClear } = renderer;
		const before = renderer.getRenderTarget();
		renderer.autoClear = false;
		cascades.forEach((cascade, i) => {
			const { x, y, half } = cascade;
			const held = this.#drawn[i];
			if (held && held.x === x && held.y === y && held.half === half) return;
			this.#drawn[i] = cascade;
			this.#uniforms.uSiteShadowSquares.value[i].set(x, y, 2 * half, (2 * half) / size);
			light.left = light.bottom = -half;
			light.right = light.top = half;
			light.updateProjectionMatrix();
			light.position.set(x, y, this.#high).applyMatrix4(this.#turn);
			const corner = [(i % 2) * size, Math.floor(i / 2) * size] as const;
			target.viewport.set(...corner, size, size);
			target.scissor.set(...corner, size, size);
			renderer.setRenderTarget(target);
			renderer.clear(false, true, false);
			renderer.render(this.#scene, light);
		});
		renderer.setRenderTarget(before);
		renderer.autoClear = autoClear;
	}
}
