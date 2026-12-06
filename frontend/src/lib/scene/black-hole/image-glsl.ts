/**
 * The images of a far point source in GLSL, for vertex shaders, and the
 * texture they read. `tableImages` in `image-table.ts` is the same code on
 * the CPU, and `starImages` there is the reference.
 *
 * The table is RGBA32F read with `texelFetch` and filtered in the shader:
 * no filtering extension, and exact weights.
 */
import { ClampToEdgeWrapping, DataTexture, FloatType, NearestFilter, RGBAFormat } from 'three';
import { glslFloat as f } from '#lib/scene/dust/glsl.ts';
import { IMAGE_COLUMNS, IMAGE_ROWS, IMAGE_U_MAX, imageTable } from './image-table.ts';

let texture: DataTexture | null = null;

/** The image table as a texture. One for the app, never disposed. */
export function imageTexture(): DataTexture {
	if (texture) return texture;
	texture = new DataTexture(imageTable(), IMAGE_COLUMNS, IMAGE_ROWS, RGBAFormat, FloatType);
	texture.magFilter = texture.minFilter = NearestFilter;
	texture.wrapS = texture.wrapT = ClampToEdgeWrapping;
	texture.needsUpdate = true;
	return texture;
}

export const BH_IMAGE_GLSL = /* glsl */ `
// The image table at a source angle beta for an observer at u = 1 / r.
vec4 bhImageRead(highp sampler2D table, float u, float beta) {
	float ring = sqrt(2.0 * u);
	float fx = beta * (${f(Math.PI)} + ring) / (max(beta + ring, 1e-30) * ${f(Math.PI)})
		* ${f(IMAGE_COLUMNS - 1)};
	float fy = asin(sqrt(min(u * ${f(1 / IMAGE_U_MAX)}, 1.0))) * ${f((2 / Math.PI) * (IMAGE_ROWS - 1))};
	ivec2 at = ivec2(min(fx, ${f(IMAGE_COLUMNS - 2)}), min(fy, ${f(IMAGE_ROWS - 2)}));
	vec2 share = vec2(fx, fy) - vec2(at);
	vec4 low = mix(texelFetch(table, at, 0), texelFetch(table, at + ivec2(1, 0), 0), share.x);
	vec4 high = mix(
		texelFetch(table, at + ivec2(0, 1), 0), texelFetch(table, at + ivec2(1, 1), 0), share.x);
	return mix(low, high, share.y);
}

// Both images of a point source for a static observer at u = 1 / r.
// beta: angle of the source from the hole's centre, 0 to π.
// setting: (share of the table's correction, share of the lens that the
// source is behind, angle of the source's drawn radius).
// angle: the primary's angle from the source, away from the hole, and the
// secondary's from the hole's centre, on its far side. Each is small where
// the lens is weak: a GPU's sine and arctangent are not exact to a float.
// magnification: each image's flux over the source's, for a source farther
// from the axis by its drawn radius: finite on the axis, 1 and 0 with no lens.
void bhStarImages(
	highp sampler2D table, float u, float beta, vec3 setting,
	out vec2 angle, out vec2 magnification
) {
	float ring2 = 2.0 * u * setting.y;
	// (β/2) · cot(β/2) on the primary's ring: the weak field at any angle from the hole.
	float h = 0.5 * beta;
	float squeezed = ring2 * (h < 0.05 ? 1.0 - h * h / 3.0 : h * cos(h) / sin(h));
	float root = sqrt(beta * beta + 4.0 * squeezed);
	// The point lens: the primary is this far past the source.
	float past = 2.0 * squeezed / max(beta + root, 1e-30);
	vec2 theta = vec2(
		0.5 * (beta + root), 2.0 * ring2 / max(beta + sqrt(beta * beta + 4.0 * ring2), 1e-30));
	angle = vec2(past, theta.y);
	float wide = sqrt(beta * beta + setting.z * setting.z);
	vec2 soft = vec2(
		0.5 * (wide + sqrt(wide * wide + 4.0 * squeezed)),
		2.0 * ring2 / max(wide + sqrt(wide * wide + 4.0 * ring2), 1e-30));
	vec2 q = vec2(squeezed / max(soft.x * soft.x, 1e-30), soft.y * soft.y / max(ring2, 1e-30));
	// Flux times the source's angle.
	vec2 lever = soft * vec2(1.0, q.y) / (1.0 + q);
	float share = setting.x * setting.y;
	if (share > 0.0) {
		vec4 fix = bhImageRead(table, u, beta);
		angle += theta * share * fix.xz;
		lever *= 1.0 + share * (fix.yw * (1.0 - u) - 1.0);
	}
	float sinBeta = sin(beta);
	magnification = lever / vec2(wide, sqrt(sinBeta * sinBeta + setting.z * setting.z));
}
`;
