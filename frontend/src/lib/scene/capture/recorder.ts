/**
 * Records a scenario frame by frame, from inside the app's page. A driver
 * outside the page (scripts/render-video.mjs) asks for each frame, waits for
 * it, and takes the screenshot; nothing here runs in real time.
 */

import type { SpaceMap } from '#lib/scene/space-map.svelte.ts';
import type { SceneRenderer } from '#lib/scene/renderer.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { sceneToEcliptic } from '#lib/scene/extensions/camera.ts';
import { jdToDate } from '#lib/time/jd.ts';
import { getSettings } from '#lib/state/settings.svelte.ts';
import { cloudHold } from '#lib/scene/objects/surface/clouds.ts';
import { sparseEmphasis } from '#lib/scene/focus/promotion.ts';
import type { Scenario, Shot } from './scenario';
import { makeSky } from './sky';
import { add, length, sub, type ScenePose } from './path';

export interface FrameReport {
	shot: string;
	jd: number;
	/** Real time spent on the frame, loads included. */
	ms: number;
	/** What was still loading when the frame gave up waiting. */
	unloaded: string[];
	/** What it is drawn without because its loads failed: a later try may
	 *  still bring it. The same from frame to frame until one does. */
	givenUp: string[];
}

interface Hooks {
	map: SpaceMap;
	renderer: SceneRenderer;
	ctx: ContextManager;
}

