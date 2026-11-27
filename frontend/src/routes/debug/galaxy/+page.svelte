<!--
  Dev tool: the light Galaxy alone, on model axes (pc from the Sun, x to the
  Galactic centre, z to the north Galactic pole), with its tuning. URL keys:
  `cam` and `at` (x,y,z pc), `fov`, `size`, `div`, `steps` (disc,bulge,volume),
  `clean` (panel hidden), `closed` (sliders folded), `raw` (the bare tuning and exposure, not the
  scene's), and one per slider. A slider in the URL or moved holds its value; the
  others follow the camera's place, as in the scene.
-->
<script lang="ts">
	import { onMount } from 'svelte';
	import { ACESFilmicToneMapping, PerspectiveCamera, Scene, Vector2, WebGLRenderer } from 'three';
	import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
	import {
		disposeLiteMaps,
		fetchLiteMaps,
		fetchLiteMetadata,
		type LiteSize
	} from '$lib/scene/galaxy-lite/data';
	import { LiteGalaxy, type LiteTuning } from '$lib/scene/galaxy-lite/lite-galaxy';
	import { SUN_EXPOSURE, placeGain } from '$lib/scene/glow/exposure';
	import { lookGain, lookTuning } from '$lib/scene/galaxy-lite/lite-sky';

	const params = new URLSearchParams(location.search);
	const vec = (key: string, fallback: number[]) =>
		params.get(key)?.split(',').map(Number) ?? fallback;
	const num = (key: string, fallback: number) => Number(params.get(key) ?? fallback);

	const SLIDERS: {
		key: keyof LiteTuning | 'exp' | 'near';
		min: number;
		max: number;
		step: number;
	}[] = [
		{ key: 'exp', min: -3, max: 3, step: 0.05 },
		{ key: 'curve', min: 0, max: 1, step: 0.05 },
		{ key: 'soften', min: 1, max: 100, step: 1 },
		{ key: 'saturation', min: 0, max: 3, step: 0.05 },
		{ key: 'dustGain', min: 0, max: 6, step: 0.05 },
		{ key: 'youngGain', min: 0, max: 8, step: 0.05 },
		{ key: 'hiiGain', min: 0, max: 50, step: 0.5 },
		{ key: 'centreGain', min: 0, max: 4, step: 0.05 },
		{ key: 'oldGain', min: 0, max: 4, step: 0.05 },
		{ key: 'detail', min: 0, max: 2, step: 0.05 },
		{ key: 'modelDust', min: 0, max: 1, step: 0.05 },
		{ key: 'volumeDust', min: 0, max: 1, step: 0.05 },
		{ key: 'near', min: 0, max: 3000, step: 10 }
	];
	const R0 = 8277;
	const raw = params.has('raw');
	const [cx, cy, cz] = vec('cam', [R0, -30000, 22000]);
	const opening = lookTuning([cx, cy, cz], !raw, true) as unknown as Record<string, number>;
	const values = $state<Record<string, number>>(
		Object.fromEntries(
			SLIDERS.map((s) => [s.key, num(s.key, s.key in opening ? opening[s.key] : 0)])
		)
	);
	const held = new Set<string>(SLIDERS.map((s) => s.key).filter((k) => params.has(k)));

	let canvas: HTMLCanvasElement;
	let marchMs = $state(0);
	let centreSb = $state('');
	let status = $state('loading');
	let gpu = $state('');

	onMount(() => {
		const renderer = new WebGLRenderer({ canvas, antialias: false });
		renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
		// The scene's output, so the page shows what the scene does.
		renderer.toneMapping = ACESFilmicToneMapping;
		const gl = renderer.getContext();
		const info = gl.getExtension('WEBGL_debug_renderer_info');
		gpu = info ? String(gl.getParameter(info.UNMASKED_RENDERER_WEBGL)) : '';
		const scene = new Scene();
		const camera = new PerspectiveCamera(num('fov', 60), 1, 1, 1e7);
		camera.up.set(0, 0, 1);
		const [ax, ay, az] = vec('at', [R0, 0, 0]);
		camera.position.set(cx, cy, cz);
		const controls = new OrbitControls(camera, canvas);
		controls.target.set(ax, ay, az);
		controls.enableDamping = true;
		controls.update();
		let galaxy: LiteGalaxy | null = null;
		let liteMaps: Parameters<typeof disposeLiteMaps>[0] | null = null;
		let frame = 0;
		const [disc, bulge, volume] = vec('steps', [48, 24, 32]);
		const size = new Vector2();

		const resize = () => {
			renderer.setSize(canvas.clientWidth, canvas.clientHeight, false);
			camera.aspect = canvas.clientWidth / canvas.clientHeight;
			camera.updateProjectionMatrix();
		};
		resize();
		window.addEventListener('resize', resize);

		let alive = true;
		fetchLiteMetadata()
			.then((meta) => (meta ? fetchLiteMaps(meta, num('size', 1024) as LiteSize) : null))
			.then((maps) => {
				if (!maps) {
					status = 'no maps';
					return;
				}
				if (!alive) {
					disposeLiteMaps(maps);
					return;
				}
				liteMaps = maps;
				galaxy = new LiteGalaxy(
					renderer,
					maps,
					{ disc, bulge, volume, divisor: num('div', 2) },
					params.has('bytes')
				);
				galaxy.inverseOutput = true;
				galaxy.composite.material.toneMapped = true;
				scene.add(galaxy.composite);
				status = 'ready';
			})
			.catch((e) => (status = String(e)));

		const tick = () => {
			frame = requestAnimationFrame(tick);
			controls.update();
			camera.updateMatrixWorld();
			if (galaxy) {
				const p = camera.projectionMatrix.elements;
				galaxy.lens.set(1 / p[0], 1 / p[5], p[8], p[9]);
				galaxy.rayAxes.setFromMatrix4(camera.matrixWorld);
				galaxy.camera.copy(camera.position);
				const at = camera.position.toArray();
				const tuning = lookTuning(at, !raw, true);
				const fields = tuning as unknown as Record<string, number>;
				for (const s of SLIDERS) {
					if (!(s.key in tuning)) continue;
					if (held.has(s.key)) fields[s.key] = values[s.key];
					else values[s.key] = fields[s.key];
				}
				galaxy.tuning = tuning as LiteTuning;
				if (params.has('bench')) galaxy.invalidate();
				const t0 = performance.now();
				renderer.getDrawingBufferSize(size);
				galaxy.update(size.x, size.y, values.near);
				// A read back waits for the GPU, so the time is the march's.
				const c = galaxy.centre();
				marchMs = marchMs * 0.9 + (performance.now() - t0) * 0.1;
				if (c) centreSb = c.map((v) => v.toPrecision(3)).join(' ');
				const gain = placeGain(at, [R0, 0, -21]) * (raw ? 1 : lookGain(at));
				galaxy.show(SUN_EXPOSURE * gain * 10 ** values.exp, 1);
			}
			renderer.render(scene, camera);
		};
		tick();
		(window as unknown as { __galaxyReady: () => boolean }).__galaxyReady = () =>
			status === 'ready';
		return () => {
			cancelAnimationFrame(frame);
			window.removeEventListener('resize', resize);
			alive = false;
			galaxy?.dispose();
			if (liteMaps) disposeLiteMaps(liteMaps);
			renderer.dispose();
		};
	});
</script>

<canvas bind:this={canvas}></canvas>
<div class="panel" style:opacity={params.has('clean') ? 0 : 1}>
	<div>{status} · march {marchMs.toFixed(1)} ms · {gpu}</div>
	<details open={!params.has('closed')}>
		<summary>tuning</summary>
		<div>centre {centreSb}</div>
		{#each SLIDERS as s (s.key)}
			<label>
				{s.key}
				<input
					type="range"
					min={s.min}
					max={s.max}
					step={s.step}
					bind:value={values[s.key]}
					oninput={() => held.add(s.key)}
				/>
				{values[s.key]}
			</label>
		{/each}
	</details>
</div>

<style>
	canvas {
		position: fixed;
		inset: 0;
		width: 100vw;
		height: 100vh;
		background: #000;
		touch-action: none;
	}
	.panel {
		position: fixed;
		top: 8px;
		left: 8px;
		color: #ccc;
		font: 12px sans-serif;
		background: rgb(0 0 0 / 0.5);
		padding: 6px;
		display: flex;
		flex-direction: column;
		gap: 2px;
		max-width: calc(100vw - 16px);
	}
	.panel label {
		display: block;
	}
</style>
