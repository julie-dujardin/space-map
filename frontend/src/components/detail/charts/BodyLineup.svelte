<script lang="ts" module>
	import type { DisplacementMeta } from '#lib/scene/objects/surface/displacement.ts';
	import type { Photosphere } from './lineup-star';

	/** One body in the lineup. Geometry is supplied by the caller (planet/moon
	 *  constants today, export diameters for asteroids later), so this engine
	 *  stays body-class agnostic. */
	export interface LineupBody {
		id: string;
		name: string;
		/** Measured surface colour. It tints a grayscale map and colours the
		 *  sphere when no map loads. */
		color?: string;
		/** V-band geometric albedo of `color`, where a hex cannot hold it. */
		geometricAlbedo?: number;
		/** Factor on the lunar weight of the ground, from a published
		 *  disk-resolved fit (`lunar_weight_scale`). */
		lunarWeightScale?: number;
		/** Localized Wikidata short description, shown under the name on hover. */
		description?: string;
		/** Equatorial radius (km) = PCK `radii.a`; the value the 3D scene renders
		 *  (`max(a,b,c)`). Drives the sphere's pixel size. */
		radiusKm: number;
		/** Polar ÷ equatorial radius (c/a); flattens oblate giants. Default 1. */
		polarRatio?: number;
		/** IAU pole RA/Dec (deg), for the real obliquity tilt. Omit → no tilt. */
		poleRa?: number;
		poleDec?: number;
		/** Monthly-textured bodies pick one frame (`low_<frame>.webp`) over `low`. */
		surfaceFrame?: string;
		/** System id whose bundle carries cloud metadata, for an overlay. */
		cloudSystem?: string;
		/** DEM sibling bundle — same relief the main map renders. `absolute_radius`
		 *  bodies (Vesta/Ceres) skip the oblateness scale and let it carry the shape. */
		displacement?: DisplacementMeta;
		/** Model bundle slug (`v1/models/<slug>/`); loads the mesh in place of the
		 *  sphere, sized/tilted to match. Falls back to the sphere on any failure. */
		model?: string;
		/** A spacecraft: `model` is the craft itself, so there is no sphere under
		 *  it and no surface to texture, and `radiusKm` is half the craft's real
		 *  body length rather than a measured body radius. */
		craft?: boolean;
		/** Craft only: the mesh's full span ÷ the body `radiusKm` sizes the slot
		 *  on. Above 1 where the model draws booms or antennas, which then
		 *  overhang the slot instead of shrinking the craft. Default 1. */
		meshSpanRatio?: number;
		/** Craft only: how wide the posed mesh stands as a fraction of its span,
		 *  so its box is cut to it — a rocket takes a strip, not a square. */
		aspect?: number;
		/** Where the body's own page is, when it is not the object page its id
		 *  names: a rocket's launch-vehicle family. Null for a body with no page
		 *  anywhere, which the row then offers no link to. */
		href?: string | null;
		/** Explicit `false` leaves the body out of the row's `/compare` link:
		 *  that page does not know it. */
		compare?: false;
		/** Whether a `v1/textures/<id>/` surface map exists. Explicit `false`
		 *  skips the fetch entirely; absent (pre-flag export) probes as before. */
		texture?: boolean;
		/** Craft only: a map of ground rather than an object, so the three-quarter
		 *  pose is dropped for a face-on one — a coastline seen at a glancing
		 *  angle is not a coastline anybody recognises. */
		flat?: boolean;
		/** A star: a self-lit disc in place of a surface. */
		photosphere?: Photosphere;
		/** `radiusKm` is an estimate, not a figure the catalogue states. */
		sizeEstimated?: boolean;
		/** Not a member of the row, but a neighbouring size band's body drawn at
		 *  the row's own scale against one edge — the step in scale, shown rather
		 *  than stated. It takes no slot, no name and no hover. */
		aside?: 'start' | 'end';
	}
</script>

