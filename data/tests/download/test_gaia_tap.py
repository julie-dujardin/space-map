"""The optional login to the Gaia archive and its queries as jobs."""

import re
from collections.abc import Callable, Sequence

import httpx
import pyarrow as pa
import pytest

from space_map_data.download.downloader import DownloadError
from space_map_data.download.providers.exoplanets import tap
from space_map_data.download.providers.stars import gaia_tap


class Jobs:
    """A TAP service that runs each query sent to an `/async` endpoint as a job.

    `answer` answers a query when it is sent; the job then reports `waiting`,
    one phase per poll, and ends COMPLETED, or ERROR for an error VOTable.
    Other requests go to `answer` as they come.
    """

    def __init__(
        self,
        answer: Callable[[httpx.Request], httpx.Response],
        waiting: Sequence[str] = (),
    ) -> None:
        self.answer = answer
        self.waiting = waiting
        self.answers: dict[str, httpx.Response] = {}
        self.polls: dict[str, int] = {}
        self.deleted: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "POST" and url.endswith("/async"):
            assert b"RUN" in request.content
            job = f"{url}/{len(self.answers)}"
            self.answers[job] = self.answer(request)
            self.polls[job] = 0
            return httpx.Response(303, headers={"location": job})
        if request.method == "DELETE":
            self.deleted.append(url)
            return httpx.Response(303, headers={"location": url.rsplit("/", 1)[0]})
        job, _, part = url.rpartition("/")
        if part == "phase":
            polls = self.polls[job]
            self.polls[job] += 1
            if polls < len(self.waiting):
                return httpx.Response(200, text=self.waiting[polls])
            failed = 'value="ERROR"' in self.answers[job].text
            return httpx.Response(200, text="ERROR" if failed else "COMPLETED")
        if url.endswith("/results/result"):
            return self.answers[url.removesuffix("/results/result")]
        if part == "error":
            return self.answers[job]
        return self.answer(request)

    @property
    def jobs(self) -> list[str]:
        return list(self.answers)


def client(status: int, sent: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(status, headers={"set-cookie": "JSESSIONID=abc"})

    return httpx.Client(transport=httpx.MockTransport(handler))


class TestLogin:
    def test_logs_in_with_an_account(self, monkeypatch):
        monkeypatch.setenv("GAIA_USER", "someone")
        monkeypatch.setenv("GAIA_PASSWORD", "secret")
        sent: list[httpx.Request] = []
        found = client(200, sent)
        assert gaia_tap.login(found)
        assert str(sent[0].url) == gaia_tap.LOGIN_URL
        assert sent[0].content == b"username=someone&password=secret"
        assert found.cookies["JSESSIONID"] == "abc"

    def test_stays_anonymous_without_one(self, monkeypatch):
        monkeypatch.delenv("GAIA_USER", raising=False)
        monkeypatch.delenv("GAIA_PASSWORD", raising=False)
        sent: list[httpx.Request] = []
        assert not gaia_tap.login(client(200, sent))
        assert sent == []

    def test_a_refused_login_fails(self, monkeypatch):
        monkeypatch.setenv("GAIA_USER", "someone")
        monkeypatch.setenv("GAIA_PASSWORD", "wrong")
        with pytest.raises(DownloadError, match="401"):
            gaia_tap.login(client(401, []))


class TestCutAnswers:
    @pytest.mark.parametrize(
        ("rows", "cut"),
        [
            (0, False),
            (1, False),
            (8192, False),
            (8193, True),
            (16385, True),
            (20_000, False),
            (49_999, False),
            (50_000, True),
        ],
    )
    def test_can_be_cut(self, rows, cut):
        assert gaia_tap.can_be_cut(rows) is cut


_OUT_OF_MEMORY = (
    '<VOTABLE><RESOURCE><INFO name="QUERY_STATUS" value="ERROR">Cannot execute'
    " query. Because: ERROR: Out of memory (seg3 slice1)</INFO></RESOURCE></VOTABLE>"
)


def _ids(request: httpx.Request) -> list[int]:
    return [int(i) for i in re.findall(rb"<TD>(\d+)</TD>", request.content)]


def _echo(request: httpx.Request) -> httpx.Response:
    """Answer one row per uploaded id."""
    return httpx.Response(
        200, text="source_id\n" + "".join(f"{i}\n" for i in _ids(request))
    )


class TestAskIds:
    @pytest.fixture(autouse=True)
    def no_poll_pause(self, monkeypatch):
        monkeypatch.setattr(tap, "POLL_FIRST_SECONDS", 0)

    def test_each_piece_is_a_job_that_is_deleted(self, monkeypatch):
        monkeypatch.setattr(gaia_tap, "PIECE", 2)
        service = Jobs(_echo, waiting=("QUEUED", "EXECUTING"))
        with httpx.Client(transport=httpx.MockTransport(service)) as found:
            rows = gaia_tap.ask_ids(found, "q", [1, 2, 3], {"source_id": pa.int64()})
        assert rows["source_id"].to_pylist() == [1, 2, 3]
        assert service.jobs == [f"{gaia_tap.ASYNC_URL}/0", f"{gaia_tap.ASYNC_URL}/1"]
        assert service.deleted == service.jobs

    def test_pieces_shrink_when_the_service_runs_out_of_memory(self, monkeypatch):
        monkeypatch.setattr(gaia_tap, "PIECE", 4)
        asked: list[list[int]] = []

        def answer(request: httpx.Request) -> httpx.Response:
            asked.append(_ids(request))
            if len(asked[-1]) > 2:
                return httpx.Response(200, text=_OUT_OF_MEMORY)
            return _echo(request)

        service = Jobs(answer)
        with httpx.Client(transport=httpx.MockTransport(service)) as found:
            ids = list(range(1, 8))
            rows = gaia_tap.ask_ids(found, "q", ids, {"source_id": pa.int64()})
        assert sorted(rows["source_id"].to_pylist()) == list(range(1, 8))
        # The piece after the failed one is asked at the smaller size at once.
        assert asked == [[1, 2, 3, 4], [1, 2], [3, 4], [5, 6], [7]]
        assert service.deleted == service.jobs

    def test_a_single_id_the_service_runs_out_of_memory_on_raises(self):
        service = Jobs(lambda _: httpx.Response(200, text=_OUT_OF_MEMORY))
        with (
            httpx.Client(transport=httpx.MockTransport(service)) as found,
            pytest.raises(tap.TooLarge, match="Out of memory"),
        ):
            gaia_tap.ask_ids(found, "q", [1], {"source_id": pa.int64()})

    def test_each_job_logs_in_first(self, monkeypatch):
        monkeypatch.setenv("GAIA_USER", "someone")
        monkeypatch.setenv("GAIA_PASSWORD", "secret")
        monkeypatch.setattr(gaia_tap, "PIECE", 2)
        sent: list[str] = []

        def answer(request: httpx.Request) -> httpx.Response:
            sent.append(str(request.url))
            return (
                httpx.Response(200)
                if request.url == gaia_tap.LOGIN_URL
                else _echo(request)
            )

        with httpx.Client(transport=httpx.MockTransport(Jobs(answer))) as found:
            gaia_tap.ask_ids(found, "q", [1, 2, 3], {"source_id": pa.int64()})
        login, ask = gaia_tap.LOGIN_URL, gaia_tap.ASYNC_URL
        assert sent == [login, ask, login, ask]
