/**
 * The bare black hole: a quad at the hole that draws, for each pixel, the
 * shadow or a background along the bent view ray. Far from the hole the quad
 * faces the camera and spans the angle within which the lens moves the
 * background by `EDGE_SHIFT_PX` or more; near it the quad is the whole screen.
 *
 * With no background the quad draws the shadow alone: it darkens what is
 * drawn before it and spans the shadow and a margin. The sky is then points
 * that carry their own lens (`starfield/lens.ts`), drawn after it.
 *
 * It tests depth at the hole's distance. A second draw of the quad writes
 * that depth inside the shadow, and no colour: what is behind the hole and
 * draws later does not show there, and what is in front does. Outside the
 * shadow no depth is written, so what lies behind draws over the quad, lensed
 * by its own shader. Put it before the stars in the frame.
 *
 * With a disk (`setDisk`) the quad also draws the disk's images, in one draw
 * that writes depth: the place of the disk's gas where the disk covers the
 * pixel, the hole's in the shadow, the far plane elsewhere. The quad is then
 * a box about the disk's images, its long side along the disk's on the
 * screen. A disk a few pixels wide hands over to a star point of its light.
 *
 * With a surface (`setSurface`), the quad draws a neutron star: the rays that
 * meet the surface draw its light where a hole's shadow would be, and write
 * the depth of the point they meet where all of its light draws. A surface a
 * few pixels wide hands over to a star point, as a disk does. The camera sees
 * the surface blueshifted by its depth in the field, as it sees the sky.
 *
 * A sky that the scene draws unlensed (`updateSky`) gets one more draw of
 * its own, where that sky has just drawn: its lensed image over the box
 * where the lens moves it, with no blending, so the plain sky under it does
 * not show.
 */
import {
	BufferAttribute,
	BufferGeometry,
	Matrix4,
	NormalBlending,
	Mesh,
	type PerspectiveCamera,
	PlaneGeometry,
	Points,
	Quaternion,
	ShaderMaterial,
	type Texture,
	Vector2,
	Vector3,
	type WebGLRenderer
} from 'three';
import { EXPOSURE_GLSL, EXPOSURE_UNIFORMS, LUMA_GLSL } from '#lib/scene/exposure/uniforms.ts';
import { HDR_MOST } from '#lib/scene/setup/hdr-range.ts';
import { EDGE_SHIFT_PX, imageShare, pixelAngle } from '#lib/scene/starfield/lens.ts';
import { STAR_RENDER_ORDER } from '#lib/scene/starfield/starfield.ts';
import { glslFloat as f } from '#lib/scene/dust/glsl.ts';
import { eyeToLogDepthGlsl } from '#lib/scene/setup/depth-mode.ts';
import {
	FOCUS_FLOOR_MAG,
	makeStarMaterial,
	NO_FLOOR,
	type StarUniforms
} from '#lib/scene/starfield/material.ts';
import type { DrawnSky, LensBackground } from './background.ts';
import { BH_SHIFT_GLSL } from './blueshift.ts';
import { DEFLECTION_FORMAT, type DeflectionFormat, deflectionTexture } from './deflection-table.ts';
import { BAND_KELVIN, diskBox, type DiskModel } from './disk.ts';
import { BH_DISK_GLSL } from './disk-glsl.ts';
import { diskTexture } from './disk-table.ts';
import { NEAREST_OBSERVER, shadowAngle, traceRay } from './geodesic.ts';
import { BH_LENS_GLSL } from './lens-glsl.ts';
import { NS_SURFACE_GLSL, type SurfaceModel } from './surface.ts';

/** Widest half-angle (rad) of the camera-facing quad. Past it the quad is the screen. */
const FULL_SCREEN_REACH = 1;
/** Pixels past the shadow's drawn edge that a quad with no background spans. */
const SHADOW_MARGIN_PX = 2;
/** Half-width (device px) of the box where the lens moves a drawn sky, under
 *  which the quad leaves that sky as it is. The same of the disc about the
 *  hole whose sky is out of view, under which that sky is told of none
 *  (`skyPastView`). */
