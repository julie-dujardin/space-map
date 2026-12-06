/**
 * A star's photosphere under a black hole's lens: the half of the sphere that
 * faces the camera, each vertex at an image of it by the lens of the star
 * points (`lens.ts`). The primary image and the secondary are two materials
 * on one grid. The lens takes the vertex's own distance: the far-source lens
 * with its ring scaled by `1 − hole distance / vertex distance`, which is the
 * point lens of a source at a finite distance. A vertex nearer than the hole
 * keeps its place, and has no secondary image.
 *
 * A point of the star on the line from the camera through the hole has a ring
 * for its image, which no triangle can hold. So the vertices are a polar grid
 * on the disc of the star about the point where that line enters the star,
 * and the vertex shader lifts the grid onto the sphere. The rings of the grid
 * then go to rings about the hole. A vertex past the limb moves onto it. The
 * grid has no centre: the image of the disc inside its first ring, `GRID_FROM`
 * star radii wide, is a ring.
 *
 * An image thinner than a pixel draws as dashes. Where the image of the
 * star's chord on a vertex's line from the hole's line is under
 * `MIN_IMAGE_PX`, the vertex is moved to widen it to that and its light is
 * dimmed by the same factor, so the tips of an arc fade out. The primary
 * grows away from the hole and the secondary toward it: the two halves of a
 * ring do not cover each other.
 *
 * The far side of the star is not drawn.
 */
import {
	BufferAttribute,
	BufferGeometry,
	DoubleSide,
	type IUniform,
	ShaderMaterial,
	Vector3
} from 'three';
import { BH_IMAGE_GLSL } from '#lib/scene/black-hole/image-glsl.ts';
import { replaceOnce, type StarImage, type StarLensUniforms } from './lens';

/** Spokes of the grid. A ring about the hole is drawn with this many sides:
 *  0.1 px off a circle 750 px in radius. */
export const GRID_SPOKES = 192;
/** Radius of the first ring, star radii. */
export const GRID_FROM = 1e-4;
/** The last ring: a grid about a point of the limb covers the disc. */
const GRID_TO = 2;
/** Each ring is this much wider than the one before: the lens bends the
 *  image of what is about the line at every scale. */
const GRID_GROWTH = 1.05;

/** Radii of the grid's rings, star radii. */
export function gridRings(): number[] {
	const rings: number[] = [];
	for (let radius = GRID_FROM; radius < GRID_TO; radius *= GRID_GROWTH) rings.push(radius);
	rings.push(GRID_TO);
	return rings;
}

let grid: BufferGeometry | null = null;

/** The polar grid, one for the app: `grid` is a vertex's radius (star radii)
 *  and angle. */
export function starGridGeometry(): BufferGeometry {
	if (grid) return grid;
	const rings = gridRings();
	const n = GRID_SPOKES;
	const at = new Float32Array(rings.length * n * 2);
	const index: number[] = [];
	rings.forEach((radius, i) => {
		for (let j = 0; j < n; j++) {
			at.set([radius, (2 * Math.PI * j) / n], (i * n + j) * 2);
			if (i === 0) continue;
			const a = i * n + j;
			const b = i * n + ((j + 1) % n);
			index.push(a - n, a, b, a - n, b, b - n);
		}
	});
	grid = new BufferGeometry();
	grid.setAttribute('grid', new BufferAttribute(at, 2));
	// three takes the vertex count from `position`.
	grid.setAttribute('position', new BufferAttribute(new Float32Array(rings.length * n * 3), 3));
	grid.setIndex(new BufferAttribute(new Uint16Array(index), 1));
	return grid;
}

/** Free the grid. The next lensed star builds it again. */
export function disposeStarGrid(): void {
	grid?.dispose();
	grid = null;
}

/** A star's own uniforms under the lens: its two images share them. */
export interface SurfaceLensUniforms {
	/** Unit direction of the hole. All of these are from the camera, on the
	 *  scene's axes: the shader turns them to the view of its draw. */
	uLensAxis: IUniform<Vector3>;
	uStarCentre: IUniform<Vector3>;
	/** The grid's centre from the star's centre, across the line of sight. */
	uStarEntry: IUniform<Vector3>;
	/** The star's centre from the hole's line, and its distance along it. */
	uStarSide: IUniform<Vector3>;
	uStarAlong: IUniform<number>;
	uStarRadius: IUniform<number>;
	/** `MIN_IMAGE_PX` as an angle. */
	uLensThin: IUniform<number>;
	/** The photosphere's colour as the camera sees it. */
	uColor: IUniform<Vector3>;
	/** The photosphere's mean luminance (cd/m²) as the camera sees it. The
	 *  physical exposure takes the light from it, not from `uColor`. */
	uLuminance: IUniform<number>;
}

