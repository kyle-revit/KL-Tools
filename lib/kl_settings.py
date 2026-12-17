# -*- coding: utf-8 -*-
"""Where KL Tools keeps its editable settings files.

Settings live in the user's own folder, %APPDATA%\\pyRevit\\KL Tools, NOT inside
the extension folder, so replacing or updating the extension never overwrites
them. The copy shipped inside a button folder is only a starting point: it is
copied to the user folder the first time a tool needs the file.
"""
import os
import shutil

FOLDER_NAME = os.path.join("pyRevit", "KL Tools")


def settings_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, FOLDER_NAME)
    if not os.path.isdir(path):
        try:
            os.makedirs(path)
        except OSError:
            if not os.path.isdir(path):
                raise
    return path


def user_file(name, seed=None):
    """Full path of settings file `name` in the user folder. If it doesn't exist
    yet and `seed` (the copy shipped with the extension) does, copy it first."""
    path = os.path.join(settings_dir(), name)
    if not os.path.exists(path) and seed and os.path.exists(seed):
        shutil.copy2(seed, path)
    return path


def reset_to_default(name, seed):
    """Replace the user's copy of `name` with the default shipped with the
    extension (`seed`). The previous copy is kept as `name`.bak.
    Returns the path of the backup, or None if there was nothing to back up."""
    if not seed or not os.path.exists(seed):
        raise IOError("Default settings file not found: {}".format(seed))
    path = os.path.join(settings_dir(), name)
    backup = None
    if os.path.exists(path):
        backup = path + ".bak"
        shutil.copy2(path, backup)
    shutil.copy2(seed, path)
    return backup
