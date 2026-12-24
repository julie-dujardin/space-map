<!--
  Dev tool: one bare Schwarzschild black hole in an empty scene, drawn through
  the production chain (reversed-Z or log depth, half-float target, bloom,
  ACES, dither). The camera goes from 1e6 Schwarzschild radii to the closest
  approach, and a button checks the lens shader against the CPU geodesic.
  The "star points" sky is the real starfield about a hole at a real place,
  lensed point by point, with its own check.
  The "Milky Way glow" sky adds the app's dust and glow of a graphics preset to
  it, from the app's data, and the quad draws the glow lensed: its check
  compares that draw with the plain glow along the geodesic.
  The "star system" sky is a star system with a black hole from a fixture
  (test data), drawn by the scene classes of the app: see `system.ts`.
  The disk is one of `disks.ts` (test data), with its values on sliders, and
  has its own check.
-->
<script lang="ts">
	import { onMount } from 'svelte';
	import {
		ACESFilmicToneMapping,
		type CubeTexture,
		DepthTexture,
		FloatType,
		HalfFloatType,
		Mesh,
		PerspectiveCamera,
		PlaneGeometry,
		Scene,
		ShaderMaterial,
		Vector2,
		Vector3,
		WebGLRenderer,
		WebGLRenderTarget
	} from 'three';
	import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
	import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
	import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
	import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
	import { replaceState } from '$app/navigation';
	import { fetchMetadata } from '#lib/fetch/metadata.ts';
	import { AU_KM, kmToScene } from '#lib/math/units.ts';
	import { BLOOM_THRESHOLD } from '#lib/scene/lighting.ts';
	import {
		cubeBackground,
		type DrawnSky,
		gridBackground,
		type LensBackground
	} from '#lib/scene/black-hole/background.ts';
	import {
		type DeflectionFormat,
		DEFLECTION_FORMAT,
		deflectionFormat,
		deflectionTexture
	} from '#lib/scene/black-hole/deflection-table.ts';
	import {
		diskAxis,
		type DiskModel,
		diskModel,
		type DiskRecord,
		DISK_STATES,
		type DiskState
	} from '#lib/scene/black-hole/disk.ts';
	import { checkDisk, type DiskImageCheck } from '#lib/scene/black-hole/disk-check.ts';
	import { shadowAngle } from '#lib/scene/black-hole/geodesic.ts';
	import {
		checkLensedSky,
		compareSkyFrames,
		type LensedSkyCheck,
		type SkyFrameCheck
	} from '#lib/scene/black-hole/glow-check.ts';
	import { BlackHoleQuad, type DiskOrders } from '#lib/scene/black-hole/hole-quad.ts';
	import {
		checkLens,
		checkPointLens,
		type LensCheck
	} from '#lib/scene/black-hole/reference-check.ts';
	import {
		loadSkyboxTier,
		SKYBOX_BASE_ROTATION,
		skyboxTiers
	} from '#lib/scene/objects/sky/skybox.ts';
	import { StarDust } from '#lib/scene/dust/star-dust.ts';
	import { LiteGalaxySky } from '#lib/scene/galaxy-lite/lite-sky.ts';
	import { GlowSky } from '#lib/scene/glow/glow-sky.ts';
	import { PickRegistry } from '#lib/scene/interaction/pick-registry.ts';
	import { GRAPHICS_PRESETS, type GraphicsPreset } from '#lib/scene/graphics.ts';
	import { DUST_PLANS, MILKY_WAY_PLANS } from '#lib/scene/render-tier.ts';
	import { installBloomHighPass } from '#lib/scene/setup/bloom-high-pass.ts';
	import { installLogDepthChunks, setReversedDepth } from '#lib/scene/setup/depth-mode.ts';
	import { installOutputDither } from '#lib/scene/setup/output-dither.ts';
	import { checkStarLens, type StarLensCheck } from '#lib/scene/starfield/lens-check.ts';
	import type { StarLens } from '#lib/scene/starfield/lens.ts';
	import { STAR_RENDER_ORDER, StarfieldSystem } from '#lib/scene/starfield/starfield.ts';
	import { icrsToTree, treeToScene, type Vec3 } from '#lib/scene/starfield/tree.ts';
	import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
	import { CAMERA_NEAR } from '#lib/scene/setup/camera-near.ts';
	import { CAMERA_FAR_DEFAULT, CAMERA_FAR_REVERSED } from '#lib/scene/setup/three-boot.ts';
	import { DISK_FIXTURES } from './disks';
	import { DebugSystem, type Marker } from './system';

	const DEG = Math.PI / 180;
	/** Schwarzschild radius of one solar mass, km. */
	const RS_SUN_KM = 2.953;
	/** Closest approach of the camera, Schwarzschild radii from the centre. */
	const R_MIN = 1.01;
	const R_MAX = 1e9;
	/** Largest skybox face the page loads: the lens needs no more to be judged. */
	const MAX_SKY_FACE = 2048;
	const PRESETS = [1000, 10, 3, 1.5, R_MIN];
	const MB = 1024 * 1024;
	type Sky = 'cube' | 'grid' | 'stars' | 'glow' | 'system';
	const SKIES: Sky[] = ['cube', 'grid', 'stars', 'glow', 'system'];
	const TIERS: GraphicsPreset[] = ['low', 'medium', 'high', 'ultra'];
	const MARKERS: Marker[] = ['none', 'front', 'behind'];
	/** Camera distances of the system mode, Schwarzschild radii: the first shows the orbit. */
	const SYSTEM_PRESETS = [2e7, 1e5, 1e3, 30, 3, R_MIN];
	const FORMATS: DeflectionFormat[] = ['rg16f', 'r16f', 'r32f'];

	const initial = new URLSearchParams(typeof location === 'undefined' ? '' : location.search);
	const num = (key: string, fallback: number) => {
		const value = Number(initial.get(key) || NaN);
		return Number.isFinite(value) ? value : fallback;
	};

	// The disk: a fixture's name, or '' for none.
	const fixture = DISK_FIXTURES[initial.get('disk') ?? ''] as
		| (typeof DISK_FIXTURES)[string]
		| undefined;
	// log10 of the mass in solar masses, a disk's own hole's by default. The
	// scene is in the app's units: the depth range is a real hole's, and the
	// starfield draws to scale.
	let massExp = $state(num('m', Math.log10(fixture?.mass ?? 10)));
	let r = $state(Math.min(Math.max(num('r', 10), R_MIN), R_MAX));
	let camLon = $state(num('lon', -28));
	let camLat = $state(num('lat', 12));
	let cameraMode = $state<'orbit' | 'look'>(initial.get('cam') === 'l' ? 'look' : 'orbit');
	let lookYaw = $state(num('yaw', 0));
	let lookPitch = $state(num('pit', 0));
	// A narrow view shows the Einstein ring of a far hole.
	let fov = $state(Math.min(Math.max(num('fov', 60), 0.01), 120));
	let sky = $state<Sky>(SKIES.find((s) => s === initial.get('sky')) ?? 'cube');
	// The hole's place for the star points: in the Galactic plane (l = 30°), 300 pc from the Sun.
	const holeRa = num('ra', 281.0);
	const holeDec = num('dec', -2.6);
	const holePc = num('pc', 300);
	/** Stars drawn at once: the low tier's budget. */
	const starPoints = num('pts', 1_200_000);
	let starLens = $state(initial.get('lens') !== '0');
	// The graphics preset whose dust and glow the glow sky draws: the light Galaxy on low.
	const glowTier = TIERS.find((t) => t === initial.get('gt')) ?? 'medium';
	let glowLens = $state(initial.get('glens') !== '0');
	// A direction (ICRS, degrees) to put behind the hole.
	const behindSky = initial.get('bra') === null ? null : [num('bra', 0), num('bdec', 0)];
	let secondImages = $state(initial.get('second') !== '0');
	// The system mode. Phase of the orbit from periastron, 0 to 1.
	let phase = $state(num('ph', 0.5));
	// The camera stays on the far side of the hole from the companion, or with
	// `side=front` on the companion's side, which then shows before the hole
	// from farther than it.
	let behind = $state(initial.get('off') !== null);
	let front = $state(initial.get('side') === 'front');
	// The fixture's hole with another mass, solar masses: a wide shadow at the companion's range.
	const systemHoleMass = initial.get('hm') === null ? undefined : num('hm', 9.62);
	// The companion's centre from the line through the hole, in its radii.
	let offLine = $state(num('off', 0));
	let marker = $state<Marker>(MARKERS.find((m) => m === initial.get('mk')) ?? 'none');
	let systemRsKm = $state<number | null>(null);
	let systemNote = $state('');
	// log2 of the factor on the sky's light: the star map is dim next to a test grid.
	let skyGain = $state(num('gain', 0));
	// Stops on the tone mapping's exposure, which the app holds at 0. It scales
	// the whole frame after the bloom; the disk is not on the physical
	// exposure's path, so the app's auto-exposure would not move it.
	let exposureEv = $state(num('ev', 0));
	// A table the link names, else the device's (`onMount`).
	const askedFormat = FORMATS.find((f) => f === initial.get('fmt'));
	let format = $state<DeflectionFormat>(askedFormat ?? DEFLECTION_FORMAT);
	// The disk's values start as the fixture's and the controls change them;
	// the radii are in r_s.
	let diskName = $state(fixture ? initial.get('disk')! : '');
	const fixtureRs = (fixture?.mass ?? 1) * RS_SUN_KM;
	let diskState = $state<DiskState>(
		DISK_STATES.find((name) => name === initial.get('ds')) ?? fixture?.disk.state ?? 'bright'
	);
	let diskInclination = $state(num('di', fixture?.disk.inclination ?? 60));
	let diskAngle = $state(num('dpa', fixture?.disk.positionAngle ?? 90));
	let diskInner = $state(num('din', Math.max((fixture?.disk.innerKm ?? 0) / fixtureRs, 3)));
	let diskOuter = $state(num('dout', (fixture?.disk.outerKm ?? 20 * fixtureRs) / fixtureRs));
	let diskMag = $state(num('dmag', fixture?.disk.absMag ?? 5));
	let diskOrders = $state<DiskOrders>(initial.get('dord') === '1' ? 1 : 2);
	// The share of the hole's light that draws, as a pair's hand-over sets it.
	const lightShare = Math.min(Math.max(num('share', 1), 0), 1);
	let diskCheck = $state<DiskImageCheck[] | null>(null);
	let diskNote = $state('');
	let diskReadout = $state('');
	// `depth=log` forces the fallback of a device without EXT_clip_control.
	const forceLogDepth = initial.get('depth') === 'log';

	let collapsed = $state(false);
	let fps = $state(0);
	let depthMode = $state('');
	let floatLinear = $state(true);
	let skyNote = $state('');
	let cover = $state(0);
	let check = $state<LensCheck | null>(null);
	let pointLensError = $state<number | null>(null);
	let checkNote = $state('');
	let starCheck = $state<StarLensCheck | null>(null);
	let starNote = $state('');
	let glowCheck = $state<{ sky: LensedSkyCheck | null; frame: SkyFrameCheck } | null>(null);
	let glowNote = $state('');
	let glowState = $state('');
	let starStats = $state('');

	/** The skies of the page's own starfield. */
	const pointSky = $derived(sky === 'stars' || sky === 'glow');
	const rsKm = $derived(
		sky === 'system' && systemRsKm !== null ? systemRsKm : RS_SUN_KM * 10 ** massExp
	);
	const rsScene = $derived(kmToScene(rsKm));
	const diskRecord = $derived<DiskRecord | null>(
		diskName
			? {
					state: diskState,
					innerKm: diskInner > 3 ? diskInner * rsKm : null,
					outerKm: diskOuter * rsKm,
					inclination: diskInclination,
					positionAngle: diskAngle,
					nodeSource: null,
					absMag: diskMag,
					assumed: DISK_FIXTURES[diskName]?.disk.assumed ?? [],
					references: []
				}
			: null
	);
	const shadowDeg = $derived(shadowAngle(r) / DEG);

	let canvas: HTMLCanvasElement;
	let renderer: WebGLRenderer;
	let scene: Scene;
	let camera: PerspectiveCamera;
	let composer: EffectComposer;
	let quad: BlackHoleQuad;
	let gridSky: Mesh<PlaneGeometry, ShaderMaterial>;
	let cube: CubeTexture | null = null;
	let starfield: StarfieldSystem | null = null;
	/** The sky that `starfield` was built for. */
	let starfieldSky: Sky | null = null;
	let system: DebugSystem | null = null;
	/** The hole from the barycentre, scene units: the starfield's floating origin. */
	let holeFocus: Vec3 = [0, 0, 0];
	/** The hole as the starfield takes it. `frame` keeps it current. */
	let lens: StarLens;
	/** The direction of the hole from the Sun, scene axes. */
	let holeSight: Vec3 = [1, 0, 0];
	/** The disk that the page's own quad draws. */
	let disk: DiskModel | null = null;
	let raf = 0;
	let fpsWindowMs = 0;
	let fpsFrames = 0;
	let lastFrameMs = 0;

	function lengthLabel(km: number): string {
		if (km >= 0.1 * AU_KM) return `${(km / AU_KM).toPrecision(3)} AU`;
		return `${km.toPrecision(3)} km`;
	}

	function radiiLabel(value: number): string {
		return value < 100 ? value.toFixed(value < 10 ? 3 : 1) : value.toExponential(1);
	}

	/** The plain sky outside the quad, for a background that is not `scene.background`. */
	function buildGridSky(background: LensBackground): Mesh<PlaneGeometry, ShaderMaterial> {
		const mesh = new Mesh(
			new PlaneGeometry(2, 2),
			new ShaderMaterial({
				uniforms: background.uniforms,
				vertexShader: /* glsl */ `
					varying vec3 vRay;
					void main() {
						vec2 lens = vec2(projectionMatrix[0][0], projectionMatrix[1][1]);
						vec2 shift = vec2(projectionMatrix[2][0], projectionMatrix[2][1]);
						vRay = vec3((position.xy + shift) / lens, -1.0) * mat3(viewMatrix);
						gl_Position = vec4(position.xy, 0.0, 1.0);
					}
				`,
				fragmentShader: /* glsl */ `
					varying vec3 vRay;
					${background.glsl}
					void main() {
						gl_FragColor = vec4(bhBackground(normalize(vRay), 1.0), 1.0);
					}
				`,
				depthTest: false,
				depthWrite: false
			})
		);
		mesh.frustumCulled = false;
		mesh.renderOrder = -2;
		return mesh;
	}

	function applySky(): void {
		const useCube = sky === 'cube' && cube !== null;
		const inSystem = sky === 'system';
		const stars = pointSky || inSystem;
		scene.background = useCube ? cube : null;
		gridSky.visible = !useCube && !stars;
		let background: LensBackground | null = null;
		if (!stars) background = useCube && cube ? cubeBackground(cube, scene) : gridBackground();
		quad.setBackground(background);
		// The system draws its own hole.
		quad.mesh.visible = !inSystem;
		if (starfield && starfieldSky !== sky) {
			// The glow and its dust go with their starfield.
			starfield.dispose();
			starfield = null;
		}
		if (pointSky) starfield ??= buildStarfield();
		starfieldSky = sky;
		if (inSystem) system ??= new DebugSystem(scene, starPoints, format, systemHoleMass);
		else {
			system?.dispose();
			system = null;
		}
		placeCamera();
		applyStarLens();
		applySkyGain();
		clearChecks();
	}

	/** What the checks found holds for the sky and table they ran with. */
	function clearChecks(): void {
		check = null;
		starCheck = null;
		glowCheck = null;
		diskCheck = null;
	}

	/** The app's starfield about the hole's place: with no dust and no glow,
	 *  or with those of the graphics preset `glowTier`. */
	function buildStarfield(): StarfieldSystem {
		const at = treeToScene(...icrsToTree(holeRa, holeDec, holePc), { x: 0, y: 0, z: 0 });
		holeFocus = [at.x, at.y, at.z];
		// What the starfield reads of the app's context.
		const ctx = {
			layers: { skipped: new Set<string>(), isVisible: () => true },
			credits: { setStars() {}, setGalaxies() {}, setGalaxyModel() {} },
			visibility: { systemShare: 0 }
		} as unknown as ContextManager;
		const options = GRAPHICS_PRESETS[glowTier];
		const plan = MILKY_WAY_PLANS[options.milkyWay];
		const dust = sky === 'glow' ? new StarDust(renderer, DUST_PLANS[options.dust], () => {}) : null;
		const glow =
			dust &&
			(plan.glow
				? new GlowSky(renderer, scene, plan.glow, dust, () => {})
				: new LiteGalaxySky(renderer, scene, plan.lite, () => {}));
		return new StarfieldSystem(
			ctx,
			scene,
			{ points: starPoints, bytes: 400 * MB, fetches: 6, preload: sky === 'glow' },
			() => {},
			new PickRegistry(),
			dust,
			glow
		);
	}

	/** The lensed glow that the quad last drew with. */
	let drawnGlow: DrawnSky | null = null;
	const lensedGlow = {
		lensed: (past: number): DrawnSky | null => (drawnGlow = starfield?.glow?.lensed(past) ?? null)
	};

	/** Fit the quad's draw of the glow to the frame, where the sky has one and
	 *  `lensed` asks for it. After the starfield's update, as the scene does. */
	function fitGlow(lensed = glowLens): void {
		drawnGlow = null;
		quad.updateSky(camera, canvas.height, sky === 'glow' && lensed ? lensedGlow : null);
	}

	function runGlowCheck(): typeof glowCheck {
		glowNote = '';
		glowCheck = null;
		if (sky !== 'glow') {
			glowNote = 'Pick the Milky Way glow sky.';
			return null;
		}
		if (!renderer.extensions.has('EXT_color_buffer_float')) {
			glowNote = 'No float render target on this device.';
			return null;
		}
		cover = quad.update(camera, canvas.height, lightShare);
		fitGlow(true);
		const drawn = drawnGlow;
		if (!drawn) {
			glowNote = 'The glow does not draw yet, or the lens moves it by under 0.25 px from here.';
			return null;
		}
		glowCheck = {
			sky: checkLensedSky(renderer, quad, camera, drawn),
			frame: compareSkyFrames(renderer, scene, camera, quad, fitGlow)
		};
		fitGlow();
		glowNote = failureNote(failedPrograms());
		return glowCheck;
	}

	/** The page's own quad takes the disk; the system mode takes the record. */
	function applyDisk(record: DiskRecord | null, rs: number, orders: DiskOrders): void {
		disk = record && diskModel(record, rs, holeSight);
		quad.setDisk(
			disk,
			orders,
			pointSky && starfield ? { uniforms: starfield.pointUniforms, focused: true } : undefined
		);
		diskCheck = null;
		diskReadout = disk
			? `${Math.round(disk.temperature(disk.innerRs * 1.36))} K near the inner edge · ` +
				`${Math.round(disk.temperature(disk.outerRs))} K at the outer · ` +
				(disk.clamped ? `clamped, draws M ${disk.absMag.toFixed(1)}` : 'not clamped')
			: record
				? 'The outer edge is inside the inner one.'
				: '';
	}

	/** Take a fixture's values, and its hole's mass. */
	function pickDisk(): void {
		const picked = DISK_FIXTURES[diskName];
		if (!picked) return;
		const rs = picked.mass * RS_SUN_KM;
		massExp = Math.log10(picked.mass);
		diskState = picked.disk.state;
		diskInclination = picked.disk.inclination;
		diskAngle = picked.disk.positionAngle;
		diskInner = Math.max((picked.disk.innerKm ?? 0) / rs, 3);
		diskOuter = picked.disk.outerKm / rs;
		diskMag = picked.disk.absMag;
		placeCamera();
	}

	/** Angle (degrees) from the disk's spin axis to the camera, seen from the hole. */
	function cameraTilt(): number {
		const axis = diskAxis(diskInclination, diskAngle, system?.sight ?? holeSight);
		return axis.angleTo(camera.position) / DEG;
	}

	/** Put the camera `degrees` from the disk's spin axis, on its side of it. */
	function viewDisk(degrees: number): void {
		const axis = diskAxis(diskInclination, diskAngle, system?.sight ?? holeSight);
		const from = camera.position.clone().normalize();
		const across = from.addScaledVector(axis, -from.dot(axis));
		if (across.lengthSq() < 1e-12) across.set(axis.y, axis.z, axis.x).cross(axis);
		across.normalize();
		const to = axis
			.multiplyScalar(Math.cos(degrees * DEG))
			.addScaledVector(across, Math.sin(degrees * DEG));
		camLat = Math.asin(Math.min(Math.max(to.y, -1), 1)) / DEG;
		camLon = Math.atan2(to.z, to.x) / DEG;
		behind = false;
		cameraMode = 'orbit';
		placeCamera();
	}

	function runDiskCheck(): DiskImageCheck[] | null {
		diskNote = '';
		diskCheck = null;
		if (!disk || sky === 'system') {
			diskNote = 'Pick a disk, and a sky other than the star system.';
			return null;
		}
		if (!renderer.extensions.has('EXT_color_buffer_float')) {
			diskNote = 'No float render target on this device.';
			return null;
		}
		cover = quad.update(camera, canvas.height);
		diskCheck = checkDisk(renderer, quad, camera, disk, diskOrders);
		diskNote = failureNote(failedPrograms());
		return diskCheck;
	}

	function applyStarLens(): void {
		lens.secondImages = secondImages;
		starfield?.setLens(pointSky && starLens ? lens : null);
		starCheck = null;
	}

	/** The programs that did not link: each draws nothing. three logs the error
	 *  and keeps `diagnostics` under `checkShaderErrors`, which the app leaves on. */
	function failedPrograms(): string[] {
		return (renderer.info.programs ?? [])
			.filter(
				(program) =>
					(program as { diagnostics?: { runnable: boolean } }).diagnostics?.runnable === false
			)
			.map((program) => {
				const name = /bh-[a-z-]+/.exec(program.cacheKey)?.[0] ?? program.name;
				return `shader ${name} did not link`;
			});
	}

	/** The line a check shows for what makes it void. */
	function failureNote(failures: string[]): string {
		return failures.length ? `Failed: ${failures.join('; ')}.` : '';
	}

	function runStarCheck(): StarLensCheck | null {
		starNote = '';
		if (!starfield || !pointSky) {
			starNote = 'Pick a sky with star points.';
			return null;
		}
		if (!renderer.extensions.has('EXT_color_buffer_float')) {
			starNote = 'No float render target on this device.';
			return null;
		}
		starCheck = checkStarLens(
			renderer,
			camera,
			lens,
			starfield.drawnNodes(),
			canvas.clientHeight,
			renderer.getPixelRatio()
		);
		if (!starCheck) {
			starNote = failureNote(failedPrograms()) || 'The lens moves no star by 0.25 px from here.';
			return null;
		}
		starCheck.failures.push(...failedPrograms());
		starNote = failureNote(starCheck.failures);
		return starCheck;
	}

	function applySkyGain(): void {
		scene.backgroundIntensity = 2 ** skyGain;
	}

	function applyExposure(): void {
		renderer.toneMappingExposure = 2 ** exposureEv;
	}

	function applyFormat(): void {
		quad.mesh.material.uniforms.uDeflection.value = deflectionTexture(format);
		system?.setFormat(format);
		clearChecks();
	}

	function placeCamera(): void {
		const distance = r * rsScene;
		const lat = camLat * DEG;
		const lon = camLon * DEG;
		camera.position
			.set(Math.cos(lat) * Math.cos(lon), Math.sin(lat), Math.cos(lat) * Math.sin(lon))
			.multiplyScalar(distance);
		const line = behind ? system?.lineOfSight(phase, offLine) : null;
		if (line) camera.position.set(...line).multiplyScalar(front ? distance : -distance);
		if (sky === 'system') {
			// The app's range.
			camera.near = CAMERA_NEAR;
			camera.far = renderer.capabilities.reversedDepthBuffer
				? CAMERA_FAR_REVERSED
				: CAMERA_FAR_DEFAULT;
		} else {
			// The full-screen quad sits at the hole's distance.
			camera.near = distance * 1e-3;
			camera.far = distance * 1e4;
		}
		camera.fov = fov;
		camera.updateProjectionMatrix();
		if (cameraMode === 'orbit') faceHole();
		else camera.rotation.set(lookPitch * DEG, lookYaw * DEG, 0);
	}

	function faceHole(): void {
		camera.lookAt(0, 0, 0);
		lookYaw = camera.rotation.y / DEG;
		lookPitch = camera.rotation.x / DEG;
	}

	/** Look straight away from the hole: near the horizon the sky is overhead. */
	function faceZenith(): void {
		cameraMode = 'look';
		camera.lookAt(camera.position.clone().multiplyScalar(2));
		lookYaw = camera.rotation.y / DEG;
		lookPitch = camera.rotation.x / DEG;
	}

	function setRadius(value: number): void {
		// The system mode stops where the app's camera does.
		r = Math.min(Math.max(value, system?.limit ?? R_MIN), R_MAX);
		placeCamera();
	}

	let dragging = false;
	let lastX = 0;
	let lastY = 0;

	function onPointerDown(e: PointerEvent): void {
		dragging = true;
		lastX = e.clientX;
		lastY = e.clientY;
		canvas.setPointerCapture(e.pointerId);
	}

	function onPointerMove(e: PointerEvent): void {
		if (!dragging) return;
		const dx = e.clientX - lastX;
		const dy = e.clientY - lastY;
		lastX = e.clientX;
		lastY = e.clientY;
		if (cameraMode === 'orbit') {
			camLon = ((((camLon + dx * 0.25) % 360) + 540) % 360) - 180;
			camLat = Math.max(-89, Math.min(89, camLat + dy * 0.25));
		} else {
			lookYaw -= dx * 0.15;
			lookPitch = Math.max(-89, Math.min(89, lookPitch - dy * 0.15));
		}
		placeCamera();
	}

	function onPointerUp(e: PointerEvent): void {
		dragging = false;
		if (canvas.hasPointerCapture(e.pointerId)) canvas.releasePointerCapture(e.pointerId);
	}

	function onWheel(e: WheelEvent): void {
		e.preventDefault();
		// The height over the horizon scales, so the approach slows near the limit.
		setRadius(1 + (r - 1) * Math.exp(e.deltaY * 0.0015));
	}

	function runCheck(): LensCheck | null {
		checkNote = '';
		if (!renderer.extensions.has('EXT_color_buffer_float')) {
			checkNote = 'No float render target on this device.';
			return null;
		}
		cover = quad.update(camera, canvas.height);
		check = checkLens(renderer, quad, camera);
		pointLensError = checkPointLens(renderer);
		checkNote = failureNote(failedPrograms());
		return check;
	}

	function resize(): void {
		const w = canvas.clientWidth;
		const h = canvas.clientHeight;
		renderer.setSize(w, h, false);
		composer.setSize(w, h);
		camera.aspect = w / h;
		camera.updateProjectionMatrix();
	}

	function frame(): void {
		raf = requestAnimationFrame(frame);
		const now = performance.now();
		const lastDtMs = lastFrameMs ? now - lastFrameMs : 0;
		if (lastFrameMs) {
			fpsWindowMs += now - lastFrameMs;
			fpsFrames++;
			if (fpsWindowMs >= 500) {
				fps = (fpsFrames * 1000) / fpsWindowMs;
				fpsWindowMs = 0;
				fpsFrames = 0;
			}
		}
		lastFrameMs = now;
		if (system) {
			systemRsKm = system.rsKm;
			// The companion's place comes with its system.
			placeCamera();
			system.update(camera, {
				phase,
				secondImages,
				disk: diskRecord,
				diskOrders,
				marker,
				heightPx: canvas.clientHeight,
				pixelRatio: renderer.getPixelRatio(),
				nowMs: now,
				dtMs: lastDtMs
			});
			systemNote = system.state;
			composer.render();
			return;
		}
		quad.rsScene = lens.rsScene = rsScene;
		cover = quad.update(camera, canvas.height, lightShare);
		const stars = pointSky ? starfield : null;
		stars?.update(camera, holeFocus, renderer.getPixelRatio(), 1, now, canvas.clientHeight);
		fitGlow();
		if (stars) {
			const stats = stars.stats();
			starStats = `${stats.drawnPoints.toLocaleString('en')} in ${stats.drawnNodes} nodes`;
			const glow = stars.glow;
			if (glow) {
				glowState = `${glow instanceof GlowSky ? 'volume march' : 'light Galaxy'}${glow.busy() ? ', settling' : ''}`;
			}
		}
		composer.render();
	}

	// Debounced: Safari throws past 100 history calls in 30 seconds.
	let ready = $state(false);
	let urlTimer: ReturnType<typeof setTimeout> | undefined;
	$effect(() => {
		const round = (n: number) => String(Number(n.toPrecision(6)));
		const p = new URLSearchParams();
		p.set('m', round(massExp));
		p.set('r', round(r));
		p.set('lon', round(camLon));
		p.set('lat', round(camLat));
		p.set('cam', cameraMode === 'orbit' ? 'o' : 'l');
		p.set('yaw', round(lookYaw));
		p.set('pit', round(lookPitch));
		p.set('fov', round(fov));
		p.set('sky', sky);
		p.set('fmt', format);
		p.set('gain', round(skyGain));
		if (exposureEv) p.set('ev', round(exposureEv));
		if (sky === 'system') {
			p.set('ph', round(phase));
			if (behind) p.set('off', round(offLine));
			if (behind && front) p.set('side', 'front');
			if (systemHoleMass !== undefined) p.set('hm', round(systemHoleMass));
			if (marker !== 'none') p.set('mk', marker);
			if (!secondImages) p.set('second', '0');
		}
		if (sky === 'glow') {
			p.set('gt', glowTier);
			if (!glowLens) p.set('glens', '0');
			if (behindSky) {
				p.set('bra', round(behindSky[0]));
				p.set('bdec', round(behindSky[1]));
			}
		}
		if (pointSky) {
			p.set('ra', round(holeRa));
			p.set('dec', round(holeDec));
			p.set('pc', round(holePc));
			p.set('pts', String(starPoints));
			if (!starLens) p.set('lens', '0');
			if (!secondImages) p.set('second', '0');
		}
		if (diskName) {
			p.set('disk', diskName);
			p.set('ds', diskState);
			p.set('di', round(diskInclination));
			p.set('dpa', round(diskAngle));
			p.set('din', round(diskInner));
			p.set('dout', round(diskOuter));
			p.set('dmag', round(diskMag));
			if (diskOrders === 1) p.set('dord', '1');
			if (lightShare < 1) p.set('share', round(lightShare));
		}
		if (forceLogDepth) p.set('depth', 'log');
		const search = p.toString();
		if (!ready) return;
		clearTimeout(urlTimer);
		urlTimer = setTimeout(() => replaceState(`?${search}`, {}), 120);
	});

	$effect(() => {
		const [record, rs, orders] = [diskRecord, rsKm, diskOrders];
		// The sky's switch makes the starfield whose uniforms the disk's point takes.
		void sky;
		if (ready) applyDisk(record, rs, orders);
	});

	onMount(() => {
		// As bootThree: reversed-Z where EXT_clip_control exists, else log depth.
		const probe = document.createElement('canvas').getContext('webgl2');
		const reversed = !forceLogDepth && Boolean(probe?.getExtension('EXT_clip_control'));
		probe?.getExtension('WEBGL_lose_context')?.loseContext();
		if (!reversed) installLogDepthChunks();
		renderer = new WebGLRenderer(
			reversed
				? { canvas, reversedDepthBuffer: true, antialias: true }
				: { canvas, logarithmicDepthBuffer: true, antialias: true }
		);
		setReversedDepth(renderer.capabilities.reversedDepthBuffer);
		depthMode = renderer.capabilities.reversedDepthBuffer ? 'reversed-Z' : 'log depth';
		floatLinear = renderer.extensions.has('OES_texture_float_linear');
		if (!askedFormat || (!floatLinear && format === 'r32f')) {
			format = deflectionFormat(floatLinear);
		}
		const pixelRatio = Math.min(window.devicePixelRatio, 2);
		renderer.setPixelRatio(pixelRatio);
		renderer.setSize(canvas.clientWidth, canvas.clientHeight, false);
		renderer.toneMapping = ACESFilmicToneMapping;
		applyExposure();

		scene = new Scene();
		scene.backgroundRotation.setFromQuaternion(SKYBOX_BASE_ROTATION);
		camera = new PerspectiveCamera(60, canvas.clientWidth / canvas.clientHeight, 1, 10);
		// Yaw then pitch, so mouse-look never rolls the horizon.
		camera.rotation.order = 'YXZ';

		const sight = treeToScene(...icrsToTree(holeRa, holeDec, 1), new Vector3()).normalize();
		holeSight = [sight.x, sight.y, sight.z];
		if (behindSky) {
			const back = treeToScene(...icrsToTree(behindSky[0], behindSky[1], 1), new Vector3());
			back.normalize();
			camLat = Math.asin(-back.y) / DEG;
			camLon = Math.atan2(-back.z, -back.x) / DEG;
		}
		gridSky = buildGridSky(gridBackground());
		scene.add(gridSky);
		quad = new BlackHoleQuad(rsScene, gridBackground(), format);
		// Before the stars: its shadow darkens what is behind the hole.
		quad.mesh.renderOrder = STAR_RENDER_ORDER - 1;
		lens = { position: quad.mesh.position, rsScene, secondImages, id: null };
		scene.add(quad.mesh);
		applySky();

		const target = new WebGLRenderTarget(canvas.clientWidth, canvas.clientHeight, {
			type: HalfFloatType,
			depthTexture: new DepthTexture(canvas.clientWidth, canvas.clientHeight, FloatType)
		});
		composer = new EffectComposer(renderer, target);
		composer.setPixelRatio(pixelRatio);
		composer.setSize(canvas.clientWidth, canvas.clientHeight);
		composer.addPass(new RenderPass(scene, camera));
		const bloomPass = new UnrealBloomPass(
			new Vector2(canvas.clientWidth, canvas.clientHeight),
			0.3,
			0.5,
			BLOOM_THRESHOLD
		);
		installBloomHighPass(bloomPass);
		composer.addPass(bloomPass);
		const outputPass = new OutputPass();
		installOutputDither(outputPass);
		outputPass.needsSwap = false;
		composer.addPass(outputPass);

		placeCamera();
		ready = true;

		let disposed = false;
		fetchMetadata()
			.then(async (meta) => {
				const limit = Math.min(renderer.capabilities.maxTextureSize, MAX_SKY_FACE);
				const tier = meta.skybox && skyboxTiers(meta.skybox, limit).at(-1);
				if (!meta.skybox || !tier) throw new Error('the export has no skybox');
				const loaded = await loadSkyboxTier(renderer, meta.skybox, tier);
				if (disposed) return loaded.dispose();
				cube = loaded;
				if (sky === 'cube') applySky();
			})
			.catch((error) => {
				skyNote = `No skybox (${error instanceof Error ? error.message : error}): grid sky.`;
			});

		// For headless render checks and timings.
		if (import.meta.env.DEV || import.meta.env.VITE_BENCH_HOOK) {
			Object.assign(window, {
				__bhDebug: {
					renderer,
					composer,
					camera,
					quad,
					runCheck,
					runStarCheck,
					runDiskCheck,
					runGlowCheck,
					viewDisk,
					cameraTilt,
					disk: () => disk,
					failedPrograms,
					starfield: () => system?.starfield ?? starfield,
					system: () => system,
					faceZenith
				}
			});
		}

		canvas.addEventListener('pointerdown', onPointerDown);
		window.addEventListener('pointermove', onPointerMove);
		window.addEventListener('pointerup', onPointerUp);
		window.addEventListener('pointercancel', onPointerUp);
		canvas.addEventListener('wheel', onWheel, { passive: false });
		window.addEventListener('resize', resize);
		raf = requestAnimationFrame(frame);

		return () => {
			disposed = true;
			cancelAnimationFrame(raf);
			clearTimeout(urlTimer);
			canvas.removeEventListener('pointerdown', onPointerDown);
			window.removeEventListener('pointermove', onPointerMove);
			window.removeEventListener('pointerup', onPointerUp);
			window.removeEventListener('pointercancel', onPointerUp);
			canvas.removeEventListener('wheel', onWheel);
			window.removeEventListener('resize', resize);
			quad.dispose();
			starfield?.dispose();
			system?.dispose();
			gridSky.geometry.dispose();
			gridSky.material.dispose();
			cube?.dispose();
			// The composer owns the scene target.
			composer.dispose();
			bloomPass.dispose();
			outputPass.dispose();
			renderer.dispose();
			renderer.forceContextLoss();
		};
	});