const SKY_BOX_PX = 1;
/** Images of the disk that a quad draws at most: the direct one and the
 *  first around the hole. */
export type DiskOrders = 1 | 2;

const VERTEX = /* glsl */ `
	#include <common>
	#include <logdepthbuf_pars_vertex>
	uniform float uFull;
	uniform float uInvRs;
	flat varying vec3 vHole;
	varying vec3 vOff;
	void main() {
		vec3 hole = modelViewMatrix[3].xyz;
		vec3 off = mat3(modelViewMatrix) * position;
		if (uFull > 0.5) {
			// The plane across the frustum at the hole's distance.
			float depth = length(hole);
			vec2 lens = vec2(projectionMatrix[0][0], projectionMatrix[1][1]);
			vec2 shift = vec2(projectionMatrix[2][0], projectionMatrix[2][1]);
			off = vec3((position.xy + shift) * depth / lens, -depth) - hole;
		}
		vHole = hole * uInvRs;
		vOff = off * uInvRs;
		gl_Position = projectionMatrix * vec4(hole + off, 1.0);
		#include <logdepthbuf_vertex>
	}
`;

/** Depth of a point `eye` (GLSL, scene units) before the camera, as the
 *  depth buffer of the frame holds it. */
const DEPTH_OF_EYE = /* glsl */ `
	#if defined(USE_LOGARITHMIC_DEPTH_BUFFER)
		#define BH_DEPTH_OF(eye) (${eyeToLogDepthGlsl('(eye)', 'uFar')})
		#define BH_DEPTH_FAR 1.0
	#elif defined(USE_REVERSED_DEPTH_BUFFER)
		#define BH_DEPTH_OF(eye) ((projectionMatrix[3][2] - projectionMatrix[2][2] * (eye)) / (eye))
		#define BH_DEPTH_FAR 0.0
	#else
		#define BH_DEPTH_OF(eye) (0.5 + 0.5 * (projectionMatrix[3][2] - projectionMatrix[2][2] * (eye)) / (eye))
		#define BH_DEPTH_FAR 1.0
	#endif
`;

