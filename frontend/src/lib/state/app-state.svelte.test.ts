import { describe, it, expect, vi, beforeEach } from 'vitest';

// vi.mock factories are hoisted above top-level statements, so the spies must
// be created via vi.hoisted to be in scope when the mock factory runs.
const { pushStateSpy, replaceStateSpy } = vi.hoisted(() => ({
	pushStateSpy: vi.fn(),
	replaceStateSpy: vi.fn()
}));

vi.mock('$app/navigation', () => ({
	pushState: pushStateSpy,
	replaceState: replaceStateSpy
}));

vi.mock('$app/paths', () => ({
	resolve: (route: string, params: Record<string, string | undefined>) =>
		route
			.replace('[type]', params.type ?? '')
			.replace('[id]', params.id ?? '')
			.replace('/[[from]]', params.from ? `/${params.from}` : '')
			.replace('/[[to]]', params.to ? `/${params.to}` : '')
			.replace('/[[name]]', params.name ? `/${params.name}` : '')
}));

// AppState's `createAppState()` calls parseUrl(), which reads $app/state.page.
// We construct AppState directly, so this only needs to satisfy the import.
vi.mock('$app/state', () => ({ page: { params: {}, url: new URL('http://x/') } }));

import { AppState, DATE_THROTTLE_MS } from './app-state.svelte';
import { isCameraFree, navEndOf } from './url';
import { DEFAULT_TRIP } from '#lib/travel/trip.ts';
import { isOverView, pageOf, type MapViewState } from './view';

const initialView: MapViewState = {
	type: 'b',
	id: 'naif-10',
	name: 'Sun',
	date: new Date('2026-01-15T12:00:00Z'),
	isNow: false,
	latitude: 45,
	longitude: 0,
	zoom: 42.43,
	imageIndex: null,
	gallery: null,
	featureId: null,
	groupSlug: null,
	figure: null,
	pageId: null,
	tab: null,
	memberPage: null,
	xRayPage: null,
	quad: null,
	featureType: null,
	ring: null,
	navFrom: null,
	navTo: null,
	navFromFeature: null,
	navToFeature: null,
	navFromPlace: null,
	navToPlace: null,
	trip: DEFAULT_TRIP,
	north: null,
	pitch: 0,
	bearing: 0
};

beforeEach(() => {
	pushStateSpy.mockClear();
	replaceStateSpy.mockClear();
	vi.useFakeTimers();
});

describe('AppState.setCamera', () => {
	it('updates view fields synchronously', () => {
		const s = new AppState({ ...initialView });
		s.setCamera({ latitude: 30, longitude: -60, zoom: 5 });
		expect(s.view.latitude).toBe(30);
		expect(s.view.longitude).toBe(-60);
		expect(s.view.zoom).toBe(5);
	});

	it('writes URL via replaceState immediately (camera settles are discrete)', () => {
		const s = new AppState({ ...initialView });
		s.setCamera({ latitude: 30, longitude: -60, zoom: 5 });
		expect(replaceStateSpy).toHaveBeenCalledOnce();
	});

	it('writes the latest value on each call (no coalescing)', () => {
		const s = new AppState({ ...initialView });
		s.setCamera({ latitude: 1, longitude: 1, zoom: 1 });
		s.setCamera({ latitude: 2, longitude: 2, zoom: 2 });
		s.setCamera({ latitude: 3, longitude: 3, zoom: 3 });
		expect(replaceStateSpy).toHaveBeenCalledTimes(3);
		const [, state] = replaceStateSpy.mock.calls[2];
		expect(state.view.latitude).toBe(3);
	});

	it('does not touch imageIndex', () => {
		const s = new AppState({ ...initialView, imageIndex: 2 });
		s.setCamera({ latitude: 30, longitude: -60, zoom: 5 });
		expect(s.view.imageIndex).toBe(2);
	});
});

