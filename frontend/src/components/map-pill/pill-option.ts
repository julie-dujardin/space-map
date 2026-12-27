import type { Component } from 'svelte';

/** Choices behind one segment, under the name they share. */
export interface PillMenuGroup<T> {
	label?: string;
	items: { value: T; label: string; selected: boolean }[];
}

/** One end of a segmented pill: what it selects, and what it says it does. */
export interface PillOption<T> {
	value: T;
	label: string;
	/** Stands in for `label` on a phone. */
	shortLabel?: string;
	description: string;
	Icon: Component<{ class?: string }>;
	/** The segment opens these choices, and selects nothing by itself. */
	menu?: PillMenuGroup<T>[];
}