function fragment(background: LensBackground | null, disk: boolean, surface = false): string {
	return /* glsl */ `
		#include <common>
		#include <logdepthbuf_pars_fragment>
		uniform highp sampler2D uDeflection;
		flat varying vec3 vHole;
		varying vec3 vOff;
		${BH_LENS_GLSL}
		${disk || background ? BH_SHIFT_GLSL : ''}
		${
			disk || surface
				? /* glsl */ `
					uniform mat4 projectionMatrix;
					uniform float uInvRs;
					uniform float uFar;
					${DEPTH_OF_EYE}`
				: ''
		}
		${disk ? BH_DISK_GLSL : ''}
		${
			surface
				? /* glsl */ `
					${EXPOSURE_GLSL}
					${NS_SURFACE_GLSL}
					uniform vec3 uSurfaceColour;
					// x: the light with the display exposure. y: the luminance
					// (cd/m²). z: the share that draws.
					uniform vec3 uSurfaceLight;
					${disk ? '' : 'uniform float uDiskGain;'}`
				: ''
		}
		${background?.glsl ?? ''}
		void main() {
			#include <logdepthbuf_fragment>
			vec3 view = normalize(vHole + vOff);
			float pixel = max(0.5 * (length(dFdx(view)) + length(dFdy(view))), 1e-9);
			float cover = bhShadowCover(vHole, vOff, pixel);
			#if !defined(BH_DEPTH) && !defined(BH_OUTPUT_CROSSING) && (defined(BH_OUTPUT_DIRECTION) || defined(BH_BACKGROUND))
				vec3 escape;
				float margin = bhLens(uDeflection, vHole, vOff, escape);
				vec3 dir = escape * mat3(viewMatrix);
			#endif
			#ifdef BH_BACKGROUND
				float shift = inversesqrt(1.0 - 1.0 / max(length(vHole), ${f(NEAREST_OBSERVER)}));
			#endif
			#if defined(BH_DEPTH)
				if (cover < 0.5) discard;
				gl_FragColor = vec4(0.0);
			#elif defined(BH_OUTPUT_DIRECTION)
				gl_FragColor = vec4(dir, margin);
			#elif defined(BH_OUTPUT_CROSSING)
				vec3 seen = bhView(vHole, vOff);
				vec4 orbit = bhOrbit(uDeflection, seen.x, seen.y, seen.z);
				vec3 outward;
				vec3 side;
				vec2 plane = bhDiskPlane(vHole, vOff, outward, side);
				float turn = plane.x + float(BH_OUTPUT_CROSSING - 1) * ${Math.PI};
				float u = bhDiskCrossing(uDiskTable, orbit, turn);
				gl_FragColor = vec4(
					u, turn, bhDiskShift(seen.x, orbit.x, clamp(u, 0.0, 1.0 / 3.0), plane.y), 2.0);
			#elif defined(BH_SURFACE)
				float onSurface = nsCover(vHole, vOff, pixel);
				float hit = onSurface * uSurfaceLight.z;
				float depth = BH_DEPTH_FAR;
				// A surface that draws in part hides nothing.
				if (onSurface >= 0.5 && uSurfaceLight.z >= 1.0) {
					depth = BH_DEPTH_OF(-(vHole + uSurface.x * nsLanding(vHole, vOff)).z / uInvRs);
				}
				gl_FragDepth = clamp(depth, 0.0, 1.0);
				float level = uPhysical
					? uSurfaceLight.y * uExposure / max(dot(uSurfaceColour, ${LUMA_GLSL}), 1e-6)
					: uSurfaceLight.x;
				vec3 light = uSurfaceColour * min(level, ${f(HDR_MOST)}) * uDiskGain;
				#ifdef BH_BACKGROUND
					gl_FragColor = vec4(hit * light + (1.0 - hit) * bhBackground(dir, shift), 1.0);
				#else
					gl_FragColor = vec4(light, hit);
				#endif
			#elif defined(BH_DISK)
				float diskRange;
				vec4 disk = bhDisk(uDeflection, vHole, vOff, diskRange);
				float depth = BH_DEPTH_FAR;
				// A disk that draws in part hides nothing. The depth is that
				// of the distance along the pixel's ray.
				if (disk.a >= 0.5 && uDiskLight.z >= 1.0) {
					depth = BH_DEPTH_OF(-view.z * diskRange / uInvRs);
				} else if (cover >= 0.5) {
					depth = BH_DEPTH_OF(-view.z * length(vHole) / uInvRs);
				}
				gl_FragDepth = clamp(depth, 0.0, 1.0);
				#ifdef BH_BACKGROUND
					gl_FragColor = vec4(
						disk.rgb + (1.0 - disk.a) * (1.0 - cover) * bhBackground(dir, shift), 1.0);
				#else
					float alpha = disk.a + (1.0 - disk.a) * cover;
					gl_FragColor = vec4(disk.rgb / max(alpha, 1e-6), alpha);
				#endif
			#elif defined(BH_SKY)
				// The quad's own draw puts the shadow over it.
				vec3 sky = vec3(0.0);
				if (cover < 1.0) sky = bhBackground(dir, shift);
				gl_FragColor = vec4(sky, 1.0);
			#elif defined(BH_BACKGROUND)
				gl_FragColor = vec4(bhBackground(dir, shift) * (1.0 - cover), 1.0);
			#else
				gl_FragColor = vec4(0.0, 0.0, 0.0, cover);
			#endif
		}
	`;
}

/**
 * Half-angle (rad) about a hole at `r` Schwarzschild radii within which the
 * lens moves the sky by `EDGE_SHIFT_PX` pixels of `pixel` rad or more. Weak
 * field: a ray at ψ from the hole bends by cot(ψ/2) / r.
 */
export function lensReach(r: number, pixel: number): number {
	return 2 * Math.atan(1 / (r * EDGE_SHIFT_PX * pixel));
}