describe('AppState.setDate', () => {
	it('updates date and isNow only', () => {
		const s = new AppState({ ...initialView, isNow: false });
		const next = new Date('2030-06-01T00:00:00Z');
		s.setDate(next, true);
		expect(s.view.date).toBe(next);
		expect(s.view.isNow).toBe(true);
		expect(s.view.id).toBe(initialView.id);
		expect(s.view.latitude).toBe(initialView.latitude);
	});

	it('throttles the URL write to one trailing call per window', () => {
		const s = new AppState({ ...initialView });
		s.setDate(new Date('2030-06-01T00:00:00Z'), true);
		expect(replaceStateSpy).not.toHaveBeenCalled();
		// Subsequent ticks within the window don't reschedule or pile up.
		s.setDate(new Date('2030-06-01T00:00:30Z'), true);
		vi.advanceTimersByTime(DATE_THROTTLE_MS);
		expect(replaceStateSpy).toHaveBeenCalledOnce();
		const [, state] = replaceStateSpy.mock.calls[0];
		expect(state.view.date).toEqual(new Date('2030-06-01T00:00:30Z'));
	});

	it('flush writes at once and cancels the window in flight', () => {
		const s = new AppState({ ...initialView });
		s.setDate(new Date('2030-06-01T00:00:00Z'), true);
		s.setDate(new Date('2035-01-01T00:00:00Z'), false, true);
		expect(replaceStateSpy).toHaveBeenCalledOnce();
		vi.advanceTimersByTime(DATE_THROTTLE_MS);
		expect(replaceStateSpy).toHaveBeenCalledOnce();
	});
});

describe('AppState.release', () => {
	it('drops the date write that waits out its throttle', () => {
		const s = new AppState({ ...initialView });
		s.setDate(new Date('2030-06-01T00:00:00Z'), false);
		s.release();
		vi.advanceTimersByTime(DATE_THROTTLE_MS);
		expect(replaceStateSpy).not.toHaveBeenCalled();
	});

	it('writes no URL for a caller that still holds the state', () => {
		const s = new AppState({ ...initialView });
		s.release();
		s.setFocus({ type: 'b', id: 'naif-499', name: 'Mars' });
		s.replaceFocusName('Mars');
		s.setCamera({ latitude: 30, longitude: -60, zoom: 5 });
		s.setDate(new Date('2030-06-01T00:00:00Z'), false);
		vi.advanceTimersByTime(DATE_THROTTLE_MS);
		expect(pushStateSpy).not.toHaveBeenCalled();
		expect(replaceStateSpy).not.toHaveBeenCalled();
		// The view is still the panel's source of truth.
		expect(s.view.id).toBe('naif-499');
	});
});

describe('AppState.setFocus', () => {
	it('updates focus fields and clears imageIndex', () => {
		const s = new AppState({ ...initialView, imageIndex: 3 });
		s.setFocus({ type: 'b', id: 'naif-399', name: 'Earth' });
		expect(s.view.id).toBe('naif-399');
		expect(s.view.name).toBe('Earth');
		expect(s.view.imageIndex).toBeNull();
	});

	it('preserves camera and date', () => {
		const s = new AppState({ ...initialView, latitude: 12, longitude: 34, zoom: 5 });
		s.setFocus({ type: 'b', id: 'naif-399', name: 'Earth' });
		expect(s.view.latitude).toBe(12);
		expect(s.view.longitude).toBe(34);
		expect(s.view.zoom).toBe(5);
	});

	it('pushes a new history entry immediately (no debounce)', () => {
		const s = new AppState({ ...initialView });
		s.setFocus({ type: 'b', id: 'naif-399', name: 'Earth' });
		expect(pushStateSpy).toHaveBeenCalledOnce();
		expect(replaceStateSpy).not.toHaveBeenCalled();
	});

	// Regression: a throttled setDate firing AFTER setFocus would replaceState the
	// new pushState entry's URL back to the old view. setFocus must cancel the
	// pending throttle.
	it('cancels a pending date-throttle write', () => {
		const s = new AppState({ ...initialView });
		s.setDate(new Date('2030-06-01T00:00:00Z'), true);
		s.setFocus({ type: 'b', id: 'naif-399', name: 'Earth' });
		vi.advanceTimersByTime(DATE_THROTTLE_MS);
		expect(replaceStateSpy).not.toHaveBeenCalled();
		expect(pushStateSpy).toHaveBeenCalledOnce();
	});
});

