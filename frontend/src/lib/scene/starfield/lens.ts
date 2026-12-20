/**
 * A black hole's lens on the star points. A lensed star material moves each
 * star to an image of it, scales its flux by the image's magnification and
 * shifts its light by the static observer's blueshift. The primary image and
 * the secondary are two programs; a star material with no lens is unchanged.
 *
 * `StarLensing` holds the frame's uniforms and says, for a node's bounding
 * sphere, whether the node needs the lensed programs.
 *
 * A star's distance enters as the share `1 − hole distance / star distance`
 * of the far-source lens: exact in the weak field, and 0 for a star in front
 * of the hole. Near the hole every star is far.
 */
import {
	type IUniform,
	type Material,
	type PerspectiveCamera,
	type Texture,
	Vector2,
	Vector3
} from 'three';
import { BH_SHIFT_GLSL, blueshiftFactor, SHIFT_FLOOR } from '#lib/scene/black-hole/blueshift.ts';
import { shadowAngle } from '#lib/scene/black-hole/geodesic.ts';
import { BH_IMAGE_GLSL, imageTexture } from '#lib/scene/black-hole/image-glsl.ts';
import { IMAGE_U_MAX } from '#lib/scene/black-hole/image-table.ts';
import { LUMA_GLSL } from '#lib/scene/exposure/uniforms.ts';
import { chainShaderHook } from '#lib/scene/shaders/program-cache-key.ts';
import { DOT_PX, MAX_DOT_PX } from './material';

export interface StarLens {
	/** The hole's centre in the floating-origin scene. Read on each frame. */
	position: Vector3;
	/** Schwarzschild radius, scene units. */
	rsScene: number;
	/** ID of the lens body, null for none. Its own point draws unlensed. */
	id: number | null;
	/** Draw the secondary images. */
	secondImages: boolean;
}

export type StarImage = 'primary' | 'secondary';

/** The lens draws where it moves the sky by this many device pixels: a
 *  star's node, the hole's quad and the hole's range. */
export const EDGE_SHIFT_PX = 0.25;
/** Nearer than this (`u = 1 / r`) every node is lensed: the blueshift is
 *  over `SHIFT_FLOOR` on the whole sky. */
const ALL_SKY_U = 1 - SHIFT_FLOOR ** -2;
/** Secondary images are drawn for the nodes within this many Einstein angles
 *  of the hole. At the edge an image has under 1/1000 of its star's flux. */
export const SECOND_RINGS = 6;
/** Nearer than this (`u`) a lensed node is drawn wherever it is: the lens
 *  moves a star by more than a cone test can bound. */
const WIDE_SHIFT_U = 0.02;
/** Shadow radius (device px) from which the image table starts to count, and
 *  where it counts in full. Under the first the lens is the point lens. */
const TABLE_FROM_PX = 0.25;
const TABLE_FULL_PX = 1;
/** Side of the probe's grid of pixels: one for each row of a node. */
export const PROBE_SIZE = 512;
/** Radius (device px) of a hole's disk or of a neutron star's surface under
 *  which it is a star point alone, and over which it is its image alone. */
const POINT_PX = 1;
const IMAGE_PX = 3;

/** The share of a source's light that its image draws, for an image `sizePx`
 *  device pixels in radius. Its star point draws the rest. */
export function imageShare(sizePx: number): number {
	const share = Math.min(Math.max((sizePx - POINT_PX) / (IMAGE_PX - POINT_PX), 0), 1);
	return share * share * (3 - 2 * share);
}

export interface StarLensUniforms {
	/** Unit direction of the hole, world axes. */
	uLensHole: IUniform<Vector3>;
	/** Distance of the hole, scene units. */
	uLensRange: IUniform<number>;
	/** 1 / r of the camera, r in Schwarzschild radii. */
	uLensU: IUniform<number>;
	/** Share of the image table, and the angle of a star's drawn radius. */
	uLensSetting: IUniform<Vector2>;
	/** The blueshift factor g. */
	uLensShift: IUniform<number>;
	/** Angle of the shadow's edge from the hole's centre. */
	uLensEdge: IUniform<number>;
	uLensTable: IUniform<Texture | null>;
	/** What a probe material writes: see `lensStarShader`. */
	uLensProbe: IUniform<number>;
}

/** How one node draws under the lens. */
export interface NodeLensing {
	lensed: boolean;
	second: boolean;
	/** Scene units to add to the node's radius for the view test: the lens
	 *  moves its stars by this much or less. Infinity: no bound. */
	reach: number;
}

/** Angle (rad) of a pixel of `camera`'s view, `heightPx` pixels high. */
export function pixelAngle(camera: PerspectiveCamera, heightPx: number): number {
	return (camera.fov * Math.PI) / 180 / camera.zoom / heightPx;
}

const hole = new Vector3();
const eye = new Vector3();