</script>

<div class="page">
	<canvas bind:this={canvas}></canvas>

	<div class="panel" class:collapsed>
		<div class="row header">
			<button
				type="button"
				class="collapse"
				aria-expanded={!collapsed}
				aria-label={collapsed ? 'Expand controls' : 'Collapse controls'}
				onclick={() => (collapsed = !collapsed)}
			>
				{collapsed ? '▸' : '▾'}
			</button>
			<span class="title">Black hole</span>
			<span class="fps">{fps.toFixed(0)}fps · {depthMode}</span>
		</div>

		{#if !collapsed}
			<p class="hint">
				{cameraMode === 'look'
					? 'Drag to look around · wheel = distance'
					: 'Drag to orbit the hole · wheel = distance'}
			</p>

			<div class="section">
				<span>Camera</span>
				<div class="actions">
					<button
						type="button"
						onclick={() => {
							cameraMode = cameraMode === 'look' ? 'orbit' : 'look';
							placeCamera();
						}}
					>
						{cameraMode === 'look' ? 'free-look' : 'orbit'}
					</button>
					<button
						type="button"
						onclick={() => {
							cameraMode = 'orbit';
							placeCamera();
						}}>face hole</button
					>
					<button type="button" onclick={faceZenith}>face zenith</button>
				</div>
			</div>
			<div class="presets">
				{#each sky === 'system' ? SYSTEM_PRESETS : PRESETS as preset (preset)}
					<button type="button" onclick={() => setRadius(preset)}>{preset}</button>
				{/each}
			</div>
			<div class="grid">
				<span class="lbl" title="Camera distance from the centre, Schwarzschild radii">Radius</span>
				<input
					type="range"
					min={Math.log10(R_MIN - 1)}
					max={Math.log10(R_MAX - 1)}
					step="0.01"
					value={Math.log10(r - 1)}
					oninput={(e) => setRadius(1 + 10 ** Number(e.currentTarget.value))}
				/>
				<span class="val">{radiiLabel(r)} r_s</span>

				<span class="lbl" title="Vertical field of view">View</span>
				<input
					type="range"
					min="-2"
					max={Math.log10(120)}
					step="0.01"
					value={Math.log10(fov)}
					oninput={(e) => {
						fov = 10 ** Number(e.currentTarget.value);
						placeCamera();
					}}
				/>
				<span class="val">{fov.toPrecision(3)}°</span>

				<span class="lbl">Distance</span>
				<span class="val wide">{lengthLabel(r * rsKm)}</span>

				<span class="lbl" title="Angle from the hole's centre to the edge of its shadow"
					>Shadow</span
				>
				<span class="val wide">{shadowDeg.toPrecision(4)}°</span>

				<span class="lbl" title="Half-angle the quad covers about the hole">Quad</span>
				<span class="val wide"
					>{cover >= Math.PI ? 'full screen' : `±${(cover / DEG).toPrecision(3)}°`}</span
				>
			</div>

			<div class="section"><span>Hole</span></div>
			<div class="grid">
				<span class="lbl">Mass</span>
				<input
					type="range"
					min="0"
					max="10"
					step="0.05"
					bind:value={massExp}
					oninput={placeCamera}
				/>
				<span class="val">{(10 ** massExp).toPrecision(2)} M☉</span>

				<span class="lbl">r_s</span>
				<span class="val wide">{lengthLabel(rsKm)}</span>
			</div>

			<div class="section"><span>Disk</span></div>
			<div class="grid">
				<span class="lbl">Disk</span>
				<select class="wide" bind:value={diskName} onchange={pickDisk}>
					<option value="">none</option>
					{#each Object.entries(DISK_FIXTURES) as [name, entry] (name)}
						<option value={name}>{entry.label}</option>
					{/each}
				</select>
				{#if diskName}
					<span class="lbl" title="Quiescent: one cold temperature. Bright: a steady thin disk"
						>State</span
					>
					<select class="wide" bind:value={diskState}>
						{#each DISK_STATES as name (name)}
							<option value={name}>{name}</option>
						{/each}
					</select>

					<span class="lbl" title="Angle from the direction of the Sun to the spin axis"
						>Inclination</span
					>
					<input type="range" min="0" max="180" step="0.5" bind:value={diskInclination} />
					<span class="val">{diskInclination.toFixed(1)}°</span>

					<span class="lbl" title="Position angle of the node where the gas goes away from the Sun"
						>Node</span
					>
					<input type="range" min="0" max="360" step="1" bind:value={diskAngle} />
					<span class="val">{diskAngle.toFixed(0)}°</span>

					<span class="lbl" title="Inner edge, Schwarzschild radii: 3 is the innermost stable orbit"
						>Inner</span
					>
					<input
						type="range"
						min={Math.log10(3)}
						max="6"
						step="0.01"
						value={Math.log10(diskInner)}
						oninput={(e) => (diskInner = 10 ** Number(e.currentTarget.value))}
					/>
					<span class="val">{radiiLabel(diskInner)} r_s</span>

					<span class="lbl" title="Outer edge, Schwarzschild radii">Outer</span>
					<input
						type="range"
						min={Math.log10(3.1)}
						max="7"
						step="0.01"
						value={Math.log10(diskOuter)}
						oninput={(e) => (diskOuter = 10 ** Number(e.currentTarget.value))}
					/>
					<span class="val">{radiiLabel(diskOuter)} r_s</span>

					<span
						class="lbl"
						title="Absolute G magnitude of the disk's own light, seen at its inclination from the Sun"
						>Brightness</span
					>
					<input type="range" min="-8" max="14" step="0.1" bind:value={diskMag} />
					<span class="val">M {diskMag.toFixed(1)}</span>

					<span class="lbl" title="The graphics options' count of the disk's images">Images</span>
					<label class="wide"
						><input
							type="checkbox"
							checked={diskOrders === 2}
							onchange={(e) => (diskOrders = e.currentTarget.checked ? 2 : 1)}
						/> around the hole</label
					>

					<span class="lbl" title="Put the camera at an angle from the disk's spin axis">View</span>
					<div class="wide actions">
						{#each [10, 50, 80, 89] as tilt (tilt)}
							<button type="button" onclick={() => viewDisk(tilt)}>{tilt}°</button>
						{/each}
					</div>
				{/if}
			</div>
			{#if diskName}<p class="hint">Test data. {diskReadout}</p>{/if}

			<div class="section"><span>Render</span></div>
			<div class="grid">
				<span class="lbl">Sky</span>
				<select class="wide" bind:value={sky} onchange={applySky}>
					<option value="cube">skybox cube</option>
					<option value="grid">grid</option>
					<option value="stars">star points</option>
					<option value="glow">Milky Way glow</option>
					<option value="system">star system (test data)</option>
				</select>

				{#if sky === 'system'}
					<span class="lbl" title="Where the companion is on its orbit, from periastron">Phase</span
					>
					<input type="range" min="0" max="1" step="0.001" bind:value={phase} />
					<span class="val">{phase.toFixed(3)}</span>

					<span class="lbl" title="Keep the camera on the line through the hole and the companion"
						>Camera</span
					>
					<label class="wide"
						><input type="checkbox" bind:checked={behind} /> companion behind the hole</label
					>

					<span class="lbl" title="The same line from the companion's side: it is before the hole"
						>Side</span
					>
					<label class="wide"
						><input type="checkbox" bind:checked={front} disabled={!behind} /> companion in front</label
					>

					<span
						class="lbl"
						title="The companion's centre from the line through the hole, in its radii: 1 grazes"
						>Off line</span
					>
					<input
						type="range"
						min="0"
						max="20"
						step="0.01"
						bind:value={offLine}
						disabled={!behind}
					/>
					<span class="val">{offLine.toFixed(2)} R</span>

					<span class="lbl" title="A disc before or behind the hole, to show the depth order"
						>Marker</span
					>
					<select class="wide" bind:value={marker}>
						{#each MARKERS as m (m)}
							<option value={m}>{m}</option>
						{/each}
					</select>

					<span class="lbl" title="The graphics options' switch for the secondary images"
						>Images</span
					>
					<label class="wide"><input type="checkbox" bind:checked={secondImages} /> second</label>
				{/if}

				{#if sky === 'glow'}
					<span class="lbl" title="The glow of the graphics preset in the gt parameter">Glow</span>
					<span class="val wide">{glowTier}: {glowState}</span>

					<span class="lbl" title="Off: the glow as the app draws it with no hole">Glow lens</span>
					<label class="wide"><input type="checkbox" bind:checked={glowLens} /> lensed</label>
				{/if}

				{#if pointSky}
					<span class="lbl" title="Stars the starfield draws now">Stars</span>
					<span class="val wide">{starStats}</span>

					<span class="lbl" title="Off: the stars as the app draws them with no hole">Lens</span>
					<label class="wide"
						><input type="checkbox" bind:checked={starLens} onchange={applyStarLens} /> lensed</label
					>

					<span class="lbl" title="The graphics options' switch for the secondary images"
						>Images</span
					>
					<label class="wide"
						><input type="checkbox" bind:checked={secondImages} onchange={applyStarLens} /> second</label
					>
				{/if}

				<span class="lbl" title="Factor on the skybox cube's light">Sky gain</span>
				<input
					type="range"
					min="0"
					max="6"
					step="0.1"
					bind:value={skyGain}
					oninput={applySkyGain}
					disabled={sky !== 'cube'}
				/>
				<span class="val">×{(2 ** skyGain).toPrecision(2)}</span>

				<span
					class="lbl"
					title="Stops on the tone mapping's exposure, over the whole frame after the bloom"
					>Exposure</span
				>
				<input
					type="range"
					min="-16"
					max="8"
					step="0.1"
					bind:value={exposureEv}
					oninput={applyExposure}
				/>
				<span class="val">{exposureEv > 0 ? '+' : ''}{exposureEv.toFixed(1)} EV</span>

				<span class="lbl" title="How the deflection table is stored on the GPU">Table</span>
				<select class="wide" bind:value={format} onchange={applyFormat}>
					{#each FORMATS as f (f)}
						<option value={f} disabled={f === 'r32f' && !floatLinear}>{f}</option>
					{/each}
				</select>
			</div>
			{#if skyNote}<p class="hint">{skyNote}</p>{/if}
			{#if sky === 'system'}<p class="hint">Gaia BH1, test data. {systemNote}</p>{/if}

			<div class="section">
				<span>Reference check</span>
				<div class="actions">
					<button type="button" onclick={runCheck}>run</button>
				</div>
			</div>
			{#if checkNote}<p class="hint">{checkNote}</p>{/if}
			{#if check}
				<div class="grid">
					<span class="lbl" title="Pixels compared, off the photon ring">Pixels</span>
					<span class="val wide">{check.compared}</span>

					<span class="lbl" title="Shader and geodesic agree on captured or not">Shadow</span>
					<span class="val wide">{(check.fateAgreement * 100).toFixed(2)}%</span>

					<span class="lbl" title="Angle between the shader's far direction and the geodesic's"
						>Median</span
					>
					<span class="val wide">{(check.median * 1e3).toPrecision(2)} mrad</span>

					<span class="lbl">99%</span>
					<span class="val wide">{(check.p99 * 1e3).toPrecision(2)} mrad</span>

					<span class="lbl">Max</span>
					<span class="val wide">{(check.max * 1e3).toPrecision(2)} mrad</span>

					<span class="lbl" title="Pixels within 1e-3 of the critical ray, and their largest error"
						>Ring</span
					>
					<span class="val wide">{check.ring} · {(check.ringMax * 1e3).toPrecision(2)} mrad</span>

					<span class="lbl" title="Pixels outside the quad, and the largest bend they miss"
						>Outside</span
					>
					<span class="val wide"
						>{check.uncovered} · {(check.uncoveredMaxBend * 1e3).toPrecision(2)} mrad</span
					>

					<span class="lbl" title="Escaping pixels with no finite direction">Invalid</span>
					<span class="val wide">{check.invalid}</span>

					<span
						class="lbl"
						title="bhPointLens on the GPU against pointLens, largest relative difference"
						>Point lens</span
					>
					<span class="val wide">{pointLensError?.toExponential(1)}</span>
				</div>
			{/if}

			<div class="section">
				<span>Disk check</span>
				<div class="actions">
					<button type="button" onclick={runDiskCheck}>run</button>
				</div>
			</div>
			{#if diskNote}<p class="hint">{diskNote}</p>{/if}
			{#if diskCheck}
				<div class="grid">
					{#each diskCheck as image, k (k)}
						<span
							class="lbl"
							title="Pixels on the disk in shader and geodesic · in one only · in the ring band · that the quad misses"
							>{k ? 'Around' : 'Direct'}</span
						>
						<span class="val wide"
							>{image.compared} · {image.edge} · {image.ring} · {image.uncovered}</span
						>

						<span
							class="lbl"
							title="Error of the radius, as pixels of 1 mrad on the screen: median · 99% · max"
							>radius</span
						>
						<span class="val wide"
							>{(image.radius.median * 1e3).toPrecision(2)} · {(image.radius.p99 * 1e3).toPrecision(
								2
							)} · {(image.radius.max * 1e3).toPrecision(2)} px</span
						>

						<span class="lbl" title="Relative error of the radius: median · 99% · max"
							>relative</span
						>
						<span class="val wide"
							>{image.radiusRelative.median.toExponential(1)} · {image.radiusRelative.p99.toExponential(
								1
							)} · {image.radiusRelative.max.toExponential(1)}</span
						>

						<span
							class="lbl"
							title="Error of the angle about the hole, as pixels of 1 mrad on the screen: median · max"
							>azimuth</span
						>
						<span class="val wide"
							>{(image.azimuth.median * 1e3).toPrecision(2)} · {(
								image.azimuth.max * 1e3
							).toPrecision(2)} px</span
						>

						<span class="lbl" title="Relative error of the shift of the light: median · 99% · max"
							>shift</span
						>
						<span class="val wide"
							>{image.shift.median.toExponential(1)} · {image.shift.p99.toExponential(1)} · {image.shift.max.toExponential(
								1
							)}</span
						>
					{/each}
				</div>
			{/if}

			<div class="section">
				<span>Glow check</span>
				<div class="actions">
					<button type="button" onclick={runGlowCheck}>run</button>
				</div>
			</div>
			{#if glowNote}<p class="hint">{glowNote}</p>{/if}
			{#if glowCheck}
				{@const { sky: lensed, frame: frames } = glowCheck}
				<div class="grid">
					{#if lensed}
						<span class="lbl" title="Pixels compared · in the ring band · that the draw leaves out"
							>Pixels</span
						>
						<span class="val wide">{lensed.compared} · {lensed.ring} · {lensed.uncovered}</span>

						<span
							class="lbl"
							title="Screen value of the plain glow along the geodesic: median · max">Level</span
						>
						<span class="val wide"
							>{lensed.level.median.toPrecision(2)} · {lensed.level.max.toPrecision(2)}</span
						>

						<span
							class="lbl"
							title="Largest channel difference from the plain glow along the geodesic: median · 99% · max"
							>Error</span
						>
						<span class="val wide"
							>{lensed.error.median.toExponential(1)} · {lensed.error.p99.toExponential(1)} · {lensed.error.max.toExponential(
								1
							)}</span
						>

						{#if lensed.sources}
							<span
								class="lbl"
								title="The all-sky map against the frame's target, in the view: median · 99% · max"
								>Map</span
							>
							<span class="val wide"
								>{lensed.sources.median.toExponential(1)} · {lensed.sources.p99.toExponential(1)} ·
								{lensed.sources.max.toExponential(1)}</span
							>
						{/if}
					{/if}

					<span
						class="lbl"
						title="Largest change of the frame from the lensed glow: anywhere · at the box's edge · outside it"
						>Frame</span
					>
					<span class="val wide"
						>{frames.changed.toExponential(1)} · {frames.edge.toExponential(1)} · {frames.outside.toExponential(
							1
						)}</span
					>

					<span class="lbl" title="Largest value inside the shadow">Shadow</span>
					<span class="val wide">{frames.shadow.toExponential(1)}</span>
				</div>
			{/if}

			<div class="section">
				<span>Star check</span>
				<div class="actions">
					<button type="button" onclick={runStarCheck}>run</button>
				</div>
			</div>
			{#if starNote}<p class="hint">{starNote}</p>{/if}
			{#if starCheck}
				<div class="grid">
					<span class="lbl" title="Share of the image table in the lens, and the blueshift factor"
						>Table · g</span
					>
					<span class="val wide">{starCheck.table.toFixed(2)} · {starCheck.g.toPrecision(5)}</span>
					{#each [['Primary', starCheck.primary], ['Secondary', starCheck.secondary]] as const as [name, image] (name)}
						<span class="lbl" title="Stars compared · stars with no image in the shader"
							>{name}</span
						>
						<span class="val wide">{image.stars} · {image.missing}</span>

						<span
							class="lbl"
							title="Angle from the shader's image to the reference's: median · 99% · max"
							>direction</span
						>
						<span class="val wide"
							>{(image.direction.median * 1e3).toPrecision(2)} · {(
								image.direction.p99 * 1e3
							).toPrecision(2)} · {(image.direction.max * 1e3).toPrecision(2)} mrad</span
						>

						<span class="lbl" title="Relative error of the magnification: median · 99% · max"
							>flux</span
						>
						<span class="val wide"
							>{image.flux.median.toExponential(1)} · {image.flux.p99.toExponential(1)} · {image.flux.max.toExponential(
								1
							)}</span
						>
					{/each}
					<span
						class="lbl"
						title="Error of a star's own direction in the shader, with no lens: median · max"
						>Star place</span
					>
					<span class="val wide"
						>{(starCheck.source.median * 1e3).toPrecision(2)} · {(
							starCheck.source.max * 1e3
						).toPrecision(2)} mrad</span
					>

					<span class="lbl" title="Relative error of the blueshift's flux factor: median · max"
						>Blueshift</span
					>
					<span class="val wide"
						>{starCheck.shift.median.toExponential(1)} · {starCheck.shift.max.toExponential(
							1
						)}</span
					>

					<span class="lbl" title="Largest channel error of the colour seen">Colour</span>
					<span class="val wide">{starCheck.colour.toExponential(1)}</span>

					<span class="lbl" title="Largest flux factor of a checked star: lens and blueshift"
						>Brightest</span
					>
					<span class="val wide">×{starCheck.brightest.toPrecision(3)}</span>

					<span
						class="lbl"
						title="Stars no farther than the hole · the largest shift and flux change that the shader gives one"
						>In front</span
					>
					<span class="val wide"
						>{starCheck.front.stars} · {(starCheck.front.shift * 1e3).toPrecision(2)} mrad · {starCheck.front.flux.toExponential(
							1
						)}</span
					>

					<span
						class="lbl"
						title="Checked stars of the lensed nodes with an image in the view · pixels that those nodes light in a 512 px target"
						>Drawn</span
					>
					<span class="val wide">{starCheck.drawn.inView} · {starCheck.drawn.pixels}</span>

					<span
						class="lbl"
						title="Nodes on the plain program · the largest shift and flux change that the reference has for their stars"
						>Unlensed</span
					>
					<span class="val wide"
						>{starCheck.unlensed.nodes} · {(starCheck.unlensed.shift / starCheck.pixel).toPrecision(
							2
						)} px · {starCheck.unlensed.flux.toExponential(1)}</span
					>
				</div>
			{/if}
		{/if}
	</div>
</div>

<style>
	.page {
		position: fixed;
		inset: 0;
		background: #05070c;
	}
	canvas {
		width: 100%;
		height: 100%;
		display: block;
		touch-action: none;
	}
	.panel {
		position: absolute;
		top: 12px;
		left: 12px;
		width: 340px;
		max-width: calc(100vw - 24px);
		max-height: calc(100vh - 24px);
		overflow-y: auto;
		background: rgba(15, 17, 21, 0.82);
		backdrop-filter: blur(6px);
		border: 1px solid #2b2f38;
		border-radius: 10px;
		padding: 12px 14px;
		color: #e7e9ee;
		font:
			12px/1.4 ui-monospace,
			monospace;
	}
	.panel.collapsed {
		overflow: visible;
	}
	.row.header {
		display: flex;
		align-items: center;
		gap: 8px;
	}
	.collapse {
		flex: none;
		width: 22px;
		height: 22px;
		background: #21262d;
		color: #e7e9ee;
		border: 1px solid #2b2f38;
		border-radius: 6px;
		cursor: pointer;
		font: inherit;
		line-height: 1;
	}
	.collapse:hover {
		background: #2b313a;
	}
	.title {
		flex: 1;
		font-weight: 600;
		font-size: 13px;
	}
	.fps {
		color: #9aa1ad;
		font-variant-numeric: tabular-nums;
	}
	select {
		background: #21262d;
		color: #e7e9ee;
		border: 1px solid #2b2f38;
		border-radius: 6px;
		padding: 3px 6px;
		font: inherit;
		width: 100%;
		text-overflow: ellipsis;
	}
	.hint {
		color: #9aa1ad;
		margin: 6px 0 4px;
	}
	.section {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin: 12px 0 6px;
		padding-top: 8px;
		border-top: 1px solid #2b2f3888;
		font-weight: 600;
		color: #c7ccd6;
	}
	.actions {
		display: flex;
		gap: 8px;
	}
	.actions button {
		background: none;
		border: none;
		color: #9aa1ad;
		text-decoration: underline;
		cursor: pointer;
		font: inherit;
	}
	.actions button:hover {
		color: #e7e9ee;
	}
	.presets {
		display: flex;
		gap: 6px;
		margin-bottom: 8px;
	}
	.presets button {
		flex: 1;
		background: #21262d;
		color: #c7ccd6;
		border: 1px solid #2b2f38;
		border-radius: 6px;
		padding: 4px 2px;
		cursor: pointer;
		font: inherit;
	}
	.presets button:hover {
		background: #2b313a;
		color: #e7e9ee;
	}
	/* Label, control, value. The label and value columns have the same least
	   width in every section, so the sliders line up from one to the next. */
	.grid {
		display: grid;
		grid-template-columns: minmax(11ch, max-content) minmax(0, 1fr) minmax(10ch, auto);
		gap: 6px 10px;
		align-items: center;
	}
	/* A cell that takes the control's column and the value's. */
	.wide {
		grid-column: 2 / -1;
	}
	.lbl {
		color: #9aa1ad;
	}
	.val {
		text-align: end;
		font-variant-numeric: tabular-nums;
		white-space: nowrap;
	}
	.val.wide {
		white-space: normal;
	}
	input[type='range'] {
		width: 100%;
		height: 12px;
	}
</style>
