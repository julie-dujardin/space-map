import {
	BoxGeometry,
	DepthTexture,
	Group,
	type Material,
	Matrix4,
	Mesh,
	MeshStandardMaterial,
	PerspectiveCamera,
	Vector3,
	type WebGLRenderer
} from 'three';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CASCADES } from '#lib/scene/lod/shadow-cascades.ts';
import { SiteShadow, type SiteShadowView, freeCasters, shadowCasters } from './site-shadow';

function tileOf(...names: string[]): Group {
	const tile = new Group();
	for (const name of names) {
		const mesh = new Mesh(new BoxGeometry(10, 10, 10), new MeshStandardMaterial({ name }));
		mesh.castShadow = name === 'walls';
		mesh.position.x = 7;
		tile.add(mesh);
	}
	return tile;
}

describe('SiteShadow', () => {
	const render = vi.fn();
	const renderer = {
		autoClear: true,
		getRenderTarget: () => null,
		setRenderTarget: vi.fn(),
		clear: vi.fn(),
		render
	} as unknown as WebGLRenderer;
	let shadow: SiteShadow;
	let view: SiteShadowView;
	const draws = (change: Partial<SiteShadowView> = {}) => {
		render.mockClear();
		shadow.update(renderer, { ...view, ...change });
		return render.mock.calls.length;
	};

	beforeEach(() => {
		shadow = new SiteShadow();
		view = {
			size: 1024,
			site: new Matrix4(),
			sun: new Vector3(1, 1, 1).normalize(),
			eye: new Vector3(0, 2, 50),
			sky: new Vector3(),
			camera: new PerspectiveCamera(60, 1.6),
			nearest: 2,
			tiles: [{ casters: shadowCasters(tileOf('walls')), box: [0, 0, -5, 12, 10, 5] }],
			materials: [new MeshStandardMaterial()]
		};
	});

	it('casts by the meshes that are to, where the tile has them', () => {
		const casters = shadowCasters(tileOf('photo', 'walls'));
		expect(casters).toHaveLength(1);
		expect(casters[0].matrix.elements[12]).toBe(7);
	});

	it('draws its maps once, until the view leaves one', () => {
		expect(draws()).toBe(CASCADES);
		expect(draws({ eye: new Vector3(0.1, 2, 50) })).toBe(0);
		const moved = draws({ eye: new Vector3(40, 2, 50) });
		expect(moved).toBeGreaterThan(0);
		expect(moved).toBeLessThan(CASCADES);
	});

	it('draws them again when the Sun or what casts has changed', () => {
		draws();
		expect(draws({ sun: new Vector3(1, 1.00001, 1).normalize() })).toBe(0);
		expect(draws({ sun: new Vector3(1, 1.01, 1).normalize() })).toBe(CASCADES);
		view.tiles.push({ casters: shadowCasters(tileOf('walls')), box: [0, 0, 0, 12, 10, 5] });
		expect(draws()).toBe(CASCADES);
	});

	it('draws nothing at night, or with nothing to cast', () => {
		expect(draws({ sun: new Vector3(1, -0.01, 0).normalize() })).toBe(0);
		expect(draws({ tiles: [{ casters: [], box: [0, 0, 0, 1, 1, 1] }] })).toBe(0);
	});

	it('leaves a depth texture bound where it draws no maps', () => {
		const material = view.materials[0];
		const shader = { uniforms: {} as Record<string, { value: unknown }>, fragmentShader: '' };
		draws({ sun: new Vector3(1, -0.01, 0).normalize() });
		material.onBeforeCompile(shader as never, renderer);
		const map = shader.uniforms.uSiteShadowMap;
		expect(map.value).toBeInstanceOf(DepthTexture);
		draws();
		shadow.rest();
		expect(map.value).toBeInstanceOf(DepthTexture);
	});

	it('frees its maps at night, and draws them again after', () => {
		const material = view.materials[0];
		const shader = { uniforms: {} as Record<string, { value: unknown }>, fragmentShader: '' };
		draws();
		material.onBeforeCompile(shader as never, renderer);
		const freed = vi.fn();
		(shader.uniforms.uSiteShadowMap.value as DepthTexture).addEventListener('dispose', freed);
		draws({ sun: new Vector3(1, -0.01, 0).normalize() });
		expect(freed).toHaveBeenCalled();
		expect(draws()).toBe(CASCADES);
	});

	it('frees the material of a cut-out picture, and keeps the shared one', () => {
		const tile = tileOf('walls', 'walls');
		(tile.children[1] as Mesh<BoxGeometry, MeshStandardMaterial>).material.alphaTest = 0.5;
		const casters = shadowCasters(tile);
		const freed = casters.map(({ material }) => {
			const listener = vi.fn();
			(material as Material).addEventListener('dispose', listener);
			return listener;
		});
		freeCasters(casters);
		expect(freed.map((listener) => listener.mock.calls.length)).toEqual([0, 1]);
	});

	it('shades each material once', () => {
		const [material] = view.materials;
		draws();
		const { version } = material;
		draws();
		expect(material.version).toBe(version);
		expect(material.customProgramCacheKey()).toContain('siteShadow');
	});
});
