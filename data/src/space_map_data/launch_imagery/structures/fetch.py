"""One polite request for bytes."""

import time

import httpx

from space_map_data.download.downloader import DownloadError, transient_wait

_ATTEMPTS, _RETRY = 5, 5
# Seconds that a host can ask to wait: some ask for hours.
_LONGEST = 120


def fetched(
    client: httpx.Client,
    url: str,
    span: tuple[int, int] | None = None,
    wait: float = 60,
) -> bytes:
    """What is at ``url``, or the bytes of ``span`` of it, end excluded. The host has
    ``wait`` seconds to answer."""
    headers = {"Range": f"bytes={span[0]}-{span[1] - 1}"} if span else {}
    reason = ""
    pause = 0.0
    for _ in range(_ATTEMPTS):
        time.sleep(pause)
        pause = float(_RETRY)
        try:
            response = client.get(url, headers=headers, timeout=wait)
        except httpx.TransportError as error:
            reason = type(error).__name__
        else:
            rest = transient_wait(response, _RETRY)
            if rest is None:
                response.raise_for_status()
                if span and len(response.content) != span[1] - span[0]:
                    raise DownloadError(f"{url} did not send only {span}")
                return response.content
            reason, pause = f"HTTP {response.status_code}", min(rest, _LONGEST)
    raise DownloadError(f"{url} did not answer: {reason}")