export class StarLensing {
	readonly uniforms: StarLensUniforms = {
		uLensHole: { value: new Vector3(0, 0, -1) },
		uLensRange: { value: 1 },
		uLensU: { value: 0 },
		uLensSetting: { value: new Vector2() },
		uLensShift: { value: 1 },
		uLensEdge: { value: 0 },
		uLensTable: { value: null },
		uLensProbe: { value: 0 }
	};
	private u = 0;
	private range = 0;
	/** Unit direction of the hole on the view axes of the node tests. */
	private readonly holeView = new Vector3();
	/** Half-angle about the hole inside which a node is lensed. */
	private cone = 0;
	/** The same for the secondary images. 0 while none can show in the view. */
	private secondCone = 0;

	/**
	 * Set the uniforms for this frame's camera. `heightPx`: the view's height
	 * in CSS pixels, `pixelRatio` device pixels each. Returns false where the
	 * lens moves no star by `EDGE_SHIFT_PX`: no node is lensed.
	 */
	frame(lens: StarLens, camera: PerspectiveCamera, heightPx: number, pixelRatio: number): boolean {
		// From the scene's own small numbers: the camera's and the hole's
		// places from the barycentre do not hold a Schwarzschild radius.
		hole.copy(lens.position).sub(camera.getWorldPosition(eye));
		this.range = hole.length();
		this.u = Math.min(lens.rsScene / this.range, IMAGE_U_MAX);
		const dot = pixelAngle(camera, heightPx);
		const pixel = dot / pixelRatio;
		const shift = EDGE_SHIFT_PX * pixel;
		// The primary of the point lens is `shift` from its source at this angle.
		this.cone = this.u > ALL_SKY_U ? Infinity : (2 * this.u) / shift - shift;
		if (this.cone <= 0) return false;
		this.secondCone = lens.secondImages ? SECOND_RINGS * Math.sqrt(2 * this.u) : 0;

		const uniforms = this.uniforms;
		uniforms.uLensHole.value.copy(hole).normalize();
		this.holeView.copy(hole).transformDirection(camera.matrixWorldInverse);
		// No secondary shows while its cone about the hole misses the cone through the view's corners.
		const corner = Math.atan(
			(Math.tan((camera.fov * Math.PI) / 360) / camera.zoom) * Math.hypot(1, camera.aspect)
		);
		const off = Math.acos(Math.min(Math.max(-this.holeView.z, -1), 1));
		if (off - corner > this.secondCone + 0.5 * MAX_DOT_PX * dot) this.secondCone = 0;
		uniforms.uLensRange.value = this.range;
		uniforms.uLensU.value = this.u;
		const edge = shadowAngle(1 / this.u);
		const px = edge / pixel;
		const t = Math.min(Math.max((px - TABLE_FROM_PX) / (TABLE_FULL_PX - TABLE_FROM_PX), 0), 1);
		uniforms.uLensSetting.value.set(t * t * (3 - 2 * t), 0.5 * DOT_PX * dot);
		uniforms.uLensShift.value = blueshiftFactor(1 / this.u);
		uniforms.uLensEdge.value = edge;
		if (t > 0) uniforms.uLensTable.value ??= imageTexture();
		return true;
	}

	/** How the node with this bounding sphere draws, after `frame` returned
	 *  true. `centre`: view axes, scene units. */
	node(centre: Vector3, radius: number, out: NodeLensing): NodeLensing {
		const distance = centre.length();
		let beta = 0;
		if (distance > radius) {
			const cos = centre.dot(this.holeView) / distance;
			beta = Math.max(Math.acos(Math.min(Math.max(cos, -1), 1)) - Math.asin(radius / distance), 0);
		}
		// A star nearer than the hole keeps its place.
		const behind = distance + radius > this.range;
		out.lensed = this.cone === Infinity || (behind && beta < this.cone);
		out.second = behind && beta < this.secondCone;
		out.reach = 0;
		if (out.lensed) {
			// Twice the point lens's shift covers the strong field's down to WIDE_SHIFT_U.
			const shift = Math.sqrt(beta * beta + 8 * this.u) - beta;
			out.reach = this.u > WIDE_SHIFT_U ? Infinity : distance * Math.tan(Math.min(shift, 1));
		}
		return out;
	}
}

/** `text` with its one `find` replaced. Throws where it has none or several. */
export function replaceOnce(text: string, find: string, replacement: string): string {
	const at = text.indexOf(find);
	if (at < 0 || text.indexOf(find, at + 1) >= 0) {
		throw new Error(`star lens: the star shader has not one "${find}"`);
	}
	return text.slice(0, at) + replacement + text.slice(at + find.length);
}

