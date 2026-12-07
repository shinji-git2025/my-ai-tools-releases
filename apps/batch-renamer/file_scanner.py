import os
import stat
from pathlib import Path

from engine import key, natural, reject_links


def is_link(path, metadata=None):
    st = metadata if metadata is not None else path.lstat()
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)


def scan(root, *, recursive=False, depth=None, excluded=(), hidden_files=False,
         hidden_folders=False, extensions='', deduplicate=True, cancelled=lambda: False, progress=None):
    root = Path(root).absolute()
    reject_links(root)
    suffixes = {part.strip().casefold().lstrip('.') for part in extensions.replace(';', ',').split(',') if part.strip()}
    excluded = {str(part).replace('\\', '/').strip('/').casefold() for part in excluded}
    folders = [(root, 0)]
    files, errors, seen = [], [], set()
    while folders and not cancelled():
        folder, level = folders.pop()
        try:
            reject_links(folder)
            with os.scandir(folder) as entries:
                ordered = sorted(entries, key=lambda entry: natural(entry.name))
        except (OSError, ValueError) as exc:
            errors.append(f'{folder}: {exc}')
            continue
        children = []
        for entry in ordered:
            if cancelled():
                break
            path = Path(entry.path)
            try:
                st = entry.stat(follow_symlinks=False)
                if is_link(path, st):
                    continue
                hidden = entry.name.startswith('.') or bool(getattr(st, 'st_file_attributes', 0) & 2)
                if stat.S_ISDIR(st.st_mode):
                    relative = path.relative_to(root).as_posix().casefold()
                    if (recursive and (depth is None or level < depth)
                            and (hidden_folders or not hidden)
                            and relative not in excluded and entry.name.casefold() not in excluded):
                        children.append((path, level + 1))
                elif (stat.S_ISREG(st.st_mode) and (hidden_files or not hidden)
                      and (not suffixes or path.suffix.casefold().lstrip('.') in suffixes)):
                    file_id = (st.st_dev, st.st_ino) if st.st_ino else key(path)
                    if not deduplicate or file_id not in seen:
                        seen.add(file_id)
                        files.append(path)
                        if progress and len(files) % 25 == 0:
                            progress(len(files), 0)
            except OSError as exc:
                errors.append(f'{path}: {exc}')
        folders.extend(reversed(children))
    return files, errors
