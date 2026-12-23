import { Texture, type WebGLRenderer } from 'three';
import { describe, expect, it, vi } from 'vitest';
import { defaultSceneSettings, setSceneSettings } from '#lib/scene/settings.svelte.ts';
import { filterAnisotropic, syncAnisotropy } from './anisotropy';

function rendererHolding(texture: Texture) {
	const texParameterf = vi.fn();
	const renderer = {
		getContext: () => ({ texParameterf, TEXTURE_2D: 1, TEXTURE_2D_ARRAY: 2 }),
		extensions: { get: () => ({ TEXTURE_MAX_ANISOTROPY_EXT: 3 }) },
		capabilities: { getMaxAnisotropy: () => 8 },
		properties: { get: (t: Texture) => (t === texture ? { __webglTexture: {} } : {}) },
		state: { bindTexture: vi.fn() }
	} as unknown as WebGLRenderer;
	return { renderer, texParameterf };
}

describe('syncAnisotropy', () => {
	it('reaches the textures of each map on the page', () => {
		const textures = [new Texture(), new Texture()];
		textures.forEach(filterAnisotropic);
		setSceneSettings({
			...defaultSceneSettings(),
			graphicsQuality: 'custom',
			graphicsCustom: { anisotropy: 16 }
		});
		for (const { renderer, texParameterf } of textures.map(rendererHolding)) {
			syncAnisotropy(renderer);
			expect(texParameterf.mock.calls).toEqual([[1, 3, 8]]);
		}
		setSceneSettings(defaultSceneSettings());
	});
});
