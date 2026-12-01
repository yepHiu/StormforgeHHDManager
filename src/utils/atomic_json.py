"""Atomic JSON file writes (temp file + os.replace)."""
import json
import os
import tempfile


def atomic_write_json(path, data, *, indent=2, ensure_ascii=False):
    """Write JSON to *path* atomically. Never leaves a truncated target file.

    The existing file is left untouched if serialization or the temp write fails.
    """
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=indent, ensure_ascii=ensure_ascii)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