<script lang="ts">
	import { getContext, onMount, untrack } from 'svelte';
	import {
		ACESFilmicToneMapping,
		AmbientLight,
		Box3,
		DirectionalLight,
		Group,
		Mesh,
		MeshStandardMaterial,
		type Object3D,
		OrthographicCamera,
		PerspectiveCamera,
		Quaternion,
		Scene,
		SphereGeometry,
		type Sprite,
		SRGBColorSpace,
		TextureLoader,
		Vector3,
		WebGLRenderer
	} from 'three';
	import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
	import {
		DAMPING_FRAME_MS,
		frameDamping,
		orbitDamping,
		orthoRotateSpeed
	} from '#lib/scene/camera/motion-scale.ts';
	import { sceneSettings } from '#lib/scene/settings.svelte.ts';
	import { starCssColour } from '#lib/scene/starfield/colour.ts';
	import { SilhouetteGlow } from './lineup-silhouette';
	import {
		addLineupStarHalo,
		fitLineupStar,
		HALO_LAYER,
		LINEUP_SKY,
		makeLineupStarMaterial
	} from './lineup-star';
	import {
		bundleTiers,
		cheapTier,
		craftTier,
		disposeGltf,
		loadModelBundle,
		modelTierCredit,
		shapeModelCredit,
		tierSpanRatio
	} from '#lib/scene/objects/body/model.ts';
	import { lineupModelCredits } from './lineup-model-credits.svelte';
	import { lineupDrawsShapeModel } from '#lib/scene/objects/body/shape-model-policy.ts';
	import {
		attachDisplacementMap,
		bilinearHeightTexel
	} from '#lib/scene/objects/surface/displacement.ts';
	import {
		attachSelfShadowToBody,
		type SelfShadowUniforms
	} from '#lib/scene/objects/surface/self-shadow.ts';
	import {
		attachSurfacePhotometry,
		makePhotometryUniforms
	} from '#lib/scene/objects/surface/photometry.ts';
	import {
		applyShapeModelMaterial,
		makeShapeModelMaterial,
		setShapeModelMap,
		setSurfaceMap
	} from '#lib/scene/objects/body/model-texture.ts';
	import { untexturedSurfaceColour } from '#lib/scene/objects/body/surface-albedo.ts';
	import {
		cloudRadiusRatio,
		disposeCloudNode,
		loadCloudNode,
		type CloudMeta,
		type CloudNode
	} from '#lib/scene/objects/surface/clouds.ts';
	import { getAtmosphereParams, loadAtmospheres } from '#lib/fetch/atmospheres.ts';
	import { makeEnvMap } from '#lib/scene/lighting.ts';
	import { frameMapQuaternion } from '#lib/math/orientation.ts';
	import { BODY_COLORS, DEFAULT_BODY_COLOR } from '#lib/constants.ts';
	import { dataBase, versionedUrl } from '#lib/fetch/data-base.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusObject } from '#lib/state/focusable.ts';
	import { focusHref } from '#lib/state/focus-link.ts';
	import { bodyHref } from '#lib/state/page-href.ts';
	import { isModifiedClick } from '#lib/modified-click.ts';
	import { createScrub, DRAG_SLOP, SWIPE_PX } from '#lib/charts/scrub.ts';
	import { formatSizeKm } from '#lib/format/distance.ts';
	import { sizeComparison } from '#lib/format/mass.ts';
	import {
		ASIDE_END_PAD,
		BOX_GAP,
		LABEL_MAX_WIDTH,
		CRAFT_VIEW_PITCH,
		CRAFT_VIEW_YAW,
		SIDE_PAD,
		VPAD,
		endStrip,
		fitScale,
		fullScale,
		labelWidth,
		limbStrip,
		sizeBands
	} from './lineup-fit';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import Maximize2Icon from '@lucide/svelte/icons/maximize-2';
	import { resolve } from '$app/paths';
	import * as m from '#lib/paraglide/messages.js';
	import { loadTextureCredits } from '#lib/credits/texture-credits.ts';

	/** The strip height a drawer row uses. */
	const DEFAULT_HEIGHT = 204;

	interface Props {
		bodies: LineupBody[];
		ariaLabel: string;
		/** When set and there are more bodies than this, the lineup paginates:
		 *  ordered by size, sliced into pages of `perPage`, each page sized to its
		 *  own largest body. Omit for a single unpaginated row (e.g. planets). */
		perPage?: number;
		/** With `perPage`, also turn the page once a body is this many times
		 *  smaller than the page's largest, for a set too wide for one scale. */
		bandRatio?: number;
		/** Canvas height in px. The default suits a row inside the drawer; a page
		 *  that gives the lineup a stage of its own passes more. */
		height?: number;
		/** Let the canvas run this far below the row, for a caller whose ground
		 *  goes on under the names: a body larger than the row is then cut at
		 *  the page's edge rather than above the names. The caller clips it. */
		bleed?: number;
		/** Give every body its own box, side by side, the way a craft row already
		 *  lays out. Meshes that overlap read as one object rather than several. */
		boxed?: boolean;
		/** Name and size under each body, in place of the hover tooltip — for a
		 *  lineup that is the page rather than a strip beside its own list. Every
		 *  body then stands in a box at least as wide as its name. */
		labels?: boolean;
		/** Draw on this scale rather than fitting the largest body to the height:
		 *  for a caller that shows one band over several screens and keeps them
		 *  on one scale. The row still shrinks below it when the width demands. */
		pxPerKm?: number;
		/** Where each body ended up, reported whenever the row is laid out. The
		 *  scale it is drawn on (px per km) is `pr / radiusKm` on any of them,
		 *  which is what a scale bar or a body drawn beside the row needs. */
		onlayout?: (
			bodies: {
				id: string;
				cx: number;
				cy: number;
				pr: number;
				radiusKm: number;
				aside?: 'start' | 'end';
			}[]
		) => void;
		/** Right click on a body, for a caller that opens its own menu. The
		 *  default menu is suppressed only when a body is actually under the
		 *  pointer. */
		oncontextpick?: (id: string, clientX: number, clientY: number) => void;
		/** Left click on a body, for a caller that opens it in place rather than
		 *  on the map. The link still points at the object's page, but only a
		 *  middle or modified click follows it. */
		onpick?: (id: string, name: string) => void;
		/** The row's own ground. Defaults to the drawer's faint panel; a page
		 *  that supplies its own sky passes a colour (or `transparent`). */
		ground?: string;
		/** Whether hovering a body pushes its neighbours aside. The drawer's
		 *  strip needs it to get at a crowded body; a row with room does not. */
		spread?: boolean;
		/** Offer the row a way out to `/compare`, carrying the same set. Off on
		 *  the compare page itself, which is where that link goes. */
		compare?: boolean;
		/** A drag on a body turns it, in place of the turn a hover gives it. For
		 *  a row with the room to look at one body at a time. */
		rotate?: boolean;
		/** With `rotate`, wheel and pinch change the scale the whole row is drawn
		 *  on, neighbours included, for a row of one body. Reported through
		 *  `onlayout` like any other scale. */
		zoomable?: boolean;
		/** With `rotate`, the element whose touches drive the controls, when the
		 *  caller floats controls of its own over the row: a pinch's second
		 *  finger lands wherever it lands. A gesture still starts on a body. */
		gestures?: HTMLElement | null;
		/** With `rotate`, whether a drag has left any body turned, for a caller
		 *  that offers `resetOrientation`. */
		onturned?: (turned: boolean) => void;
		/** Where a boxed row stands its bodies: on the middle line, or all on
		 *  the floor, the way a sphere row already does. */
		align?: 'center' | 'bottom';
		/** How far above the row's bottom edge the floor is, for a caller that
		 *  keeps something of its own under the bodies. */
		floor?: number;
	}
	let {
		bodies,
		ariaLabel,
		perPage,
		bandRatio,
		height = DEFAULT_HEIGHT,
		bleed = 0,
		boxed = false,
		labels = false,
		pxPerKm,
		onlayout,
		oncontextpick,
		onpick,
		ground: groundProp,
		spread = true,
		compare = false,
		rotate = false,
		zoomable = false,
		gestures = null,
		onturned,
		align = 'center',
		floor = VPAD
	}: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');

	// Shared "north-west" viewing angle for every body, layered on top of each
	// body's real axial tilt. VIEW_PITCH tips the equator down (viewed from the
	// north); FACE_YAW spins the visible face about the pole.
	const DEG2RAD = Math.PI / 180;
	const ECLIPTIC_RAD = 23.4392911 * DEG2RAD;
	const VIEW_PITCH = 0.32;
	const FACE_YAW = 0;
	// The row's key light. The relief shader and the law of the ground use its direction.
	const KEY_LIGHT_DIR = { value: new Vector3(-0.4, 0.45, 1).normalize() };
	const AXIS_X = new Vector3(1, 0, 0);
	const AXIS_Y = new Vector3(0, 1, 0);
	const AXIS_Z = new Vector3(0, 0, 1);

	/** Obliquity of the spin axis to the ecliptic (radians), from the IAU pole. */
	function obliquityRad(raDeg: number, decDeg: number): number {
		const ra = raDeg * DEG2RAD;
		const dec = decDeg * DEG2RAD;
		const y = Math.cos(dec) * Math.sin(ra);
		const z = Math.sin(dec);
		const zEcl = -y * Math.sin(ECLIPTIC_RAD) + z * Math.cos(ECLIPTIC_RAD);
		return Math.acos(Math.max(-1, Math.min(1, zEcl)));
	}

	/** Sphere orientation for the NW view; +Y is the texture's north. Roll = the
	 *  body's real obliquity, so the visible tilt is true to the body. */
	function styledQuaternion(b: LineupBody): Quaternion {
		if (b.flat) return new Quaternion().setFromAxisAngle(AXIS_X, Math.PI / 2);
		if (b.craft) {
			const q = new Quaternion().setFromAxisAngle(AXIS_X, CRAFT_VIEW_PITCH);
			return q.multiply(new Quaternion().setFromAxisAngle(AXIS_Y, CRAFT_VIEW_YAW));
		}
		const roll = b.poleRa != null && b.poleDec != null ? obliquityRad(b.poleRa, b.poleDec) : 0;
		const q = new Quaternion().setFromAxisAngle(AXIS_Z, roll);
		q.multiply(new Quaternion().setFromAxisAngle(AXIS_X, VIEW_PITCH));
		q.multiply(new Quaternion().setFromAxisAngle(AXIS_Y, FACE_YAW));
		return q;
	}

	function rowGround(row: LineupBody[], asked: string | undefined): string | undefined {
		return asked ?? (row.some((b) => b.photosphere) ? LINEUP_SKY : undefined);
	}

	interface Body extends LineupBody {
		diameterKm: number;
	}
	const sized = (b: LineupBody): Body => ({ ...b, diameterKm: b.radiusKm * 2 });
	// A row with a star in it stands in space, on every page of it.
	let ground = $derived(rowGround(bodies, groundProp));
	let items = $derived<Body[]>(bodies.filter((b) => !b.aside).map(sized));
	// A neighbouring band is fitted to its strip by the vertices it draws, and
	// relief is applied in the shader where that fit cannot see it — so the one
	// place it is dropped is here, where a few pixels of misfit is the whole
	// body missing the screen.
	let asides = $derived<Body[]>(
		bodies.filter((b) => b.aside).map((b) => sized({ ...b, displacement: undefined }))
	);

	// Largest → smallest. Pagination slices this, so each page is a size band that
	// (in `layout`) scales to its own largest body — small worlds aren't dwarfed
	// by giants on another page.
	let sorted = $derived<Body[]>([...items].sort((a, b) => b.diameterKm - a.diameterKm));

	// The whole row, not the page on screen: the link carries every body of the
	// lineup that can be compared. One alone has nothing to compare itself with.
	let compared = $derived(sorted.filter((b) => b.compare !== false).map((b) => b.id));
	let compareHref = $derived(
		compare && compared.length > 1 ? `${resolve('/compare')}?m=${compared.join(',')}` : null
	);
	let pages = $derived(
		perPage ? sizeBands(sorted, (b) => b.diameterKm, perPage, bandRatio ?? Infinity) : [sorted]
	);
	let pageCount = $derived(Math.max(1, pages.length));
	let page = $state(0);
	// Clamp when the body set shrinks (switching collections) so a stale index
	// can't strand the view on an empty slice.
	$effect(() => {
		if (page > pageCount - 1) page = pageCount - 1;
	});
	let visibleItems = $derived(pages[Math.min(page, pageCount - 1)] ?? []);

	// Enough room reflection to model a craft's foil and panels without washing
	// out the key light's shading. Craft rows only — see setRoomEnvironment.
	const CRAFT_ENV_INTENSITY = 0.45;

	// Ortho depth separation between stacked bodies — large enough that their
	// 3D geometry never intersects, invisible because the projection is ortho.
	const Z_STEP = 10000;
	let width = $state(0);
	let containerEl = $state<HTMLDivElement | null>(null);
	let hoveredId = $state<string | null>(null);

	// Hover-capable pointers get real <a> links + live hover; touch gets <button>
	// (no link callout on long-press) + a drag-to-scrub preview. Desktop-default
	// so SSR/first paint renders the link variant.
	let hoverCapable = $state(true);
	$effect(() => {
		const mq = window.matchMedia('(hover: hover)');
		const update = () => (hoverCapable = mq.matches);
		update();
		mq.addEventListener('change', update);
		return () => mq.removeEventListener('change', update);
	});

	interface LaidOut extends Body {
		pr: number; // sphere pixel radius
		cx: number; // center x (px, left origin)
		cy: number; // center y (px, top origin)
		colLeft: number;
		colWidth: number;
		/** Room a name has under the body without reaching its neighbour's. */
		labelWidth: number;
	}

	// A craft fills its box to the edge, so a paginated row must keep clear of the
	// page chevrons; spheres taper away from them on their own.
	const CHEVRON_PAD = 26;
	// What stands on the floor of a paginated row must keep clear of its dots too.
	const DOTS_PAD = 24;
	let standing = $derived(align === 'bottom' && pageCount > 1 ? Math.max(floor, DOTS_PAD) : floor);
	// In a row that steps bodies rather than boxing them, a name with less room
	// than this goes unnamed rather than overlapping its neighbour's.
	const LABEL_MIN_WIDTH = 44;
	const ASIDE_MAX_PR = 20000;

	let layout = $derived.by<LaidOut[]>(() => {
		if (!width || visibleItems.length === 0) return [];
		// Already largest → smallest; left → right (mockup order).
		const ordered = visibleItems;
		const raw = ordered.map((p) => p.diameterKm / 2);
		const n = ordered.length;
		// Largest fits the height with equal top/bottom padding, unless the caller
		// holds the row to a scale of its own; true-linear from there.
		const heightK = pxPerKm ?? fullScale(raw[0], height - (standing - VPAD));
		// Overlapping discs still read as discs, so spheres take the height and
		// crowd. A craft's mesh is its own silhouette — two of them overlapping
		// read as one machine — so the row must fit them side by side as well,
		// on the one scale that keeps the comparison honest. A named body's box
		// is as wide as its name, so names never pile up either.
		const boxRow = boxed || ordered.some((p) => p.craft);
		const names = ordered.map((p) => (labels ? labelWidth(p.name, sizeText(p)) : 0));
		const sidePad = pageCount > 1 ? CHEVRON_PAD : SIDE_PAD;
		const padStart = asides.some((a) => a.aside === 'start') ? limbStrip(width) : 0;
		const end = asides.find((a) => a.aside === 'end');
		const padEnd = end ? endStrip((end.diameterKm / 2) * heightK, width) : 0;
		const boxRun0 = width - 2 * sidePad - padStart - padEnd;
		const k = boxRow
			? fitScale(
					raw.map((r, i) => ({ radiusKm: r, label: names[i], aspect: ordered[i].aspect })),
					boxRun0,
					heightK
				)
			: heightK;
		const prs = raw.map((r) => Math.max(2, r * k * zoom)); // floor so tiny worlds stay visible
		const slots = prs.map((pr, i) => Math.max(2 * pr * (ordered[i].aspect ?? 1), names[i]));
		// Boxes sit end to end, centred in the row; spheres get a constant
		// centre-to-centre step, fit so the end ones touch the pads.
		const spanLeft = SIDE_PAD + padStart;
		const spanWidth = width - 2 * SIDE_PAD - padStart - padEnd;
		const step = n > 1 ? (spanWidth - prs[0] - prs[n - 1]) / (n - 1) : 0;
		const boxRun = slots.reduce((a, slot) => a + slot, 0) + (n - 1) * BOX_GAP;
		let boxX = sidePad + padStart + (boxRun0 - boxRun) / 2;
		const baseline = height - standing;
		const laid: LaidOut[] = ordered.map((p, i) => {
			const pr = prs[i];
			let cx: number;
			if (boxRow) {
				cx = boxX + slots[i] / 2;
				boxX += slots[i] + BOX_GAP;
			} else {
				cx = spanLeft + prs[0] + i * step;
			}
			// A sphere stands on the row's baseline; a craft has no ground to stand
			// on, and the width fit leaves it well short of the height, so it reads
			// better centred than sunk to the floor — unless the caller asks for
			// the floor.
			return {
				...p,
				pr,
				cx,
				cy: boxRow && align === 'center' ? height / 2 : baseline - pr,
				colLeft: 0,
				colWidth: 0,
				labelWidth: 0
			};
		});
		// Hit columns span midpoint-to-midpoint so tiny bodies get a roomy target.
		for (let i = 0; i < laid.length; i++) {
			const left = i === 0 ? 0 : (laid[i - 1].cx + laid[i].cx) / 2;
			const right = i === laid.length - 1 ? width : (laid[i].cx + laid[i + 1].cx) / 2;
			laid[i].colLeft = left;
			laid[i].colWidth = right - left;
		}
		// A name is centred on its body and reaches to the middle of the air on
		// either side of its box, or of its step. Only when names are drawn: a
		// width on an undrawn name would suppress the body's tooltip.
		if (labels) {
			laid.forEach((p, i) => {
				const room = boxRow ? slots[i] + BOX_GAP : n > 1 ? step : width;
				p.labelWidth = Math.min(LABEL_MAX_WIDTH, room, 2 * p.cx, 2 * (width - p.cx));
			});
		}
		return laid;
	});

	/** A neighbouring page's body, on this row's scale: the one before it drawn
	 *  against the start edge, where only its limb fits, and the one after it at
	 *  the end — as the speck it is when the band changes there, else by its own
	 *  limb, like the one before. */
	let asideLayout = $derived.by<LaidOut[]>(() => {
		if (!width || layout.length === 0 || asides.length === 0) return [];
		const k = layout[0].pr / layout[0].radiusKm;
		return asides.map((b) => {
			// Past a few screens across, the limb is a straight edge and more size
			// changes nothing on screen — while the real number runs into the
			// millions of pixels, where float precision and the frustum give out.
			const pr = Math.min(ASIDE_MAX_PR, Math.max(2, (b.diameterKm / 2) * k));
			// A limb runs off its edge, showing whatever fits its strip; a speck
			// sits in the middle of its own gutter, where the caller has room to
			// mark it — at true size it is a few pixels across.
			const shown = Math.min(limbStrip(width) - SIDE_PAD, pr);
			const cx =
				b.aside === 'start'
					? shown - pr
					: 2 * pr <= ASIDE_END_PAD
						? width - SIDE_PAD - ASIDE_END_PAD / 2
						: width - shown + pr;
			// On the floor with the row when it fits there; a limb larger than
			// the row stays on the middle line, where its edge still shows.
			const cy = align === 'bottom' ? Math.max(height / 2, height - standing - pr) : height / 2;
			return { ...b, pr, cx, cy, colLeft: 0, colWidth: 0, labelWidth: 0 };
		});
	});

	/** Everything with a mesh: the row, plus the bands on either side of it. */
	let drawn = $derived<Body[]>([...visibleItems, ...asides]);

	let hovered = $derived(layout.find((p) => p.id === hoveredId) ?? null);

	/** The bodies whose map is an artist's impression, which the row marks. */
	let impressions = $state<ReadonlySet<string>>(new Set());
	onMount(() => {
		loadTextureCredits().then((credits) => {
			impressions = new Set(
				[...credits].filter(([, credit]) => credit.artistImpression).map(([id]) => id)
			);
		});
	});
	let marksImpression = $derived(layout.some((p) => impressions.has(p.id)));

	// `w-max` + `max-width` sizes the box to its content, capped at the canvas:
	// auto width would shrink-to-fit the space right of `left` and squash it.
	// `tipLeft` then clamps the center so the whole box stays inside the canvas.
	const TIP_MARGIN = 6;
	let tipWidth = $state(0);
	let tipMaxWidth = $derived(Math.max(0, width - 2 * TIP_MARGIN));
	let tipLeft = $derived.by(() => {
		if (!hovered) return 0;
		const half = tipWidth / 2;
		return Math.min(Math.max(hovered.cx, half), Math.max(half, width - half));
	});

	/** Body under the cursor: a sphere it sits inside wins (front-most, i.e. the
	 *  smallest — last in `layout`), a craft its box; otherwise the column it's
	 *  in. */
	function pickAt(clientX: number, clientY: number): string | null {
		if (!containerEl) return null;
		const r = containerEl.getBoundingClientRect();
		const mx = clientX - r.left;
		const my = clientY - r.top;
		for (let i = layout.length - 1; i >= 0; i--) {
			const p = layout[i];
			const dx = mx - p.cx;
			const dy = my - p.cy;
			if (p.aspect) {
				if (Math.abs(dx) <= p.pr * p.aspect && Math.abs(dy) <= p.pr) return p.id;
			} else if (dx * dx + dy * dy <= p.pr * p.pr) return p.id;
		}
		for (const p of layout) if (mx >= p.colLeft && mx < p.colLeft + p.colWidth) return p.id;
		return null;
	}

	function goToPage(p: number) {
		const next = Math.min(Math.max(p, 0), pageCount - 1);
		if (next === page) return;
		page = next;
		hoveredId = null; // a hovered body from the old page would strand the glow
	}

	function focusBody(id: string) {
		const b = items.find((x) => x.id === id);
		if (onpick) {
			onpick(id, b?.name ?? id);
			return;
		}
		if (!focusObject) return;
		focusObject(id, b?.name ?? id, { moveCamera: true });
	}

	/** A left click on a body's column, `column` being the body it belongs
	 *  to. A caller taking the pick never gets the link followed: a tap records
	 *  no hover, so the body is read off the click itself, and the column
	 *  stands in where that finds nothing. */
	function focusHovered(e: MouseEvent, column: string) {
		if (isModifiedClick(e)) return;
		if (onpick) {
			e.preventDefault();
			const picked = hoveredId ?? pickAt(e.clientX, e.clientY) ?? column;
			onpick(picked, items.find((x) => x.id === picked)?.name ?? picked);
			return;
		}
		if (!focusObject || !hoveredId) return;
		e.preventDefault();
		focusBody(hoveredId);
	}

	/** How big the body is. A craft is quoted across its whole mesh, as the
	 *  row draws it. */
	function sizeText(b: Body): string {
		return formatSizeKm(b.diameterKm * (b.craft ? (b.meshSpanRatio ?? 1) : 1), b.sizeEstimated);
	}

	const scrub = createScrub({
		onScrub: (clientX, clientY) => (hoveredId = pickAt(clientX, clientY)),
		onEnd: () => (hoveredId = null)
	});

	// A finger dragged across a paginated row turns the page. It rides alongside the scrub preview: scrubbing shows what is under
	// the finger, and where the finger ends decides whether the row moves on.
	let touchFrom: number | null = null;
	/** Whether the click closing this gesture ended a swipe. Reading it spends
	 *  the start, so a later click on the same body picks it as usual. */
	function swiped(clientX: number): boolean {
		const from = touchFrom;
		touchFrom = null;
		return from !== null && Math.abs(clientX - from) >= SWIPE_PX;
	}
	function onSwipeStart(e: PointerEvent) {
		if (rotate) return;
		touchFrom = e.pointerType === 'touch' && pageCount > 1 ? e.clientX : null;
		scrub.onpointerdown(e);
	}
	function onSwipeEnd(e: PointerEvent) {
		if (rotate) return;
		const dx = touchFrom === null ? 0 : e.clientX - touchFrom;
		if (Math.abs(dx) >= SWIPE_PX) goToPage(page + (dx < 0 ? 1 : -1));
		scrub.onpointerup();
	}

	// Mouse hover tracks the pointer directly; touch/pen goes through the scrub
	// gesture so a tap (which fires the button's click → focus) never flashes the
	// spread/glow.
	function onPointerMove(e: PointerEvent) {
		if (orbiting) return;
		if (e.pointerType === 'mouse') {
			hoveredId = pickAt(e.clientX, e.clientY);
			return;
		}
		if (!rotate) scrub.onpointermove(e);
	}

	// Drag to turn uses the map's own camera controls, orbiting a stand-in eye
	// about whichever body was grabbed. That body is drawn turned by the inverse
	// of the orbit, so it moves exactly as a focused body does on the map. The
	// eye's distance is the row's zoom.
	const ORBIT_DISTANCE = 1;
	const MIN_ZOOM = 0.5;
	const MAX_ZOOM = 40;
	const orbitEye = new PerspectiveCamera();
	let orbit: OrbitControls | undefined;
	/** The body the controls drive, and the orbit each body was left at. */
	let orbitId: string | null = null;
	const orbitDirs = new Map<string, Vector3>();
	const orbitQuats = new Map<string, Quaternion>();
	let orbiting = $state(false);
	let zoom = $state(1);
	let orbitFrame: number | undefined;
	let pressFrom: { x: number; y: number; touch: boolean } | null = null;

	$effect(() => {
		if (!rotate || !containerEl) return;
		const el = gestures ?? containerEl;
		orbitEye.position.set(0, 0, ORBIT_DISTANCE / untrack(() => zoom));
		const controls = new OrbitControls(orbitEye, el);
		controls.enableDamping = true;
		controls.enablePan = false;
		controls.minDistance = ORBIT_DISTANCE / MAX_ZOOM;
		controls.maxDistance = ORBIT_DISTANCE / MIN_ZOOM;
		controls.update();
		controls.addEventListener('change', takeOrbit);
		controls.addEventListener('start', onOrbitStart);
		controls.addEventListener('end', onOrbitEnd);
		// Capture phase, so the body is chosen before the controls see the press.
		el.addEventListener('pointerdown', onOrbitPress, { capture: true });
		el.addEventListener('wheel', onOrbitWheel, { capture: true });
		el.addEventListener('click', onRowClick);
		orbit = controls;
		return () => {
			el.removeEventListener('pointerdown', onOrbitPress, { capture: true });
			el.removeEventListener('wheel', onOrbitWheel, { capture: true });
			el.removeEventListener('click', onRowClick);
			if (orbitFrame !== undefined) cancelAnimationFrame(orbitFrame);
			orbitFrame = undefined;
			controls.dispose();
			orbit = undefined;
			orbitId = null;
			orbiting = false;
		};
	});

	// A new body, or a row that can no longer zoom, is drawn at its own scale.
	$effect(() => {
		void zoomable;
		void visibleItems.map((b) => b.id).join();
		untrack(() => {
			zoom = 1;
			orbitEye.position.setLength(ORBIT_DISTANCE);
		});
	});

	function onOrbitPress(e: PointerEvent) {
		if (!orbit) return;
		// A second finger joins the pinch on the body the first one holds.
		if (orbiting) return;
		pressFrom = { x: e.clientX, y: e.clientY, touch: e.pointerType !== 'mouse' };
		// A modified or secondary press belongs to the links and the menu, and
		// one off the row to whatever it landed on.
		const id = isModifiedClick(e) || !onRow(e.target) ? null : pickAt(e.clientX, e.clientY);
		orbit.enabled = id !== null;
		orbit.enableZoom = zoomable;
		if (id) grab(id);
	}

	function onOrbitWheel(e: WheelEvent) {
		if (!orbit) return;
		// Outside a zoomable row the wheel is the page's.
		orbit.enabled = zoomable;
		orbit.enableZoom = zoomable;
		const id = zoomable ? (pickAt(e.clientX, e.clientY) ?? layout[0]?.id) : null;
		if (id) grab(id);
		spinOrbit();
	}

	/** Point the controls at a body, from the orbit it was left at. */
	function grab(id: string) {
		if (!orbit) return;
		if (id !== orbitId) {
			// The last body stops where its coast would have taken it.
			if (orbitId) {
				orbit.enableDamping = false;
				orbit.update();
				orbit.enableDamping = true;
			}
			orbitId = id;
			const dir = orbitDirs.get(id) ?? new Vector3(0, 0, 1);
			orbitEye.position.copy(dir).multiplyScalar(ORBIT_DISTANCE / zoom);
			orbit.update();
		}
		const p = layout.find((l) => l.id === id);
		orbit.rotateSpeed = orthoRotateSpeed(p?.pr ?? 0, height);
	}

	/** Draw the grabbed body as the eye now sees it. */
	function takeOrbit() {
		if (!orbitId) return;
		orbitDirs.set(orbitId, orbitEye.position.clone().normalize());
		orbitQuats.set(orbitId, orbitEye.quaternion.clone().invert());
		syncTurned();
		const zoomed = zoomable ? ORBIT_DISTANCE / orbitEye.position.length() : 1;
		if (Math.abs(zoomed - zoom) > 1e-6) {
			// The row is laid out again on the new scale, and drawn from there.
			zoom = zoomed;
			return;
		}
		const obj = displayObject(orbitId);
		if (obj) applySpin(obj, orbitId);
		updateGlow();
		draw();
	}

	// Only the page's own bodies count: a neighbouring page's cannot be reached
	// to turn. The controls never roll the eye, so one still on its first axis
	// has not turned its body.
	function syncTurned() {
		onturned?.(layout.some((p) => (orbitDirs.get(p.id)?.z ?? 1) < 1 - 1e-9));
	}
	$effect(() => {
		void layout.map((p) => p.id).join();
		untrack(syncTurned);
	});

	/** Put the page's bodies back as the row first drew them. The zoom stays,
	 *  and so does a neighbouring page's body, left as it was turned there. */
	export function resetOrientation() {
		const held = layout.some((p) => p.id === orbitId);
		if (orbit && held) {
			// A coast still running would turn the body again.
			orbit.enableDamping = false;
			orbit.update();
			orbit.enableDamping = true;
			orbitEye.position.set(0, 0, ORBIT_DISTANCE / zoom);
			orbit.update();
		}
		for (const p of layout) {
			orbitDirs.delete(p.id);
			orbitQuats.delete(p.id);
			const obj = displayObject(p.id);
			if (obj) applySpin(obj, p.id);
		}
		onturned?.(false);
		updateGlow();
		draw();
	}

	function onOrbitStart() {
		orbiting = true;
		hoveredId = orbitId;
		spinOrbit();
	}

	function onOrbitEnd() {
		orbiting = false;
		if (pressFrom?.touch) hoveredId = null;
		spinOrbit();
	}

	/** Run the controls a frame at a time while held and while they coast. */
	function spinOrbit() {
		if (orbitFrame !== undefined) return;
		let lastMs: number | undefined;
		const step = (nowMs: number) => {
			orbitFrame = undefined;
			if (!orbit) return;
			orbit.dampingFactor = frameDamping(
				orbitDamping(sceneSettings().resolvedReducedMotion),
				lastMs === undefined ? DAMPING_FRAME_MS : nowMs - lastMs
			);
			lastMs = nowMs;
			if (orbitId) grab(orbitId);
			if (orbit.update() || orbiting) orbitFrame = requestAnimationFrame(step);
		};
		orbitFrame = requestAnimationFrame(step);
	}

	function onRow(target: EventTarget | null): boolean {
		return target instanceof Node && !!containerEl?.contains(target);
	}

	/** With the controls holding the pointer, a click lands on the row rather
	 *  than on the body's link, so it is read here. One that ends a drag is
	 *  the drag's. The keyboard still goes through the links. */
	function onRowClick(e: MouseEvent) {
		if (e.detail === 0 || !(onRow(e.target) || e.target === e.currentTarget)) return;
		const from = pressFrom;
		if (isModifiedClick(e)) return;
		e.preventDefault();
		if (from && Math.hypot(e.clientX - from.x, e.clientY - from.y) > DRAG_SLOP) return;
		const id = pickAt(e.clientX, e.clientY);
		if (id) focusBody(id);
	}

	// --- Three.js: a flat, orthographic, pixel-space lineup of textured spheres.
	let canvasEl = $state<HTMLCanvasElement | null>(null);
	let renderer: WebGLRenderer | undefined;
	let scene: Scene | undefined;
	let camera: OrthographicCamera | undefined;
	const geometry = new SphereGeometry(1, 48, 48);
	// Displacement needs the vertices to show relief — match the main map's top LOD.
	const dispGeometry = new SphereGeometry(1, 128, 128);
	const meshes = new Map<string, Mesh>();
	const cloudNodes = new Map<string, CloudNode>();

	// Shape-model members: the loaded GLB root replaces the placeholder sphere,
	// scaled px-per-km (pr / radiusKm) to match the spheres' true scale. A build
	// token discards loads that resolve after a page flip rebuilt the meshes.
	const modelRoots = new Map<string, Object3D>();
	/** The pose and place a neighbouring band had to take to show itself; see
	 *  showAside. */
	const asideFit = new Map<string, { mark: string; roll: number; dx: number; dy: number }>();
	/** What each body's mesh was built from, and a token bumped whenever one is
	 *  torn down — a load that resolves for a mesh since replaced is dropped,
	 *  while one for a mesh still standing is kept. Per body, not per row: the
	 *  row is rebuilt a body at a time. */
	const builtKeys = new Map<string, string>();
	const buildTokens = new Map<string, number>();
	const tokenFor = (id: string): number => buildTokens.get(id) ?? 0;
	const displayObject = (id: string): Object3D | undefined => modelRoots.get(id) ?? meshes.get(id);

	// Hover spin: cache each body's base orientation so a frame is base · spin,
	// letting the hovered body turn about its own pole without losing its tilt.
	const HOVER_SPIN = Math.PI / 2;
	const baseQuats = new Map<string, Quaternion>();
	const spinAngles = new Map<string, number>();
	const spinQuat = new Quaternion();
	let spinAnimId: number | undefined;

	// Hover spread: an eased per-body x-offset layered over the static layout (so
	// hit-testing, on the base columns, is untouched — same trick as the spin).
	const HOVER_MARGIN_BASE = 20; // px floor, so a tiny hovered body still clears its neighbours
	const HOVER_MARGIN_FACTOR = 0.6; // + this × the hovered body's on-screen radius
	const HOVER_COMPRESS = 0.5; // the other gaps shrink to this fraction
	const bodyShift = new Map<string, number>();
	let shiftAnimId: number | undefined;

	// Hover halo: a rim glow that traces the hovered body's true silhouette (see
	// SilhouetteGlow). Sits at the body's depth so the buffer occludes it behind
	// nearer bodies and its own disc masks the rim's core.
	const GLOW_PX = 28;
	const GLOW_MAX = 0.55; // peak halo opacity
	let glowOpacity = 0;
	let glowAnimId: number | undefined;
	let silhouette: SilhouetteGlow | undefined;

	/** Cloud overlay: a child sphere inheriting the body's tilt + scale. Frame
	 *  ids can be live timestamps, so read the system meta rather than bake one.
	 *  Best-effort — clouds are optional. */
	async function loadClouds(bodyId: string, systemId: string, radiusKm: number, bodyMesh: Mesh) {
		try {
			const res = await fetch(`${dataBase()}/v1/systems/${systemId}.json`);
			if (!res.ok) return;
			const sys = await res.json();
			const meta: CloudMeta | undefined = sys[bodyId]?.clouds;
			if (!meta?.frames?.length) return;
			const frame = meta.frames[meta.frames.length - 1];
			await loadAtmospheres().catch(() => {});
			const ratio = cloudRadiusRatio(getAtmosphereParams(bodyId), radiusKm);
			if (meshes.get(bodyId) !== bodyMesh) return; // rebuilt while awaiting
			const node = await loadCloudNode(bodyMesh, 1, meta, frame, ratio);
			if (node) cloudNodes.set(bodyId, node);
			render();
		} catch {
			/* clouds are a nice-to-have */
		}
	}

	/** DEM relief on the lineup's unit sphere (radius 1 = equatorial `radiusKm`).
	 *  `absolute_radius` texels are radius-from-centre, so the shared bias drops
	 *  the unit sphere (−1) and the layout skips oblateness for those bodies.
	 *
	 *  Vertex displacement alone leaves the sphere's own normals, so a lumpy body
	 *  still shades as a smooth ellipsoid beside the shape models. The same
	 *  height-gradient relief + self-shadow pass the main map runs gives it the
	 *  geometry's shading instead. */
	function loadDisplacement(b: LineupBody, material: MeshStandardMaterial, loader: TextureLoader) {
		if (!b.displacement) return;
		attachDisplacementMap(material, b.displacement, 'low', loader, 1, 1 / b.radiusKm).then(
			(tex) => {
				if (!tex) return;
				// Slopes are measured against the mesh's world radius, which `place`
				// sets in row pixels — so is this, and it follows the scale there.
				attachSelfShadowToBody(material, tex, material.displacementScale, KEY_LIGHT_DIR);
				render();
			}
		);
	}

	/** The law of the ground depends on the atmosphere table, which can come
	 *  after the body is built. So does the brightness of a measured colour
	 *  on a body with no map. */
	async function attachPhotometry(material: MeshStandardMaterial, b: Body) {
		await loadAtmospheres().catch(() => {});
		attachSurfacePhotometry(
			material,
			b.id,
			makePhotometryUniforms(b.lunarWeightScale),
			KEY_LIGHT_DIR
		);
		if (b.color && !material.map) untexturedSurfaceColour(b, material.color);
		render();
	}

	/** Take one body out of the row: its mesh, its textures, its pose, and any
	 *  load still on its way. The turn it has taken under the pointer is left
	 *  alone — a body that is only being rebuilt keeps it. */
	function dropBody(id: string) {
		buildTokens.set(id, tokenFor(id) + 1);
		builtKeys.delete(id);
		asideFit.delete(id);
		floorFit.delete(id);
		baseQuats.delete(id);
		const cloud = cloudNodes.get(id);
		if (cloud) {
			disposeCloudNode(cloud);
			cloudNodes.delete(id);
		}
		const mesh = meshes.get(id);
		if (mesh) {
			scene?.remove(mesh);
			const material = mesh.material as MeshStandardMaterial;
			material.map?.dispose();
			material.displacementMap?.dispose();
			material.dispose();
			(mesh.children[0] as Sprite | undefined)?.material.dispose();
			meshes.delete(id);
		}
		const root = modelRoots.get(id);
		if (root) {
			scene?.remove(root);
			disposeGltf(root);
			modelRoots.delete(id);
		}
	}

	function clearMeshes() {
		for (const id of new Set([...meshes.keys(), ...modelRoots.keys(), ...builtKeys.keys()])) {
			dropBody(id);
		}
		spinAngles.clear();
		orbitDirs.clear();
		orbitQuats.clear();
		onturned?.(false);
		bodyShift.clear();
	}

	/** Room reflections belong to craft rows only: they carry a spacecraft's
	 *  metal, but on a sphere they would wash out the albedo the surface maps are
	 *  tuned against. One instance survives paging within a craft lineup. */
	function setRoomEnvironment(wanted: boolean) {
		if (!scene || !renderer) return;
		if (wanted && !scene.environment) {
			scene.environment = makeEnvMap(renderer);
			scene.environmentIntensity = CRAFT_ENV_INTENSITY;
		} else if (!wanted && scene.environment) {
			scene.environment.dispose();
			scene.environment = null;
		}
	}

	/** What a body's mesh is built from. Everything else the row decides — where
	 *  a body stands, how large it is drawn, which page it is on — is applied to
	 *  the mesh it already has, so a body that survives a change to the row keeps
	 *  its model, its surface map and the turn it has taken under the pointer.
	 *  A body standing as a neighbouring page's limb is built differently (no
	 *  relief, and lit by its own surface), so its side counts. */
	function buildKey(b: Body): string {
		return JSON.stringify([
			b.aside ?? '',
			b.craft ?? false,
			b.color ?? null,
			b.photosphere ?? null,
			b.geometricAlbedo ?? null,
			b.model ?? null,
			b.surfaceFrame ?? null,
			b.cloudSystem ?? null,
			b.texture ?? null,
			b.poleRa ?? null,
			b.poleDec ?? null,
			b.displacement ?? null
		]);
	}

	function buildMeshes() {
		if (!scene) return;
		const wanted = new Map(drawn.map((b) => [b.id, b]));
		// Only what has gone, or is no longer what it was built from.
		for (const id of [...builtKeys.keys()]) {
			const b = wanted.get(id);
			if (!b || builtKeys.get(id) !== buildKey(b)) dropBody(id);
		}
		for (const id of [...spinAngles.keys()]) if (!wanted.has(id)) spinAngles.delete(id);
		for (const id of [...orbitDirs.keys()]) {
			if (wanted.has(id)) continue;
			orbitDirs.delete(id);
			orbitQuats.delete(id);
		}
		syncTurned();
		for (const id of [...bodyShift.keys()]) if (!wanted.has(id)) bodyShift.delete(id);
		setRoomEnvironment(drawn.some((b) => b.craft));
		const loader = new TextureLoader();
		for (const b of drawn) {
			if (builtKeys.has(b.id)) continue;
			builtKeys.set(b.id, buildKey(b));
			buildBody(b, loader);
		}
	}

	function buildBody(b: Body, loader: TextureLoader) {
		if (!scene) return;
		const token = tokenFor(b.id);
		// A craft is only ever its mesh: nothing stands in while it loads, and
		// nothing is left behind if it fails.
		if (b.craft) {
			baseQuats.set(b.id, styledQuaternion(b));
			loadCraftMesh(b, token);
			return;
		}
		const color = b.color ?? BODY_COLORS[b.id] ?? DEFAULT_BODY_COLOR;
		if (b.photosphere) {
			const seed = [...b.id].reduce((a, c) => a + c.charCodeAt(0), 0);
			const mesh = new Mesh(geometry, makeLineupStarMaterial(b.photosphere, b.radiusKm, seed));
			addLineupStarHalo(mesh, b.photosphere);
			baseQuats.set(b.id, styledQuaternion(b));
			mesh.quaternion.copy(baseQuats.get(b.id)!);
			scene.add(mesh);
			meshes.set(b.id, mesh);
			return;
		}
		const material = new MeshStandardMaterial({ color, roughness: 1, metalness: 0 });
		attachPhotometry(material, b);
		const mesh = new Mesh(b.displacement ? dispGeometry : geometry, material);
		baseQuats.set(b.id, styledQuaternion(b));
		mesh.quaternion.copy(baseQuats.get(b.id)!);
		scene.add(mesh);
		meshes.set(b.id, mesh);
		// Shape-model members swap in the mesh (unless a DEM exists — the
		// textured relief sphere wins, matching the main scene). The
		// flat-colour sphere is the placeholder and the silent fallback.
		if (lineupDrawsShapeModel(b)) {
			loadModelMesh(b, color, token, loader);
			return;
		}
		if (b.texture !== false) {
			const url = versionedUrl(
				`/v1/textures/${b.id}/${b.surfaceFrame ? `low_${b.surfaceFrame}` : 'low'}.webp`,
				'textures'
			);
			loader.load(
				url,
				(tex) => {
					setSurfaceMap(material, tex, b.color);
					render();
				},
				undefined,
				() => {} // keep the flat color on failure
			);
		}
		if (b.displacement) loadDisplacement(b, material, loader);
		if (b.cloudSystem) loadClouds(b.id, b.cloudSystem, b.radiusKm, mesh);
	}

	/** Load a spacecraft member's mesh, keeping the bundle's own materials — a
	 *  craft's colour is its foil and panels, not a body tint. The mesh is
	 *  normalised to unit radius inside a wrapper the view pose turns, so
	 *  `render` scales that wrapper straight to the member's pixel size. */
	async function loadCraftMesh(b: Body, token: number) {
		if (!b.model) return;
		try {
			const wanted = craftTier(await bundleTiers(b.model));
			const loaded = wanted && (await loadModelBundle(b.model, wanted));
			if (!loaded) return;
			const { gltf, meta, tier } = loaded;
			if (token !== tokenFor(b.id) || !scene || !renderer) {
				disposeGltf(gltf.scene);
				return;
			}
			lineupModelCredits.set(b.model, modelTierCredit(meta, tier));
			// The bundle's frame map is the model's own authoring convention, so it
			// applies under the shared view pose — the order the scene uses too.
			const baseFrame = meta.frame_map ? frameMapQuaternion(meta.frame_map) : null;
			if (baseFrame) gltf.scene.quaternion.copy(baseFrame);
			const fitted = new Group();
			fitted.add(gltf.scene);
			const anchor = meta.model_anchor ? new Vector3(...meta.model_anchor) : null;
			fitUnitRadius(
				fitted,
				anchor && baseFrame ? anchor.applyQuaternion(baseFrame) : anchor,
				tierSpanRatio(meta, tier)
			);
			const root = new Group();
			root.quaternion.copy(baseQuats.get(b.id) ?? new Quaternion());
			root.add(fitted);
			scene.add(root);
			modelRoots.set(b.id, root);
			floorFit.delete(b.id);
			render();
		} catch {
			/* a craft with no usable mesh simply isn't drawn */
		}
	}

	/** Scale + recentre `group`'s contents so its bounding box spans 2 units on
	 *  its longest axis, origin at the craft body (`anchor`) or else the box
	 *  centre — the same normalisation the main scene applies, so `scale_meters`
	 *  means the same thing in both. `span` scales the result, for a tier whose
	 *  real span differs from the one the slot was sized on. */
	function fitUnitRadius(group: Group, anchor: Vector3 | null = null, span = 1): void {
		group.updateMatrixWorld(true);
		// Precise, for the reason the scene's fitToUnitRadius gives.
		const bbox = new Box3().setFromObject(group, true);
		const maxDim = Math.max(...bbox.getSize(new Vector3()).toArray());
		if (maxDim <= 0) return;
		const k = (2 * span) / maxDim;
		const centre = bbox.getCenter(new Vector3());
		if (anchor) centre.addScaledVector(anchor, maxDim / 2);
		group.scale.setScalar(k);
		group.position.copy(centre).multiplyScalar(-k);
	}

	/** Load a member's shape-model mesh, tinted like the sphere, tilted by the
	 *  same base quaternion, and draped with the body's low-tier surface map
	 *  when one exists. On any failure the placeholder sphere is left in place. */
	async function loadModelMesh(b: Body, color: string, token: number, loader: TextureLoader) {
		if (!b.model) return;
		try {
			const loaded = await loadModelBundle(b.model, cheapTier(await bundleTiers(b.model)));
			if (!loaded) return;
			const { gltf, meta } = loaded;
			// Guard against a spacecraft slug slipping through; those aren't lineup
			// bodies.
			if (token !== tokenFor(b.id) || !scene || meta.kind !== 'shape_model' || !meta.true_scale) {
				disposeGltf(gltf.scene);
				return;
			}
			lineupModelCredits.set(b.model, shapeModelCredit(meta));
			const root = gltf.scene;
			const material = makeShapeModelMaterial(color);
			attachPhotometry(material, b);
			applyShapeModelMaterial(root, material);
			if (b.texture !== false) {
				loader.load(
					versionedUrl(`/v1/textures/${b.id}/low.webp`, 'textures'),
					(tex) => {
						if (token !== tokenFor(b.id)) return;
						tex.colorSpace = SRGBColorSpace;
						setShapeModelMap(root, tex, color, b.color);
						render();
					},
					undefined,
					() => {} // keep the tint when the surface map fails to load
				);
			}
			root.quaternion.copy(baseQuats.get(b.id) ?? new Quaternion());
			scene.add(root);
			modelRoots.set(b.id, root);
			floorFit.delete(b.id);
			meshes.get(b.id)?.removeFromParent(); // sphere placeholder no longer needed
			render();
		} catch {
			/* keep the sphere placeholder */
		}
	}

	function render() {
		if (!renderer || !scene || !camera || !width) return;
		renderer.setSize(width, height + bleed, false);
		camera.left = 0;
		camera.right = width;
		camera.top = height;
		camera.bottom = -bleed;
		// A sphere is as deep as it is wide, and the band before this one can be
		// drawn thousands of screens across: clip to whatever is actually here,
		// or it falls outside the frustum and vanishes.
		const reach = Math.max(
			1e6,
			2 *
				([...layout, ...asideLayout].reduce((a, p) => Math.max(a, p.pr), 0) +
					layout.length * Z_STEP)
		);
		camera.near = -reach;
		camera.far = reach;
		camera.updateProjectionMatrix();
		const n = layout.length;
		// Smaller bodies (later in `layout`) sit nearer the camera, so they render
		// on top of giants they overlap — easier to see and click. Huge depth gaps
		// avoid any 3D intersection, invisible under the orthographic projection.
		layout.forEach((p, i) => place(p, -(n - 1 - i) * Z_STEP, bodyShift.get(p.id) ?? 0));
		// The neighbouring bands sit behind every one of them.
		asideLayout.forEach((p) => {
			place(p, -n * Z_STEP, 0);
			showAside(p);
		});
		updateGlow();
		animateSpin();
		animateShift();
		draw();
	}

	function draw() {
		if (renderer && scene && camera) renderer.render(scene, camera);
	}

	/** The row exactly as it stands, as a PNG, for a caller animating a change
	 *  to it. Drawn again on the spot: the drawing buffer is not kept between
	 *  frames, so the last one is already gone. */
	export function snapshot(): string | null {
		if (!renderer || !canvasEl || !width) return null;
		draw();
		return canvasEl.toDataURL();
	}

	/** Put one body where the layout says, at the given depth and on the row's
	 *  scale. */
	function place(p: LaidOut, z: number, shift: number) {
		const obj = displayObject(p.id);
		if (!obj) return;
		obj.position.set(p.cx + shift, height - p.cy, z);
		const modelRoot = modelRoots.get(p.id);
		if (modelRoot) {
			// Uniform px per real unit: a shape model carries true km, a craft's
			// wrapper is already normalised to the unit radius `pr` measures —
			// grown back to the mesh's full span, which reaches past the body
			// the slot was sized on.
			modelRoot.scale.setScalar(p.craft ? p.pr * (p.meshSpanRatio ?? 1) : p.pr / p.radiusKm);
		} else {
			// Non-uniform: flatten the polar (local +Y) axis for oblateness. Applied
			// in local space before the tilt quaternion, so it aligns with the pole.
			// absolute_radius bodies skip it — their displacement carries the shape.
			const polarY = p.displacement?.absolute_radius ? 1 : (p.polarRatio ?? 1);
			obj.scale.set(p.pr, p.pr * polarY, p.pr);
			if (p.photosphere) fitLineupStar(obj as Mesh, p.photosphere, p.pr);
			// The relief shader measures slopes against the world radius the scale
			// above just set, so its height scale is the local one times that.
			const material = (obj as Mesh).material as MeshStandardMaterial;
			const relief = material.userData.selfShadow as SelfShadowUniforms | undefined;
			if (relief) relief.uSelfScale.value = material.displacementScale * p.pr;
		}
		if (align === 'bottom' && !p.aside) obj.position.y += floorLift(p, obj);
		applySpin(obj, p.id);
	}

	/** On the floor, a body stands by what it draws rather than by the radius it
	 *  is named by: a flattened or lumpy world stops short of it, a contact
	 *  binary or a long craft reaches past it. Read in the body's own pose,
	 *  before any spin, so it does not bob as it turns, and kept as a share of
	 *  `pr`, which everything drawn scales with. */
	const floorFit = new Map<string, { mark: string; low: number }>();
	function floorLift(p: LaidOut, obj: Object3D): number {
		const relief = ((obj as Mesh).material as MeshStandardMaterial | undefined)?.displacementMap;
		const mark = modelRoots.has(p.id) ? 'mesh' : relief ? 'relief' : 'sphere';
		let fit = floorFit.get(p.id);
		if (fit?.mark !== mark) {
			const base = baseQuats.get(p.id);
			if (base) obj.quaternion.copy(base);
			const low = lowestPoint(obj);
			fit = { mark, low: Number.isFinite(low) ? (low - obj.position.y) / p.pr : -1 };
			floorFit.set(p.id, fit);
		}
		return standing - (obj.position.y + fit.low * p.pr);
	}

	/** The lowest point `obj` draws, in row pixels. Relief is added in the
	 *  vertex shader, so a sphere with a height map is displaced here too. */
	function lowestPoint(obj: Object3D): number {
		obj.updateWorldMatrix(true, true);
		const v = new Vector3();
		const n = new Vector3();
		let low = Infinity;
		obj.traverse((o) => {
			if (!(o instanceof Mesh)) return;
			const { position, normal, uv } = o.geometry.attributes;
			if (!position) return;
			const relief = normal && uv ? reliefOf(o.material as MeshStandardMaterial) : null;
			for (let i = 0; i < position.count; i++) {
				o.getVertexPosition(i, v);
				if (relief) {
					v.addScaledVector(n.fromBufferAttribute(normal, i), relief(uv.getX(i), uv.getY(i)));
				}
				low = Math.min(low, v.applyMatrix4(o.matrixWorld).y);
			}
		});
		return low;
	}

	/** A material's height map as the vertex shader reads it: how far a vertex
	 *  moves along its normal, by its uv. */
	function reliefOf(material: MeshStandardMaterial): ((u: number, v: number) => number) | null {
		const image = material.displacementMap?.image as
			| HTMLImageElement
			| { data: Uint8Array; width: number; height: number }
			| undefined;
		if (!image?.width) return null;
		const { width: w, height: h } = image;
		const { displacementScale: scale, displacementBias: bias } = material;
		// The rows of a data texture start in the south.
		if ('data' in image) {
			return (u, v) =>
				bias + scale * bilinearHeightTexel(image.data, w, h, u * w - 0.5, v * h - 0.5);
		}
		const canvas = document.createElement('canvas');
		canvas.width = w;
		canvas.height = h;
		const ctx = canvas.getContext('2d');
		if (!ctx) return null;
		ctx.drawImage(image, 0, 0);
		const rgba = ctx.getImageData(0, 0, w, h).data;
		const heights = new Uint8Array(w * h);
		for (let i = 0; i < heights.length; i++) heights[i] = rgba[i * 4];
		return (u, v) =>
			bias + scale * bilinearHeightTexel(heights, w, h, u * w - 0.5, (1 - v) * h - 0.5);
	}

	/** How much of its own surface a neighbouring band shows, as light: the row
	 *  is lit from the left, and the band before it is on screen only by the
	 *  limb turned away from that, which comes out black. */
	const ASIDE_EMISSIVE = 0.35;

	/** Poses tried for the band before this one, and how many of its own
	 *  vertices are read to try them. */
	const LIMB_ROLLS = 12;
	const LIMB_SAMPLES = 1500;
	const rollQuat = new Quaternion();

	/** What is drawn, sampled in row pixels about the object's own origin. The
	 *  projection is orthographic down −z, so x and y are already the screen. */
	function asideSamples(obj: Object3D): number[] {
		const pts: number[] = [];
		obj.updateWorldMatrix(true, true);
		const v = new Vector3();
		const { x: ox, y: oy } = obj.position;
		obj.traverse((o) => {
			if (!(o instanceof Mesh)) return;
			const pos = o.geometry?.attributes?.position;
			if (!pos) return;
			const stride = Math.max(1, Math.floor(pos.count / LIMB_SAMPLES));
			for (let i = 0; i < pos.count; i += stride) {
				v.fromBufferAttribute(pos, i).applyMatrix4(o.matrixWorld);
				pts.push(v.x - ox, v.y - oy);
			}
		});
		return pts;
	}

	/**
	 * The pose that fills the strip: a body meets it edge-on at one roll and
	 * broadside at another, and only the second says anything about its size.
	 * Rolled about the view axis, so the face it shows is still its own —
	 * `strip` is the width it has to fill, `edge` how far from the object's
	 * origin its outermost surface goes, both in row pixels. `side` is the way
	 * the body faces: +1 from the start edge towards the row's end, −1 from the
	 * end edge, worked in mirror so the roll and the shift come back mirrored.
	 */
	function fitLimb(pts: number[], strip: number, edge: number, side: 1 | -1) {
		let best = { roll: 0, dx: 0, dy: 0, shown: -1 };
		for (let step = 0; step < LIMB_ROLLS; step++) {
			const roll = (step * Math.PI) / LIMB_ROLLS;
			const cos = Math.cos(roll);
			const sin = Math.sin(roll);
			let far = -Infinity;
			for (let i = 0; i < pts.length; i += 2) {
				const x = side * pts[i] * cos - pts[i + 1] * sin;
				if (x > far) far = x;
			}
			let top = Infinity;
			let bottom = -Infinity;
			for (let i = 0; i < pts.length; i += 2) {
				if (side * pts[i] * cos - pts[i + 1] * sin < far - strip) continue;
				const y = side * pts[i] * sin + pts[i + 1] * cos;
				if (y < top) top = y;
				if (y > bottom) bottom = y;
			}
			// Past the row's own height there is nothing left to win, so the
			// squarest pose that fills it wins on the +1 rather than on a sliver.
			const shown = Math.min(bottom - top, height);
			if (shown > best.shown + 1) {
				best = { roll: side * roll, dx: side * (edge - far), dy: -(top + bottom) / 2, shown };
			}
		}
		return best;
	}

	/**
	 * Place a neighbouring band by what it actually draws, not by the sphere its
	 * size implies: a shape model's mesh sits where its own origin puts it, and
	 * presents whatever it happens to present, which for a body drawn as a strip
	 * at the edge decides whether any of it lands on screen at all. Its surface
	 * lights itself, at the same time, for the same reason — nothing else here
	 * can reach it.
	 */
	function showAside(p: LaidOut) {
		const obj = displayObject(p.id);
		if (!obj) return;
		// Kept until the scale changes or the mesh itself is swapped in.
		const mark = `${Math.round(p.cx)}:${Math.round(p.pr)}:${modelRoots.has(p.id) ? 'mesh' : 'sphere'}`;
		let fit = asideFit.get(p.id);
		if (fit?.mark !== mark) {
			if (p.aside === 'start') {
				const { roll, dx, dy } = fitLimb(asideSamples(obj), p.cx + p.pr, p.pr, 1);
				fit = { mark, roll, dx, dy };
			} else if (2 * p.pr > ASIDE_END_PAD) {
				const { roll, dx, dy } = fitLimb(asideSamples(obj), width - (p.cx - p.pr), p.pr, -1);
				fit = { mark, roll, dx, dy };
			} else {
				// A speck only has to sit on its mark.
				const box = new Box3().setFromObject(obj, true);
				fit = box.isEmpty()
					? { mark, roll: 0, dx: 0, dy: 0 }
					: {
							mark,
							roll: 0,
							dx: p.cx - (box.min.x + box.max.x) / 2,
							dy: height - p.cy - (box.min.y + box.max.y) / 2
						};
			}
			asideFit.set(p.id, fit);
		}
		if (fit.roll) obj.quaternion.premultiply(rollQuat.setFromAxisAngle(AXIS_Z, fit.roll));
		obj.position.x += fit.dx;
		obj.position.y += fit.dy;
		obj.traverse((o) => {
			const mat = (o as Mesh).material as MeshStandardMaterial | undefined;
			if (!mat?.isMeshStandardMaterial) return;
			if (mat.emissiveIntensity !== ASIDE_EMISSIVE) {
				mat.emissive.copy(mat.color);
				mat.emissiveIntensity = ASIDE_EMISSIVE;
			}
			// The surface map arrives later; the glow has to carry it too, or the
			// body reads as a flat cut-out.
			if (mat.map && mat.emissiveMap !== mat.map) {
				mat.emissive.setRGB(1, 1, 1);
				mat.emissiveMap = mat.map;
				mat.needsUpdate = true;
			}
		});
	}

	/** orbit · base · spin(about the pole): the turn a drag left it at, in view
	 *  space, over the hover's turn about its own pole. */
	function applySpin(obj: Object3D, id: string) {
		const base = baseQuats.get(id);
		if (!base) return;
		const a = spinAngles.get(id) ?? 0;
		const turned = orbitQuats.get(id);
		obj.quaternion.copy(base);
		if (a !== 0) obj.quaternion.multiply(spinQuat.setFromAxisAngle(AXIS_Y, a));
		if (turned) obj.quaternion.premultiply(turned);
	}

	/** Ease each body's spin toward its target, ticking rAF only while in motion. */
	function animateSpin() {
		if (spinAnimId !== undefined) return;
		// A row turned by dragging has no hover turn.
		const spinTarget = (id: string) => (!rotate && id === hoveredId ? HOVER_SPIN : 0);
		if (!layout.some((p) => (spinAngles.get(p.id) ?? 0) !== spinTarget(p.id))) return;
		const step = () => {
			spinAnimId = undefined;
			if (!renderer || !scene || !camera) return;
			let active = false;
			for (const p of layout) {
				const target = spinTarget(p.id);
				let a = spinAngles.get(p.id) ?? 0;
				a += (target - a) * 0.1;
				if (Math.abs(target - a) < 0.0005) a = target;
				spinAngles.set(p.id, a);
				const obj = displayObject(p.id);
				if (obj) applySpin(obj, p.id);
				if (a !== target) active = true;
			}
			updateGlow(); // a spinning model turns its silhouette — re-trace the rim
			draw();
			if (active) spinAnimId = requestAnimationFrame(step);
		};
		spinAnimId = requestAnimationFrame(step);
	}

	/** Per-body x-offset for the current hover, built outward from the pinned
	 *  hovered body. Clamped to point *away* from it (left bodies never move
	 *  right and vice-versa) — drifting toward the hovered body looked wrong. */
	function shiftTargets(): Map<string, number> {
		const out = new Map<string, number>();
		for (const p of layout) out.set(p.id, 0);
		const n = layout.length;
		const h = spread && hoveredId ? layout.findIndex((p) => p.id === hoveredId) : -1;
		if (h < 0 || n < 2) return out;
		const cxH = layout[h].cx;
		const margin = HOVER_MARGIN_BASE + HOVER_MARGIN_FACTOR * layout[h].pr;
		let x = cxH;
		for (let i = h - 1; i >= 0; i--) {
			const baseGap = layout[i + 1].cx - layout[i].cx;
			x -= i === h - 1 ? baseGap + margin : baseGap * HOVER_COMPRESS;
			out.set(layout[i].id, Math.min(0, x - layout[i].cx));
		}
		x = cxH;
		for (let i = h + 1; i < n; i++) {
			const baseGap = layout[i].cx - layout[i - 1].cx;
			x += i === h + 1 ? baseGap + margin : baseGap * HOVER_COMPRESS;
			out.set(layout[i].id, Math.max(0, x - layout[i].cx));
		}
		return out;
	}

	/** Ease each body toward its hover-spread offset, ticking rAF only in motion. */
	function animateShift() {
		if (shiftAnimId !== undefined) return;
		const settled = (t: Map<string, number>) =>
			layout.every((p) => Math.abs((bodyShift.get(p.id) ?? 0) - (t.get(p.id) ?? 0)) < 0.5);
		if (settled(shiftTargets())) return;
		const step = () => {
			shiftAnimId = undefined;
			if (!renderer || !scene || !camera) return;
			const targets = shiftTargets(); // recomputed live: hover can change mid-flight
			let active = false;
			for (const p of layout) {
				const target = targets.get(p.id) ?? 0;
				let s = bodyShift.get(p.id) ?? 0;
				s += (target - s) * 0.18;
				if (Math.abs(target - s) < 0.5) s = target;
				bodyShift.set(p.id, s);
				const obj = displayObject(p.id);
				if (obj) obj.position.x = p.cx + s;
				if (s !== target) active = true;
			}
			updateGlow(); // keep the halo on the hovered body as it eases into place
			draw();
			if (active) shiftAnimId = requestAnimationFrame(step);
		};
		shiftAnimId = requestAnimationFrame(step);
	}

	function updateGlow() {
		if (!silhouette || !renderer || !scene) return;
		const i = hoveredId ? layout.findIndex((p) => p.id === hoveredId) : -1;
		if (i >= 0) {
			const p = layout[i];
			// Traces whatever mesh renders the body, so the rim gets the true
			// silhouette (lumps, tilt) for free, live at its animated x-position.
			const disp = displayObject(p.id);
			if (disp) {
				// Sits just behind the body (ε ≪ Z_STEP) so its own disc masks the
				// rim's core while nearer bodies still occlude it.
				const depth = -(layout.length - 1 - i) * Z_STEP;
				// White default when the body has no colour of its own.
				const tint = p.photosphere
					? starCssColour(p.photosphere.teff, null)
					: (BODY_COLORS[p.id] ?? p.color ?? '#ffffff');
				silhouette.update(renderer, scene, disp, depth - (p.pr + 60), tint, glowOpacity);
			}
		}
		animateGlow();
	}

	/** Tween the halo toward its target opacity (GLOW_MAX when hovered, else 0),
	 *  driving an rAF loop only while in transition. The frozen rim just dims on
	 *  the way out, so no mask re-render is needed. */
	function animateGlow() {
		const target = hoveredId ? GLOW_MAX : 0;
		if (glowOpacity === target || glowAnimId !== undefined) return;
		const step = () => {
			glowAnimId = undefined;
			if (!silhouette || !renderer || !scene || !camera) return;
			const t = hoveredId ? GLOW_MAX : 0;
			glowOpacity += (t - glowOpacity) * 0.25;
			if (Math.abs(t - glowOpacity) < 0.01) glowOpacity = t;
			silhouette.setOpacity(glowOpacity);
			draw();
			if (glowOpacity !== t) glowAnimId = requestAnimationFrame(step);
		};
		glowAnimId = requestAnimationFrame(step);
	}

	$effect(() => {
		if (!canvasEl) return;
		renderer = new WebGLRenderer({ canvas: canvasEl, alpha: true, antialias: true });
		renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
		// Match the main scene's colour pipeline (three-boot.ts): sRGB output +
		// ACES, which rolls bright albedos off smoothly instead of hard-clipping
		// to washed-out white.
		renderer.outputColorSpace = SRGBColorSpace;
		renderer.toneMapping = ACESFilmicToneMapping;
		renderer.toneMappingExposure = 1.0;
		scene = new Scene();
		// Frustum is fixed up per-render from `width` and `height`; don't read
		// either here, or this setup effect would re-run and orphan the meshes on
		// every resize. Deep
		// near/far range so the z-separated spheres (see Z_STEP) all stay in view.
		camera = new OrthographicCamera(0, 1, 1, 0, -1e6, 1e6);
		camera.position.z = 10;
		camera.layers.enable(HALO_LAYER);
		const key = new DirectionalLight(0xffffff, 3.1);
		key.position.copy(KEY_LIGHT_DIR.value);
		const ambient = new AmbientLight(0xffffff, 0.12);
		scene.add(key, ambient);
		glowOpacity = 0;
		silhouette = new SilhouetteGlow(GLOW_PX);
		scene.add(silhouette.plane);
		return () => {
			if (glowAnimId !== undefined) cancelAnimationFrame(glowAnimId);
			glowAnimId = undefined;
			if (spinAnimId !== undefined) cancelAnimationFrame(spinAnimId);
			spinAnimId = undefined;
			if (shiftAnimId !== undefined) cancelAnimationFrame(shiftAnimId);
			shiftAnimId = undefined;
			clearMeshes();
			// PMREM output belongs to this renderer; it can't outlive the context.
			scene?.environment?.dispose();
			silhouette?.dispose();
			silhouette = undefined;
			// Safe across effect re-runs: three re-uploads a disposed geometry's
			// buffers on the next render.
			geometry.dispose();
			dispGeometry.dispose();
			// dispose() alone leaves the GL context alive until GC; the browser
			// caps live contexts (~16) and force-drops the oldest.
			renderer?.forceContextLoss();
			renderer?.dispose();
			renderer = scene = camera = undefined;
		};
	});

	// Rebuilds meshes only when the visible set changes. The render is untracked
	// so this effect doesn't also subscribe to layout/hover/width — reading
	// those in render() would rebuild (and reload textures) on hover.
	$effect(() => {
		void drawn;
		buildMeshes();
		untrack(() => render());
	});
	$effect(() => {
		void layout;
		void asideLayout;
		void hoveredId;
		render();
	});
	$effect(() => {
		const laid = [...layout, ...asideLayout].map((p) => ({
			id: p.id,
			cx: p.cx,
			cy: p.cy,
			pr: p.pr,
			radiusKm: p.radiusKm,
			aside: p.aside
		}));
		untrack(() => onlayout?.(laid));
	});
