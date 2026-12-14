/**
 * Renders a scenario of src/lib/scene/capture/scenarios to a video at a
 * constant frame rate. Each frame is drawn on request and only once all it
 * shows has loaded, so the run is slower than real time and the video is
 * smooth whatever the machine.
 *
 * Needs a dev server (its build exposes `__smMap`, `__smRenderer`, `__smCtx`),
 * a Chromium with remote debugging, and ffmpeg:
 *
 *   chromium --headless=new --remote-debugging-port=9222 about:blank
 *   pnpm dev
 *   node scripts/render-video.mjs earthrise --out earthrise.mp4 [options]
 *
 * Options:
 *   --out <file>        .mp4 to write (default <scenario>.mp4)
 *   --fps <n>           frames per second (60)
 *   --size <w>x<h>      frame size in pixels (1920x1080)
 *   --scale <n>         labels and overlay drawn <n> times larger, for a small
 *                       player; the frame keeps its size (1)
 *   --from <s> --to <s> render only that part, in seconds
 *   --preroll <s>       frames drawn and not kept before --from, so that what
 *                       fades in with time has (3)
 *   --stills <dir>      write the frames to <dir> as images instead of a video
 *   --every <n>         with --stills, keep one frame in n
 *   --labels            draw the map's labels
 *   --hud               draw the clock's rate and the date
 *   --opt <key>=<value> an option for the scenario, repeatable
 *   --crf <n>           encoder quality (16)
 *   --shot png|jpeg     how the browser hands over each frame (jpeg, at quality 97:
 *                       PNG encoding takes most of a frame's time)
 *   --encoder nvenc|x264  encode on the GPU (the default) or on the CPU
 *   SM_URL (http://localhost:5173), SM_CDP (http://127.0.0.1:9222)
 *
 * The dev server reloads the page when a file it serves changes, which ends
 * the run: leave the checkout alone while it renders. The browser's other
 * tabs are closed, so give it one of its own.
 */

import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { parseArgs } from 'node:util';

const { values: opt, positionals } = parseArgs({
	allowPositionals: true,
	options: {
		out: { type: 'string' },
		fps: { type: 'string', default: '60' },
		size: { type: 'string', default: '1920x1080' },
		scale: { type: 'string', default: '1' },
		from: { type: 'string' },
		to: { type: 'string' },
		stills: { type: 'string' },
		every: { type: 'string', default: '1' },
		preroll: { type: 'string', default: '3' },
		labels: { type: 'boolean', default: false },
		hud: { type: 'boolean', default: false },
		opt: { type: 'string', multiple: true, default: [] },
		crf: { type: 'string', default: '16' },
		shot: { type: 'string', default: 'jpeg' },
		encoder: { type: 'string', default: 'nvenc' }
	}
});
const name = positionals[0];
if (!name) {
	console.error('usage: render-video.mjs <scenario> [options]');
	process.exit(2);
}
const URL_BASE = process.env.SM_URL ?? 'http://localhost:5173';
const CDP = process.env.SM_CDP ?? 'http://127.0.0.1:9222';
const fps = Number(opt.fps);
const [width, height] = opt.size.split('x').map(Number);
const scale = Number(opt.scale);
// The page is sized in whole CSS pixels: a scale that does not divide the
// frame would hand ffmpeg frames a pixel off, or of odd width.
const fits = (n) => Math.abs(n / scale - Math.round(n / scale)) < 1e-6;
if (!(scale > 0) || !fits(width) || !fits(height)) {
	console.error(`--scale ${opt.scale} does not divide --size ${opt.size}`);
	process.exit(2);
}
const every = Number(opt.every);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** One browser tab, driven over the DevTools protocol. */
class Tab {
	static async open() {
		// A tab in the background stops drawing: this one is the only one.
		for (const t of await (await fetch(`${CDP}/json/list`)).json()) {
			if (t.type === 'page') await fetch(`${CDP}/json/close/${t.id}`);
		}
		const target = await (await fetch(`${CDP}/json/new?about:blank`, { method: 'PUT' })).json();
		const tab = new Tab(target);
		await new Promise((resolve, reject) => {
			tab.ws.addEventListener('open', resolve, { once: true });
			tab.ws.addEventListener('error', reject, { once: true });
		});
		await tab.send('Page.enable');
		await tab.send('Runtime.enable');
		// A page of the frame's size over `scale`, drawn at `scale` device
		// pixels to each: the scene keeps every pixel, the page's text grows.
		await tab.send('Emulation.setDeviceMetricsOverride', {
			width: Math.round(width / scale),
			height: Math.round(height / scale),
			deviceScaleFactor: scale,
			mobile: false
		});
		return tab;
	}