/** The star vertex shader with the lens. `probe`: see `lensStarShader`. */
export function lensVertexShader(vertex: string, image: StarImage, probe = false): string {
	let out = replaceOnce(
		vertex,
		'\nvoid main() {',
		/* glsl */ `
uniform vec3 uLensHole;
uniform float uLensRange;
uniform float uLensU;
uniform vec2 uLensSetting;
uniform float uLensShift;
uniform float uLensEdge;
uniform highp sampler2D uLensTable;
uniform int uLensProbe;
${BH_IMAGE_GLSL}
${BH_SHIFT_GLSL}
void main() {`
	);
	// A star behind the camera can have its image in front.
	out = replaceOnce(out, 'if (uDustShare > 0.0 && mv.z < 0.0) {', 'if (uDustShare > 0.0) {');
	out = replaceOnce(out, 'if (uCloudCount > 0 && mv.z < 0.0)', 'if (uCloudCount > 0)');
	const probeBlock = /* glsl */ `
	if (uLensProbe == 1) vColour = lensGain > 0.0 ? normalize(mv.xyz) : vec3(0.0);
	else if (uLensProbe == 2) vColour = vec3(lensGain / lensLight.a, lensLight.a, 1.0);
	else if (uLensProbe == 3) vColour = lensLight.rgb;
	else if (uLensProbe == 4) vColour = dustColour(colour, dust);
	else vColour = lensStar;
	gl_Position = vec4(
		(vec2(gl_VertexID % ${PROBE_SIZE}, gl_VertexID / ${PROBE_SIZE}) + 0.5) / ${PROBE_SIZE}.0 * 2.0 - 1.0,
		0.0, 1.0);
	gl_PointSize = 1.0;
	return;`;
	out = replaceOnce(
		out,
		'\tfloat above = max(uLimit - m, uFloor);',
		/* glsl */ `	float lensRange = max(length(mv.xyz), 1e-30);
	vec3 lensStar = mv.xyz / lensRange;
	// On the view axes of this draw: the camera can move after the uniforms are set.
	vec3 lensHole = normalize(mat3(viewMatrix) * uLensHole);
	float lensCos = dot(lensStar, lensHole);
	vec3 lensSide = lensStar - lensCos * lensHole;
	float lensSin = length(lensSide);
	// A star on the axis has no side of its own: any side serves.
	if (lensSin < 1e-7) {
		lensSide = normalize(
			cross(lensHole, abs(lensHole.x) < 0.5 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 1.0, 0.0)));
	} else {
		lensSide /= lensSin;
	}
	vec2 lensAngle;
	vec2 lensFlux;
	bhStarImages(
		uLensTable, uLensU, atan(lensSin, lensCos),
		vec3(uLensSetting.x, clamp(1.0 - uLensRange / lensRange, 0.0, 1.0), uLensSetting.y),
		lensAngle, lensFlux);
	${
		image === 'primary'
			? // Turned from the star's own direction, which a small turn keeps exact.
				`float lensGain = lensFlux.x;
	vec3 lensImage = cos(lensAngle.x) * lensStar
		+ sin(lensAngle.x) * (lensCos * lensSide - lensSin * lensHole);`
			: // The point lens puts a far source's secondary inside the shadow.
				`float lensGain = lensAngle.y > uLensEdge ? lensFlux.y : 0.0;
	vec3 lensImage = cos(lensAngle.y) * lensHole - sin(lensAngle.y) * lensSide;`
	}
	vec4 lensLight = bhBlueshift(dustColour(colour, dust), uLensShift);
	lensGain *= lensLight.a;
	mv.xyz = lensRange * lensImage;${probe ? probeBlock : ''}
	// The physical dot puts its light on the unshifted colour's luminance: give it the shifted one's.
	if (uPhysical) {
		lensGain *= max(dot(dustColour(colour, dust), ${LUMA_GLSL}), 1e-3)
			/ max(dot(lensLight.rgb, ${LUMA_GLSL}), 1e-3);
	}
	// A star with no image goes behind the camera, where the test below drops it.
	if (lensGain <= 0.0) mv.z = 1.0;
	m -= 2.5 * log2(max(lensGain, 1e-30)) * 0.30103;
	float above = max(uLimit - m, uFloor);`
	);
	return replaceOnce(
		out,
		'vColour = dustColour(colour, dust) * uTint',
		'vColour = lensLight.rgb * uTint'
	);
}

/**
 * Put the lens into a star material, draw or pick: its own program for each
 * image. `material.uniforms` must hold the lens's uniforms.
 *
 * `probe` makes a material for a check against the CPU: it draws row `i` of
 * a node at pixel `i` of a `PROBE_SIZE` target, and writes what
 * `uLensProbe` asks. 1: the image's unit direction on view axes, 0 for no
 * image. 2: (magnification, blueshift flux factor, 1). 3: the colour seen.
 * 4: the colour before the shift. 5: the star's own unit direction.
 */
export function lensStarShader(material: Material, image: StarImage, probe = false): void {
	chainShaderHook(material, `bh-star-${image}${probe ? '-probe' : ''}`, (shader) => {
		shader.vertexShader = lensVertexShader(shader.vertexShader, image, probe);
	});
}
