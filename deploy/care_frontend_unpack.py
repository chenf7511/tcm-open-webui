"""Stream a verified build, sharing identical immutable files without peak copies."""
from contextlib import ExitStack
import os
from pathlib import Path, PurePosixPath
import tarfile
from uuid import uuid4


def extract_frontend(archive, destination, previous):
    destination, previous = Path(destination), Path(previous).resolve()
    assert not destination.exists(), 'Frontend destination must be new'
    destination.mkdir(parents=True)
    root = destination.resolve()
    seen = set()
    linked = 0
    with tarfile.open(archive, 'r|gz') as stream:
        while True:
            member = stream.next()
            if member is None:
                break
            relative = PurePosixPath(member.name)
            if str(relative) == '.' and member.isdir():
                continue
            if relative.is_absolute() or '..' in relative.parts or '\\' in member.name:
                raise ValueError('Unsafe frontend archive path')
            if not member.isdir() and not member.isfile():
                raise ValueError('Frontend archive supports only regular files and directories')
            if str(relative) in seen:
                raise ValueError('Duplicate frontend archive path')
            seen.add(str(relative))
            target = root.joinpath(*relative.parts)
            if not target.resolve().is_relative_to(root):
                raise ValueError('Frontend archive escaped its destination')
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + '.unpack-' + uuid4().hex)
            try:
                old = previous.joinpath(*relative.parts)
                comparable = old.is_file() and not old.is_symlink() and old.resolve().is_relative_to(previous) and old.stat().st_size == member.size
                with ExitStack() as stack:
                    source = stack.enter_context(stream.extractfile(member))
                    old_stream = stack.enter_context(old.open('rb')) if comparable else None
                    output = None if comparable else stack.enter_context(temporary.open('xb'))
                    matched = 0
                    while chunk := source.read(1024 * 1024):
                        if output is None and old_stream.read(len(chunk)) == chunk:
                            matched += len(chunk)
                            continue
                        if output is None:
                            output = stack.enter_context(temporary.open('xb'))
                            # A different suffix still needs its identical prefix;
                            # copy only after the first difference is proven.
                            with old.open('rb') as prefix:
                                remaining = matched
                                while remaining:
                                    block = prefix.read(min(remaining, 1024 * 1024))
                                    if not block:
                                        raise ValueError('Previous frontend file changed during extraction')
                                    output.write(block)
                                    remaining -= len(block)
                        output.write(chunk)
                    identical = output is None
                if identical:
                    os.link(old, target)
                    linked += 1
                else:
                    temporary.chmod(0o644)
                    os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
            # Stream mode does not need to retain per-file metadata for the full build.
            stream.members.clear()
    return linked
