<script lang="ts">
	import { galaxyLightUniforms } from '#lib/scene/starfield/material.ts';
	import { onMount } from 'svelte';
	import XIcon from '@lucide/svelte/icons/x';
	import * as m from '#lib/paraglide/messages.js';
	import type { SceneRenderer } from '#lib/scene/renderer.ts';
	import type { AtmosphereParams } from '#lib/scene/objects/surface/atmosphere.ts';
	import type { ExposureTuning } from '#lib/scene/exposure/auto-exposure.ts';
	import { getSettings } from '#lib/state/settings.svelte.ts';

	interface Props {
		getRenderer: () => SceneRenderer | undefined;
	}

	let { getRenderer }: Props = $props();
	const settings = getSettings();
	const galaxyControls = [
		{ label: 'Anchor (px)', key: 'uGalaxyAnchor', min: 0.25, max: 8, step: 0.25 },
		{ label: 'Growth power', key: 'uGalaxyGrowth', min: 0, max: 3, step: 0.05 },
		{ label: 'Gain', key: 'uGalaxyGain', min: 0, max: 32, step: 0.1 }
	] as const;
	let galaxy = $state(galaxyControls.map(({ key }) => galaxyLightUniforms[key].value));

	// Mirrors the layer-menu render toggles so lighting experiments don't
	// need round-trips to a separate menu.
	const SCENE_TOGGLES: { label: string; get: () => boolean; set: (v: boolean) => void }[] = [
		{ label: 'Clouds', get: () => settings.showClouds, set: (v) => settings.setShowClouds(v) },
		{
			label: 'Atmospheres',
			get: () => settings.showAtmospheres,
			set: (v) => settings.setShowAtmospheres(v)
		},
		{
			label: 'High ambient',
			get: () => settings.highAmbient,
			set: (v) => settings.setHighAmbient(v)
		},
		{
			label: 'Fixed exposure',
			get: () => settings.realisticLighting,
			set: (v) => settings.setRealisticLighting(v)
		},
		{
			label: 'Physical exposure',
			get: () => settings.physicalExposure,
			set: (v) => settings.setPhysicalExposure(v)
		}
	];

	// The renderer holds the tuning, so it survives panel close/reopen.
	let tuning = $state<ExposureTuning | null>(null);
	let exposureEv = $state(0);

	function tune(change: Partial<ExposureTuning>): void {
		const r = getRenderer();
		if (!r || !tuning) return;
		Object.assign(r.exposure.tuning, change);
		tuning = { ...r.exposure.tuning };
		r.invalidate();
	}

	// Global exposure multiplier on every direct-sunlight path. Lives in the
	// renderer so it survives panel close/reopen.
	let sunX = $state(0);
	let sunSynced = false;

	// Coefficient sliders are log2 multipliers over the shipped params, so one
	// panel serves every body regardless of absolute magnitude. Gains and the
	// baked-texture compensation are absolute.
	let bodyId = $state<string | null>(null);
	let comp = $state(1);
	let sunIntensity = $state(5);
	let multiScatter = $state(0.3);
	let rayleighX = $state(0);
	let mieX = $state(0);
	let mieAbsX = $state(0);
	let absorberX = $state(0);
	let rayleighHX = $state(0);
	let mieHX = $state(0);
	let copied = $state(false);

	let shipped: AtmosphereParams | null = null;

	const LOG_SLIDERS: { label: string; get: () => number; set: (v: number) => void }[] = [
		{ label: 'Rayleigh β', get: () => rayleighX, set: (v) => (rayleighX = v) },
		{ label: 'Mie β', get: () => mieX, set: (v) => (mieX = v) },
		{ label: 'Mie absorb', get: () => mieAbsX, set: (v) => (mieAbsX = v) },
		{ label: 'Absorber β', get: () => absorberX, set: (v) => (absorberX = v) },
		{ label: 'Rayleigh H', get: () => rayleighHX, set: (v) => (rayleighHX = v) },
		{ label: 'Mie H', get: () => mieHX, set: (v) => (mieHX = v) }
	];

	function pushSun(): void {
		getRenderer()?.setSunIntensityScale(2 ** sunX);
	}

	function resetSun(): void {
		sunX = 0;
		pushSun();
	}

	function resolved(): AtmosphereParams | null {
		if (!shipped) return null;
		const scale3 = (v: [number, number, number], f: number): [number, number, number] => [
			v[0] * f,
			v[1] * f,
			v[2] * f
		];
		return {
			...shipped,
			rayleighScatterPerKm: scale3(shipped.rayleighScatterPerKm, 2 ** rayleighX),
			mieScatterPerKm: scale3(shipped.mieScatterPerKm, 2 ** mieX),
			mieMultiScatterPerKm: scale3(shipped.mieMultiScatterPerKm, 2 ** mieX),
			mieAbsorptionPerKm: scale3(shipped.mieAbsorptionPerKm, 2 ** mieAbsX),
			absorptionPerKm: scale3(shipped.absorptionPerKm, 2 ** absorberX),
			rayleighScaleHeightKm: shipped.rayleighScaleHeightKm * 2 ** rayleighHX,
			mieScaleHeightKm: shipped.mieScaleHeightKm * 2 ** mieHX,
			bakedCompensation: comp,
			multiScatterGain: multiScatter,
			sunIntensity
		};
	}

	function push(): void {
		const p = resolved();
		if (p) getRenderer()?.setFocusedAtmosphereParams(p);
	}

	// Recover slider state from a body's live params so refocusing a tuned body
	// shows its actual values, not a stale shipped baseline.
	function syncFrom(current: AtmosphereParams, base: AtmosphereParams): void {
		const ratio = (a: number, b: number) => (b > 0 && a > 0 ? Math.log2(a / b) : 0);
		comp = current.bakedCompensation;
		sunIntensity = current.sunIntensity;
		multiScatter = current.multiScatterGain;
		rayleighX = ratio(current.rayleighScatterPerKm[0], base.rayleighScatterPerKm[0]);
		mieX = ratio(current.mieScatterPerKm[0], base.mieScatterPerKm[0]);
		mieAbsX = ratio(current.mieAbsorptionPerKm[0], base.mieAbsorptionPerKm[0]);
		absorberX = ratio(current.absorptionPerKm[1], base.absorptionPerKm[1]);
		rayleighHX = ratio(current.rayleighScaleHeightKm, base.rayleighScaleHeightKm);
		mieHX = ratio(current.mieScaleHeightKm, base.mieScaleHeightKm);
	}

	function resetShipped(): void {
		if (!shipped) return;
		syncFrom(shipped, shipped);
		push();
	}

	function setComp(v: number): void {
		comp = v;
		push();
	}

	async function copyJson(): Promise<void> {
		const p = resolved();
		if (!p) return;
		// miePhase is a 384-float offline table, pointless in a param dump.
		const rest = { ...p, miePhase: undefined };
		await navigator.clipboard.writeText(JSON.stringify(rest, null, '\t'));
		copied = true;
		setTimeout(() => (copied = false), 1200);
	}

	onMount(() => {
		let raf = 0;
		let lastPoll = 0;
		const tick = (now: number) => {
			raf = requestAnimationFrame(tick);
			if (now - lastPoll < 250) return;
			lastPoll = now;
			const r = getRenderer();
			if (!r) return;
			if (!sunSynced) {
				sunX = Math.log2(r.getSunIntensityScale());
				sunSynced = true;
			}
			tuning ??= { ...r.exposure.tuning };
			exposureEv = r.exposure.ev;
			const atmo = r.getFocusedAtmosphere();
			if (!atmo) {
				bodyId = null;
				shipped = null;
				return;
			}
			if (atmo.id !== bodyId) {
				bodyId = atmo.id;
				shipped = atmo.shipped;
				syncFrom(atmo.current, atmo.shipped);
			}
		};
		raf = requestAnimationFrame(tick);
		return () => cancelAnimationFrame(raf);
	});