/**
 * How far (rad) past the view's edge the lens reaches for the sky: where the
 * ray `SKY_BOX_PX` pixels from the hole's centre comes from, on the side of
 * the hole that bends it toward the nearest edge. For a hole out of view the
 * ray is that many pixels inside the edge. The rays that come from farther
 * are nearer the hole, on a disc under those pixels: at 0 or under, the view
 * holds the sky of all that draws. Infinity where the ray is in the shadow:
 * the rays about the shadow's edge come from all of the sky.
 *
 * `r`: the camera's distance, Schwarzschild radii. `edge`: angle from the
 * hole's centre to the nearest edge of the view, under 0 for a hole out of
 * view (`viewEdgeAngle`). `pixel`: rad.
 */
export function skyPastView(r: number, edge: number, pixel: number): number {
	const psi = Math.max(-edge, 0) + SKY_BOX_PX * pixel;
	if (psi >= Math.PI) return -Infinity;
	const ray = traceRay(Math.max(r, NEAREST_OBSERVER), psi);
	return ray.captured ? Infinity : ray.bend - psi - edge;
}

/** Outward unit normals of the four sides of a view, and a direction's
 *  component along each. */
const sides = new Float64Array(12);
const beyond = new Float64Array(4);

/**
 * Angle (rad) from the unit direction (`x`, `y`, `z`) on view axes to the
 * nearest edge of `camera`'s view. Under 0 out of view.
 */
export function viewEdgeAngle(x: number, y: number, z: number, camera: PerspectiveCamera): number {
	const p = camera.projectionMatrix.elements;
	// x and y over -z at the view's edges.
	const left = (p[8] - 1) / p[0];
	const right = (p[8] + 1) / p[0];
	const bottom = (p[9] - 1) / p[5];
	const top = (p[9] + 1) / p[5];
	sides.set([1, 0, right, -1, 0, -left, 0, 1, top, 0, -1, -bottom]);
	let inside = Infinity;
	for (let i = 0; i < 4; i++) {
		const k = 1 / Math.hypot(1, sides[3 * i + 2]);
		for (let c = 0; c < 3; c++) sides[3 * i + c] *= k;
		beyond[i] = x * sides[3 * i] + y * sides[3 * i + 1] + z * sides[3 * i + 2];
		inside = Math.min(inside, -beyond[i]);
	}
	if (inside >= 0) return Math.asin(Math.min(inside, 1));
	let nearest = Math.PI;
	for (let i = 0; i < 4; i++) {
		if (beyond[i] <= 0) continue;
		// The foot of the direction on this side's plane, where the view holds it.
		const fx = x - beyond[i] * sides[3 * i];
		const fy = y - beyond[i] * sides[3 * i + 1];
		const fz = z - beyond[i] * sides[3 * i + 2];
		let held = true;
		for (let j = 0; j < 4; j++) {
			held &&= j === i || fx * sides[3 * j] + fy * sides[3 * j + 1] + fz * sides[3 * j + 2] <= 0;
		}
		if (held) nearest = Math.min(nearest, Math.asin(Math.min(beyond[i], 1)));
	}
	for (const cx of [left, right]) {
		for (const cy of [bottom, top]) {
			const cos = (x * cx + y * cy - z) / Math.hypot(cx, cy, 1);
			nearest = Math.min(nearest, Math.acos(Math.min(Math.max(cos, -1), 1)));
		}
	}
	return -nearest;
}

const holePosition = new Vector3();
const cameraPosition = new Vector3();
const toCamera = new Vector3();
const along = new Vector3();
const across = new Vector3();
const basis = new Matrix4();
const facing = new Quaternion();
const span = new Vector3();

/** The star points' uniforms for a disk's point, and whether the disk's hole
 *  is the focused object. */
export interface DiskPoint {
	uniforms: StarUniforms;
	focused: boolean;
	/** The starfield draws the point: the quad keeps it hidden. */
	elsewhere?: boolean;
}

/** What a check's material writes: each pixel's far direction (world axes)
 *  and margin, or where its ray meets the plane of the quad's disk for an
 *  image (the inverse radius, the angle turned about the hole, the shift of
 *  the light, and 2). */
export type CheckOutput = 'direction' | { crossing: DiskOrders };

