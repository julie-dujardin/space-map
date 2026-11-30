/**
 * Fetch one probes-payload position file. Probe IDs (`probe-<value>`) ride
 * inside the binary's per-probe header — no sidecar fetch.
 *
 * Zone-level `float64_coeffs` flag is required to size the coefficient reads;
 * the URL also omits the zoom segment per the probes-zone URL convention.
 *
 * Sparse-zone gaps (chunks with no file on the export) are filtered upstream
 * by the `ProbeStore` via the manifest's `present` ranges — every URL we
 * issue here is expected to resolve, so any 404/403 indicates a stale
 * manifest and is surfaced as a thrown error.
 */

import { parsePosition } from '#lib/fetch/position/parse.ts';
import { chunkedUrl } from '#lib/fetch/position/format.ts';
import { fetchWithTimeout } from '#lib/fetch/fetch-timeout.ts';
import { StatusError } from '#lib/fetch/retry-backoff.ts';
import type { ProbeChunk } from '#lib/fetch/position/probes/parse.ts';

export interface FetchedProbes extends ProbeChunk {
	/** Row index in `probes` → full probe id (mirrors `probes[i].id`). */
	ids: string[];
}

/** `priority` is high for the chunk the first frame waits on, low for a
 *  neighbor warmed behind it. */
export async function fetchProbes(
	zone: string,
	chunk: number,
	float64Coeffs: boolean,
	priority: RequestPriority
): Promise<FetchedProbes> {
	const url = chunkedUrl(zone, null, chunk);
	const res = await fetchWithTimeout(url, { priority });
	if (!res.ok) throw new StatusError(res.status, `Failed to fetch ${url}: ${res.status}`);
	const ds = new DecompressionStream('gzip');
	const buffer = await new Response(res.body!.pipeThrough(ds)).arrayBuffer();
	const parsed = parsePosition(buffer, { probesFloat64: float64Coeffs });
	if (parsed.kind !== 'probes') {
		throw new Error(`Expected probes payload at ${zone}/${chunk}, got ${parsed.kind}`);
	}
	return { ...parsed.chunk, ids: parsed.chunk.probes.map((p) => p.id) };
}
