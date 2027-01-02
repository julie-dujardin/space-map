import {
	BufferAttribute,
	BufferGeometry,
	DataTexture,
	GLSL3,
	LinearFilter,
	LinearMipmapLinearFilter,
	Matrix3,
	Mesh,
	OrthographicCamera,
	RGBAFormat,
	Scene,
	ShaderMaterial,
	type Texture,
	UnsignedByteType,
	Vector3,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { CLOUD_TILES, CLOUD_TOP_PARS, cloudTierGrey } from './cloud-tiles';
import type { CloudModel } from './cloud-model';
import { CLOUD_SHAPE_GLSL, WEATHER_KM, glslFloat } from './cloud-volume-shape';
import type { CloudNode } from './clouds';
import { setDefine } from '#lib/scene/shaders/program-cache-key.ts';
import { bindChain, chainHeightsIn, createChain } from './tile-chain';

/**
 * The weather map of a volumetric cloud layer about the point under the
 * camera, as the march reads it. One texel holds the amount of cloud,
 * from the tier and from the tiles where they cover it, and the column there.
 *
 * The map is a gnomonic projection about its centre, in the body's own frame,
 * out to `tan` of the half-angle each way. It is made again when the camera
 * moves far enough, and when the tier or a tile changes.
 *
 * Texel: R the opacity of the cloud and A its brightness, as the flat shell
 * draws them. G the top and B the base of the column above the datum, over
 * `WEATHER_KM`. The column stands on the ground of the body's height map. Its
 * top is the export's, above sea level, where {@link cloudTopKm} allows, else
 * the placeholder's, over the ground.
 *
 * With the weather model (`CLOUD_MODEL`), the column is the model's
 * (`modelColumn`), and a second map, a quarter as wide, holds what the model
 * adds: in `layers` the lower layer's top and the upper layer's base over
 * `WEATHER_KM`, the lower layer's share of the optical depth and the share of
 * convective cloud; in `winds` the model's winds as it stores them.
 */

const VERTEX = /* glsl */ `
varying vec3 vCloudTileOff;
void main() {
	vCloudTileOff = vec3( 0.0 );
	gl_Position = vec4( position.xy, 0.0, 1.0 );
}
`;

const FRAGMENT = /* glsl */ `
#include <common>
${CLOUD_TOP_PARS}
${CLOUD_SHAPE_GLSL}
uniform sampler2D uTier;
uniform sampler2D uTierTop;
// Height of a top of 1. 0: no heights, the placeholder.
uniform float uTopKm;
uniform mat3 uAxes;
uniform float uTan;
uniform float uSize;
uniform float uSphere;
uniform vec3 uAnchorShift;
uniform sampler2D uGround;
uniform float uGroundScale;
uniform float uGroundBias;
#ifdef CLOUD_MODEL
uniform sampler2D uModelHeights;
uniform float uModelKm;
#endif

void main() {
	vec2 g = ( gl_FragCoord.xy / uSize * 2.0 - 1.0 ) * uTan;
	vec3 side = uAxes * vec3( g, 0.0 );
	float g2 = dot( g, g );
	float len = sqrt( 1.0 + g2 );
	vec3 centre = uAxes[ 2 ];
	vec3 dir = ( centre + side ) / len;
	// The place on the cloud sphere from the tiles' anchor, without the
	// difference of two radii.
	vec3 off = uSphere * ( side - centre * ( g2 / ( len + 1.0 ) ) ) / len + uAnchorShift;

	vec3 dx = dFdx( dir );
	vec3 dy = dFdy( dir );
	float flat2 = max( dir.x * dir.x + dir.z * dir.z, 1e-12 );
	vec2 uv = vec2( fract( atan( dir.z, - dir.x ) / ( 2.0 * PI ) ), 1.0 - acos( clamp( dir.y, - 1.0, 1.0 ) ) / PI );
	vec2 rate = vec2( 1.0 / ( 2.0 * PI * flat2 ), 1.0 / ( PI * sqrt( flat2 ) ) );
	vec2 gx = vec2( dir.z * dx.x - dir.x * dx.z, dx.y ) * rate;
	vec2 gy = vec2( dir.z * dy.x - dir.x * dy.z, dy.y ) * rate;
	float top;
	vec4 cloud = cloudTexel( off, cloudTier( textureGrad( uTier, uv, gx, gy ) ), textureGrad( uTierTop, uv, gx, gy ).g, top );
	float ground = uGroundBias + uGroundScale * textureGrad( uGround, uv, gx, gy ).r;
	vec2 column = ( uTopKm > 0.0 ? satelliteColumn( cloud.a, top * uTopKm, ground ) : groundedColumn( cloudColumn( cloud.a ), ground ) ) / ${glslFloat(WEATHER_KM)};
#ifdef CLOUD_MODEL
	vec4 model = textureGrad( uModelHeights, uv, gx, gy ) * uModelKm;
	column = modelColumn( model, top * uTopKm, ground, uModelKm / 255.0 ) / ${glslFloat(WEATHER_KM)};
#endif
	gl_FragColor = vec4( cloud.a, column.y, column.x, luminance( cloud.rgb ) );
}
`;

const AUX_FRAGMENT = /* glsl */ `
#include <common>
${CLOUD_SHAPE_GLSL}
layout( location = 0 ) out highp vec4 outLayers;
layout( location = 1 ) out highp vec4 outWinds;
uniform sampler2D uModelHeights;
uniform sampler2D uModelCovers;
uniform sampler2D uModelWinds;
uniform float uModelKm;
uniform mat3 uAxes;
uniform float uTan;
uniform float uSize;

void main() {
	vec2 g = ( gl_FragCoord.xy / uSize * 2.0 - 1.0 ) * uTan;
	vec3 dir = normalize( uAxes * vec3( g, 1.0 ) );
	vec2 uv = vec2( fract( atan( dir.z, - dir.x ) / ( 2.0 * PI ) ), 1.0 - acos( clamp( dir.y, - 1.0, 1.0 ) ) / PI );
	vec4 heights = texture( uModelHeights, uv ) * uModelKm;
	vec4 covers = texture( uModelCovers, uv );
	outLayers = vec4( heights.yz / ${glslFloat(WEATHER_KM)}, lowerShare( heights, covers.xyz ), covers.w );
	outWinds = texture( uModelWinds, uv );
}
`;

/** The aux map's edge over the weather map's. */
const AUX_SHARE = 4;

/**
 * Height of a top of 1 in the layer's height planes, while the shell draws
 * the bundle's own tier and every plane the map reads holds heights: the
 * tier's, and the tiles' where windows are drawn. 0 otherwise: the map then
 * takes the placeholder's columns.
 */
export function cloudTopKm(node: CloudNode): number {
	const chain = node.tileChain;
	const tilesReady = !chain || chain.uniforms.window.value[0].w < 0.5 || chainHeightsIn(chain);
	return cloudTierGrey(node) && node.heightKm && node.tops && tilesReady ? node.heightKm : 0;
}

/** The map's frame: columns east, north, and its centre, in the body's own frame. */
export interface WeatherFrame {
	axes: Matrix3;
	tan: number;
}

/** The body's height map: `km = biasKm + scaleKm * texel` over the datum. */
export interface WeatherGround {
	map: Texture | null;
	scaleKm: number;
	biasKm: number;
}

/** Turn of the centre, as a share of the half-width, that makes the map again. */
const RECENTRE_SHARE = 0.04;
/** Change of the half-width that makes the map again. */
const RESIZE_SHARE = 0.1;

export class CloudWeather {
	readonly target: WebGLRenderTarget;
	/** The model's map: `layers` then `winds`. Null without the model. */
	aux: WebGLRenderTarget | null = null;
	readonly frame: WeatherFrame = { axes: new Matrix3(), tan: 0 };
	/** Counts the maps made. */
	version = 0;
	private readonly material: ShaderMaterial;
	private readonly auxMaterial: ShaderMaterial;
	private readonly scene = new Scene();
	private readonly auxScene = new Scene();
	private readonly size: number;
	private readonly camera = new OrthographicCamera();
	private readonly chain = createChain(CLOUD_TILES).uniforms;
	private readonly idle = createChain(CLOUD_TILES).uniforms;
	private readonly centre = new Vector3();
	/** The ground of a body with no height map. */
	readonly flat = new DataTexture(new Uint8Array(4), 1, 1);
	/** What the map was made from; NaN before the first. */
	private readonly made: number[] = [];
	private readonly now: number[] = [];

	constructor(size: number) {
		this.size = size;
		this.flat.needsUpdate = true;
		// Mipmaps for the march's long steps.
		this.target = new WebGLRenderTarget(size, size, {
			format: RGBAFormat,
			type: UnsignedByteType,
			depthBuffer: false,
			generateMipmaps: true,
			minFilter: LinearMipmapLinearFilter,
			magFilter: LinearFilter
		});
		const u = this.chain;
		this.material = new ShaderMaterial({
			vertexShader: VERTEX,
			fragmentShader: FRAGMENT,
			uniforms: {
				uTier: { value: null },
				uTierTop: { value: null },
				uTopKm: { value: 0 },
				uCloudTierGrey: { value: 0 },
				uAxes: { value: this.frame.axes },
				uTan: { value: 0 },
				uSize: { value: size },
				uSphere: { value: 1 },
				uAnchorShift: { value: new Vector3() },
				uGround: { value: null },
				uGroundScale: { value: 0 },
				uGroundBias: { value: 0 },
				uModelHeights: { value: null },
				uModelKm: { value: 0 },
				uCloudTileMap: u.map,
				uCloudTileHeights: u.heights,
				uCloudTileMask: u.mask,
				uCloudTileGrid: u.grid,
				uCloudTileWindow: u.window,
				uCloudTileHome: u.home,
				uCloudTileAnchor: u.anchor,
				uCloudTileFilter: u.filter
			},
			depthTest: false,
			depthWrite: false
		});
		const geometry = new BufferGeometry();
		geometry.setAttribute(
			'position',
			new BufferAttribute(new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0]), 3)
		);
		const quad = new Mesh(geometry, this.material);
		quad.frustumCulled = false;
		this.scene.add(quad);
		this.auxMaterial = new ShaderMaterial({
			glslVersion: GLSL3,
			vertexShader: VERTEX,
			fragmentShader: AUX_FRAGMENT,
			uniforms: {
				uModelHeights: { value: null },
				uModelCovers: { value: null },
				uModelWinds: { value: null },
				uModelKm: { value: 0 },
				uAxes: { value: this.frame.axes },
				uTan: { value: 0 },
				uSize: { value: size / AUX_SHARE }
			},
			depthTest: false,
			depthWrite: false
		});
		const auxQuad = new Mesh(geometry, this.auxMaterial);
		auxQuad.frustumCulled = false;
		this.auxScene.add(auxQuad);
	}

	/**
	 * Make the map again if it no longer holds what the camera sees. `nadir` is
	 * the unit direction under the camera and `halfAngle` the half-width, in
	 * the body's own frame. `model`: the weather model's fields, which need the
	 * heights of the tops. True when it was made.
	 */
	update(
		renderer: WebGLRenderer,
		node: CloudNode,
		nadir: Vector3,
		halfAngle: number,
		tier: Texture,
		ground: WeatherGround,
		model: CloudModel | undefined
	): boolean {
		const tiles = node.tileChain?.uniforms ?? this.idle;
		const topKm = cloudTopKm(node);
		if (!topKm) model = undefined;
		const tan = Math.tan(halfAngle);
		if (!this.stale(nadir, tan, tier, ground, tiles, topKm, model)) return false;
		bindChain(this.chain, tiles);

		const centre = this.centre.copy(nadir).normalize();
		// East and north of the centre; any pair at the poles.
		const east = new Vector3(0, 1, 0).cross(centre);
		if (east.lengthSq() < 1e-12) east.set(1, 0, 0);
		east.normalize();
		const north = new Vector3().crossVectors(centre, east);
		this.frame.axes.set(
			east.x,
			north.x,
			centre.x,
			east.y,
			north.y,
			centre.y,
			east.z,
			north.z,
			centre.z
		);
		this.frame.tan = tan;

		const sphere =
			(node.mesh.geometry as { parameters?: { radius?: number } }).parameters?.radius ?? 1;
		const u = this.material.uniforms;
		u.uTier.value = tier;
		u.uTierTop.value = topKm ? node.tops!.texture : null;
		u.uTopKm.value = topKm;
		u.uCloudTierGrey.value = cloudTierGrey(node);
		u.uTan.value = tan;
		u.uSphere.value = sphere;
		(u.uAnchorShift.value as Vector3).copy(centre).multiplyScalar(sphere).sub(tiles.anchor.value);
		u.uGround.value = ground.map ?? this.flat;
		u.uGroundScale.value = ground.map ? ground.scaleKm : 0;
		u.uGroundBias.value = ground.map ? ground.biasKm : 0;
		setDefine(this.material, 'CLOUD_MODEL', !!model);
		u.uModelHeights.value = model?.maps[0].texture ?? null;
		u.uModelKm.value = model?.heightKm ?? 0;

		const prevTarget = renderer.getRenderTarget();
		const prevAutoClear = renderer.autoClear;
		renderer.autoClear = false;
		renderer.setRenderTarget(this.target);
		renderer.render(this.scene, this.camera);
		if (model) {
			const a = this.auxMaterial.uniforms;
			a.uModelHeights.value = model.maps[0].texture;
			a.uModelCovers.value = model.maps[1].texture;
			a.uModelWinds.value = model.maps[2].texture;
			a.uModelKm.value = model.heightKm;
			a.uTan.value = tan;
			this.aux ??= this.auxTarget();
			renderer.setRenderTarget(this.aux);
			renderer.render(this.auxScene, this.camera);
		} else {
			this.aux?.dispose();
			this.aux = null;
		}
		renderer.setRenderTarget(prevTarget);
		renderer.autoClear = prevAutoClear;
		this.made.length = 0;
		this.made.push(...this.now);
		this.version++;
		return true;
	}

	/** The model's map: two RGBA8 textures, mipmapped for the long steps. */
	private auxTarget(): WebGLRenderTarget {
		const size = this.size / AUX_SHARE;
		return new WebGLRenderTarget(size, size, {
			count: 2,
			format: RGBAFormat,
			type: UnsignedByteType,
			depthBuffer: false,
			generateMipmaps: true,
			minFilter: LinearMipmapLinearFilter,
			magFilter: LinearFilter
		});
	}

	/** Whether the map no longer holds this view, its tier, its tiles or its model. */
	private stale(
		nadir: Vector3,
		tan: number,
		tier: Texture,
		ground: WeatherGround,
		tiles: typeof this.chain,
		topKm: number,
		model: CloudModel | undefined
	): boolean {
		const now = this.now;
		now.length = 0;
		// Not the tiles' anchor: it follows the camera, and the map holds the
		// offset to the anchor it was made with.
		now.push(tier.id, ground.map?.id ?? -1, ground.scaleKm, ground.biasKm, topKm);
		now.push(model?.maps[0].texture.id ?? -1);
		for (let i = 0; i < tiles.window.value.length; i++) {
			const w = tiles.window.value[i];
			const g = tiles.grid.value[i];
			now.push(w.x, w.y, w.z, w.w, g.x, g.y, g.z, g.w);
			now.push(tiles.loaded.value[i], tiles.shown.value[i]);
		}
		const made = this.made;
		if (made.length !== now.length || now.some((v, i) => v !== made[i])) return true;
		const prevTan = this.frame.tan;
		if (Math.abs(tan - prevTan) > RESIZE_SHARE * prevTan) return true;
		const turn = this.centre.angleTo(nadir);
		return turn > RECENTRE_SHARE * Math.atan(prevTan);
	}

	dispose(): void {
		this.target.dispose();
		this.aux?.dispose();
		this.flat.dispose();
		this.material.dispose();
		this.auxMaterial.dispose();
		for (const child of this.scene.children) (child as Mesh).geometry.dispose();
	}
}