	constructor(target) {
		this.ws = new WebSocket(target.webSocketDebuggerUrl);
		this.seq = 0;
		this.pending = new Map();
		this.ws.addEventListener('message', (event) => {
			const msg = JSON.parse(event.data);
			if (msg.id !== undefined) {
				const p = this.pending.get(msg.id);
				this.pending.delete(msg.id);
				if (msg.error) p?.reject(new Error(`${p.method}: ${msg.error.message}`));
				else p?.resolve(msg.result);
			} else if (msg.method === 'Runtime.exceptionThrown') {
				const d = msg.params.exceptionDetails;
				console.error('[page]', d.exception?.description ?? d.text);
			} else if (msg.method === 'Runtime.consoleAPICalled') {
				const text = msg.params.args.map((a) => a.value ?? a.description).join(' ');
				if (text.startsWith('[capture]')) console.error('[page]', text);
			}
		});
	}

	send(method, params = {}) {
		const id = ++this.seq;
		this.ws.send(JSON.stringify({ id, method, params }));
		return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject, method }));
	}

	async eval(expression) {
		const r = await this.send('Runtime.evaluate', {
			expression,
			awaitPromise: true,
			returnByValue: true
		});
		if (r.exceptionDetails) {
			throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
		}
		return r.result.value;
	}

	async navigate(url) {
		const loaded = new Promise((resolve) => {
			const on = (event) => {
				if (JSON.parse(event.data).method !== 'Page.loadEventFired') return;
				this.ws.removeEventListener('message', on);
				resolve();
			};
			this.ws.addEventListener('message', on);
		});
		await this.send('Page.navigate', { url });
		await loaded;
	}

	async waitFor(expression, timeoutMs, what) {
		const until = Date.now() + timeoutMs;
		while (Date.now() < until) {
			if (await this.eval(expression).catch(() => false)) return;
			await sleep(500);
		}
		throw new Error(`timed out waiting for ${what}`);
	}
}

// The scene and its labels over the whole page, and nothing of the app's own.
const HIDE_UI = (labels) => `
	.sm-map { position: fixed !important; inset: 0 !important; width: 100vw !important;
		height: 100vh !important; z-index: 2147483000 !important; background: #000; }
	.sm-map > :not(.sm-map__canvas):not(.scene-overlay) { display: none !important; }
	${labels ? '' : '.sm-map > .scene-overlay { display: none !important; }'}
	/* A transition runs in wall time, while frames here are minutes apart. */
	.scene-overlay, .scene-overlay * { transition: none !important; }
`;

const tab = await Tab.open();
// A light page of the app, to read the scenario's own page from.
await tab.navigate(`${URL_BASE}/credits`);
const meta = await tab.eval(`(async () => {
	const { scenarios } = await import('/src/lib/scene/capture/scenarios/index.ts');
	const s = (await scenarios[${JSON.stringify(name)}]()).default;
	return { title: s.title, url: s.url };
})()`);
console.error(`${meta.title}: ${meta.url}`);
await tab.navigate(`${URL_BASE}${meta.url}`);
await tab.waitFor(
	'!!window.__smMap && !!window.__smRenderer && !window.__smCtx.loading',
	180_000,
	'the map'
);
await sleep(3000);
await tab.eval(`(() => {
	const style = document.createElement('style');
	style.textContent = ${JSON.stringify(HIDE_UI(opt.labels))};
	document.head.append(style);
})()`);
// The canvas takes its new size on the next frames.
await sleep(1000);
const frames = await tab.eval(`(async () => {
	const { startRecording } = await import('/src/lib/scene/capture/recorder.ts');
	window.__rec = await startRecording(${JSON.stringify(name)}, ${JSON.stringify({
		fps,
		hud: opt.hud,
		options: Object.fromEntries(
			opt.opt.map((kv) => [kv.slice(0, kv.indexOf('=')), kv.slice(kv.indexOf('=') + 1)])
		)
	})});
	return window.__rec.frames;
})()`);
const first = opt.from ? Math.round(Number(opt.from) * fps) : 0;
const last = opt.to ? Math.min(frames, Math.round(Number(opt.to) * fps)) : frames;
console.error(`${frames} frames at ${fps} fps; rendering ${first}..${last - 1}`);

