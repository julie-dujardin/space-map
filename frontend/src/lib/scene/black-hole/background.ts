/**
 * What the hole quad shows along a bent ray. A background is GLSL that
 * defines `vec3 bhBackground(vec3 dir, float shift)`: linear HDR light from
 * the unit direction `dir` in world axes, with the uniforms it reads. `shift`
 * is the factor on the frequency of that light at the static observer
 * (`blueshiftFactor`); the test skies here draw as placed and ignore it. The
 * quad calls it with `BH_SHIFT_GLSL` in scope, once for each pixel and
 * outside any branch, so it may take derivatives: all but a `DrawnSky`.
 */
import { type CubeTexture, Euler, type IUniform, Matrix3, Matrix4, type Scene } from 'three';

export interface LensBackground {
	glsl: string;
	uniforms: Record<string, IUniform>;
	/** Sets the uniforms for the frame. The quad calls it from its own `update`. */
	update?(): void;
}

/** A sky that the scene has drawn unlensed by the time `renderOrder` comes.
 *  The quad draws its lensed image over it there, before anything else
 *  draws, and with no depth: the sky is behind all. The quad skips its
 *  `bhBackground` in the shadow, so it takes no derivatives: textures are
 *  read at an explicit level. */
export interface DrawnSky extends LensBackground {
	renderOrder: number;
}

const euler = new Euler();
const rotation = new Matrix4();

/** `cube` as `scene` draws it for `scene.background`: with the scene's
 *  background rotation and intensity of each frame. */
export function cubeBackground(cube: CubeTexture, scene: Scene): LensBackground {
	const uniforms = {
		uBhSky: { value: cube },
		uBhSkyRotation: { value: new Matrix3() },
		uBhSkyIntensity: { value: 1 }
	};
	return {
		uniforms,
		update() {
			// WebGLBackground's convention for a cube texture.
			const { x, y, z, order } = scene.backgroundRotation;
			uniforms.uBhSkyRotation.value.setFromMatrix4(
				rotation.makeRotationFromEuler(euler.set(-x, y, z, order))
			);
			uniforms.uBhSkyIntensity.value = scene.backgroundIntensity;
		},
		glsl: /* glsl */ `
			uniform samplerCube uBhSky;
			uniform mat3 uBhSkyRotation;
			uniform float uBhSkyIntensity;
			vec3 bhBackground(vec3 dir, float shift) {
				return texture(uBhSky, uBhSkyRotation * vec3(-dir.x, dir.yz)).rgb * uBhSkyIntensity;
			}
		`
	};
}

/** Half-width of a grid line of the test sky, rad. */
const GRID_LINE = 0.0015;
/** Grid cells in a radian: a line each 10°. */
const GRID_CELLS = 18 / Math.PI;

/**
 * A test sky: a line each 10° of longitude and latitude over a colour that
 * tells the direction (red +X, green +Y, blue +Z), and an HDR disc of 1.5° at
 * +X. Lines and disc have a width on the sky, so the lens squeezes them.
 */
export function gridBackground(): LensBackground {
	return {
		uniforms: {},
		glsl: /* glsl */ `
			// Share of a pixel under the nearest grid line of one axis. at: the
			// angle in cells; scale: radians on the sky to a cell; pixel: half
			// the pixel's span along that axis, rad.
			float bhGridLine(float at, float scale, float pixel) {
				const float LINE = ${GRID_LINE};
				float gap = abs(fract(at - 0.5) - 0.5) * scale;
				float line = clamp((LINE + pixel - gap) / (2.0 * pixel), 0.0, min(1.0, LINE / pixel));
				// A pixel that spans cells holds the lines' mean cover.
				return mix(min(2.0 * LINE / scale, 1.0), line, clamp(0.25 * scale / pixel, 0.0, 1.0));
			}
			vec3 bhBackground(vec3 dir, float shift) {
				const float CELLS = ${GRID_CELLS.toFixed(6)};
				float lat = asin(clamp(dir.y, -1.0, 1.0));
				float lon = atan(dir.z, dir.x);
				// Each axis has its own span from the direction's derivatives: the
				// lens squeezes one axis, and longitude itself jumps at ±180°.
				vec3 dx = dFdx(dir);
				vec3 dy = dFdy(dir);
				float flat2 = max(dir.x * dir.x + dir.z * dir.z, 1e-8);
				float cosLat = sqrt(flat2);
				float pixelLat = max(0.5 * (abs(dx.y) + abs(dy.y)) / cosLat, 1e-6);
				float pixelLon = max(
					0.5 * (abs(dir.x * dx.z - dir.z * dx.x) + abs(dir.x * dy.z - dir.z * dy.x)) / cosLat, 1e-6);
				float line = max(
					bhGridLine(lat * CELLS, 1.0 / CELLS, pixelLat),
					bhGridLine(lon * CELLS, cosLat / CELLS, pixelLon));
				vec3 colour = 0.04 + 0.22 * (0.5 + 0.5 * dir);
				colour = mix(colour, vec3(0.7), line);
				float pixel = max(0.25 * length(fwidth(dir)), 1e-6);
				float disc = 1.0 - smoothstep(0.026 - pixel, 0.026 + pixel, acos(clamp(dir.x, -1.0, 1.0)));
				// A pixel wider than the disc holds its share of the pixel.
				disc *= min(1.0, 0.026 * 0.026 / (pixel * pixel));
				return colour + 8.0 * disc;
			}
		`
	};
}