describe('an object page open over the view', () => {
	const camera = '2026-01-15T12:00:00.000Z,45.00000,0.00000,42.43';
	const open = () => {
		const s = new AppState({ ...initialView, type: 'x', id: 'x-20593262', name: 'Vega' });
		s.setFocus({ type: 'x', id: 'x-74489380', name: 'Milky Way', keepView: true });
		return s;
	};

	it('pushes a link with the camera and the object it is on', () => {
		const s = open();
		expect(s.view).toMatchObject({ id: 'x-20593262', pageId: 'x-74489380' });
		expect(pushStateSpy.mock.lastCall?.[0]).toBe(
			`/x/74489380/Milky%20Way?at=${camera}&focus=x-20593262`
		);
		s.setCamera({ latitude: 1, longitude: 2, zoom: 3 });
		expect(replaceStateSpy.mock.lastCall?.[0]).toBe(
			'/x/74489380/Milky%20Way?at=2026-01-15T12:00:00.000Z,1.00000,2.00000,3&focus=x-20593262'
		);
	});

	it('drops the focus, in the same entry, once the camera is on its object', () => {
		const s = open();
		pushStateSpy.mockClear();
		s.setPageFocus('x-74489380');
		expect(s.view).toMatchObject({ type: 'x', id: 'x-74489380', pageId: null, name: 'Milky Way' });
		expect(replaceStateSpy.mock.lastCall?.[0]).toBe(`/x/74489380/Milky%20Way?at=${camera}`);
		expect(pushStateSpy).not.toHaveBeenCalled();
	});

	it('stays up while the camera leaves a feature for its host', () => {
		const s = new AppState({ ...initialView, type: 'f', id: 'naif-499', featureId: 2757 });
		s.setFocus({ type: 'x', id: 'x-74489380', name: 'Milky Way', keepView: true });
		s.setPageFocus('naif-499');
		expect(s.view).toMatchObject({ id: 'naif-499', featureId: null, pageId: 'x-74489380' });
		expect(replaceStateSpy.mock.lastCall?.[0]).toContain('&focus=naif-499');
	});

	it('stays up when the feature the camera is on is not one of its body', () => {
		const s = new AppState({ ...initialView, type: 'f', id: 'naif-499', featureId: 2757 });
		s.setFocus({ type: 'x', id: 'x-74489380', name: 'Milky Way', keepView: true });
		s.clearFeature('Mars');
		expect(s.view).toMatchObject({ type: 'x', pageId: 'x-74489380', featureId: null });
		expect(s.view.name).toBe('Milky Way');
	});

	it('closes onto the object the camera is on', () => {
		const s = open();
		s.closeDetail('x-20593262');
		expect(pushStateSpy.mock.lastCall?.[0]).toBe(`/x/20593262?at=${camera}`);
	});

	it('gives a group opened from it the camera and the same focus', () => {
		const s = open();
		s.setGroup('cat-stars', 'Stars');
		expect(s.view.pageId).toBeNull();
		expect(pushStateSpy.mock.lastCall?.[0]).toBe(
			`/g/cat-stars/Stars?at=${camera}&camera=free&focus=x-20593262`
		);
	});

	it('comes back whole from a history entry', () => {
		const s = open();
		const entry = pushStateSpy.mock.lastCall?.[1] as { view: MapViewState };
		s.setFocus({ type: 'b', id: 'naif-499', name: 'Mars' });
		s.syncFromPopState(entry.view);
		expect(s.view).toMatchObject({ id: 'x-20593262', pageId: 'x-74489380', name: 'Milky Way' });
	});

	it('gives the entry to the camera object when its own object does not load', () => {
		const s = open();
		pushStateSpy.mockClear();
		s.dropPage();
		expect(s.view).toMatchObject({ type: 'x', id: 'x-20593262', pageId: null, name: '' });
		// Replaced: back must not land on the page that cannot open.
		expect(pushStateSpy).not.toHaveBeenCalled();
		expect(replaceStateSpy.mock.lastCall?.[0]).toBe(`/x/20593262?at=${camera}`);
	});

	it('leaves the camera on its feature when it is dropped', () => {
		const s = new AppState({ ...initialView, type: 'f', id: 'naif-499', featureId: 2757 });
		s.setFocus({ type: 'x', id: 'x-74489380', name: 'Milky Way', keepView: true });
		s.dropPage();
		expect(s.view).toMatchObject({ type: 'f', id: 'naif-499', featureId: 2757, pageId: null });
	});
});

