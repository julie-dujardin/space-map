"""The photo of a site in the colours of a season, cut where the cut hides."""

import math
from collections.abc import Iterator

import cv2
import numpy as np
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import breadth_first_order, maximum_flow

from .grid import (
    Box,
    blur,
    grey,
    ramp,
    shrunk,
    smooth,
    stretched,
    to_linear,
    to_srgb,
)

# Ground size of a pixel of Sentinel-2, which the photo is compared at.
_SEEN_M = 10
# Metres of ground that set one colour transform, and that hold it steady.
_LOCAL_M, _BROAD_M = 80, 500
# How far, as a log of light, the match may leave the broad one near built
# ground. There Sentinel-2 has shadows and works that the photo has not.
_STEADY = 0.18
# Blocks that the match and the join run in, and the pixels read around each.
_BLOCK, _MARGIN, _JOIN_MARGIN = 2048, 512, 256

# Pixels of the work level for each node of the cut.
_CUT_STEP = 4
# Parts that the capacities of the cut are counted in.
_CUT_PARTS = 2000
# What the cut pays for each node of land that it takes from the photo.
_CUT_HOLD = 0.012
# Metres over which the photo softens into Sentinel-2: where the cut hides,
# and where it shows.
_SOFT_M, _SOFTEST_M = 25, 400


def _blocks(
    shape: tuple[int, ...], margin: int
) -> Iterator[tuple[tuple[slice, slice], tuple[slice, slice], tuple[slice, slice]]]:
    """Each block, the window to read for it, and where it is in the window."""
    height, width = shape[:2]
    for top in range(0, height, _BLOCK):
        for left in range(0, width, _BLOCK):
            y0, x0 = max(top - margin, 0), max(left - margin, 0)
            yield (
                np.s_[top : top + _BLOCK, left : left + _BLOCK],
                np.s_[
                    y0 : min(top + _BLOCK + margin, height),
                    x0 : min(left + _BLOCK + margin, width),
                ],
                np.s_[top - y0 : top - y0 + _BLOCK, left - x0 : left - x0 + _BLOCK],
            )


def _coarse(image: np.ndarray, box: Box) -> np.ndarray:
    """``image`` at the pixel size of Sentinel-2."""
    factor = 1 / max(1, round(_SEEN_M / box.metres))
    return cv2.resize(
        np.asarray(image, np.float32),
        None,
        fx=factor,
        fy=factor,
        interpolation=cv2.INTER_AREA,
    )


def edges(image: np.ndarray, box: Box) -> np.ndarray:
    """How much the light of ``image`` changes at each pixel of ``box``."""
    light = blur(np.log1p(np.maximum(grey(image), 0)), 5 / box.metres)
    return np.hypot(
        cv2.Sobel(light, cv2.CV_32F, 1, 0), cv2.Sobel(light, cv2.CV_32F, 0, 1)
    )