export class BlackHoleQuad {
	/** At the hole's centre. The owner sets its position and no rotation above it. */
	readonly mesh: Mesh<PlaneGeometry, ShaderMaterial>;
	/** Schwarzschild radius, scene units. */
	rsScene: number;
	private readonly uniforms = {
		uDeflection: { value: null as Texture | null },
		uFull: { value: 0 },
		uInvRs: { value: 1 },
		uFar: { value: 1 },
		uDiskTable: { value: null as Texture | null },
		uDiskAxis: { value: new Vector3(0, 1, 0) },
		uDiskEdge: { value: new Vector2(1 / 3, 0) },
		uDiskLight: { value: new Vector3(1, 0, 1) },
		uDiskGain: { value: 1 },
		uSurface: { value: new Vector2(3, 3) },
		uSurfaceColour: { value: new Vector3(1, 1, 1) },
		uSurfaceLight: { value: new Vector3(0, 0, 1) },
		uPhysical: EXPOSURE_UNIFORMS.uPhysical,
		uExposure: EXPOSURE_UNIFORMS.uExposure
	};
	private readonly checks = new Map<string, ShaderMaterial>();
	private background: LensBackground | null;
	private disk: DiskModel | null = null;
	private surface: SurfaceModel | null = null;
	private orders: DiskOrders = 2;
	/** Writes the shadow's depth for a quad with no disk. A child of `mesh`,
	 *  drawn after it. */
	private readonly depth: Mesh<PlaneGeometry, ShaderMaterial>;
	/** The disk as a star point, on the star uniforms it was made with. A
	 *  child of `mesh`. */
	private point: Points<BufferGeometry, ShaderMaterial> | null = null;
	private pointUniforms: StarUniforms | null = null;
	/** The disk or the surface whose colour the point has. */
	private pointSource: { colour: readonly number[] } | null = null;
	private pointElsewhere = false;
	/** The lensed image of a drawn sky, and the sky it was built for. A child
	 *  of `mesh` with a box of its own. */
	private sky: Mesh<PlaneGeometry, ShaderMaterial> | null = null;
	private drawnSky: DrawnSky | null = null;
	private readonly skyFull = { value: 0 };

	/** `background`: null for the shadow alone. `format`: of the deflection
	 *  table; a quad with no background or disk reads none. */
	constructor(
		rsScene: number,
		background: LensBackground | null,
		private readonly format: DeflectionFormat = DEFLECTION_FORMAT
	) {
		this.rsScene = rsScene;
		this.background = background;
		this.mesh = new Mesh(new PlaneGeometry(2, 2), this.build());
		// Full screen, its vertices are not where the geometry says.
		this.mesh.frustumCulled = false;
		this.depth = new Mesh(
			this.mesh.geometry,
			new ShaderMaterial({
				uniforms: this.uniforms,
				vertexShader: VERTEX,
				fragmentShader: fragment(null, false),
				defines: { BH_DEPTH: 1 },
				colorWrite: false,
				// With the transparent draws, where the render order holds.
				transparent: true
			})
		);
		this.depth.frustumCulled = false;
		this.mesh.add(this.depth);
	}

	private build(): ShaderMaterial {
		const { background, disk, surface } = this;
		if (background || disk) this.uniforms.uDeflection.value ??= deflectionTexture(this.format);
		if (disk) this.uniforms.uDiskTable.value ??= diskTexture();
		return new ShaderMaterial({
			uniforms: { ...this.uniforms, ...background?.uniforms },
			vertexShader: VERTEX,
			fragmentShader: fragment(background, !!disk, !!surface),
			defines: {
				...(background ? { BH_BACKGROUND: 1 } : {}),
				...(disk ? { BH_DISK: 1, BH_DISK_ORDERS: this.orders } : {}),
				...(surface && !disk ? { BH_SURFACE: 1 } : {})
			},
			// With no background, the shadow, the disk and the surface go at
			// their cover over what is there.
			transparent: !background,
			blending: NormalBlending,
			depthWrite: !!disk || !!surface
		});
	}

	private rebuild(): void {
		this.mesh.material.dispose();
		this.mesh.material = this.build();
		for (const check of this.checks.values()) check.dispose();
		this.checks.clear();
	}