describe('AppState.setImage', () => {
	it('null → 0 pushes (open is a history boundary)', () => {
		const s = new AppState({ ...initialView, imageIndex: null });
		s.setImage(0);
		expect(pushStateSpy).toHaveBeenCalledOnce();
		expect(replaceStateSpy).not.toHaveBeenCalled();
		expect(s.view.imageIndex).toBe(0);
	});

	it('0 → 1 replaces (in-viewer nav, no history pollution)', () => {
		const s = new AppState({ ...initialView, imageIndex: 0 });
		s.setImage(1);
		expect(replaceStateSpy).toHaveBeenCalledOnce();
		expect(pushStateSpy).not.toHaveBeenCalled();
		expect(s.view.imageIndex).toBe(1);
	});

	it('0 → null pushes (close is a history boundary)', () => {
		const s = new AppState({ ...initialView, imageIndex: 0 });
		s.setImage(null);
		expect(pushStateSpy).toHaveBeenCalledOnce();
		expect(replaceStateSpy).not.toHaveBeenCalled();
		expect(s.view.imageIndex).toBeNull();
	});
});

describe('AppState.setTab', () => {
	it('stores a non-overview tab and writes via replaceState', () => {
		const s = new AppState({ ...initialView });
		s.setTab('members');
		expect(s.view.tab).toBe('members');
		expect(replaceStateSpy).toHaveBeenCalledOnce();
		expect(pushStateSpy).not.toHaveBeenCalled();
	});

	it("maps 'overview' to a null tab (the default needs no URL block)", () => {
		const s = new AppState({ ...initialView, tab: 'members' });
		s.setTab('overview');
		expect(s.view.tab).toBeNull();
	});

	it('resets member-page depth — a manual switch lands at the top of the list', () => {
		const s = new AppState({ ...initialView, tab: 'members', memberPage: 4 });
		s.setTab('images');
		expect(s.view.memberPage).toBeNull();
	});

	it('is a no-op when already on the tab with no depth to clear', () => {
		const s = new AppState({ ...initialView, tab: 'members', memberPage: null });
		s.setTab('members');
		expect(replaceStateSpy).not.toHaveBeenCalled();
	});

	// The "‹ Images" crumb back out of an open shelf: the picture is depth inside
	// the shelf, so it closes with it rather than re-pointing at another shelf.
	it('closes an open picture along with its shelf', () => {
		const s = new AppState({ ...initialView, tab: 'images', gallery: 'rings', imageIndex: 2 });
		s.setTab('images');
		expect(s.view.gallery).toBeNull();
		expect(s.view.imageIndex).toBeNull();
	});

	// An open viewer is depth the guard has to see, or the link that would close
	// it does nothing at all and the click has to be repeated.
	it('is not a no-op when the tab is unchanged but a picture is open', () => {
		const s = new AppState({ ...initialView, tab: 'images', imageIndex: 0 });
		s.setTab('images');
		expect(s.view.imageIndex).toBeNull();
		expect(replaceStateSpy).toHaveBeenCalledOnce();
	});

	it('preserves camera and focus', () => {
		const s = new AppState({ ...initialView, id: 'naif-399', latitude: 12 });
		s.setTab('members');
		expect(s.view.id).toBe('naif-399');
		expect(s.view.latitude).toBe(12);
	});
});

