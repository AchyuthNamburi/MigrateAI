"""Read and recreate a checked repository ZIP without filesystem extraction."""

import stat
import unicodedata
import zipfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from io import BytesIO

from migrate_ai.public_preview import (
    PREVIEW_ARCHIVE_BYTES,
    PREVIEW_EXPANDED_BYTES,
    PREVIEW_FILE_COUNT,
)
from migrate_ai.repository.github import MAX_ARCHIVE_BYTES, RepositoryError

MAX_FILES = 5000
MAX_EXPANDED = 64 * 1024 * 1024
MAX_FILE_BYTES = 16 * 1024 * 1024
WINDOWS_DEVICES = {"con", "prn", "aux", "nul"} | {
    f"{prefix}{number}" for prefix in ("com", "lpt") for number in "123456789¹²³"
}


@dataclass(frozen=True)
class Member:
    data: bytes
    executable: bool = False
    directory: bool = False


def _safe_segment(segment: str) -> bool:
    return bool(
        segment
        and segment not in {".", ".."}
        and segment.casefold() != ".git"
        and not segment.endswith((" ", "."))
        and not any(ord(char) < 32 or char in '\\:<>"|?*' for char in segment)
        and segment.split(".", 1)[0].casefold() not in WINDOWS_DEVICES
    )


def read_archive(raw: bytes) -> dict[str, Member]:
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise RepositoryError(
            "archive_too_large", "The repository exceeds the import size limit.", 413
        )
    try:
        with zipfile.ZipFile(BytesIO(raw)) as source:
            return _read_members(source, _bounded_members(source, MAX_FILES, MAX_EXPANDED))
    except (OSError, RuntimeError, zipfile.BadZipFile, zlib.error) as error:
        raise RepositoryError(
            "invalid_archive", "GitHub's archive could not be read safely.", 422
        ) from error


def validate_preview_archive(raw: bytes) -> None:
    """Apply the smaller hosted limits before allocating decompressed contents."""
    if len(raw) > PREVIEW_ARCHIVE_BYTES:
        raise RepositoryError(
            "archive_too_large", "This ZIP exceeds the public preview size limit.", 413
        )
    try:
        with zipfile.ZipFile(BytesIO(raw)) as source:
            _bounded_members(source, PREVIEW_FILE_COUNT, PREVIEW_EXPANDED_BYTES)
    except (OSError, RuntimeError, zipfile.BadZipFile) as error:
        raise RepositoryError(
            "invalid_archive", "GitHub's archive could not be read safely.", 422
        ) from error


def _bounded_members(
    source: zipfile.ZipFile, maximum_files: int, maximum_expanded: int
) -> list[zipfile.ZipInfo]:
    infos = source.infolist()
    if len(infos) > maximum_files or sum(info.file_size for info in infos) > maximum_expanded:
        raise RepositoryError(
            "archive_too_large",
            "This repository exceeds the file count or uncompressed size limit.",
            413,
        )
    return infos


def _read_members(source: zipfile.ZipFile, infos: list[zipfile.ZipInfo]) -> dict[str, Member]:
    members: dict[str, Member] = {}
    roots = set()
    paths: dict[tuple[str, ...], tuple[str, bool]] = {}
    explicit = set()
    for info in infos:
        filename = info.orig_filename
        directory = info.is_dir()
        parts = filename.removesuffix("/").split("/")
        mode = info.external_attr >> 16
        kind = stat.S_IFMT(mode)
        if (
            filename != info.filename
            or len(filename) > 512
            or not all(_safe_segment(part) for part in parts)
            or kind not in {0, stat.S_IFDIR if directory else stat.S_IFREG}
            or (directory and info.file_size)
            or info.flag_bits & 1
            or info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
        ):
            raise RepositoryError(
                "unsafe_archive",
                "The repository includes an unsafe path, link, or archive entry.",
                422,
            )
        if info.file_size > MAX_FILE_BYTES:
            raise RepositoryError(
                "archive_too_large", "A repository file exceeds the import size limit.", 413
            )
        roots.add(parts[0])
        if len(roots) != 1 or (len(parts) == 1 and not directory):
            raise RepositoryError(
                "invalid_archive", "The archive must have one repository root.", 422
            )
        relative = parts[1:]
        if not relative:
            continue
        key = tuple(unicodedata.normalize("NFC", part).casefold() for part in relative)
        path = "/".join(relative)
        if key in explicit:
            raise RepositoryError(
                "unsafe_archive", "The repository has duplicate or case-colliding paths.", 422
            )
        for index in range(1, len(key) + 1):
            prefix = key[:index]
            entry = ("/".join(relative[:index]), index < len(key) or directory)
            if paths.setdefault(prefix, entry) != entry:
                raise RepositoryError(
                    "unsafe_archive", "The repository has conflicting archive paths.", 422
                )
        explicit.add(key)
        members[path] = Member(
            b"" if directory else source.read(info), bool(mode & 0o111), directory
        )
    if not any(not member.directory for member in members.values()):
        raise RepositoryError("empty_repository", "The repository archive has no files.", 422)
    return members


def write_archive(root: str, members: Mapping[str, Member], changes: Mapping[str, bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for path, member in sorted(members.items()):
            name = f"{root}/{path}{'/' if member.directory else ''}"
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            mode = (
                stat.S_IFDIR | 0o755
                if member.directory
                else stat.S_IFREG | (0o755 if member.executable else 0o644)
            )
            entry.external_attr = mode << 16
            output.writestr(
                entry, changes.get(path, member.data), compress_type=zipfile.ZIP_DEFLATED
            )
    return buffer.getvalue()