let ffmpeg = null;
let done = null;
if (opt.stills) {
	mkdirSync(opt.stills, { recursive: true });
} else {
	const out = opt.out ?? `${name}.mp4`;
	ffmpeg = spawn(
		'ffmpeg',
		[
			'-loglevel',
			'error',
			'-y',
			'-f',
			'image2pipe',
			'-framerate',
			String(fps),
			'-c:v',
			opt.shot === 'png' ? 'png' : 'mjpeg',
			'-i',
			'-',
			...(opt.encoder === 'x264'
				? ['-c:v', 'libx264', '-preset', 'slow', '-crf', opt.crf]
				: [
						'-c:v',
						'h264_nvenc',
						'-preset',
						'p7',
						'-tune',
						'hq',
						'-rc',
						'vbr',
						'-cq',
						opt.crf,
						'-b:v',
						'0'
					]),
			'-pix_fmt',
			'yuv420p',
			'-movflags',
			'+faststart',
			out
		],
		{ stdio: ['pipe', 'inherit', 'inherit'] }
	);
	done = new Promise((resolve, reject) =>
		ffmpeg.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`ffmpeg ${code}`))))
	);
	// An ffmpeg that died says why on its own; the write that finds it gone
	// should not bury that under a pipe error.
	ffmpeg.stdin.on('error', () => {});
	done.catch((e) => {
		console.error(e.message);
		process.exit(1);
	});
}

/** Draw frame `i`: the recorder lives in the page, so a reload loses it. */
async function frame(i) {
	const report = await tab.eval(`window.__rec ? window.__rec.frame(${i}) : null`);
	if (!report) throw new Error(`the page reloaded before frame ${i}: a file it serves changed`);
	return report;
}

for (let i = Math.max(0, first - Math.round(Number(opt.preroll) * fps)); i < first; i++) {
	await frame(i);
}
const began = Date.now();
// Where the time goes, in ms summed over the frames since the last progress line.
const spent = { frames: 0, frame: 0, shot: 0, write: 0 };
// Loads given up on, as last reported: a change is told once, not every frame.
let lacking = '';
const shotParams =
	opt.shot === 'png'
		? { format: 'png', optimizeForSpeed: true }
		: { format: 'jpeg', quality: 97, optimizeForSpeed: true };
for (let i = first; i < last; i++) {
	let t0 = performance.now();
	const report = await frame(i);
	spent.frame += performance.now() - t0;
	spent.frames++;
	const keep = !opt.stills || (i - first) % every === 0;
	if (keep) {
		t0 = performance.now();
		const shot = await tab.send('Page.captureScreenshot', shotParams);
		const image = Buffer.from(shot.data, 'base64');
		spent.shot += performance.now() - t0;
		t0 = performance.now();
		if (opt.stills) {
			writeFileSync(join(opt.stills, `${String(i).padStart(6, '0')}.${opt.shot}`), image);
		} else if (!ffmpeg.stdin.write(image)) {
			await new Promise((r) => ffmpeg.stdin.once('drain', r));
		}
		spent.write += performance.now() - t0;
	}
	const lacks = report.givenUp.join(', ');
	if (lacks !== lacking) {
		console.error(
			`${i}/${last} ${lacks ? `drawn without ${lacks} (given up)` : 'given-up loads back'}`
		);
		lacking = lacks;
	}
	const slow =
		report.unloaded.length > 0 ? ` gave up waiting on ${report.unloaded.join(', ')}` : '';
	if (slow || report.ms > 5000 || i % fps === 0) {
		const left = ((Date.now() - began) / (i - first + 1)) * (last - i - 1);
		const per = (v) => Math.round(v / spent.frames);
		console.error(
			`${i}/${last} ${report.shot} ${Math.round(report.ms)} ms${slow} (${Math.round(left / 60000)} min left;` +
				` per frame ${per(spent.frame)} draw, ${per(spent.shot)} shot, ${per(spent.write)} encode)`
		);
		spent.frames = spent.frame = spent.shot = spent.write = 0;
	}
}
if (ffmpeg) {
	ffmpeg.stdin.end();
	await done;
}
console.error(`done in ${Math.round((Date.now() - began) / 1000)} s`);
process.exit(0);