describe('AppState.setMemberPage', () => {
	it('records depth > 1 via replaceState (no history pollution)', () => {
		const s = new AppState({ ...initialView, tab: 'members' });
		s.setMemberPage(3);
		expect(s.view.memberPage).toBe(3);
		expect(replaceStateSpy).toHaveBeenCalledOnce();
		expect(pushStateSpy).not.toHaveBeenCalled();
	});

	it('normalizes page 1 back to null (the implicit default)', () => {
		const s = new AppState({ ...initialView, tab: 'members', memberPage: 2 });
		s.setMemberPage(1);
		expect(s.view.memberPage).toBeNull();
	});

	it('is a no-op when the depth is unchanged', () => {
		const s = new AppState({ ...initialView, tab: 'members', memberPage: 3 });
		s.setMemberPage(3);
		expect(replaceStateSpy).not.toHaveBeenCalled();
	});
});

describe('AppState on a group with a feature in view', () => {
	const onFeature: MapViewState = {
		...initialView,
		type: 'g',
		id: 'naif-499',
		name: 'Chasma',
		groupSlug: 'ft-chasma',
		featureId: 2757
	};

	it('moving to another member leaves the feature', () => {
		const s = new AppState(onFeature);
		s.setPageFocus('naif-401');
		expect(s.view.id).toBe('naif-401');
		expect(s.view.featureId).toBeNull();
	});

	it('moving to the feature host leaves the feature too', () => {
		const s = new AppState(onFeature);
		s.setPageFocus('naif-499');
		expect(s.view.featureId).toBeNull();
		expect(replaceStateSpy).toHaveBeenCalledOnce();
	});

	it('closing the panel leaves the camera on the feature, unnamed', () => {
		const s = new AppState(onFeature);
		s.closeDetail('naif-499');
		expect(s.view.type).toBe('f');
		expect(s.view.id).toBe('naif-499');
		expect(s.view.featureId).toBe(2757);
		expect(s.view.groupSlug).toBeNull();
		expect(s.view.name).toBe('');
	});

	it('closing the panel on another body than the view drops the feature', () => {
		const s = new AppState(onFeature);
		s.closeDetail('naif-401');
		expect(s.view.type).toBe('b');
		expect(s.view.featureId).toBeNull();
	});

	it('a feature that is gone leaves the group page in place', () => {
		const s = new AppState(onFeature);
		s.clearFeature('Mars');
		expect(s.view.type).toBe('g');
		expect(s.view.groupSlug).toBe('ft-chasma');
		expect(s.view.name).toBe('Chasma');
		expect(s.view.featureId).toBeNull();
		// A correction: back must not land on the bad id again.
		expect(pushStateSpy).not.toHaveBeenCalled();
	});
});

describe('AppState.replaceFocusName', () => {
	it('keeps the name off the URL while the camera is the default one', () => {
		const s = new AppState({ ...initialView, name: '' });
		s.replaceFocusName('Sun');
		expect(s.view.name).toBe('Sun');
		expect(replaceStateSpy).not.toHaveBeenCalled();
	});

	it('writes the name with the first camera the scene reports', () => {
		const s = new AppState({ ...initialView, name: '' });
		s.replaceFocusName('Sun');
		s.setCamera({ latitude: 30, longitude: -60, zoom: 5 });
		expect(replaceStateSpy).toHaveBeenCalledTimes(1);
		expect(replaceStateSpy.mock.calls[0][0]).toContain('/Sun?at=');
		expect(replaceStateSpy.mock.calls[0][0]).toContain(',30.00000,-60.00000,');
	});

	it('writes at once when the URL gave the camera', () => {
		const s = new AppState({ ...initialView, name: '', framed: 'link' });
		s.replaceFocusName('Sun');
		expect(replaceStateSpy).toHaveBeenCalledTimes(1);
	});

	it('writes at once after the scene has reported a camera', () => {
		const s = new AppState({ ...initialView, name: '' });
		s.setCamera({ latitude: 30, longitude: -60, zoom: 5 });
		replaceStateSpy.mockClear();
		s.replaceFocusName('Sun');
		expect(replaceStateSpy).toHaveBeenCalledTimes(1);
	});
});

