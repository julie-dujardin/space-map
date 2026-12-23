import { DataArrayTexture, type Texture, type WebGLRenderer } from 'three';
import { currentGraphics } from '#lib/scene/graphics.ts';

const filtered = new Set<WeakRef<Texture>>();

/**
 * Give a map of a globe or a ring the anisotropy the reader chose, now and
 * after each change; three clamps it to the device's limit. Towards the limb a
 * pixel covers many more map pixels along the view than across it, and on the
 * map also east-west by 1 / cos φ. It has an effect only on a texture with a
 * mipmap filter.
 */
export function filterAnisotropic(texture: Texture): void {
	texture.anisotropy = currentGraphics().anisotropy;
	const ref = new WeakRef(texture);
	filtered.add(ref);
	texture.addEventListener('dispose', () => filtered.delete(ref));
}

/** Bring the textures already on the GPU to the option's value. Set on the GL
 *  texture itself: three would upload the image again, which may be gone. */
export function syncAnisotropy(renderer: WebGLRenderer): void {
	const { anisotropy } = currentGraphics();
	const gl = renderer.getContext() as WebGL2RenderingContext;
	const extension = renderer.extensions.get('EXT_texture_filter_anisotropic') as {
		TEXTURE_MAX_ANISOTROPY_EXT: number;
	} | null;
	if (!extension) return;
	const value = Math.min(anisotropy, renderer.capabilities.getMaxAnisotropy());
	for (const ref of filtered) {
		const texture = ref.deref();
		if (!texture) {
			filtered.delete(ref);
			continue;
		}
		if (texture.anisotropy === anisotropy) continue;
		texture.anisotropy = anisotropy;
		const { __webglTexture: held } = renderer.properties.get(texture) as {
			__webglTexture?: WebGLTexture;
		};
		if (!held) continue;
		const target = texture instanceof DataArrayTexture ? gl.TEXTURE_2D_ARRAY : gl.TEXTURE_2D;
		renderer.state.bindTexture(target, held);
		gl.texParameterf(target, extension.TEXTURE_MAX_ANISOTROPY_EXT, value);
	}
}
