<script lang="ts">
	import { Slider } from '#lib/components/ui/slider/index.js';

	interface Props {
		label: string;
		value: number;
		min: number;
		max: number;
		step: number;
		format: (value: number) => string;
		/** Called once the thumb is let go: some options rebuild a lot. */
		onCommit: (value: number) => void;
	}

	let { label, value, min, max, step, format, onCommit }: Props = $props();

	/** The value's place on the track: a preset can sit between two steps. */
	const placed = $derived(
		Math.min(max, Math.max(min, min + Math.round((value - min) / step) * step))
	);
	let dragged = $state<number | null>(null);
	const text = $derived(format(dragged ?? value));
</script>

<div class="flex flex-col gap-2.5">
	<div class="flex items-baseline justify-between gap-3">
		<div class="min-w-0 text-sm font-medium">{label}</div>
		<div class="shrink-0 text-xs text-muted-foreground tabular-nums">{text}</div>
	</div>
	<Slider
		type="single"
		value={dragged ?? placed}
		onValueChange={(v: number) => (dragged = v === placed ? null : v)}
		onValueCommit={(v: number) => {
			dragged = null;
			if (v !== placed) onCommit(v);
		}}
		{min}
		{max}
		{step}
		thumbProps={{ 'aria-label': label, 'aria-valuetext': text }}
	/>
</div>