describe('AppState.syncFromPopState', () => {
	it('replaces the view without writing to URL', () => {
		const s = new AppState({ ...initialView });
		const incoming: MapViewState = {
			...initialView,
			id: 'naif-399',
			name: 'Earth',
			imageIndex: 2
		};
		s.syncFromPopState(incoming);
		expect(s.view.id).toBe('naif-399');
		expect(s.view.imageIndex).toBe(2);
		expect(pushStateSpy).not.toHaveBeenCalled();
		expect(replaceStateSpy).not.toHaveBeenCalled();
	});

	it('holds every URL write from awaitPopState until the popped view is in', () => {
		const s = new AppState({ ...initialView });
		s.setDate(new Date('2030-06-01T00:00:00Z'), false);
		s.awaitPopState();
		s.setCamera({ latitude: 30, longitude: -60, zoom: 5 });
		s.setFocus({ type: 'b', id: 'naif-499', name: 'Mars' });
		s.setDate(new Date('2031-06-01T00:00:00Z'), false);
		vi.advanceTimersByTime(DATE_THROTTLE_MS);
		expect(pushStateSpy).not.toHaveBeenCalled();
		expect(replaceStateSpy).not.toHaveBeenCalled();

		expect(s.awaitingPopState).toBe(true);

		s.syncFromPopState({ ...initialView, id: 'naif-399', name: 'Earth' });
		expect(s.awaitingPopState).toBe(false);
		expect(replaceStateSpy).not.toHaveBeenCalled();
		s.setCamera({ latitude: 10, longitude: 20, zoom: 5 });
		expect(replaceStateSpy).toHaveBeenCalledOnce();
		const [url, state] = replaceStateSpy.mock.calls[0];
		expect(url).toMatch(/^\/b\/399\/Earth/);
		expect(state.view.id).toBe('naif-399');
	});

	it('writes again after a pop with no view, and keeps the view', () => {
		const s = new AppState({ ...initialView });
		s.awaitPopState();
		expect(s.syncFromPopState(null)).toBeNull();
		expect(s.view.id).toBe('naif-10');
		s.setCamera({ latitude: 10, longitude: 20, zoom: 5 });
		expect(replaceStateSpy).toHaveBeenCalledOnce();
	});

	it('reads an entry of a build with no `pageId` as a plain page', () => {
		const s = new AppState({ ...initialView });
		const saved: Partial<MapViewState> = { ...initialView, id: 'x-20593262', name: 'Vega' };
		delete saved.pageId;
		const view = s.syncFromPopState(saved as MapViewState);
		expect(view?.pageId).toBeNull();
		expect(s.view.pageId).toBeNull();
		expect(pageOf(s.view)).toEqual({ kind: 'object', id: 'x-20593262' });
		expect(isOverView(s.view)).toBe(false);
		// What the entry holds stays.
		expect(s.view).toMatchObject({ id: 'x-20593262', name: 'Vega', latitude: 45 });
		expect(s.view.date).toEqual(initialView.date);
	});
});

