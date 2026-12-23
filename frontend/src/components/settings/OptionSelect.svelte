<script lang="ts" generics="T extends string | number">
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';

	interface Props {
		label: string;
		value: T;
		options: readonly { value: T; label: string; disabled?: boolean }[];
		onSelect: (value: T) => void;
	}

	let { label, value, options, onSelect }: Props = $props();
</script>

<label class="flex items-center justify-between gap-3">
	<span class="min-w-0 text-sm font-medium">{label}</span>
	<span class="relative shrink-0">
		<select
			class="appearance-none rounded-md border border-input bg-background pe-7 ps-2.5 py-1.5 text-sm
				cursor-pointer hover:bg-accent transition-colors
				focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
			aria-label={label}
			bind:value={() => value, onSelect}
		>
			{#each options as opt (opt.value)}
				<option value={opt.value} disabled={opt.disabled}>{opt.label}</option>
			{/each}
		</select>
		<ChevronDownIcon
			class="absolute end-1.5 top-1/2 -translate-y-1/2 size-3.5 opacity-50 pointer-events-none"
		/>
	</span>
</label>