export function surfaceLensUniforms(): SurfaceLensUniforms {
	return {
		uLensAxis: { value: new Vector3(0, 0, -1) },
		uStarCentre: { value: new Vector3(0, 0, -1) },
		uStarEntry: { value: new Vector3() },
		uStarSide: { value: new Vector3() },
		uStarAlong: { value: 1 },
		uStarRadius: { value: 1 },
		uLensThin: { value: 0 },
		uColor: { value: new Vector3(1, 1, 1) },
		uLuminance: { value: 0 }
	};
}

const sight = new Vector3();
const X_AXIS = new Vector3(1, 0, 0);
const Y_AXIS = new Vector3(0, 1, 0);

/**
 * Set a star's uniforms for a frame, in doubles: the differences here are
 * small beside the star's distance. `centre`: the star from the camera,
 * `axis`: the unit direction of the hole, both on the scene's axes.
 *
 * The grid's centre is where the hole's line enters the star, else the point
 * of the limb nearest that line.
 */
export function setSurfaceLens(
	uniforms: SurfaceLensUniforms,
	centre: Vector3,
	axis: Vector3,
	radius: number
): void {
	const along = centre.dot(axis);
	const side = uniforms.uStarSide.value.copy(centre).addScaledVector(axis, -along);
	uniforms.uLensAxis.value.copy(axis);
	uniforms.uStarCentre.value.copy(centre);
	uniforms.uStarAlong.value = along;
	uniforms.uStarRadius.value = radius;
	const entry = uniforms.uStarEntry.value.copy(side).negate();
	const off2 = side.lengthSq();
	const hit = along > 0 && off2 < radius * radius;
	if (hit) entry.addScaledVector(axis, -Math.sqrt(radius * radius - off2));
	sight.copy(centre).normalize();
	entry.addScaledVector(sight, -entry.dot(sight));
	const length = entry.length();
	if (hit) return;
	// A line through the star's centre from behind has no nearest point of the limb.
	if (length > 0) entry.multiplyScalar(radius / length);
	else entry.crossVectors(sight, Math.abs(sight.x) < 0.5 ? X_AXIS : Y_AXIS).setLength(radius);
}

/** The least width (device px) of an image across the rings about the hole. */
export const MIN_IMAGE_PX = 2;

/** The vertex of the grid at `radius` (star radii) and `angle`, from the
 *  star's centre: the vertex shader's code, for the tests. Null past the limb. */
export function gridVertex(
	{ uStarCentre, uStarEntry, uStarRadius }: SurfaceLensUniforms,
	radius: number,
	angle: number
): Vector3 | null {
	const line = uStarCentre.value.clone().normalize();
	const e1 = new Vector3().crossVectors(line, Math.abs(line.x) < 0.5 ? X_AXIS : Y_AXIS).normalize();
	const e2 = new Vector3().crossVectors(line, e1);
	const q = uStarEntry.value
		.clone()
		.addScaledVector(e1, radius * uStarRadius.value * Math.cos(angle))
		.addScaledVector(e2, radius * uStarRadius.value * Math.sin(angle));
	const m = q.length() / uStarRadius.value;
	if (m > 1) return null;
	return q.addScaledVector(line, -uStarRadius.value * Math.sqrt(1 - m * m));
}

/**
 * The photosphere material `plain` for the grid under the lens, drawing one
 * image: its uniforms, the lens's and the star's own `star`
 * (`setSurfaceLens`), whose `uColor` and `uLuminance` have the blueshift.
 */