	/** Swap the background, or drop it with null. The table and the quad's state carry over. */
	setBackground(background: LensBackground | null): void {
		this.background = background;
		this.rebuild();
	}

	/** The surface of a neutron star to draw in place of the shadow, null for
	 *  a hole. Set it before `setDisk`, which makes the star point. */
	setSurface(surface: SurfaceModel | null): void {
		if (surface === this.surface) return;
		const built = !surface === !this.surface;
		this.surface = surface;
		if (surface) this.uniforms.uSurface.value.set(surface.radiusRs, surface.impactRs);
		if (!built) this.rebuild();
	}

	/**
	 * The disk to draw, null for none, and how many of its images. `point`:
	 * for the star point that a small disk draws as, and whose gain the
	 * images follow; with none a disk stays its images at any size.
	 */
	setDisk(disk: DiskModel | null, orders: DiskOrders, point?: DiskPoint): void {
		const uniforms = point?.uniforms ?? null;
		const made = uniforms !== this.pointUniforms;
		if (made) {
			this.point?.removeFromParent();
			this.point?.geometry.dispose();
			this.point?.material.dispose();
			this.point = null;
			this.pointUniforms = uniforms;
			this.pointSource = null;
			// The gain's own uniform: the starfield sets it after the quad's update.
			this.uniforms.uDiskGain = uniforms?.uGain ?? { value: 1 };
		}
		if (made && uniforms) {
			const geometry = new BufferGeometry();
			for (const [name, size] of [
				['position', 3],
				['mag', 1],
				['starColour', 3],
				['dustBound', 1],
				['fadeSize', 1]
			] as const) {
				geometry.setAttribute(name, new BufferAttribute(new Float32Array(size), size));
			}
			// The disk's magnitude holds no dust, and it sits in no dust map.
			this.point = new Points(
				geometry,
				makeStarMaterial({ ...uniforms, uDustShare: { value: 0 } })
			);
			this.point.frustumCulled = false;
			this.point.renderOrder = STAR_RENDER_ORDER;
			this.mesh.add(this.point);
		}
		this.pointElsewhere = point?.elsewhere ?? false;
		if (this.point) {
			this.point.material.uniforms.uFloor.value = point?.focused ? FOCUS_FLOOR_MAG : NO_FLOOR;
		}
		if (disk && disk !== this.disk)
			this.uniforms.uDiskEdge.value.set(1 / disk.innerRs, 1 / disk.outerRs);
		const source = disk ?? this.surface?.far;
		const colour = this.point?.geometry.getAttribute('starColour');
		if (source && colour && source !== this.pointSource) {
			colour.setXYZ(0, source.colour[0], source.colour[1], source.colour[2]);
			colour.needsUpdate = true;
			this.pointSource = source;
		}
		const built = !made && !!disk === !!this.disk && orders === this.orders;
		this.disk = disk;
		this.orders = orders;
		if (!built) this.rebuild();
	}

	/** A material that writes `output` for each pixel, on the quad's uniforms. */
	checkMaterial(output: CheckOutput): ShaderMaterial {
		const [define, value] =
			output === 'direction' ? ['BH_OUTPUT_DIRECTION', 1] : ['BH_OUTPUT_CROSSING', output.crossing];
		const key = `${define}=${value}`;
		let material = this.checks.get(key);
		if (!material) {
			this.uniforms.uDeflection.value ??= deflectionTexture(this.format);
			this.uniforms.uDiskTable.value ??= diskTexture();
			material = new ShaderMaterial({
				uniforms: this.mesh.material.uniforms,
				vertexShader: VERTEX,
				fragmentShader: fragment(this.background, output !== 'direction'),
				defines: { [define]: value, BH_DISK_ORDERS: 1 },
				depthWrite: false
			});
			this.checks.set(key, material);
		}
		return material;
	}

	/** For the checks: the lensed sky alone into the renderer's target, as
	 *  the last `updateSky` left it. False where the quad draws none. */
	renderSky(renderer: WebGLRenderer, camera: PerspectiveCamera): boolean {
		if (!this.sky?.visible) return false;
		renderer.render(this.sky, camera);
		return true;
	}

