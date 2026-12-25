<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import { Switch } from '#lib/components/ui/switch/index.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { isLowEndDevice } from '#lib/device.ts';
	import { getSettings } from '#lib/state/settings.svelte.ts';
	import {
		ALL_POINTS,
		currentGraphics,
		currentPreset,
		type GraphicsOptions,
		type GraphicsQuality
	} from '#lib/scene/graphics.ts';
	import { recalibrateAtmosphere } from '#lib/scene/perf/atmosphere-calibration.ts';
	import OptionSelect from './OptionSelect.svelte';
	import OptionSlider from './OptionSlider.svelte';
	import { PRESET_LABELS } from './graphics-quality';

	type KeyOf<V> = {
		[K in keyof GraphicsOptions]: GraphicsOptions[K] extends V ? K : never;
	}[keyof GraphicsOptions];

	interface SliderRow {
		kind: 'slider';
		key: KeyOf<number>;
		label: () => string;
		min: number;
		max: number;
		step: number;
		format: (value: number) => string;
		/** What one step of the slider's unit is in the option's. */
		unit?: number;
	}
	interface ChoiceRow {
		kind: 'choice';
		key: KeyOf<string | number>;
		label: () => string;
		options: readonly { value: string | number; label: () => string; off?: () => boolean }[];
	}
	interface SwitchRow {
		kind: 'switch';
		key: KeyOf<boolean>;
		label: () => string;
	}
	type Row = SliderRow | ChoiceRow | SwitchRow;

	const settings = getSettings();
	const graphics = $derived(currentGraphics());

	const plain = new Intl.NumberFormat(getLocale());
	const percent = new Intl.NumberFormat(getLocale(), { style: 'percent' });
	const compact = new Intl.NumberFormat(getLocale(), { notation: 'compact' });
	const off = () => m.settings_reduced_motion_off();

	const levels = (['low', 'medium', 'high'] as const).map((value) => ({
		value,
		label: PRESET_LABELS[value]
	}));
	const times = (value: number) => ({
		value,
		label: () => (value > 1 ? `${plain.format(value)}×` : off())
	});
	const edge = (value: number) => ({ value, label: () => `${value / 1024}K` });
	const steps = (key: SliderRow['key'], label: () => string, min: number, max: number, step = 1) =>
		({ kind: 'slider', key, label, min, max, step, format: (v) => plain.format(v) }) as SliderRow;

	/** The slider's 100 % is every pixel of this screen. */
	const screenRatio = typeof window === 'undefined' ? 1 : window.devicePixelRatio;

	const DISPLAY: Row[] = [
		{
			kind: 'slider',
			key: 'pixelRatio',
			label: () => m.settings_graphics_resolution(),
			min: 25,
			max: 100,
			step: 5,
			unit: screenRatio / 100,
			format: (v) => percent.format(Math.min(v, 100) / 100)
		},
		{
			kind: 'choice',
			key: 'msaaSamples',
			label: () => m.settings_graphics_antialiasing(),
			options: [0, 2, 4, 8].map(times)
		},
		{
			kind: 'slider',
			key: 'bloomScale',
			label: () => m.settings_graphics_bloom(),
			min: 25,
			max: 100,
			step: 5,
			unit: 1 / 100,
			format: (v) => percent.format(v / 100)
		},
		{
			kind: 'choice',
			key: 'anisotropy',
			label: () => m.settings_graphics_anisotropy(),
			options: [1, 2, 4, 8, 16].map(times)
		}
	];

	const GROUPS: { title: () => string; rows: Row[] }[] = [
		{
			title: () => m.settings_graphics_section_atmosphere(),
			rows: [
				steps('atmosphereSteps', () => m.settings_graphics_scattering(), 4, 64),
				steps('atmosphereLightSteps', () => m.settings_graphics_sunlight(), 1, 16),
				{ kind: 'switch', key: 'sunsetTints', label: () => m.settings_graphics_sunset() },
				{ kind: 'switch', key: 'layeredHaze', label: () => m.settings_graphics_haze() },
				{ kind: 'switch', key: 'airShadows', label: () => m.settings_graphics_air_shadows() },
				{
					kind: 'choice',
					key: 'cloudVolume',
					label: () => m.settings_graphics_cloud_volume(),
					options: [{ value: 'off', label: off }, ...levels.slice(1)]
				}
			]
		},
		{
			title: () => m.settings_graphics_section_surfaces(),
			rows: [
				{
					kind: 'choice',
					key: 'textures',
					label: () => m.settings_graphics_textures(),
					options: levels
				},
				{
					...steps('surfaceWindows', () => m.settings_graphics_surface_detail(), 0, 6),
					format: (v) => (v > 0 ? plain.format(v) : off())
				},
				{
					...steps('terrainCells', () => m.settings_graphics_terrain(), 8, 32, 4),
					format: (v) => compact.format((125 + 14 * v) ** 2)
				},
				steps('terrainShadowSteps', () => m.settings_graphics_terrain_shadows(), 4, 64, 4),
				{
					kind: 'choice',
					key: 'structures',
					label: () => m.settings_graphics_structures(),
					options: [{ value: 'off', label: off }, ...levels]
				},
				{
					kind: 'choice',
					key: 'modelShadowSize',
					label: () => m.settings_graphics_model_shadows(),
					options: [1024, 2048, 4096].map(edge)
				}
			]
		},
		{
			title: () => m.settings_graphics_section_deep_space(),
			rows: [
				{
					kind: 'choice',
					key: 'milkyWay',
					label: () => m.settings_graphics_milky_way(),
					options: [...levels, { value: 'ultra', label: PRESET_LABELS.ultra }]
				},
				{
					kind: 'choice',
					key: 'dust',
					label: () => m.settings_graphics_dust(),
					options: levels.map((level) => ({
						...level,
						// The Milky Way past its own low level marches the dust's map.
						off: () => level.value === 'low' && graphics.milkyWay !== 'low'
					}))
				},
				{
					...steps('stars', () => m.settings_graphics_stars(), 600_000, 4_000_000, 100_000),
					format: (v) => compact.format(v)
				},
				{
					...steps('points', () => m.settings_graphics_points(), 100_000, ALL_POINTS, 100_000),
					format: (v) => (v >= ALL_POINTS ? m.settings_graphics_no_limit() : compact.format(v))
				},
				{
					kind: 'choice',
					key: 'skyboxFace',
					label: () => m.settings_graphics_skybox(),
					options: [2048, 4096].map(edge)
				},
				{
					kind: 'switch',
					key: 'blackHoleImages',
					label: () => m.settings_graphics_black_holes()
				}
			]
		}
	];

	const qualityOptions: { value: GraphicsQuality; label: string }[] = [
		{ value: 'auto', label: m.settings_auto() },
		...(['low', 'medium', 'high', 'ultra'] as const).map((value) => ({
			value,
			label: PRESET_LABELS[value]()
		})),
		{ value: 'custom', label: m.settings_quality_custom() }
	];

	const frameLimits = [0, 30, 60, 120].map((value) => ({
		value,
		label:
			value > 0
				? m.settings_graphics_fps({ value: plain.format(value) })
				: m.settings_graphics_no_limit()
	}));

	const auto = $derived(settings.graphicsQuality === 'auto');

	let recalibrating = $state(false);
	async function rerunBenchmark(): Promise<void> {
		recalibrating = true;
		try {
			await recalibrateAtmosphere();
		} finally {
			recalibrating = false;
		}
	}
