/** An /about video's callouts as text track cues. A phone's fullscreen player
 *  shows the video element alone, without the boxes under it, but draws its
 *  text tracks. */

import { saidAt, type AboutVideo } from './about-videos.svelte.ts';

/** Samples per second: finer than any callout's start, end or change of text. */
const RATE = 10;

export interface TrackCue {
	start: number;
	end: number;
	text: string;
	/** The callout's place in the video's list, for cues that start together. */
	order: number;
}

/** Each callout's spans on screen, one cue per text it shows. Overlapping cues
 *  stack, so each keeps its own box as in the page. */
export function calloutCues(video: AboutVideo, duration: number): TrackCue[] {
	const cues: TrackCue[] = [];
	const open = new Map<number, TrackCue>();
	const samples = Math.ceil(duration * RATE);
	for (let i = 0; i <= samples; i++) {
		// Integer steps, so a sample lands on 1.5 and not beside it.
		const time = i / RATE;
		const said = i < samples ? saidAt(video, time) : [];
		const now = new Map(said.map(({ callout, text }) => [video.callouts.indexOf(callout), text]));
		for (const [order, cue] of open) {
			if (now.get(order) === cue.text) continue;
			cue.end = Math.min(time, duration);
			cues.push(cue);
			open.delete(order);
		}
		for (const [order, text] of now)
			if (!open.has(order)) open.set(order, { start: time, end: time, text, order });
	}
	return cues.sort((a, b) => a.start - b.start || a.order - b.order);
}

/** A cue for the track: its text is read as WebVTT, which takes `<` and `&` for markup. */
export function vttCue({ start, end, text }: TrackCue): VTTCue {
	const cue = new VTTCue(
		start,
		end,
		text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
	);
	// The top, clear of the player's controls.
	cue.line = 0;
	return cue;
}