</script>

<!-- Wrapper isn't clipped, so the hover tooltip can sit below the canvas. -->
<div class="relative w-full">
	<div
		bind:this={containerEl}
		bind:clientWidth={width}
		oncontextmenu={(e) => {
			const id = pickAt(e.clientX, e.clientY);
			if (!id || !oncontextpick) return;
			e.preventDefault();
			oncontextpick(id, e.clientX, e.clientY);
		}}
		onpointerdown={onSwipeStart}
		onpointermove={onPointerMove}
		onpointerup={onSwipeEnd}
		onpointercancel={() => {
			touchFrom = null;
			scrub.onpointercancel();
		}}
		onpointerleave={() => {
			if (orbiting) return;
			hoveredId = null;
			scrub.onpointerleave();
		}}
		class="relative w-full {bleed ? '' : 'overflow-hidden'} {rotate
			? 'touch-none'
			: 'touch-pan-y'} {orbiting ? 'cursor-grabbing [&>a]:cursor-grabbing' : ''} {ground
			? 'rounded-md'
			: 'rounded-md bg-muted/30'}"
		style="height: {height}px; {ground ? `background: ${ground}` : ''}"
		role="group"
		aria-label={ariaLabel}
	>
		<canvas
			bind:this={canvasEl}
			class="absolute inset-x-0 top-0 w-full"
			style="height: {height + bleed}px"
		></canvas>

		{#each layout as p (p.id)}
			<!-- Per-body hit column; hover is resolved by pickAt (mesh-priority), not
		     these columns. Hover-capable pointers get a real <a> (middle/⌘-click
		     opens the URL); touch gets a <button> so long-press shows no callout.
		     Mouse focus is suppressed — these columns can disagree with pickAt's
		     sphere-priority pick, so a mouse-focused link would flip the hover on
		     click. Keyboard focus still mirrors hover, unaffected by the guard. -->
			{#if typeof p.href === 'string' || (hoverCapable && p.href !== null)}
				<!-- A body with a page of its own named is a plain link to it, unless
				     the caller takes the click; the link is then for middle/⌘-click. -->
				<a
					href={p.href ??
						((!onpick && focusHref(appState, p.id, p.name)) || bodyHref(p.id, p.name))}
					onclick={(e) => {
						// A click that ends a page swipe belongs to the swipe, not the body
						// it happens to land on.
						if (rotate && e.detail !== 0) {
							// Read off the row; see onRowClick.
							if (!isModifiedClick(e)) e.preventDefault();
							return;
						}
						if (swiped(e.clientX)) {
							e.preventDefault();
							return;
						}
						if (p.href && !onpick) return;
						focusHovered(e, p.id);
					}}
					onmousedown={(e) => e.button === 0 && e.preventDefault()}
					onfocus={(e) => e.currentTarget.matches(':focus-visible') && (hoveredId = p.id)}
					onblur={() => hoveredId === p.id && (hoveredId = null)}
					aria-label={p.name}
					class="absolute top-0 bottom-0 outline-none"
					style="left: {p.colLeft}px; width: {p.colWidth}px"
				></a>
			{:else}
				<button
					type="button"
					onclick={(e) => !(rotate && e.detail !== 0) && !swiped(e.clientX) && focusBody(p.id)}
					aria-label={p.name}
					class="absolute top-0 bottom-0 outline-none"
					style="left: {p.colLeft}px; width: {p.colWidth}px"
				></button>
			{/if}
		{/each}

		{#if compareHref}
			<!-- Suppresses body hover the same way the page controls do. -->
			<a
				href={compareHref}
				onpointerenter={() => (hoveredId = null)}
				onpointerdown={(e) => e.stopPropagation()}
				onpointermove={(e) => e.stopPropagation()}
				aria-label={m.lineup_compare()}
				title={m.lineup_compare()}
				class="bg-background/70 text-foreground/80 hover:bg-background absolute top-1 right-1 z-20 rounded-full p-1 shadow-sm backdrop-blur-sm transition"
			>
				<Maximize2Icon size={16} />
			</a>
		{/if}

		{#if pageCount > 1}
			<!-- Controls suppress body hover: stopPropagation stops the container
		     resolving a body under the cursor, pointerenter clears a lingering glow. -->
			<button
				type="button"
				onclick={() => goToPage(page - 1)}
				onpointerenter={() => (hoveredId = null)}
				onpointermove={(e) => e.stopPropagation()}
				aria-disabled={page === 0}
				aria-label={m.search_prev_page()}
				class="bg-background/70 text-foreground/80 absolute top-1/2 left-1 z-20 -translate-y-1/2 rounded-full p-1 shadow-sm backdrop-blur-sm transition {page ===
				0
					? 'cursor-default opacity-30'
					: 'hover:bg-background'}"
			>
				<ChevronLeftIcon size={18} />
			</button>
			<button
				type="button"
				onclick={() => goToPage(page + 1)}
				onpointerenter={() => (hoveredId = null)}
				onpointermove={(e) => e.stopPropagation()}
				aria-disabled={page === pageCount - 1}
				aria-label={m.search_next_page()}
				class="bg-background/70 text-foreground/80 absolute top-1/2 right-1 z-20 -translate-y-1/2 rounded-full p-1 shadow-sm backdrop-blur-sm transition {page ===
				pageCount - 1
					? 'cursor-default opacity-30'
					: 'hover:bg-background'}"
			>
				<ChevronRightIcon size={18} />
			</button>
			<!-- Left to right in every locale, like the lineup and its arrows. -->
			<div
				role="group"
				dir="ltr"
				aria-label={ariaLabel}
				onpointerenter={() => (hoveredId = null)}
				onpointermove={(e) => e.stopPropagation()}
				class="absolute bottom-2 left-1/2 z-20 flex -translate-x-1/2 gap-1.5"
			>
				{#each Array.from({ length: pageCount }).map((_x, i) => i) as i (i)}
					<button
						type="button"
						onclick={() => goToPage(i)}
						aria-label={m.pagination_go_to_page({ n: i + 1 })}
						aria-current={i === page}
						class="h-1.5 w-1.5 rounded-full transition {i === page
							? ground
								? 'bg-white/80'
								: 'bg-foreground/80'
							: ground
								? 'bg-white/30 hover:bg-white/50'
								: 'bg-foreground/30 hover:bg-foreground/50'}"
					></button>
				{/each}
			</div>
		{/if}
	</div>

	{#if labels}
		<!-- The name sits under the body it belongs to. One left unnamed by the
		     declutter is still named by hovering it, and by the caller's list.
		     Over a bleeding canvas a body can run under it, hence the backing. -->
		<div class="relative {marksImpression ? 'h-13' : 'h-9'}" aria-hidden="true">
			{#each layout as p (p.id)}
				{#if p.labelWidth >= LABEL_MIN_WIDTH}
					<div
						class="absolute top-1.5 -translate-x-1/2 text-center leading-tight {bleed
							? 'rounded-md bg-stage/70 px-1.5'
							: ''}"
						style="left: {p.cx}px; max-width: {p.labelWidth}px"
					>
						<div dir="auto" class="truncate text-xs font-medium">{p.name}</div>
						<div
							class="truncate text-xs text-muted-foreground tabular-nums"
							title={p.sizeEstimated ? m.tooltip_size_estimated() : undefined}
						>
							{sizeText(p)}
						</div>
						{#if impressions.has(p.id)}
							<div class="truncate text-2xs text-muted-foreground italic">
								{m.artist_impression_qualifier()}
							</div>
						{/if}
					</div>
				{/if}
			{/each}
		</div>
	{/if}

	<!-- Named under the row already, unless the crowd left it unnamed — then the
	     tooltip is the only way to read what it is. -->
	{#if hovered && !hovered.labelWidth}
		<!-- Offset below the canvas so it never covers the bodies. -->
		<div
			bind:clientWidth={tipWidth}
			class="bg-popover text-popover-foreground border-border pointer-events-none absolute z-10 w-max -translate-x-1/2 rounded-md border px-2 py-1 text-center shadow-md"
			style="left: {tipLeft}px; top: {height +
				6}px; max-width: {tipMaxWidth}px; visibility: {tipWidth === 0 ? 'hidden' : 'visible'}"
		>
			<div dir="auto" class="text-xs font-medium whitespace-nowrap">{hovered.name}</div>
			{#if hovered.description}
				<div class="text-muted-foreground text-xs">{hovered.description}</div>
			{/if}
			{#if impressions.has(hovered.id)}
				<div class="text-muted-foreground text-xs italic">{m.artist_impression_title()}</div>
			{/if}
			<div class="text-muted-foreground text-xs tabular-nums">
				{hovered.craft ? m.lineup_span() : m.diameter()}: {(bandRatio &&
					sizeComparison(hovered.radiusKm, { self: hovered.id })) ||
					sizeText(hovered)}
			</div>
			{#if hovered.sizeEstimated}
				<div class="text-muted-foreground text-xs">{m.tooltip_size_estimated()}</div>
			{/if}
		</div>
	{/if}
</div>