describe('AppState.setNav', () => {
	const PAD = { latDeg: 28.562, lonDeg: -80.5772, siteSlug: 'site-cape-canaveral' };

	/** A trip that has left a launch pad and gone nowhere yet. */
	function fromPad(): AppState {
		const s = new AppState({ ...initialView });
		s.setNav({ id: 'naif-399', featureId: null, place: PAD }, null);
		pushStateSpy.mockClear();
		return s;
	}

	it('keeps the pad the trip leaves from when a destination is chosen', () => {
		const s = fromPad();
		// What the map does on a click, and the panel on a search result: move one
		// end, hand back the other as it stands.
		s.setNav(navEndOf(s.view, 'from'), 'probe-115347456');
		expect(s.view.navFromPlace).toEqual(PAD);
		expect(s.view.navTo).toBe('probe-115347456');
	});

	it('carries the pad through a swap', () => {
		const s = fromPad();
		s.setNav(navEndOf(s.view, 'from'), 'naif-499');
		s.setNav(navEndOf(s.view, 'to'), navEndOf(s.view, 'from'));
		expect(s.view.navFrom).toBe('naif-499');
		expect(s.view.navToPlace).toEqual(PAD);
		expect(s.view.navFromPlace).toBeNull();
	});

	// Two pads of one range are the same body and the same feature — nothing but
	// the point tells them apart, so a comparison that ignores it does nothing.
	it('moves between two pads of one range', () => {
		const s = fromPad();
		const other = { latDeg: 28.6084, lonDeg: -80.6041, siteSlug: 'site-cape-canaveral' };
		s.setNav({ id: 'naif-399', featureId: null, place: other }, null);
		expect(s.view.navFromPlace).toEqual(other);
		expect(pushStateSpy).toHaveBeenCalled();
	});

	it('still ignores a call that changes nothing', () => {
		const s = fromPad();
		s.setNav({ id: 'naif-399', featureId: null, place: { ...PAD } }, null);
		expect(pushStateSpy).not.toHaveBeenCalled();
	});
});

describe('AppState.setCamera on a trip', () => {
	const EARTH = { latitude: 1, longitude: 2, zoom: 3, pitch: 40, bearing: 5 };
	const MARS = { latitude: 10, longitude: 20, zoom: 30, pitch: 0, bearing: 0 };

	function trip() {
		const s = new AppState({ ...initialView });
		s.setNav('naif-399', 'naif-499');
		s.setCamera(MARS, 'naif-499');
		replaceStateSpy.mockClear();
		pushStateSpy.mockClear();
		s.setCamera(EARTH, 'naif-399');
		return s;
	}

	it('keeps the camera of the end it opens on, on a step elsewhere', () => {
		const s = trip();
		expect(replaceStateSpy).not.toHaveBeenCalled();
		s.setDate(new Date('2030-01-01T00:00:00Z'), false, true);
		expect(replaceStateSpy.mock.lastCall![1].view).toMatchObject(MARS);
	});

	it('takes the camera over the other end once the view names it', () => {
		for (const change of [
			(s: AppState) => s.setNav('naif-499', 'naif-399'),
			(s: AppState) => s.setNav('naif-399', null),
			(s: AppState) => s.closeDetail('naif-399')
		]) {
			const s = trip();
			change(s);
			expect(s.view).toMatchObject({ id: 'naif-399', ...EARTH });
			expect(pushStateSpy.mock.lastCall![1].view).toMatchObject(EARTH);
		}
	});

	it('takes none of it back from history', () => {
		const s = trip();
		s.syncFromPopState({ ...initialView, id: 'naif-399', ...MARS });
		s.setDate(new Date('2030-01-01T00:00:00Z'), false, true);
		expect(s.view).toMatchObject(MARS);
	});
});

describe('AppState.replaceNav', () => {
	it('names the star of a star system in the same history entry, and keeps the terms', () => {
		const s = new AppState({ ...initialView });
		s.setNav('naif-399', 'x-597894079');
		s.setTrip({
			...DEFAULT_TRIP,
			ends: { ...DEFAULT_TRIP.ends, target: { ...DEFAULT_TRIP.ends.target, mode: 'flyby' } }
		});
		pushStateSpy.mockClear();
		replaceStateSpy.mockClear();
		s.replaceNav(navEndOf(s.view, 'from'), { id: 'x-27468735' });
		expect(pushStateSpy).not.toHaveBeenCalled();
		expect(s.view.navTo).toBe('x-27468735');
		expect(replaceStateSpy.mock.calls[0][0]).toMatch(/\/nav\/naif-399\/x-27468735\b.*&tm=flyby/);
	});
});

