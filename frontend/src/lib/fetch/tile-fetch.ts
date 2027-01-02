/** The host answered that it will not serve the tile. */
export class TileRefused extends Error {
	constructor(readonly status: number) {
		super(`tile ${status}`);
	}
}

/** Statuses below 500 that pass: a slow request, and too many of them. */
const PASSING = [408, 429];

/** The tile at `url`. Throws `TileRefused` on a status that will not pass. */
export async function fetchTile(url: string, signal: AbortSignal): Promise<Response> {
	const response = await fetch(url, { signal });
	const { ok, status } = response;
	if (!ok && (status >= 500 || PASSING.includes(status))) throw new Error(`tile ${status}`);
	if (!ok) throw new TileRefused(status);
	return response;
}
