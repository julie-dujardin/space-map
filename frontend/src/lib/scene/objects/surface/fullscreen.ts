/** A mesh that draws a shader over a whole target. */
import { BufferAttribute, BufferGeometry, Mesh, type ShaderMaterial } from 'three';

const TRIANGLE = new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0]);

export const FULLSCREEN_VERTEX = /* glsl */ `
void main() {
	gl_Position = vec4( position.xy, 0.0, 1.0 );
}
`;

export function fullscreen(material: ShaderMaterial): Mesh {
	const geometry = new BufferGeometry();
	geometry.setAttribute('position', new BufferAttribute(TRIANGLE, 3));
	const mesh = new Mesh(geometry, material);
	mesh.frustumCulled = false;
	return mesh;
}
