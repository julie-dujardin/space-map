/**
 * The mark that lies on the ground toward a neighbouring panorama: a chevron
 * on a dark ringed disc, which brings its own background to pale ground, dark
 * ground and the void of a partial mosaic. Drawn from distance fields, so its
 * edges stay sharp at any zoom.
 */

import {
	CustomBlending,
	Mesh,
	OneFactor,
	OneMinusSrcAlphaFactor,
	PlaneGeometry,
	ShaderMaterial
} from 'three';

/** The mark fits this circle; the plane past it holds the shadow. */
export const MARK_RADIUS = 1;
const PLANE_SIZE = 2.6;
const HOVER_SCALE = 1.1;

const VERTEX = /* glsl */ `
	varying vec2 at;
	void main() {
		at = vec2(position.x, -position.z);
		gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
	}
`;

const FRAGMENT = /* glsl */ `
	varying vec2 at;
	uniform bool hovered;

	float inside(float d) {
		float pixel = max(length(vec2(dFdx(d), dFdy(d))), 1e-4);
		return clamp(0.5 - d / pixel, 0.0, 1.0);
	}

	/** Colours are premultiplied. */
	vec4 paint(vec4 under, vec3 color, float alpha) {
		return vec4(color, 1.0) * alpha + under * (1.0 - alpha);
	}

	float segment(vec2 p, vec2 a, vec2 b) {
		vec2 pa = p - a, ba = b - a;
		return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0));
	}

	void main() {
		vec3 dark = vec3(0.0);
		// The minimap's yellow.
		vec3 ink = hovered ? vec3(0.98, 0.8, 0.082) : vec3(1.0);
		float disc = length(at) - 0.95;
		float chevron = segment(vec2(abs(at.x), at.y), vec2(0.0, 0.52), vec2(0.42, -0.32)) - 0.12;
		vec4 c = vec4(dark, 0.3 * (1.0 - smoothstep(0.0, 0.25, disc)));
		c = paint(c, dark, 0.5 * inside(disc));
		c = paint(c, ink, 0.9 * inside(abs(disc + 0.035) - 0.035));
		gl_FragColor = paint(c, ink, inside(chevron));
	}
`;

/** Points along -Z, flat on the plane y = 0. */
export class ArrowMark extends Mesh<PlaneGeometry, ShaderMaterial> {
	constructor() {
		super(
			new PlaneGeometry(PLANE_SIZE, PLANE_SIZE).rotateX(-Math.PI / 2),
			new ShaderMaterial({
				uniforms: { hovered: { value: false } },
				vertexShader: VERTEX,
				fragmentShader: FRAGMENT,
				transparent: true,
				depthWrite: false,
				blending: CustomBlending,
				blendSrc: OneFactor,
				blendDst: OneMinusSrcAlphaFactor
			})
		);
	}

	set hovered(on: boolean) {
		this.material.uniforms.hovered.value = on;
		this.scale.setScalar(on ? HOVER_SCALE : 1);
	}

	dispose(): void {
		this.geometry.dispose();
		this.material.dispose();
	}
}