export function lensSurfaceMaterial(
	plain: ShaderMaterial,
	lens: StarLensUniforms,
	star: SurfaceLensUniforms,
	image: StarImage
): ShaderMaterial {
	const main = plain.vertexShader.indexOf('void main() {');
	if (main < 0) throw new Error('star lens: the photosphere shader has no main');
	const vertex = /* glsl */ `${plain.vertexShader.slice(0, main)}
		uniform vec3 uLensAxis;
		uniform vec3 uStarCentre;
		uniform vec3 uStarEntry;
		uniform vec3 uStarSide;
		uniform float uStarAlong;
		uniform float uStarRadius;
		uniform float uLensThin;
		uniform float uLensRange;
		uniform float uLensU;
		uniform vec2 uLensSetting;
		uniform highp sampler2D uLensTable;
		attribute vec2 grid;
		varying float vLensCut;
		varying float vLensReach;
		varying float vLensWidth;
		varying vec3 vLensRay;
		${BH_IMAGE_GLSL}
		// x: the image's angle from the hole's centre, toward the source's side.
		// y: the turn that takes a source at beta to it, small where the lens
		// is weak.
		vec2 lensImage(float beta, float reach) {
			vec2 angle;
			vec2 flux;
			// The flux is not used: the image's area holds it.
			bhStarImages(
				uLensTable, uLensU, beta, vec3(uLensSetting.x, reach, 1e-6), angle, flux);
			#ifdef LENS_SECOND
				return vec2(-angle.y, -beta - angle.y);
			#else
				return vec2(beta + angle.x, angle.x);
			#endif
		}
		void main() {
			vec3 sight = normalize(uStarCentre);
			vec3 e1 = normalize(cross(sight, abs(sight.x) < 0.5 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 1.0, 0.0)));
			vec3 e2 = cross(sight, e1);
			vec3 q = uStarEntry + grid.x * uStarRadius * (cos(grid.y) * e1 + sin(grid.y) * e2);
			float m = length(q) / uStarRadius;
			// A triangle with every vertex past the limb is not drawn.
			vLensCut = m >= 1.0 ? 1.0 : 0.0;
			if (m > 1.0) q /= m;
			vec3 rel = q - uStarRadius * sqrt(max(1.0 - min(m * m, 1.0), 0.0)) * sight;
			mat3 toView = mat3(viewMatrix);
			vNormalView = toView * rel / uStarRadius;
			vViewDir = -normalize(toView * (uStarCentre + rel));
			vWorldPos = cameraPosition + uStarCentre + rel;
			// From the hole's line, as two small terms: the star is far and near the line.
			vec3 side = uStarSide + rel - dot(rel, uLensAxis) * uLensAxis;
			float along = uStarAlong + dot(rel, uLensAxis);
			float lensSin = length(side);
			float lensRange = max(length(vec2(lensSin, along)), 1e-30);
			side = lensSin > 0.0 ? side / lensSin : e1;
			vec3 own = (along * uLensAxis + lensSin * side) / lensRange;
			vLensReach = clamp(1.0 - uLensRange / lensRange, 0.0, 1.0);
			vec2 seen = lensImage(atan(lensSin, along), vLensReach);
			// The image's width on this vertex's line, over the least: a fragment
			// dims by it, so one thin vertex of a wide triangle darkens a pixel.
			vLensWidth = 1.0;
			if (uLensThin > 0.0 && vLensReach > 0.0 && uStarAlong > 0.0) {
				// The ends of the star's chord on this vertex's line from the hole's line.
				float middle = dot(uStarSide, side);
				float halfChord = sqrt(max(
					uStarRadius * uStarRadius - dot(uStarSide, uStarSide) + middle * middle, 0.0));
				float chordFrom =
					lensImage(max(middle - halfChord, 0.0) / uStarAlong, vLensReach).x;
				float chordTo = lensImage(max(middle + halfChord, 0.0) / uStarAlong, vLensReach).x;
				float width = abs(chordTo - chordFrom);
				vLensWidth = width / uLensThin;
				// From the end nearest the hole's line, whose image is nearest the ring.
				seen.y += clamp(
					max(uLensThin / max(width, 1e-30) - 1.0, 0.0) * (seen.x - chordFrom),
					-uLensThin, uLensThin);
			}
			// Turned from the vertex's own direction, which a small turn keeps exact.
			vLensRay = cos(seen.y) * own
				+ sin(seen.y) * (along * side - lensSin * uLensAxis) / lensRange;
			gl_Position = projectionMatrix * vec4(toView * (lensRange * vLensRay), 1.0);
			#include <logdepthbuf_vertex>
		}
	`;
	const fragment = replaceOnce(
		replaceOnce(
			plain.fragmentShader,
			'vec3 hdr = uColor',
			'vec3 hdr = min(vLensWidth, 1.0) * uColor'
		),
		'void main() {',
		/* glsl */ `uniform vec3 uLensAxis;
			uniform float uLensEdge;
			varying float vLensCut;
			varying float vLensReach;
			varying float vLensWidth;
			varying vec3 vLensRay;
			void main() {
				vec3 lensRay = normalize(vLensRay);
				// What is behind the hole has no image inside the shadow.
				bool lensShadow = vLensReach > 0.0
					&& atan(length(cross(lensRay, uLensAxis)), dot(lensRay, uLensAxis)) < uLensEdge;
				if (vLensCut > 0.999 || lensShadow) discard;`
	);
	return new ShaderMaterial({
		uniforms: { ...plain.uniforms, ...lens, ...star },
		defines: image === 'secondary' ? { LENS_SECOND: 1 } : {},
		vertexShader: vertex,
		fragmentShader: fragment,
		// An image can turn a triangle over.
		side: DoubleSide,
		forceSinglePass: true
	});
}
