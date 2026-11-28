import { Vector3, type PerspectiveCamera } from 'three';
import type { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import type { BodyObjects } from '#lib/scene/types.ts';
import { EARTH_ID } from '#lib/constants.ts';
import { behindGround } from '#lib/scene/visibility/horizon.ts';

const _tmp = new Vector3();

/** Hide the marker past Earth's curve. */
export function updateUserLocationOcclusion(
	marker: CSS2DObject | null,
	bodyObjects: Map<string, BodyObjects>,
	camera: PerspectiveCamera
): void {
	if (!marker) return;
	const earth = bodyObjects.get(EARTH_ID);
	if (!earth?.mesh) return;
	// Earth-center → marker, scene-frame.
	_tmp.copy(marker.position).applyQuaternion(earth.mesh.quaternion);
	const ex = _tmp.x;
	const ey = _tmp.y;
	const ez = _tmp.z;
	// Earth-center → camera; the root is at the focus-relative place of Earth.
	const ep = earth.root.position;
	const cx = camera.position.x - ep.x;
	const cy = camera.position.y - ep.y;
	const cz = camera.position.z - ep.z;
	marker.visible = !behindGround(ex, ey, ez, cx, cy, cz);
}