	/** Aim the scratch vectors at this frame's hole and camera. Returns the
	 *  distance between them, scene units. */
	private aim(camera: PerspectiveCamera): number {
		this.mesh.getWorldPosition(holePosition);
		camera.getWorldPosition(cameraPosition);
		const distance = holePosition.distanceTo(cameraPosition);
		toCamera.subVectors(cameraPosition, holePosition).divideScalar(distance);
		return distance;
	}

	/**
	 * Fit the lensed image of the sky that the scene draws unlensed, or hide
	 * it. Call it after `update` and after that sky's own update of the frame:
	 * a sky taken before it can be freed by the render. `sky.lensed` is asked
	 * in the frames where the lens moves the sky by `EDGE_SHIFT_PX` over a box
	 * of a pixel or more, with `skyPastView`; null from it leaves the sky as
	 * drawn.
	 */
	updateSky(
		camera: PerspectiveCamera,
		viewportHeightPx: number,
		sky: { lensed(past: number): DrawnSky | null } | null
	): void {
		const distance = this.aim(camera);
		const pixel = pixelAngle(camera, viewportHeightPx);
		const r = distance / this.rsScene;
		const reach = lensReach(r, pixel);
		let drawn: DrawnSky | null = null;
		if (sky && reach >= SKY_BOX_PX * pixel) {
			const e = camera.matrixWorld.elements;
			const edge = viewEdgeAngle(
				-(toCamera.x * e[0] + toCamera.y * e[1] + toCamera.z * e[2]),
				-(toCamera.x * e[4] + toCamera.y * e[5] + toCamera.z * e[6]),
				-(toCamera.x * e[8] + toCamera.y * e[9] + toCamera.z * e[10]),
				camera
			);
			drawn = sky.lensed(skyPastView(r, edge, pixel));
		}
		if (drawn && drawn !== this.drawnSky) {
			if (this.sky && drawn.glsl === this.drawnSky?.glsl) {
				// The same program. Three reads the uniforms from the object it
				// was made with.
				Object.assign(this.sky.material.uniforms, drawn.uniforms);
			} else {
				this.sky?.removeFromParent();
				this.sky?.material.dispose();
				this.uniforms.uDeflection.value ??= deflectionTexture(this.format);
				this.sky = new Mesh(
					this.mesh.geometry,
					new ShaderMaterial({
						uniforms: { ...this.uniforms, uFull: this.skyFull, ...drawn.uniforms },
						vertexShader: VERTEX,
						fragmentShader: fragment(drawn, false),
						defines: { BH_BACKGROUND: 1, BH_SKY: 1 },
						depthTest: false,
						depthWrite: false
					})
				);
				this.sky.frustumCulled = false;
				// Its box is not the quad's: it keeps a world matrix of its own.
				this.sky.matrixAutoUpdate = this.sky.matrixWorldAutoUpdate = false;
				this.mesh.add(this.sky);
			}
			this.sky.renderOrder = drawn.renderOrder;
			this.drawnSky = drawn;
		}
		if (!this.sky) return;
		this.sky.visible = !!drawn;
		if (!drawn) return;
		drawn.update?.();
		this.skyFull.value = reach > FULL_SCREEN_REACH ? 1 : 0;
		along.crossVectors(camera.up, toCamera);
		if (along.lengthSq() < 1e-12) along.set(1, 0, 0).addScaledVector(toCamera, -toCamera.x);
		along.normalize();
		across.crossVectors(toCamera, along);
		const side = distance * Math.tan(Math.min(reach, FULL_SCREEN_REACH));
		this.sky.matrixWorld.compose(
			holePosition,
			facing.setFromRotationMatrix(basis.makeBasis(along, across, toCamera)),
			span.set(side, side, distance)
		);
	}