def offset(
    photo: np.ndarray,
    seen: np.ndarray,
    ground: np.ndarray,
    box: Box,
    most_m: float = 25,
) -> tuple[float, float] | None:
    """Pixels east and south that put ``photo`` on ``ground``: the median of
    the windows that the photo fills, each off by ``most_m`` at most. None if it is
    like the ground in none of them, as a wood in leaf is not like its winter."""
    ours, theirs = edges(photo, box), edges(ground, box)
    side = 512
    window = cv2.createHanningWindow((side, side), cv2.CV_32F)
    found = []
    for top in range(0, box.shape[0] - side, side // 2):
        for left in range(0, box.shape[1] - side, side // 2):
            part = np.s_[top : top + side, left : left + side]
            if not seen[part].all():
                continue
            move, response = cv2.phaseCorrelate(ours[part], theirs[part], window)
            if response > 0.15 and math.hypot(*move) * box.metres < most_m:
                found.append(move)
    if not found:
        return None
    east, south = np.median(found, 0)
    return float(east), float(south)


def _by_ratio(
    photo: np.ndarray, seen: np.ndarray, ground: np.ndarray, sigma: float
) -> np.ndarray:
    """Tone broader than ``sigma`` pixels from the ground, the rest from the
    photo."""
    ours, theirs = to_linear(photo), to_linear(ground)
    mask = seen.astype(np.float32)
    share = np.maximum(blur(mask, sigma), 1e-3)[..., None]
    broad = np.maximum(blur(ours * mask[..., None], sigma) / share, 1e-3)
    out = blur(theirs, sigma) * np.clip(ours / broad, 0.1, 6)
    out[~seen] = theirs[~seen]
    return to_srgb(out)


def _by_transform(
    photo: np.ndarray,
    seen: np.ndarray,
    ground: np.ndarray,
    box: Box,
    radius_m: float,
    keep: float,
) -> np.ndarray:
    """For each neighbourhood, the affine transform of colour that turns the
    photo at 10 m into the ground, put on the photo at its full detail.
    ``keep`` pulls it toward a plain gain, which keeps the photo's detail where
    the two pictures disagree."""
    ours, theirs = to_linear(photo), to_linear(ground)
    small, target = _coarse(ours, box), _coarse(theirs, box)
    weight = _coarse(seen, box) ** 4
    factor = max(1, round(_SEEN_M / box.metres))
    sigma = max(1, round(radius_m / (box.metres * factor))) * 0.6
    share = np.maximum(blur(weight, sigma), 1e-4)[..., None]

    def mean(values: np.ndarray) -> np.ndarray:
        return blur(values * weight[..., None], sigma) / share

    middle, wanted = mean(small), mean(target)
    spread = np.stack(
        [mean(small * small[..., [i]]) - middle * middle[..., [i]] for i in range(3)],
        -2,
    )
    cross = np.stack(
        [mean(target * small[..., [i]]) - wanted * middle[..., [i]] for i in range(3)],
        -2,
    )
    unit = np.eye(3, dtype=np.float32)
    pull = np.zeros_like(spread)
    gain = np.clip(wanted / np.maximum(middle, 1e-3), 0.1, 4) * keep
    pull[..., range(3), range(3)] = gain
    size = np.trace(spread, axis1=-2, axis2=-1)[..., None, None]
    weak = 2e-4 * unit + 0.02 * size * unit / 3
    transform = np.linalg.solve(spread + weak, cross + weak @ pull).astype(np.float32)
    shape = photo.shape[:2]
    out = stretched(wanted, shape)
    detail = ours - stretched(middle, shape)
    for i in range(3):
        out += detail[..., [i]] * stretched(transform[..., i, :].copy(), shape)
    # A fit can turn a dark detail black.
    out = np.maximum(out, 0.15 * stretched(target, shape))
    out[~seen] = theirs[~seen]
    return to_srgb(out)


def _matched(
    photo: np.ndarray, seen: np.ndarray, ground: np.ndarray, box: Box
) -> np.ndarray:
    """The local transform where it explains the ground, and the ratio where
    it does not: on a pad, things move and shadows lie elsewhere, and a fit
    would flatten them."""
    metres = box.metres
    fitted = _by_transform(photo, seen, ground, box, _LOCAL_M, keep=0.5)
    ratio = _by_ratio(photo, seen, ground, 60 / metres)

    def light(image: np.ndarray) -> np.ndarray:
        return blur(grey(_coarse(image, box)), 0.7)

    def mean(values: np.ndarray) -> np.ndarray:
        return blur(values, 4)

    ours, theirs = light(fitted), light(ground)
    ours_mean, theirs_mean = mean(ours), mean(theirs)
    varied = mean(ours * ours) - ours_mean**2
    varied_there = mean(theirs * theirs) - theirs_mean**2
    common = mean(ours * theirs) - ours_mean * theirs_mean
    # The ones make flat ground count as explained.
    alike = (common + 1) / np.sqrt((varied + 1) * (varied_there + 1))
    built = ramp(blur(grey(_coarse(photo, box)), 3), 150, 190)
    trust = ramp(alike, 0.35, 0.75) * (1 - 0.85 * built)
    trust = stretched(blur(trust.astype(np.float32), 2), photo.shape)[..., None]
    out = (fitted * trust + ratio * (1 - trust)).astype(np.float32)

    # Where the fit flattened the photo's own detail, give it back.
    def detail(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        fine = image - blur(image, 12 / metres)
        return fine, np.sqrt(blur((fine * fine).mean(-1), 25 / metres)) + 0.3

    (fine, strength), (full, full_strength) = detail(out), detail(ratio)
    lost = np.clip(1.05 - strength / full_strength, 0, 1)[..., None]
    return np.clip(out + lost * (full - fine), 0, 255)


def _steadied(
    matched: np.ndarray,
    photo: np.ndarray,
    seen: np.ndarray,
    ground: np.ndarray,
    loose: np.ndarray,
    box: Box,
) -> np.ndarray:
    """``matched`` held near what the photo's colours stand for over a wide
    neighbourhood, where ``loose`` is not 1."""

    def light(image: np.ndarray) -> np.ndarray:
        return np.log(to_linear(np.clip(image, 0, 255)) + 0.01)

    broad = _by_transform(photo, seen, ground, box, _BROAD_M, keep=0)
    apart = blur(light(matched) - light(broad), 12 / box.metres)
    limit = blur((_STEADY + 3 * loose**2).astype(np.float32), 15 / box.metres)
    limit = limit[..., None]
    held = np.exp(limit * np.tanh(apart / limit) - apart)
    return to_srgb((to_linear(np.clip(matched, 0, 255)) + 0.01) * held - 0.01)


def match(
    photo: np.ndarray,
    seen: np.ndarray,
    ground: np.ndarray,
    loose: np.ndarray,
    box: Box,
) -> np.ndarray:
    """``photo`` in the colours of ``ground``. ``loose``, 0..1, is how far the
    ground may be followed: least near built ground."""
    out = np.empty(photo.shape, np.float32)
    for block, window, inner in _blocks(photo.shape, _MARGIN):
        if not seen[window].any():
            out[block] = ground[block]
            continue
        colours = _matched(photo[window], seen[window], ground[window], box)
        if seen[block].any() and loose[block].min() < 1:
            colours = _steadied(
                colours,
                photo[window],
                seen[window],
                ground[window],
                loose[window],
                box,
            )
        out[block] = colours[inner]
    return out


def cut_cost(
    photo: np.ndarray, ground: np.ndarray, water: np.ndarray, metres: float
) -> np.ndarray:
    """What a cut costs at each node, and what it costs to leave the node out. Little
    on an edge that both pictures show, on smooth ground and where they agree; much on
    built ground."""
    shape = photo.shape[0] // _CUT_STEP, photo.shape[1] // _CUT_STEP

    def lab(image: np.ndarray) -> np.ndarray:
        return cv2.cvtColor(shrunk(image, shape) / 255, cv2.COLOR_RGB2LAB)

    def slope(image: np.ndarray) -> np.ndarray:
        light = blur(image, 1.2)[..., 0]
        across = cv2.Sobel(light, cv2.CV_32F, 1, 0)
        return np.hypot(across, cv2.Sobel(light, cv2.CV_32F, 0, 1)) / 8

    ours, theirs = lab(photo), lab(ground)
    apart = np.linalg.norm(blur(ours, 1) - blur(theirs, 1), axis=-1)
    light = grey(photo)
    fine = light - blur(light, 8 / metres)
    texture = np.sqrt(shrunk(blur(fine * fine, 12 / metres), shape))
    shared = np.sqrt(slope(ours) * slope(theirs))
    built = blur(ramp(ours[..., 0], 48, 60), 5)
    cost = (0.25 + apart / 6 + texture / 5) / (1 + 8 * shared) + 0.8 * built
    return np.stack([cost, np.where(shrunk(water, shape) > 0.5, 0, _CUT_HOLD)])


def _least_cut(
    cost: np.ndarray, hold: np.ndarray, must: np.ndarray, may: np.ndarray
) -> np.ndarray:
    """The nodes on the photo's side of the closed line of least cost around
    ``must`` and inside ``may``. ``hold`` is what each node pays to leave."""
    inside = must & may
    free = may & ~inside
    count = int(free.sum())
    photo, ground = count, count + 1
    node = np.full(cost.shape, ground, np.int64)
    node[inside] = photo
    node[free] = np.arange(count)
    starts, ends, sizes = [], [], []
    for down, right in ((0, 1), (1, 0), (1, 1), (1, -1)):
        here = np.s_[
            : cost.shape[0] - down, max(0, -right) : cost.shape[1] - max(0, right)
        ]
        there = np.s_[down:, max(0, right) : cost.shape[1] - max(0, -right)]
        a, b = node[here].ravel(), node[there].ravel()
        size = (cost[here] + cost[there]).ravel() / 2 / math.hypot(down, right)
        keep = a != b
        starts += [a[keep], b[keep]]
        ends += [b[keep], a[keep]]
        sizes += [size[keep]] * 2
    starts.append(np.full(count, photo))
    ends.append(np.arange(count))
    sizes.append(hold[free])
    graph = coo_matrix(
        (
            np.rint(np.concatenate(sizes) * _CUT_PARTS).astype(np.int64),
            (np.concatenate(starts), np.concatenate(ends)),
        ),
        (count + 2, count + 2),
    ).tocsr()
    graph.data = np.minimum(graph.data, np.iinfo(np.int32).max)
    graph = graph.astype(np.int32)
    graph.eliminate_zeros()
    left = graph - maximum_flow(graph, photo, ground).flow
    left.data = np.maximum(left.data, 0)
    left.eliminate_zeros()
    reached = np.zeros(count + 2, bool)
    reached[breadth_first_order(left, photo, return_predecessors=False)] = True
    return reached[node]


def seam(costs: np.ndarray, must: np.ndarray, may: np.ndarray, box: Box) -> np.ndarray:
    """How deep each pixel is inside the ground that the photo shows, by `cut_cost`: 0
    outside, 1 past the width that the photo softens over."""
    metres = box.metres
    cost, hold = costs
    shape = cost.shape
    allowed = shrunk(may, shape) > 0.99
    kept = _least_cut(cost, hold, shrunk(must, shape) > 0.5, allowed)
    kept = ndimage.binary_fill_holes(kept) & allowed
    # Softened, or the enlarged mask is a staircase.
    shown = (
        cv2.resize(
            blur(kept.astype(np.float32), 0.8),
            box.shape[::-1],
            interpolation=cv2.INTER_CUBIC,
        )
        > 0.5
    )
    small = cv2.resize(
        shown.astype(np.uint8), shape[::-1], interpolation=cv2.INTER_AREA
    )
    _, labels = cv2.distanceTransformWithLabels(
        small, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
    )
    nearest = np.asarray(labels, np.int32)
    at_cut = np.zeros(nearest.max() + 1, np.float32)
    at_cut[nearest[small == 0]] = cost[small == 0]
    shows = blur(ramp(at_cut[nearest], 0.15, 0.75), 40 / metres / _CUT_STEP)
    width = _SOFT_M + (_SOFTEST_M - _SOFT_M) * stretched(shows, box.shape)
    inside = cv2.distanceTransform(shown.astype(np.uint8), cv2.DIST_L2, 5)
    return np.clip(inside * metres / width, 0, 1).astype(np.float32)


def _softened(image: np.ndarray, depth: np.ndarray, metres: float) -> np.ndarray:
    """``image``, blurred to about what Sentinel-2 holds where ``depth`` is 0."""
    sigmas = (0, 1.5, 3, 5, 8)
    step = (1 - smooth(depth)) * (len(sigmas) - 1)
    out = np.zeros_like(image)
    for index, sigma in enumerate(sigmas):
        share = np.clip(1 - np.abs(step - index), 0, 1)[..., None]
        out += (blur(image, sigma / metres) if sigma else image) * share
    return out


def _blended(
    shown: np.ndarray, photo: np.ndarray, ground: np.ndarray, levels: int
) -> np.ndarray:
    """The two pictures joined over a pyramid: wide for colour, narrow for
    detail."""

    def pyramid(image: np.ndarray) -> list[np.ndarray]:
        out = [np.asarray(image, np.float32)]
        for _ in range(levels):
            out.append(cv2.pyrDown(out[-1]))
        return out

    ours, theirs, masks = pyramid(photo), pyramid(ground), pyramid(shown)

    def mixed(level: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
        share = masks[level][..., None]
        return a * share + b * (1 - share)

    out = mixed(levels, ours[-1], theirs[-1])
    for level in range(levels - 1, -1, -1):
        size = ours[level].shape[1::-1]
        fine = [
            image[level] - cv2.pyrUp(image[level + 1], dstsize=size)
            for image in (ours, theirs)
        ]
        out = cv2.pyrUp(out, dstsize=size) + mixed(level, *fine)
    return out


def join(
    photo: np.ndarray,
    ground: np.ndarray,
    shown: np.ndarray,
    depth: np.ndarray,
    box: Box,
) -> np.ndarray:
    """``photo`` where it is ``shown``, over ``ground``."""
    out = np.empty(photo.shape, np.float32)
    levels = round(math.log2(40 / box.metres))
    for block, window, inner in _blocks(photo.shape, _JOIN_MARGIN):
        if not shown[window].any():
            out[block] = ground[block]
            continue
        soft = _softened(photo[window], depth[window], box.metres)
        out[block] = _blended(shown[window], soft, ground[window], levels)[inner]
    return np.clip(out, 0, 255)