describe('AppState.setTrip', () => {
	function onNav(): AppState {
		const s = new AppState({ ...initialView });
		s.setNav('naif-399', 'naif-499');
		pushStateSpy.mockClear();
		replaceStateSpy.mockClear();
		return s;
	}

	// Refining a trip is the same destination — back should leave the planner,
	// not undo one field of it.
	it('replaces rather than pushing', () => {
		const s = onNav();
		s.setTrip({
			...DEFAULT_TRIP,
			ends: { ...DEFAULT_TRIP.ends, target: { ...DEFAULT_TRIP.ends.target, mode: 'flyby' } }
		});
		expect(pushStateSpy).not.toHaveBeenCalled();
		expect(replaceStateSpy.mock.calls[0][0]).toContain('&tm=flyby');
	});

	// The panel's mirroring effect fires on every change it makes, most of which
	// the URL does not carry.
	it('ignores a change the URL cannot tell apart', () => {
		const s = onNav();
		s.setTrip({ ...DEFAULT_TRIP, pickedJd: 2460000.5 });
		expect(replaceStateSpy).not.toHaveBeenCalled();
	});
});

// History.state must be structured-cloneable. In the real browser, Svelte 5's
// $state proxy is NOT cloneable (DataCloneError), which is why we snapshot
// before pushing. Vitest's environment doesn't fully reproduce that proxy
// behavior — `s.view` here ends up plain even without snapshot — so these
// assertions document the contract rather than reproducing the exact failure.
// The browser-side repro lives in manual QA.
describe('history.state payload is structured-cloneable', () => {
	it('pushState receives plain data (setFocus)', () => {
		const s = new AppState({ ...initialView });
		s.setFocus({ type: 'b', id: 'naif-399', name: 'Earth' });
		const [, state] = pushStateSpy.mock.calls[0];
		expect(() => structuredClone(state)).not.toThrow();
	});

	it('replaceState receives plain data (setCamera)', () => {
		const s = new AppState({ ...initialView });
		s.setCamera({ latitude: 30, longitude: -60, zoom: 5 });
		const [, state] = replaceStateSpy.mock.calls[0];
		expect(() => structuredClone(state)).not.toThrow();
	});

	// Snapshots must be detached from the live reactive view; otherwise a later
	// setter mutation could retroactively rewrite past history entries.
	it('snapshot is detached from the live reactive view', () => {
		const s = new AppState({ ...initialView });
		s.setFocus({ type: 'b', id: 'naif-399', name: 'Earth' });
		const [, snapshot] = pushStateSpy.mock.calls[0];
		const idAtPushTime = snapshot.view.id;
		s.setFocus({ type: 'b', id: 'naif-499', name: 'Mars' });
		expect(snapshot.view.id).toBe(idAtPushTime);
	});
});

describe('AppState.settleCamera', () => {
	it('keeps the camera free in the URL and the entry until it settles', () => {
		const s = new AppState({ ...initialView, framed: 'link' });
		s.setGroup('cat-galaxies', 'Galaxies');
		expect(pushStateSpy.mock.lastCall?.[0]).toContain('&camera=free');
		const entry = pushStateSpy.mock.lastCall?.[1] as { view: MapViewState };
		expect(isCameraFree(entry.view)).toBe(true);

		s.settleCamera();
		expect(replaceStateSpy.mock.lastCall?.[0]).not.toContain('camera');
		const settled = replaceStateSpy.mock.lastCall?.[1] as { view: MapViewState };
		expect(isCameraFree(settled.view)).toBe(false);
	});
});
