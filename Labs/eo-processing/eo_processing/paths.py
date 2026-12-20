"""Portable file references used by manifests, catalogues and reports."""
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote


PATH_VERSION = 2
EXTERNAL = "external:"
UNMAPPED = "legacy:"


def absolute_path(value):
    """Recognize absolute paths from either operating system."""
    windows = PureWindowsPath(value)
    if windows.drive and windows.is_absolute():
        return windows
    posix = PurePosixPath(value)
    return posix if posix.is_absolute() else None


def local_absolute(value, keep_name=False):
    if absolute_path(value) is None or not Path(value).is_absolute():
        raise FileNotFoundError(f"Path is unavailable on this platform: {value}")
    path = Path(value)
    return path.parent.resolve() / path.name if keep_name else path.resolve()


def path_ref(root, path, keep_name=False):
    path = Path(path)
    path = path.parent.resolve() / path.name if keep_name else path.resolve()
    if path.is_relative_to(root):
        return path.relative_to(root).as_posix()
    return EXTERNAL + path.as_posix()


def managed_path(root, reference, keep_name=False):
    name = PurePosixPath(reference)
    if not reference or name.is_absolute() or ".." in name.parts or "\\" in reference or ":" in reference:
        raise ValueError(f"Expected a project relative path: {reference}")
    path = root.joinpath(*name.parts)
    path = path.parent.resolve() / path.name if keep_name else path.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Managed path leaves the project directory: {reference}")
    return path


def resolve_ref(root, reference, keep_name=False):
    if reference.startswith(EXTERNAL):
        return local_absolute(reference[len(EXTERNAL):], keep_name)
    if reference.startswith(UNMAPPED):
        raise FileNotFoundError(f"Supply a local copy or configuration for {reference[len(UNMAPPED):]}")
    return managed_path(root, reference, keep_name)


def mapped_path(value, old_root, new_root, keep_name=False):
    origin = absolute_path(old_root)
    previous = absolute_path(value)
    if type(previous) is type(origin) and previous is not None and previous.is_relative_to(origin):
        return managed_path(new_root, previous.relative_to(origin).as_posix(), keep_name)
    raise FileNotFoundError(f"Path is outside the recorded legacy root {old_root}: {value}")


def root_ref(directory, root):
    depth = len(directory.relative_to(root).parts)
    return "/".join([".."] * depth) or "."


def resolve_root(directory, reference):
    if reference == ".":
        return directory
    parts = reference.split("/")
    if any(part != ".." for part in parts) or len(parts) >= len(directory.parts):
        raise ValueError("Project root must be an ancestor of the containing directory")
    return directory.parents[len(parts) - 1]


def manifest_root(manifest_path, workspace, catalogue_root, requested=None):
    directory = Path(manifest_path).resolve().parent
    if requested is not None:
        root = Path(requested).resolve()
        if not directory.is_relative_to(root) or not workspace.is_relative_to(root):
            raise ValueError("The manifest and workspace must be inside --project-root")
        return root
    if directory.is_relative_to(catalogue_root) and workspace.is_relative_to(catalogue_root):
        return catalogue_root
    if directory.is_relative_to(workspace):
        return workspace
    try:
        return Path(os.path.commonpath((directory, workspace)))
    except ValueError:  # A manifest and workspace on different Windows drives.
        return directory


def runtime_paths(path, root, database, workspace):
    return {"path_version": PATH_VERSION, "project_root": root_ref(path.parent, root),
            "database": path_ref(root, database), "workspace": path_ref(root, workspace)}


def load_runtime(path, runtime):
    """Resolve paths from the supplied manifest, independent of the working directory."""
    path = Path(path).resolve()
    if "path_version" not in runtime:
        workspace = absolute_path(runtime["workspace"])
        if (workspace is None or not Path(runtime["workspace"]).is_absolute()
                or not path.is_relative_to(Path(runtime["workspace"]).resolve())):
            raise ValueError("Legacy manifest is outside its recorded workspace. Use adopt on the destination copy.")
        database = local_absolute(runtime["database"])
        adjacent_copy = path.parent / database.name
        if adjacent_copy.is_file() and adjacent_copy != database:
            raise ValueError("Adjacent catalogue differs from the legacy manifest's catalogue. Use adopt on the destination copy.")
        return runtime
    if type(runtime["path_version"]) is not int or runtime["path_version"] != PATH_VERSION:
        raise ValueError("Unsupported manifest path version")
    root = resolve_root(path.parent, runtime["project_root"])
    return {**runtime, "project_root": str(root), "database": str(resolve_ref(root, runtime["database"])),
            "workspace": str(resolve_ref(root, runtime["workspace"]))}


def relative_path(path, directory):
    """Path relative to a directory, with an absolute fallback across drives."""
    try:
        return Path(os.path.relpath(path, directory)).as_posix()
    except ValueError:
        return Path(path).as_posix()


def report_path(path, directory):
    reference = relative_path(path, directory)
    return Path(reference).as_uri() if Path(reference).is_absolute() else reference


def report_href(path, directory):
    reference = report_path(path, directory)
    return reference if reference.startswith("file://") else quote(reference)