	/**
	 * Fit the quad to this frame's camera, before the render. `light`: the
	 * share of the disk's light that draws, which the gain of its point's
	 * star uniforms scales. Returns the half-angle (rad) the quad covers
	 * about the hole, π when it is the whole screen.
	 */
	update(camera: PerspectiveCamera, viewportHeightPx: number, light = 1): number {
		const uniforms = this.uniforms;
		const { disk, surface } = this;
		this.depth.renderOrder = this.mesh.renderOrder;
		this.depth.visible = !disk && !surface;
		this.background?.update?.();
		uniforms.uInvRs.value = 1 / this.rsScene;
		uniforms.uFar.value = camera.far;
		const distance = this.aim(camera);
		const pixel = pixelAngle(camera, viewportHeightPx);
		const r = distance / this.rsScene;
		const edge = surface
			? Math.asin(Math.min((surface.impactRs * Math.sqrt(1 - 1 / r)) / r, 1))
			: shadowAngle(Math.max(r, NEAREST_OBSERVER));
		const reach = this.background
			? lensReach(r, pixel)
			: // A shadow under a pixel is drawn one pixel in radius.
				Math.max(edge, pixel) + SHADOW_MARGIN_PX * pixel;
		let box: { along: number; across: number } | null = { along: 0, across: 0 };
		let image = 1;
		if (disk) {
			// The camera's own inverse is the last render's.
			basis.copy(camera.matrixWorld).invert();
			uniforms.uDiskAxis.value.copy(disk.axis).transformDirection(basis);
			const cosTilt = disk.axis.dot(toCamera);
			if (this.point)
				image = this.showPoint(disk.outerRs / r / pixel, disk.magnitude(cosTilt), light);
			// The colour, the cover and the depth go with the share together.
			uniforms.uDiskLight.value.set(BAND_KELVIN / disk.tempScale, disk.flat ? 1 : 0, image * light);
			box = diskBox(disk.outerRs, r, cosTilt, FULL_SCREEN_REACH);
			if (box) {
				box.along += SHADOW_MARGIN_PX * pixel;
				box.across += SHADOW_MARGIN_PX * pixel;
			}
		} else if (surface) {
			if (this.point) image = this.showPoint(surface.impactRs / r / pixel, surface.absMag, light);
			const seen = surface.seenFrom(Math.max(r, NEAREST_OBSERVER));
			uniforms.uSurfaceColour.value.set(...seen.colour);
			uniforms.uSurfaceLight.value.set(seen.level, seen.luminance, image * light);
		} else if (this.point) {
			this.point.visible = false;
		}
		const full = !box || reach > FULL_SCREEN_REACH;
		uniforms.uFull.value = full ? 1 : 0;
		if (full) return Math.PI;
		const side = Math.tan(reach);
		// The disk's long axis on the screen is across its spin axis.
		if (disk) along.crossVectors(disk.axis, toCamera);
		if (!disk || along.lengthSq() < 1e-12) along.crossVectors(camera.up, toCamera);
		if (along.lengthSq() < 1e-12) along.set(1, 0, 0).addScaledVector(toCamera, -toCamera.x);
		along.normalize();
		across.crossVectors(toCamera, along);
		this.mesh.quaternion.setFromRotationMatrix(basis.makeBasis(along, across, toCamera));
		this.mesh.scale.set(
			distance * Math.max(box!.along, side),
			distance * Math.max(box!.across, side),
			distance
		);
		return Math.atan(Math.max(box!.along, box!.across, side));
	}

	/** Draw the star point at `mag` for a source `sizePx` device pixels in
	 *  radius, with `light` of its light, where the starfield does not draw
	 *  it. Returns the share of the light that the source's images draw. */
	private showPoint(sizePx: number, mag: number, light: number): number {
		const point = this.point!;
		const image = imageShare(sizePx);
		const attribute = point.geometry.getAttribute('mag');
		attribute.setX(0, mag);
		attribute.needsUpdate = true;
		// Its material has the gain.
		point.material.uniforms.uFade.value = (1 - image) * light;
		point.visible = image < 1 && !this.pointElsewhere;
		return image;
	}

	dispose(): void {
		this.mesh.geometry.dispose();
		this.mesh.material.dispose();
		this.depth.material.dispose();
		for (const check of this.checks.values()) check.dispose();
		this.point?.geometry.dispose();
		this.point?.material.dispose();
		this.sky?.material.dispose();
	}
}