</script>

<div
	class="absolute top-24 end-3 z-20 max-md:static max-md:min-h-0
		rounded-md bg-background/80 backdrop-blur-sm border border-border/60
		px-3 py-2 text-[11px] font-mono leading-tight text-foreground/90
		shadow-md w-[420px] max-w-[calc(100vw-1.5rem)] select-text
		max-h-[calc(100dvh-7rem)] overflow-y-auto overscroll-contain"
	role="group"
	aria-label="Lighting tuner debug controls"
>
	<div class="flex items-center justify-between mb-2">
		<span class="font-semibold text-foreground">Lighting tuner</span>
		<div class="flex items-center gap-3">
			<button
				type="button"
				class="text-muted-foreground hover:text-foreground underline"
				onclick={resetSun}
			>
				×1
			</button>
			<button
				type="button"
				class="inline-flex items-center justify-center w-5 h-5 rounded
					hover:bg-accent transition-colors cursor-pointer"
				onclick={() => settings.setShowLightingTuner(false)}
				aria-label={m.close()}
			>
				<XIcon class="size-3.5" />
			</button>
		</div>
	</div>

	<div class="grid grid-cols-[auto_1fr_auto] gap-x-3 gap-y-1.5 items-center">
		<span class="text-muted-foreground" title="Multiplies every direct-sunlight path">
			Sun light
		</span>
		<input
			type="range"
			min="-3"
			max="3"
			step="0.05"
			bind:value={sunX}
			oninput={pushSun}
			class="w-full h-3"
		/>
		<span class="text-end tabular-nums w-14">×{(2 ** sunX).toFixed(2)}</span>
	</div>

	<div class="mt-2 pt-2 border-t border-border/40 grid grid-cols-2 gap-x-3 gap-y-1">
		{#each SCENE_TOGGLES as t (t.label)}
			<label class="flex items-center gap-2 cursor-pointer">
				<input type="checkbox" checked={t.get()} onchange={(e) => t.set(e.currentTarget.checked)} />
				<span>{t.label}</span>
			</label>
		{/each}
	</div>

	<div class="mt-2 pt-2 border-t border-border/40 font-semibold">Resolved galaxies</div>
	<div class="grid grid-cols-[auto_1fr_auto] gap-x-3 gap-y-1.5 items-center">
		{#each galaxyControls as control, i (control.key)}
			<span>{control.label}</span>
			<input
				type="range"
				class="w-full h-3"
				aria-label={control.label}
				min={control.min}
				max={control.max}
				step={control.step}
				value={galaxy[i]}
				oninput={(e) => {
					galaxy[i] = galaxyLightUniforms[control.key].value = e.currentTarget.valueAsNumber;
					getRenderer()?.invalidate();
				}}
			/>
			<span class="text-end tabular-nums w-14">{galaxy[i].toFixed(2)}</span>
		{/each}
	</div>
	{#if settings.physicalExposure && tuning}
		<div class="flex items-center justify-between mt-3 mb-2 pt-2 border-t border-border/40">
			<span class="font-semibold text-foreground">Exposure</span>
			<span class="tabular-nums" title="Stops over the exposure of a sunlit surface at 1 AU">
				{exposureEv >= 0 ? '+' : ''}{exposureEv.toFixed(1)} EV
			</span>
		</div>
		<div class="grid grid-cols-2 gap-x-3 gap-y-1 mb-1.5">
			<label class="flex items-center gap-2 cursor-pointer">
				<span class="text-muted-foreground">Metering</span>
				<select
					class="bg-transparent border border-border/60 rounded px-1"
					value={tuning.metering}
					onchange={(e) => tune({ metering: e.currentTarget.value as ExposureTuning['metering'] })}
				>
					<option value="area">area (small sources clip)</option>
					<option value="flux">flux (mean light)</option>
				</select>
			</label>
			<label class="flex items-center gap-2 cursor-pointer">
				<input
					type="checkbox"
					checked={tuning.locked}
					onchange={(e) => tune({ locked: e.currentTarget.checked })}
				/>
				<span>Lock</span>
			</label>
		</div>
		<div class="grid grid-cols-[auto_1fr_auto] gap-x-3 gap-y-1.5 items-center">
			<span class="text-muted-foreground" title="Stops over the metered exposure">Compensation</span
			>
			<input
				type="range"
				min="-10"
				max="10"
				step="0.1"
				value={tuning.compensationEv}
				oninput={(e) => tune({ compensationEv: Number(e.currentTarget.value) })}
				class="w-full h-3"
			/>
			<span class="text-end tabular-nums w-14">{tuning.compensationEv.toFixed(1)} EV</span>

			<span class="text-muted-foreground" title="Share of the frame the area metering lets clip">
				Clipped area
			</span>
			<input
				type="range"
				min="-3"
				max="-0.5"
				step="0.05"
				value={Math.log10(tuning.clippedShare)}
				oninput={(e) => tune({ clippedShare: 10 ** Number(e.currentTarget.value) })}
				class="w-full h-3"
			/>
			<span class="text-end tabular-nums w-14">{(tuning.clippedShare * 100).toFixed(1)}%</span>

			<span class="text-muted-foreground" title="Share of the light the glare spreads">Glare</span>
			<input
				type="range"
				min="0"
				max="0.2"
				step="0.005"
				value={tuning.glare}
				oninput={(e) => tune({ glare: Number(e.currentTarget.value) })}
				class="w-full h-3"
			/>
			<span class="text-end tabular-nums w-14">{(tuning.glare * 100).toFixed(1)}%</span>

			<span class="text-muted-foreground" title="Luminance of the brightest night lights (cd/m²)">
				Night lights
			</span>
			<input
				type="range"
				min="-2"
				max="1"
				step="0.05"
				value={Math.log10(tuning.nightLights)}
				oninput={(e) => tune({ nightLights: 10 ** Number(e.currentTarget.value) })}
				class="w-full h-3"
			/>
			<span class="text-end tabular-nums w-14">{tuning.nightLights.toPrecision(2)}</span>

			<span class="text-muted-foreground" title="Sigma of a star dot's PSF (CSS px)">Star PSF</span>
			<input
				type="range"
				min="0.3"
				max="3"
				step="0.05"
				value={tuning.starPsf}
				oninput={(e) => tune({ starPsf: Number(e.currentTarget.value) })}
				class="w-full h-3"
			/>
			<span class="text-end tabular-nums w-14">{tuning.starPsf.toFixed(2)} px</span>
		</div>
		<label
			class="flex items-center gap-2 cursor-pointer mt-1.5"
			title="A star dot past white grows, with the same light"
		>
			<input
				type="checkbox"
				checked={tuning.starGrow}
				onchange={(e) => tune({ starGrow: e.currentTarget.checked })}
			/>
			<span>Bright stars grow</span>
		</label>
	{/if}

	<div class="flex items-center justify-between mt-3 mb-2 pt-2 border-t border-border/40">
		<span class="font-semibold text-foreground">
			Atmosphere {bodyId ? `· ${bodyId}` : ''}
		</span>
		{#if bodyId}
			<div class="flex items-center gap-2">
				<button
					type="button"
					class="text-muted-foreground hover:text-foreground underline"
					onclick={resetShipped}
				>
					shipped
				</button>
				<button
					type="button"
					class="text-muted-foreground hover:text-foreground underline"
					onclick={copyJson}
				>
					{copied ? 'copied!' : 'copy JSON'}
				</button>
			</div>
		{/if}
	</div>

	{#if !bodyId}
		<div class="text-muted-foreground">Focused body has no atmosphere shell.</div>
	{:else}
		<div class="grid grid-cols-[auto_1fr_auto] gap-x-3 gap-y-1.5 items-center">
			<span class="text-muted-foreground" title="0 = pre-compensation look">Baked comp</span>
			<input
				type="range"
				min="0"
				max="1"
				step="0.01"
				value={comp}
				oninput={(e) => setComp(Number(e.currentTarget.value))}
				class="w-full h-3"
			/>
			<span class="text-end tabular-nums w-14">{comp.toFixed(2)}</span>

			<span class="text-muted-foreground">Atmo sun</span>
			<input
				type="range"
				min="0"
				max="40"
				step="0.1"
				value={sunIntensity}
				oninput={(e) => {
					sunIntensity = Number(e.currentTarget.value);
					push();
				}}
				class="w-full h-3"
			/>
			<span class="text-end tabular-nums w-14">{sunIntensity.toFixed(1)}</span>

			<span class="text-muted-foreground">Multi-scat</span>
			<input
				type="range"
				min="0"
				max="3"
				step="0.05"
				value={multiScatter}
				oninput={(e) => {
					multiScatter = Number(e.currentTarget.value);
					push();
				}}
				class="w-full h-3"
			/>
			<span class="text-end tabular-nums w-14">{multiScatter.toFixed(2)}</span>

			{#each LOG_SLIDERS as s (s.label)}
				<span class="text-muted-foreground">{s.label}</span>
				<input
					type="range"
					min="-4"
					max="4"
					step="0.05"
					value={s.get()}
					oninput={(e) => {
						s.set(Number(e.currentTarget.value));
						push();
					}}
					class="w-full h-3"
				/>
				<span class="text-end tabular-nums w-14">×{(2 ** s.get()).toFixed(2)}</span>
			{/each}
		</div>
	{/if}
</div>
