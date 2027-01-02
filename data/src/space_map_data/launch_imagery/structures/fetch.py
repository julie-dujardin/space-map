"""Polite requests for bytes: files, parts of them, and files in a zip archive."""

import gc
import io
import os
import struct
import time
import zipfile
import zlib
from collections.abc import Buffer, Generator, Iterator
from contextlib import contextmanager
from datetime import date
from itertools import pairwise
from typing import BinaryIO, cast

import httpx

from space_map_data.download.downloader import DownloadError, transient_wait

_ATTEMPTS, _RETRY = 5, 5
# Seconds that a host can ask to wait: some ask for hours.
_LONGEST = 120
# How an archive starts.
ZIP = b"PK"
# What is before the place of a file in an archive.
_INSIDE = ".zip!"
# Bytes that the list of an archive is read by.
_LIST = 1 << 18
# The hosts whose files need a login, with the variables that have its two parts.
_LOGINS = {
    "dl1.lantmateriet.se": ("LANTMATERIET_IDENTITY", "LANTMATERIET_PASSWORD"),
}
# Those with a key in the query, with its parameter and its variable.
_KEYS = {"api.datafordeler.dk": ("apikey", "DATAFORDELER_API_KEY")}
# The header before the data of a file, without its name and what follows that.
_HEADER = struct.Struct("<8xH16xHH")


class _KeyedURL(httpx.URL):
    """One whose key is only in what goes to the host: httpx has the URL of a request in
    its log and its errors."""

    def __init__(self, url: httpx.URL, key: bytes) -> None:
        super().__init__(url)
        self._key = key

    @property
    def raw_path(self) -> bytes:
        path = super().raw_path
        return path + (b"&" if b"?" in path else b"?") + self._key


class _Key(httpx.Auth):
    def __init__(self, parameter: str, value: str) -> None:
        self.value = value.encode()
        self._sent = str(httpx.QueryParams({parameter: value})).encode()

    def auth_flow(
        self, request: httpx.Request
    ) -> Generator[httpx.Request, httpx.Response]:
        request.url = _KeyedURL(request.url, self._sent)
        yield request


def needs_login(url: str) -> bool:
    return httpx.URL(url).host in _LOGINS | _KEYS


def _login(url: str) -> httpx.Auth | None:
    """What a request for ``url`` is sent with. httpx drops it where another host, or one
    without encryption, takes over."""
    if not needs_login(url):
        return None
    if not url.startswith("https:"):
        raise DownloadError(f"{url} would send a login without encryption")
    host = httpx.URL(url).host
    parameter, *names = _KEYS.get(host, ("", *_LOGINS.get(host, ())))
    if not all(parts := [os.environ.get(name, "") for name in names]):
        raise DownloadError(f"{'/'.join(names)} not set")
    return _Key(parameter, *parts) if parameter else httpx.BasicAuth(*parts)


def fetched(
    client: httpx.Client,
    url: str,
    span: tuple[int, int] | None = None,
    wait: float = 60,
) -> bytes:
    """What is at ``url``, which can be one of `members`, or the bytes of ``span`` of
    it, end excluded. The host has ``wait`` seconds to answer."""
    if _INSIDE in url:
        return _member(client, url)
    content = _answer(client, url, span, wait).content
    # Datafordeleren has the key in the links of some answers.
    login = _login(url)
    return content.replace(login.value, b"") if isinstance(login, _Key) else content


def _answer(
    client: httpx.Client,
    url: str,
    span: tuple[int, int] | None,
    wait: float,
) -> httpx.Response:
    """That of `fetched`, after as many attempts as it takes."""
    headers = {"Range": f"bytes={span[0]}-{span[1] - 1}"} if span else {}
    login = _login(url)
    key = login.value if isinstance(login, _Key) else b""
    reason = ""
    pause = 0.0
    for _ in range(_ATTEMPTS):
        time.sleep(pause)
        pause = float(_RETRY)
        try:
            response = client.get(
                url,
                headers=headers,
                timeout=wait,
                auth=login,
                follow_redirects=client.follow_redirects and not key,
            )
        except httpx.TransportError as error:
            reason = type(error).__name__
        else:
            rest = transient_wait(response, _RETRY)
            if rest is None:
                # The other place can have the key in its link.
                if key and response.is_redirect:
                    raise DownloadError(f"{url} is at another place")
                response.raise_for_status()
                if span and len(response.content) != span[1] - span[0]:
                    raise DownloadError(f"{url} did not send only {span}")
                return response
            reason, pause = f"HTTP {response.status_code}", min(rest, _LONGEST)
    raise DownloadError(f"{url} did not answer: {reason}")


@contextmanager
def unzipped(content: bytes, *endings: str) -> Generator[BinaryIO]:
    """A file, or the one with some ``endings`` in a zip archive."""
    if not content.startswith(ZIP):
        yield io.BytesIO(content)
        return
    with zipfile.ZipFile(io.BytesIO(content)) as files:
        # Some have files about it too.
        (name,) = (name for name in files.namelist() if name.endswith(endings))
        with files.open(name) as file:
            yield cast(BinaryIO, file)


def members(client: httpx.Client, archive: str) -> Iterator[str]:
    """The links of the files in a zip archive, of which only the list is read: that of
    a whole city has gigabytes."""
    with zipfile.ZipFile(remote(client, _today(archive), _LIST)) as file:
        there = sorted(file.infolist(), key=lambda info: info.header_offset)
        edges = [*(info.header_offset for info in there), file.start_dir]
    for info, (start, end) in zip(there, pairwise(edges), strict=True):
        yield f"{archive}!{start}-{end}/{info.filename}"


def _member(client: httpx.Client, link: str) -> bytes:
    archive, _, place = link.partition("!")
    start, end = map(int, place.partition("/")[0].split("-"))
    content = fetched(client, _today(archive), (start, end))
    method, *lengths = _HEADER.unpack_from(content)
    data = content[_HEADER.size + sum(lengths) :]
    if method == zipfile.ZIP_STORED:
        return data
    return zlib.decompressobj(-zlib.MAX_WBITS).decompress(data)


def _today(archive: str) -> str:
    """The link of an archive: those of Hesse have the ``{day}``, and soon expire."""
    return archive.replace("{day}", f"{date.today():%Y%m%d}")


def remote(client: httpx.Client, url: str, part: int) -> io.BufferedReader:
    """A file of a host, which can be larger than the memory: it comes by the ``part``,
    in bytes, and only where it is read."""
    return io.BufferedReader(_Remote(client, url, part), part)


class _Remote(io.RawIOBase):
    def __init__(self, client: httpx.Client, url: str, part: int) -> None:
        self._client, self._url, self._part = client, url, part
        # Hesse refuses HEAD.
        response = _answer(client, url, (0, 1), 60)
        size = response.headers["Content-Range"].rpartition("/")[2]
        self._size, self._at = int(size), 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._at = offset + (0, self._at, self._size)[whence]
        return self._at

    def readinto(self, buffer: Buffer, /) -> int:
        view = memoryview(buffer)
        end = min(self._at + min(len(view), self._part), self._size)
        if end <= self._at:
            return 0
        content = fetched(self._client, self._url, (self._at, end))
        view[: len(content)] = content
        self._at = end
        # An answer of httpx is in a cycle: a file would stay in memory as it is read.
        gc.collect(0)
        return len(content)