/** `f()`, or null where it throws: a body it reads is not in yet. */
function attempt<T>(f: () => T): T | null {
	try {
		return f();
	} catch {
		return null;
	}
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function hooks(): Hooks {
	const w = window as unknown as Record<string, unknown>;
	const map = w.__smMap as SpaceMap | undefined;
	const renderer = w.__smRenderer as SceneRenderer | undefined;
	const ctx = w.__smCtx as ContextManager | undefined;
	if (!map || !renderer || !ctx)
		throw new Error('the map has not started, or this is not a dev build');
	return { map, renderer, ctx };
}

export class Recorder {
	readonly frames: number;
	private readonly starts: number[] = [];
	private readonly hold;
	private focused: string | null = null;
	private warm = false;

	constructor(
		readonly scenario: Scenario,
		private readonly shots: Shot[],
		readonly fps: number,
		private readonly h: Hooks,
		private readonly maxWaitMs: number,
		private readonly hud: HTMLElement | null
	) {
		let at = 0;
		for (const shot of shots) {
			this.starts.push(at);
			at += Math.round(shot.seconds * fps);
		}
		this.frames = at;
		h.map.clock.hold();
		// From here the page draws nothing on its own.
		h.renderer.step(0);
		this.hold = h.map.holdCamera();
	}

	/** Draw frame `index` once everything in it has loaded. */
	async frame(index: number): Promise<FrameReport> {
		const started = performance.now();
		let k = this.starts.length - 1;
		while (this.starts[k] > index) k--;
		const shot = this.shots[k];
		const count = Math.round(shot.seconds * this.fps);
		// The last frame of a shot is the first of the next, so t never reaches 1.
		const t = (index - this.starts[k]) / count;
		const jd = shot.jd(t);
		const { map, renderer, ctx } = this.h;

		map.clock.sweepTo(jd);
		await this.pumping(ctx.ready(jdToDate(jd)).catch((e) => console.warn('[capture] date', e)));
		// The scene at the new date first: until then it holds the old one, and
		// a pose read off it would be read at the wrong date.
		renderer.step(0);
		await this.settle(performance.now());
		const hide = typeof shot.hide === 'function' ? shot.hide(t) : (shot.hide ?? []);
		// The labels are the driver's to show or not.
		for (const id of map.getLayers()) {
			if (id !== 'labels') map.setLayerVisible(id, !hide.includes(id));
		}
		const focus = typeof shot.focus === 'function' ? shot.focus(t) : shot.focus;
		// A pose can name a body that only the new focus brings in.
		let pose = attempt(() => shot.pose(t, makeSky(ctx, jd)));
		if (focus !== this.focused) await this.refocus(focus, pose, jd);
		// Every frame: the page sets its own pins when the focus moves it on.
		if (shot.pinned) renderer.setPinnedBodies(shot.pinned(t));
		pose ??= shot.pose(t, makeSky(ctx, jd));
		this.hold.set(this.cameraPose(pose));
		// A pose can read places at other dates, which leaves bodies there.
		renderer.placeAllAgain();
		const overlay = document.querySelector<HTMLElement>('.sm-map > .scene-overlay');
		if (overlay) overlay.style.opacity = String(shot.labels?.(t) ?? 1);
		ctx.visibility.overlayFade = shot.overlays?.(t) ?? 1;
		const fov = typeof shot.fov === 'function' ? shot.fov(t) : (shot.fov ?? 60);
		renderer.setFieldOfView(fov);
		if (!this.warm) {
			this.warm = true;
			// What the page showed before the first pose fades out in animation
			// time: let two seconds of it pass unseen.
			for (let k = 0; k < 2 * this.fps; k++) {
				renderer.step(1000 / this.fps);
				await this.settle(performance.now());
			}
		}
		// Seconds of the sky per second of video, over the frame to come.
		if (this.hud)
			this.hud.textContent = hudDate(jd, (shot.jd(t + 1 / count) - jd) * 86400 * this.fps);
		renderer.step(1000 / this.fps);
		const unloaded = await this.settle(started);
		const givenUp = renderer.loadsGivenUp();
		return {
			shot: shot.label?.(t) ?? shot.name,
			jd,
			ms: performance.now() - started,
			unloaded,
			givenUp
		};
	}

	/** Give the focus, and the detail that goes with it, to `id`. The cut is
	 *  made at the held camera's own distance: what shows depends on it, and
	 *  a cut from afar fades things in that the held camera never sees. */
	private async refocus(id: string, pose: ScenePose | null, jd: number): Promise<void> {
		this.focused = id;
		const { ctx } = this.h;
		const distance = (): number | undefined => {
			if (!pose) return undefined;
			const sky = makeSky(ctx, jd);
			return length(sub(add(sky.centre(pose.ref), pose.eye), sky.centre(id)));
		};
		const arrival = await this.pumping(
			this.h.map.goTo(id, {
				clock: 'keep',
				camera: 'cut',
				view: () => ({ distance: attempt(distance) ?? undefined })
			})
		);
		if (arrival.outcome !== 'placed') console.warn(`[capture] focus ${id}: ${arrival.outcome}`);
	}

	private cameraPose(pose: ScenePose) {
		const offset = (v: readonly [number, number, number]) => sceneToEcliptic([v[0], v[1], v[2]]);
		const [ux, uy, uz] = pose.up;
		return {
			position: { body: pose.ref, offsetKm: offset(pose.eye) },
			target: { body: pose.ref, offsetKm: offset(pose.look) },
			// Scene axes to ecliptic ones, as for an offset, without the scaling.
			up: [ux, -uz, uy] as [number, number, number]
		};
	}

	/** Draw the same instant again until nothing it shows is on its way. A load
	 *  can start a moment after the frame that asked for it, so an empty list
	 *  counts only when the next check finds one too. */
	private async settle(started: number): Promise<string[]> {
		const { renderer } = this.h;
		let quiet = 0;
		let pending: string[] = [];
		while (quiet < 2) {
			await sleep(quiet === 0 && pending.length === 0 ? 0 : pending.length > 0 ? 16 : 2);
			pending = renderer.loadsPending();
			if (pending.length > 0) {
				quiet = 0;
				if (performance.now() - started > this.maxWaitMs) return pending;
			} else {
				quiet++;
			}
			if (quiet < 2) renderer.step(0);
		}
		return [];
	}

	/** Await `promise` with frames drawn meanwhile: some loads finish only on a frame. */
	private async pumping<T>(promise: Promise<T>): Promise<T> {
		let done = false;
		const run = async () => {
			while (!done) {
				this.h.renderer.step(0);
				await sleep(30);
			}
		};
		void run();
		try {
			return await promise;
		} finally {
			done = true;
		}
	}
}

/** The overlay's date, without the hour. While a day lasts under a second
 *  of video the day and month change too fast to read: the year alone. The
 *  margin is the rounding of a Julian date. */
function hudDate(jd: number, rate: number): string {
	const fast = Math.abs(rate) > 86400 * 1.01;
	return jdToDate(jd).toLocaleDateString('en-GB', {
		day: fast ? undefined : 'numeric',
		month: fast ? undefined : 'short',
		year: 'numeric',
		timeZone: 'UTC'
	});
}

function makeHud(): HTMLElement {
	const el = document.createElement('div');
	el.style.cssText =
		'position:fixed;left:32px;bottom:28px;z-index:2147483646;white-space:pre;' +
		'font:500 22px "Geist Variable",system-ui,sans-serif;font-variant-numeric:tabular-nums;' +
		'color:rgba(255,255,255,.85);text-shadow:0 0 4px #000,0 0 8px #000;pointer-events:none';
	document.body.append(el);
	return el;
}

/** Start recording the scenario named `name` on the page as it stands.
 *  `options` go to the scenario; `hud` draws the date. */
export async function startRecording(
	name: string,
	{
		fps = 60,
		maxWaitMs = 90_000,
		options = {},
		hud = false
	}: { fps?: number; maxWaitMs?: number; options?: Record<string, string>; hud?: boolean } = {}
): Promise<Recorder> {
	const { scenarios } = await import('./scenarios');
	const load = scenarios[name];
	if (!load) throw new Error(`no scenario ${name}; there are ${Object.keys(scenarios).join(', ')}`);
	const scenario = (await load()).default;
	const h = hooks();
	// The panorama traces are a way into the app's own pages, drawn over the
	// ground. The setting persists, in the recording browser's profile only.
	getSettings().showPanoramaTraces = false;
	cloudHold.jd = scenario.cloudsAt;
	sparseEmphasis.on = !scenario.satelliteDots;
	const shots = await scenario.shots((jd) => makeSky(h.ctx, jd), options);
	return new Recorder(scenario, shots, fps, h, maxWaitMs, hud ? makeHud() : null);
}