</script>

{#snippet heading(title: string)}
	<h3 class="text-2xs font-semibold tracking-[0.12em] text-muted-foreground uppercase">{title}</h3>
{/snippet}

{#snippet source(value: string, from: string)}
	<span class="size-1.5 shrink-0 rounded-full bg-emerald-500" aria-hidden="true"></span>
	<span>{m.settings_auto_source({ value, source: from })}</span>
{/snippet}

{#snippet option(row: Row)}
	{#if row.kind === 'slider'}
		{@const unit = row.unit ?? 1}
		<OptionSlider
			label={row.label()}
			value={graphics[row.key] / unit}
			min={row.min}
			max={row.max}
			step={row.step}
			format={row.format}
			onCommit={(v) => settings.setGraphicsOptions({ [row.key]: v * unit })}
		/>
	{:else if row.kind === 'choice'}
		<OptionSelect
			label={row.label()}
			value={graphics[row.key] as string | number}
			options={row.options.map((o) => ({
				value: o.value,
				label: o.label(),
				disabled: o.off?.()
			}))}
			onSelect={(v) => settings.setGraphicsOptions({ [row.key]: v })}
		/>
	{:else}
		<label class="flex cursor-pointer items-center justify-between gap-3">
			<span class="min-w-0 text-sm font-medium">{row.label()}</span>
			<Switch
				bind:checked={
					() => graphics[row.key], (on) => settings.setGraphicsOptions({ [row.key]: on })
				}
				aria-label={row.label()}
			/>
		</label>
	{/if}
{/snippet}

<div class="flex flex-col gap-6 px-5 pb-5">
	<div class="flex flex-col gap-2">
		<OptionSelect
			label={m.settings_graphics_quality()}
			value={settings.graphicsQuality}
			options={qualityOptions}
			onSelect={(v) => settings.setGraphicsQuality(v)}
		/>
		{#if auto}
			<div class="flex items-center gap-1.5 text-xs text-muted-foreground">
				{@render source(
					PRESET_LABELS[currentPreset()](),
					settings.atmosphereCalibration
						? m.settings_source_benchmark()
						: m.settings_source_device()
				)}
				<button
					type="button"
					class="ms-auto shrink-0 cursor-pointer underline underline-offset-2 hover:text-foreground
						disabled:opacity-60 disabled:no-underline transition-colors
						focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring rounded-sm"
					disabled={recalibrating}
					onclick={rerunBenchmark}
				>
					{recalibrating ? m.settings_recalibrate_running() : m.settings_recalibrate()}
				</button>
			</div>
		{:else if settings.graphicsQuality === 'custom' && isLowEndDevice()}
			<p class="text-xs text-amber-600 dark:text-amber-400">{m.settings_graphics_low_memory()}</p>
		{/if}
	</div>

	<section class="flex flex-col gap-4">
		{@render heading(m.settings_section_display())}
		<OptionSelect
			label={m.settings_graphics_frame_limit()}
			value={settings.frameLimit}
			options={frameLimits}
			onSelect={(v) => settings.setFrameLimit(v)}
		/>
		{#each DISPLAY as row (row.key)}
			{@render option(row)}
		{/each}
	</section>

	{#each GROUPS as group, i (i)}
		<section class="flex flex-col gap-4">
			{@render heading(group.title())}
			{#if i === 0 && auto && settings.atmosphereAutoTier}
				<div class="flex items-center gap-1.5 text-xs text-muted-foreground">
					{@render source(PRESET_LABELS[settings.atmosphereAutoTier](), m.settings_source_perf())}
				</div>
			{/if}
			{#each group.rows as row (row.key)}
				{@render option(row)}
			{/each}
		</section>
	{/each}
</div>
