<script lang="ts">
	import { getAllContexts, getContext, mount, onDestroy, unmount, untrack } from 'svelte';
	import 'photoswipe/style.css';
	import type PhotoSwipeT from 'photoswipe';
	import * as m from '#lib/paraglide/messages.js';
	import type { ObjectImage } from '#lib/fetch/objects/object-data.ts';
	import {
		fetchImageMetadata,
		imageMetadataText,
		variantUrl,
		type ImageMetadata
	} from '#lib/fetch/objects/images.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import {
		CHART_PICTURE,
		pictureSlide,
		slidePicture,
		type ShelfLink,
		type StarChartPicture
	} from '#lib/fetch/objects/galleries.ts';
	import { MD_UP } from '#lib/breakpoint.ts';
	import { ltrSeparator } from '#lib/format/bidi.ts';
	import { detailPanelPx } from '#lib/drawer.ts';
	import type { LabelBox } from '#lib/star-chart/labels.ts';
	import StarChart from '../detail/frame/StarChart.svelte';
	import ImageViewerCaption, {
		type Attribution,
		type DrawnCredit
	} from './ImageViewerCaption.svelte';

	interface Props {
		images: ObjectImage[];
		/** The chart of a figure, before the images. The viewer draws it at its own size. */
		chart?: StarChartPicture;
		alt: string;
		/** What the picture on screen is of, when the shelf mixes subjects. The
		 *  caption is mounted outside the tree, so the link arrives resolved. */
		subjectLink?: (image: ObjectImage) => ShelfLink | undefined;
	}

	let { images, chart, alt, subjectLink }: Props = $props();

	const appState = getContext<AppState>('appState');
	// A chart in a slide is outside the component tree, and reads the same contexts.
	const contexts = getAllContexts();

	const CHART_SLIDE = 'chart';
	/** CSS pixels that the figure stays out of: the sides, then the top bar and the caption. */
	const CHART_CLEAR = [16, 72] as const;

	/** Client boxes of the chrome that shows over a slide. */
	let chrome = $state.raw<readonly LabelBox[]>([]);
	let viewerRoot: HTMLElement | null = null;

	/** The parts of the chart slide under the chrome. The slide at rest has the
	 *  viewer's own box. */
	function chartCovered(): LabelBox[] {
		const origin = viewerRoot?.getBoundingClientRect();
		if (!origin) return [];
		return chrome.map((box) => ({
			...box,
			left: box.left - origin.left,
			top: box.top - origin.top
		}));
	}

	/** Keeps `chrome` to the top bar's buttons, the caption and the arrows that show. */
	function watchChrome(root: HTMLElement): () => void {
		const parts = () => [
			...root.querySelectorAll(
				'.pswp__top-bar > *, .pswp-sm-caption-root > *, .pswp__button--arrow'
			)
		];
		const measure = () => {
			const boxes = parts()
				.filter(
					(el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility === 'visible'
				)
				.map((el) => {
					const { left, top, width, height } = el.getBoundingClientRect();
					return { left, top, width, height };
				});
			// A new array lays the names out again.
			if (JSON.stringify(boxes) !== JSON.stringify(chrome)) chrome = boxes;
		};
		const resized = new ResizeObserver(measure);
		const changed = new MutationObserver(measure);
		resized.observe(root);
		// The arrows hide by a class of the root (touch, mouse) or by `disabled`.
		changed.observe(root, { attributes: true, attributeFilter: ['class'] });
		for (const part of parts()) {
			resized.observe(part);
			changed.observe(part, {
				attributes: true,
				attributeFilter: ['disabled'],
				childList: true,
				subtree: true,
				characterData: true
			});
		}
		const caption = root.querySelector('.pswp-sm-caption-root');
		if (caption) changed.observe(caption, { childList: true, subtree: true, characterData: true });
		measure();
		return () => {
			resized.disconnect();
			changed.disconnect();
		};
	}

	// Plain `let` (not $state) so the lifecycle effect tracks only
	// `imageIndex`, not our own ref mutations.
	let pswp: PhotoSwipeT | null = null;
	// `opening` guards against a fast re-entry spawning a second instance
	// while the `import('photoswipe')` is in flight. `destroyed` cancels that
	// open if the component unmounts before the import lands.
	let opening = false;
	let destroyed = false;

	$effect(() => {
		const picture = appState.view.imageIndex;
		// The shelf is fixed while the viewer is open. A chart-only shelf is a new
		// array at each recompute.
		const idx = picture === null ? null : untrack(() => pictureSlide({ images, chart }, picture));
		if (idx !== null && !pswp && !opening) {
			void open(idx);
		} else if (idx === null && pswp) {
			// Null the ref before calling close() so the close-event handler
			// doesn't bounce setImage(null) right back at us.
			const inst = pswp;
			pswp = null;
			inst.close();
		} else if (idx !== null && pswp && idx !== pswp.currIndex) {
			// External setImage while already open: slide to the requested
			// index. The `change` listener fires setImage(idx) back, a no-op.
			pswp.goTo(idx);
		}
	});

	onDestroy(() => {
		// destroy() (not close()) so an unmount-mid-viewer doesn't leave a
		// hide-animation playing in detached DOM. Null the ref first: destroy()
		// fires 'close', whose handler would otherwise push a redundant state.
		destroyed = true;
		if (pswp) {
			const inst = pswp;
			pswp = null;
			inst.destroy();
		}
	});

	async function open(initialIndex: number) {
		opening = true;
		try {
			const PhotoSwipe = (await import('photoswipe')).default;
			if (destroyed || appState.view.imageIndex === null) return;

			const inst = new PhotoSwipe({
				dataSource: [...(chart ? [{ type: CHART_SLIDE }] : []), ...images.map(toSlideData)],
				index: initialIndex,
				loop: false,
				wheelToZoom: true,
				mainClass: 'pswp-space-map',
				closeTitle: m.close(),
				zoomTitle: m.image_zoom(),
				arrowPrevTitle: m.image_previous(),
				arrowNextTitle: m.image_next(),
				errorMsg: m.image_error(),
				indexIndicatorSep: ltrSeparator(' / '),
				// Desktop reserves the start edge for the object sidebar; tell
				// PhotoSwipe the inset width so its image fit math doesn't
				// oversize past the visible viewer area.
				getViewportSizeFn: () => ({
					x: window.matchMedia(MD_UP).matches
						? Math.max(0, window.innerWidth - detailPanelPx())
						: window.innerWidth,
					y: window.innerHeight
				})
			});

			inst.on('uiRegister', () => {
				inst.ui?.registerElement({
					name: 'space-map-caption',
					appendTo: 'root',
					onInit: (rootEl) => attachCaption(rootEl, inst)
				});
			});

			// setImage uses replaceState while the viewer is open, so paging
			// through a gallery doesn't grow browser history.
			inst.on('change', () => {
				if (pswp) appState.setImage(slidePicture({ images, chart }, inst.currIndex));
			});

			if (chart) holdChart(inst, chart);

			inst.on('afterInit', () => {
				if (!inst.element) return;
				viewerRoot = inst.element;
				inst.on('destroy', watchChrome(inst.element));
			});

			// pswp is already null when we initiated the close ourselves.
			inst.on('close', () => {
				if (pswp) {
					pswp = null;
					appState.setImage(null);
				}
			});

			pswp = inst;
			inst.init();
		} finally {
			opening = false;
		}
	}

	function toSlideData(image: ObjectImage) {
		// srcset lets the browser pick the right variant by viewport/DPR;
		// PhotoSwipe just passes these attributes to the <img> verbatim.
		const labels = (['s', 'm', 'xl'] as const).filter((l) => image.variants[l]);
		const dims = { s: 512, m: 1024, xl: 4096 } as const;
		const srcsetParts = labels
			.map((l) => {
				const url = variantUrl(image, l);
				return url ? `${url} ${dims[l]}w` : null;
			})
			.filter((s): s is string => s !== null);
		const largest = labels[labels.length - 1];
		const smallest = labels[0];
		return {
			src: largest ? variantUrl(image, largest) : undefined,
			srcset: srcsetParts.length > 1 ? srcsetParts.join(', ') : undefined,
			msrc: smallest ? variantUrl(image, smallest) : undefined,
			width: image.width,
			height: image.height,
			alt
		};
	}

	// --- chart (a slide that the browser draws) --------------------------------

	function holdChart(inst: PhotoSwipeT, picture: StarChartPicture) {
		let drawn: Record<string, never> | null = null;
		inst.on('contentLoad', (e) => {
			if (e.content.type !== CHART_SLIDE) return;
			e.preventDefault();
			e.content.element = document.createElement('div');
			e.content.element.className = 'pswp__content';
		});
		// The chart of a slide next to the open one would read its tiles for nothing.
		inst.on('contentActivate', ({ content }) => {
			if (content.type !== CHART_SLIDE || !content.element || drawn) return;
			drawn = mount(StarChart, {
				target: content.element,
				props: {
					picture,
					name: alt,
					fill: true,
					clear: CHART_CLEAR,
					covered: chartCovered,
					oncredits: (credits) => (chartCredits = credits)
				},
				context: contexts
			});
		});
		const drop = () => {
			if (drawn) void unmount(drawn);
			drawn = null;
		};
		// A slide two away is taken out of the page. Its chart holds a canvas of the
		// viewer's size and its credits.
		inst.on('contentRemove', ({ content }) => {
			if (content.type === CHART_SLIDE) drop();
		});
		// A closing viewer drops its listeners before its slides.
		inst.on('destroy', drop);
	}

	/** What the mounted chart reports it draws from. The viewer covers the credit
	 *  bar, which names the same works. */
	let chartCredits = $state.raw<DrawnCredit[]>([]);

	// --- caption (Svelte component mounted into PhotoSwipe's DOM) --------------

	// PhotoSwipe is recreated per open, so this resets between viewer sessions
	// (fine: sessions are short and metadata is small).
	const metadataCache = new Map<string, Promise<ImageMetadata | null>>();

	function getMetadata(image: ObjectImage): Promise<ImageMetadata | null> {
		let p = metadataCache.get(image.file);
		if (!p) {
			p = fetchImageMetadata(image).catch(() => null);
			metadataCache.set(image.file, p);
		}
		return p;
	}

	function attachCaption(root: HTMLElement, inst: PhotoSwipeT) {
		root.className = 'pswp-sm-caption-root pswp__hide-on-close';

		// $state proxy so prop mutations propagate into the mounted component.
		const captionState: {
			image: ObjectImage | null;
			attribution: Attribution | null;
			subject: ShelfLink | null;
			chart: boolean;
		} = $state({
			image: null,
			attribution: null,
			subject: null,
			chart: false
		});

		const captionApp = mount(ImageViewerCaption, {
			target: root,
			props: {
				get image() {
					return captionState.image;
				},
				get attribution() {
					return captionState.attribution;
				},
				get subject() {
					return captionState.subject;
				},
				get drawn() {
					return captionState.chart
						? { title: m.star_chart_label({ name: alt }), credits: chartCredits }
						: null;
				}
			}
		});

		// Bumped per render so a slow fetch for a prior slide can't overwrite
		// the caption for the slide the user is now on.
		let fetchToken = 0;

		async function render() {
			const picture = slidePicture({ images, chart }, inst.currIndex);
			const token = ++fetchToken;
			captionState.chart = picture === CHART_PICTURE;
			captionState.attribution = null;
			if (picture === CHART_PICTURE) {
				captionState.image = null;
				captionState.subject = null;
				return;
			}
			const image = images[picture];
			if (!image) return;
			captionState.image = image;
			captionState.subject = subjectLink?.(image) ?? null;

			const meta = await getMetadata(image);
			if (token !== fetchToken) return;

			captionState.attribution = meta ? extractAttribution(meta) : null;
		}

		inst.on('change', render);
		render();

		inst.on('destroy', () => {
			void unmount(captionApp);
		});
	}

	function extractAttribution(meta: ImageMetadata): Attribution {
		return {
			license: meta.license?.name,
			license_url: meta.license?.url,
			artist: imageMetadataText(meta.artist),
			// A multilang fallback to an arbitrary language would be unreadable,
			// so only the user's own locale is picked (bare strings still show).
			description: imageMetadataText(meta.description, true),
			date: meta.date
		};
	}
</script>

<style>
	:global(.pswp) {
		-webkit-backdrop-filter: blur(10px);
		backdrop-filter: blur(10px);
	}

	/* Vaul/bits-ui Dialog sets pointer-events:none on a body-level wrapper;
	   PhotoSwipe inherits it as a sibling, so touches fall through. Re-assert auto. */
	:global(.pswp.pswp-space-map) {
		pointer-events: auto;
	}

	/* Desktop: leave the sidebar's width clear at the start edge. Drop the
	   default `width: 100%` too, or the overlay overflows past the viewport. */
	@media (min-width: 48rem) {
		:global(.pswp.pswp-space-map) {
			inset-inline-start: var(--detail-panel);
			inset-inline-end: 0;
			width: auto;
		}
	}

	/* Mobile merges description + credits into one full-width blurred bar;
	   desktop splits them into two pills side-by-side. */
	:global(.pswp-space-map .pswp-sm-caption-root) {
		position: absolute;
		inset-inline: 0;
		bottom: 0;
		z-index: 10;
		display: flex;
		flex-direction: column;
		pointer-events: none;
		background: rgba(0, 0, 0, 0.55);
		-webkit-backdrop-filter: blur(10px);
		backdrop-filter: blur(10px);
	}
	@media (min-width: 48rem) {
		:global(.pswp-space-map .pswp-sm-caption-root) {
			flex-direction: row;
			align-items: flex-end;
			background: none;
			-webkit-backdrop-filter: none;
			backdrop-filter: none;
		}
	}

	:global(.pswp-space-map .pswp-sm-caption-desc-wrap) {
		pointer-events: auto;
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
		width: 100%;
		padding: 0.625rem 0 0;
		font-size: 0.875rem;
		line-height: 1.25;
		color: rgba(255, 255, 255, 0.85);
	}
	@media (min-width: 48rem) {
		:global(.pswp-space-map .pswp-sm-caption-desc-wrap) {
			width: fit-content;
			max-width: 50%;
			padding: 0.625rem 0;
			background: rgba(0, 0, 0, 0.55);
			-webkit-backdrop-filter: blur(10px);
			backdrop-filter: blur(10px);
		}
	}

	/* max-height goes on the viewport, not the ScrollArea root: the root has
	   no definite height, so a percentage height there would resolve to auto
	   and content would spill instead of scrolling. */
	:global(.pswp-space-map .pswp-sm-caption-scroll [data-slot='scroll-area-viewport']) {
		max-height: 3lh;
		overscroll-behavior: contain;
	}
	:global(.pswp-space-map .pswp-sm-caption-scroll.is-expanded [data-slot='scroll-area-viewport']) {
		max-height: 40vh;
	}

	/* The 1rem inset matches the text under it. */
	:global(.pswp-space-map .pswp-sm-caption-subject) {
		align-self: flex-start;
		display: inline-flex;
		align-items: center;
		gap: 0.25rem;
		margin: 0 1rem;
		font-size: 0.75rem;
		font-weight: 500;
		color: rgba(255, 255, 255, 0.85);
		text-decoration: none;
	}
	:global(.pswp-space-map .pswp-sm-caption-subject:hover) {
		color: #fff;
		text-decoration: underline;
	}

	:global(.pswp-space-map .pswp-sm-caption-desc) {
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
		padding: 0 1rem;
	}
	:global(.pswp-space-map .pswp-sm-caption-desc p) {
		margin: 0;
	}

	:global(.pswp-space-map .pswp-sm-caption-toggle) {
		align-self: flex-start;
		display: inline-flex;
		align-items: center;
		gap: 0.25rem;
		margin: 0 1rem;
		padding: 0;
		font-size: 0.75rem;
		color: rgba(255, 255, 255, 0.6);
		background: none;
		border: 0;
		cursor: pointer;
	}
	:global(.pswp-space-map .pswp-sm-caption-toggle:hover) {
		color: #fff;
	}

	:global(.pswp-space-map .pswp-sm-caption-credits) {
		pointer-events: auto;
		display: flex;
		flex-wrap: nowrap;
		align-items: center;
		gap: 0.375rem;
		width: 100%;
		padding: 0.5rem 1rem 0.625rem;
		font-size: 12px;
		line-height: 1.1;
		color: rgba(255, 255, 255, 0.75);
		white-space: nowrap;
		overflow: hidden;
		justify-content: end;
	}
	@media (min-width: 48rem) {
		:global(.pswp-space-map .pswp-sm-caption-credits) {
			align-self: flex-end;
			margin-inline-start: auto;
			max-width: 50%;
			width: auto;
			padding: 0.25rem 0.5rem;
			background: rgba(0, 0, 0, 0.55);
			-webkit-backdrop-filter: blur(10px);
			backdrop-filter: blur(10px);
			border-start-start-radius: 2px;
		}
	}
	/* A drawn picture names several works, so its credits wrap. */
	:global(.pswp-space-map .pswp-sm-caption-credits.is-drawn) {
		display: block;
		line-height: 1.3;
		white-space: normal;
	}
	:global(.pswp-space-map .pswp-sm-caption-credits.is-drawn .pswp-sm-caption-sep) {
		margin-inline: 0.375rem;
	}
	@media (min-width: 48rem) {
		:global(.pswp-space-map .pswp-sm-caption-credits.is-drawn) {
			max-width: 65%;
			text-align: end;
		}
	}
	:global(.pswp-space-map .pswp-sm-caption-credits a) {
		color: inherit;
		text-decoration: underline;
		text-decoration-color: rgba(255, 255, 255, 0.4);
	}
	:global(.pswp-space-map .pswp-sm-caption-credits a:hover) {
		color: #fff;
		text-decoration-color: #fff;
	}
	:global(.pswp-space-map .pswp-sm-caption-artist) {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	:global(.pswp-space-map .pswp-sm-caption-sep) {
		color: rgba(255, 255, 255, 0.4);
	}
</style>
