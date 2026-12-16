"""Resolve the controller version retained by a historical microscope work order."""


def recorded_source(folder, path, name=None):
    snapshot = folder / "controllers" / (name or path.name)
    return snapshot if snapshot.is_file() else path
