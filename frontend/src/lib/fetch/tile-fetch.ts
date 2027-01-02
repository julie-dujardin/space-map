/** The host answered that it has no such tile, or cannot serve it. */
export class TileRefused extends Error {
	constructor(readonly status: number) {
		super(`tile ${status}`);
	}
}

/** The body of the tile at `url`. Throws `TileRefused` on an error status. */
export async function fetchTile(url: string, signal: AbortSignal): Promise<Response> {
	const response = await fetch(url, { signal });
	if (!response.ok) throw new TileRefused(response.status);
	return response;
}
