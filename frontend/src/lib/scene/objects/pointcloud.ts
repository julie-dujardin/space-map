import {
	BufferAttribute,
	BufferGeometry,
	CanvasTexture,
	Color,
	Float32BufferAttribute,
	Points,
	PointsMaterial,
	Sphere,
	Vector3
} from 'three';
import type { PositionedBody } from '#lib/types/objects.ts';
import { keepOutOfMeter } from '#lib/scene/exposure/decorative.ts';

const F32_MAX = 3.4028235e38;

/** After clouds and atmosphere so they don't paint over the dots; before
 *  trails so every orbit line draws over them. */
export const POINT_CLOUD_RENDER_ORDER = 2.5;

// Point-cloud dots read directly as the body's halo colour under ACES; scale
// down so they render as a darker shade rather than matching the halo.
function overlayColor(color: string): Color {
	return new Color(color).multiplyScalar(0.5);
}

export function makeCircleTexture(): CanvasTexture {
	const size = 32;
	const canvas = document.createElement('canvas');
	canvas.width = size;
	canvas.height = size;
	const ctx = canvas.getContext('2d')!;
	ctx.beginPath();
	ctx.arc(size / 2, size / 2, size / 2 - 2, 0, Math.PI * 2);
	ctx.fillStyle = '#aaaaaa';
	ctx.globalAlpha = 0.3;
	ctx.fill();
	return new CanvasTexture(canvas);
}

/** Screen-space point size for asteroid clouds. Smaller on phones so the
 *  1.3M-asteroid main belt doesn't swamp the planets. 768px matches the
 *  breakpoint used elsewhere (DetailDrawer). */
export function asteroidPointSize(): number {
	if (typeof window === 'undefined') return 3;
	return window.matchMedia('(max-width: 768px)').matches ? 2 : 3;
}

export function makePointCloud(
	bodies: PositionedBody[],
	texture: CanvasTexture,
	color: string,
	basisPos: [number, number, number] = [0, 0, 0],
	size: number = 4,
	colorForBody: ((body: PositionedBody) => string) | null = null
): Points {
	// A body with no place, or with one a float32 cannot hold, has no dot.
	const valid: { body: PositionedBody; at: [number, number, number] }[] = [];
	for (const body of bodies) {
		const at = body.position;
		if (at && Math.max(Math.abs(at[0]), Math.abs(at[1]), Math.abs(at[2])) <= F32_MAX) {
			valid.push({ body, at });
		}
	}
	const positions = new Float32Array(valid.length * 3);
	const colors = colorForBody ? new Float32Array(valid.length * 3) : null;
	const tmp = colors ? new Color() : null;
	for (let i = 0; i < valid.length; i++) {
		const { body: b, at } = valid[i];
		positions[i * 3] = at[0] - basisPos[0];
		positions[i * 3 + 1] = at[1] - basisPos[1];
		positions[i * 3 + 2] = at[2] - basisPos[2];
		if (colors && tmp && colorForBody) {
			tmp.set(colorForBody(b));
			colors[i * 3] = tmp.r;
			colors[i * 3 + 1] = tmp.g;
			colors[i * 3 + 2] = tmp.b;
		}
	}
	const geometry = new BufferGeometry();
	geometry.setAttribute('position', new Float32BufferAttribute(positions, 3));
	if (colors) geometry.setAttribute('color', new Float32BufferAttribute(colors, 3));
	const material = new PointsMaterial({
		map: texture,
		// vertexColors path: material color is the 0.5 dim multiplier (vColor * 0.5).
		color: colors ? new Color(0.5, 0.5, 0.5) : overlayColor(color),
		vertexColors: !!colors,
		transparent: true,
		size,
		sizeAttenuation: false,
		depthTest: true,
		depthWrite: false
	});
	keepOutOfMeter(material);
	const points = new Points(geometry, material);
	points.frustumCulled = false; // visibility managed by context-manager thresholds
	points.renderOrder = POINT_CLOUD_RENDER_ORDER;
	return points;
}

/**
 * A moon group's dots, one per moon in list order so the per-frame write can
 * index them by moon. A moon with no place is a NaN vertex, which draws
 * nothing. three still sizes a transparent-sorted or raycast geometry from
 * its vertices, and NaN would poison that, so the sphere is fixed and spans
 * everything.
 */
export function setMoonPositions(
	points: Points,
	moons: PositionedBody[],
	basisPos: readonly [number, number, number]
): void {
	const positions = new Float32Array(moons.length * 3);
	for (let i = 0; i < moons.length; i++) {
		const at = moons[i].position;
		positions[i * 3] = at ? at[0] - basisPos[0] : NaN;
		positions[i * 3 + 1] = at ? at[1] - basisPos[1] : NaN;
		positions[i * 3 + 2] = at ? at[2] - basisPos[2] : NaN;
	}
	points.geometry.setAttribute('position', new Float32BufferAttribute(positions, 3));
	points.geometry.boundingSphere = new Sphere(new Vector3(), Infinity);
}

/**
 * Points object backed by a caller-owned Float32Array kept for its lifetime:
 * callers mutate it in place and set `position.needsUpdate = true` so
 * Three.js reuses the same VBO (`bufferSubData`) instead of a fresh one.
 * `drawCount` sets the initial draw range; update via geometry.setDrawRange().
 */
export function makePointCloudFromBuffer(
	positions: Float32Array,
	drawCount: number,
	texture: CanvasTexture,
	color: string,
	size: number = 4,
	colors: Float32Array | null = null
): Points {
	const geometry = new BufferGeometry();
	geometry.setAttribute('position', new BufferAttribute(positions, 3));
	if (colors) geometry.setAttribute('color', new BufferAttribute(colors, 3));
	geometry.setDrawRange(0, drawCount);
	const material = new PointsMaterial({
		map: texture,
		color: colors ? new Color(0.5, 0.5, 0.5) : overlayColor(color),
		vertexColors: !!colors,
		transparent: true,
		size,
		sizeAttenuation: false,
		depthTest: true,
		depthWrite: false
	});
	keepOutOfMeter(material);
	const points = new Points(geometry, material);
	points.frustumCulled = false;
	points.renderOrder = POINT_CLOUD_RENDER_ORDER;
	return points;
}
