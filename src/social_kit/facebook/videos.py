"""Videos on a Page: reels and video stories go through rupload, long-form video in chunks on `/videos`;
then skit waits for Meta to process them. A URL is handed to Meta to fetch itself.
"""

from pathlib import Path

from ..core import notices
from ..core.errors import SkitError
from ..core.media import Media
from ..meta import containers
from . import graph

FAILED = ("error", "upload_failed", "expired")


def reel(page: str, item: Media, *, check: str, **finish: object) -> str:
    """The reel's video id. It is published by the finish call; skit then waits until Meta processed it."""
    video = _rupload(page, "video_reels", item)
    graph.post(f"/{page}/video_reels", upload_phase="finish", video_id=video, **_given(finish))
    _wait(video, check=check, outcome="the reel may still go out")
    return video


def story(page: str, item: Media, *, check: str, **finish: object) -> tuple[str, str]:
    """The video story's post id and video id. Meta processes the video before the finish call publishes it."""
    video = _rupload(page, "video_stories", item)
    _wait(video, check=check, outcome="posted nothing")
    answer = graph.post(f"/{page}/video_stories", upload_phase="finish", video_id=video, **_given(finish))
    return str(answer.get("post_id") or video), video


def long_form(page: str, item: Media, *, thumb: Media | None, check: str, **params: object) -> str:
    """The video's id, sent in the chunks Meta asks for; `thumb` is a local image."""
    params = _given(params)
    files = {"thumb": (thumb.path.name, thumb.path, thumb.content_type)} if thumb and thumb.path else {}
    if item.url:
        video = _send(f"/{page}/videos", files, file_url=item.url, **params)["id"]
    else:
        assert item.path is not None
        session, video = _chunks(page, item.path)
        _send(f"/{page}/videos", files, upload_phase="finish", upload_session_id=session, **params)
    _wait(video, check=check, outcome="the video may still go out")
    return video


def _chunks(page: str, path: Path) -> tuple[str, str]:
    size = path.stat().st_size
    message = f"uploading the video ({size / 1_000_000:.1f} MB)"
    notices.progress("video_uploading", message, percent=0, bytes=size)
    start = graph.post(f"/{page}/videos", upload_phase="start", file_size=size)
    session, video = str(start["upload_session_id"]), str(start["video_id"])
    offset, end = int(start["start_offset"]), int(start["end_offset"])
    with path.open("rb") as file:
        while offset < end:
            file.seek(offset)
            chunk = (path.name, file.read(end - offset), "application/octet-stream")
            answer = graph.upload(
                f"/{page}/videos",
                {"video_file_chunk": chunk},
                upload_phase="transfer",
                upload_session_id=session,
                start_offset=offset,
            )
            following = int(answer["start_offset"]), int(answer["end_offset"])
            if following[0] <= offset and following[0] < following[1]:
                raise SkitError(f"Meta stopped taking the video at byte {offset}. Nothing was published; rerun it.")
            offset, end = following
            notices.progress("video_uploading", message, percent=min(100, offset * 100 // max(size, 1)), bytes=size)
    return session, video


def _rupload(page: str, edge: str, item: Media) -> str:
    video = str(graph.post(f"/{page}/{edge}", upload_phase="start")["video_id"])
    if item.path:
        size = item.path.stat().st_size
        notices.progress("video_uploading", f"uploading the video ({size / 1_000_000:.1f} MB)", bytes=size)
    graph.rupload(video, file=item.path, url=item.url)
    return video


def _wait(video: str, *, check: str, outcome: str) -> None:
    notices.progress("video_processing", "waiting for Meta to process the video", video=video)

    def finished() -> bool:
        status = graph.get(f"/{video}", fields="status").get("status") or {}
        phases = [status.get(name) or {} for name in ("uploading_phase", "processing_phase", "publishing_phase")]
        if status.get("video_status") in FAILED or any(phase.get("status") == "error" for phase in phases):
            errors = [(phase.get("error") or {}).get("message") for phase in phases]
            raise containers.rejected("video", next(filter(None, errors), status.get("video_status")), video)
        return status.get("video_status") == "ready" and phases[2].get("status") != "in_progress"

    containers.poll(finished, kind="video", container=video, check=check, outcome=outcome)


def _send(path: str, files: dict, **data: object) -> dict:
    return graph.upload(path, files, **data) if files else graph.post(path, **data)


def _given(params: dict[str, object]) -> dict[str, object]:
    return {key: value for key, value in params.items() if value is not None}
