from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

OUTPUT_WIDTH = 1440
OUTPUT_HEIGHT = 1000
PLAYBACK_RATE = 0.5
TITLE_CARD_SECONDS = 5.0
INTRO_SECONDS = 5.0
OUTRO_SECONDS = 6.12
FPS = 25

CHAPTERS = (
    (
        "01 / PUBLIC DEMO",
        "One question. Different permitted answers.",
        "Three fictional profiles show how access changes the sources a person can use.",
        "accesslens-public-demo.webm",
    ),
    (
        "02 / POLICY ADMIN",
        "Publish a dated revision.",
        "An admin publishes policy versions and assigns access to each member.",
        "accesslens-admin-lifecycle.webm",
    ),
    (
        "03 / CURRENT ANSWER",
        "A member sees the current policy.",
        "The answer cites an authorized passage from its exact version.",
        "accesslens-current-policy-member.webm",
    ),
    (
        "04 / HISTORICAL ACCESS",
        "Old citations are checked again.",
        "An as-of date selects history; revocation makes the old citation unavailable.",
        "accesslens-member-before-after-revoke.webm",
    ),
)


def _run(command: list[str]) -> str:
    completed = subprocess.run(command, check=True, capture_output=True, text=True)
    return completed.stdout.strip()


def _probe_duration(path: Path) -> float:
    raw = _run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ]
    )
    return float(json.loads(raw)["format"]["duration"])


def _drawtext(path: Path, *, y: int, size: int, color: str) -> str:
    return (
        f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
        f"textfile={path}:fontcolor={color}:fontsize={size}:"
        f"x=112:y={y}:shadowcolor=#081512:shadowx=1:shadowy=1"
    )


def _encode_title_card(
    directory: Path,
    *,
    segment_path: Path,
    duration: float,
    eyebrow: str,
    title: str,
    body: str,
    index: int,
) -> None:
    text_dir = directory / f"card-{index}"
    text_dir.mkdir(parents=True, exist_ok=True)
    eyebrow_path = text_dir / "eyebrow.txt"
    title_path = text_dir / "title.txt"
    body_path = text_dir / "body.txt"
    eyebrow_path.write_text(eyebrow, encoding="utf-8")
    title_path.write_text(title, encoding="utf-8")
    body_path.write_text(body, encoding="utf-8")

    filters = ",".join(
        (
            "drawbox=x=112:y=248:w=84:h=6:color=#82ad95:t=fill",
            _drawtext(eyebrow_path, y=204, size=24, color="#a8c6b2"),
            _drawtext(title_path, y=300, size=54, color="#f1f1e8"),
            _drawtext(body_path, y=410, size=29, color="#c0cdc3"),
            "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:"
            "text=ACCESSLENS:fontcolor=#6f987f:fontsize=20:x=112:y=860",
        )
    )
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=#10211f:s={OUTPUT_WIDTH}x{OUTPUT_HEIGHT}:r={FPS}:d={duration}",
            "-vf",
            filters,
            "-t",
            f"{duration:.3f}",
            "-an",
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "27",
            "-pix_fmt",
            "yuv420p",
            str(segment_path),
        ]
    )


def _encode_browser_clip(source: Path, *, segment_path: Path) -> float:
    duration = _probe_duration(source)
    output_duration = duration / PLAYBACK_RATE
    filters = ",".join(
        (
            f"setpts={1.0 / PLAYBACK_RATE}*PTS",
            f"fps={FPS}",
            f"scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:force_original_aspect_ratio=decrease",
            f"pad={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=#f1f1e8",
            "format=yuv420p",
        )
    )
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-vf",
            filters,
            "-t",
            f"{output_duration:.3f}",
            "-an",
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "27",
            "-pix_fmt",
            "yuv420p",
            str(segment_path),
        ]
    )
    return output_duration


def build(recordings_dir: Path, output_path: Path, cover_path: Path) -> float:
    missing = [filename for *_, filename in CHAPTERS if not (recordings_dir / filename).is_file()]
    if missing:
        raise FileNotFoundError(f"required Playwright recordings are missing: {', '.join(missing)}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cover_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="accesslens-video-") as temporary:
        directory = Path(temporary)
        segments: list[Path] = []
        title_one = directory / "segment-00.mp4"
        _encode_title_card(
            directory,
            segment_path=title_one,
            duration=INTRO_SECONDS,
            eyebrow="ACCESSLENS / ENGINEERING WALKTHROUGH",
            title="Answers change with access.",
            body="Exact policy versions. Current permissions. Revocable citations.",
            index=0,
        )
        segments.append(title_one)

        video_seconds = 0.0
        segment_index = 1
        for chapter_index, (eyebrow, title, body, filename) in enumerate(CHAPTERS, start=1):
            card_path = directory / f"segment-{segment_index:02d}.mp4"
            _encode_title_card(
                directory,
                segment_path=card_path,
                duration=TITLE_CARD_SECONDS,
                eyebrow=eyebrow,
                title=title,
                body=body,
                index=chapter_index,
            )
            segments.append(card_path)
            segment_index += 1

            clip_path = directory / f"segment-{segment_index:02d}.mp4"
            video_seconds += _encode_browser_clip(
                recordings_dir / filename,
                segment_path=clip_path,
            )
            segments.append(clip_path)
            segment_index += 1

        outro_seconds = 90.0 - INTRO_SECONDS - len(CHAPTERS) * TITLE_CARD_SECONDS - video_seconds
        if outro_seconds <= 0:
            raise ValueError("source recordings are too long for a 90-second title and chapter sequence")
        outro_path = directory / f"segment-{segment_index:02d}.mp4"
        _encode_title_card(
            directory,
            segment_path=outro_path,
            duration=outro_seconds,
            eyebrow="VERIFIED FLOW / RUN 46309780568",
            title="A safe pause after a policy change.",
            body="PostgreSQL CI · test identity · synthetic policy text · not a live hosted service.",
            index=99,
        )
        segments.append(outro_path)

        manifest = directory / "segments.txt"
        manifest.write_text(
            "".join(f"file '{segment.as_posix()}'\n" for segment in segments),
            encoding="utf-8",
        )
        _run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(manifest),
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "medium",
                "-crf",
                "34",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
        )

    duration = _probe_duration(output_path)
    if abs(duration - 90.0) > 0.15:
        raise RuntimeError(f"walkthrough duration is {duration:.3f}s, expected 90 seconds")
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-ss",
            "1",
            "-i",
            str(output_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(cover_path),
        ]
    )
    return duration


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a permanent 90-second video from verified Playwright recordings."
    )
    parser.add_argument(
        "--recordings-dir",
        type=Path,
        default=Path("artifacts/recordings"),
        help="directory containing the four CI Playwright WebM files",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("docs/media/accesslens-walkthrough.mp4"),
    )
    parser.add_argument(
        "--cover",
        type=Path,
        default=Path("docs/media/accesslens-walkthrough-cover.png"),
    )
    args = parser.parse_args()
    duration = build(args.recordings_dir, args.output, args.cover)
    print(f"Wrote {args.output} ({duration:.2f}s) and {args.cover}")


if __name__ == "__main__":
    main()
