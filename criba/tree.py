"""Index of the reference tree, derived from a repository tarball (CONTRACT §5.3).

`{"ref_sha", "committed_at", "files", "go_imports", "ex_defs", "ex_refs"}`:

- `files`: every regular file or symlink, sorted, relative to the
  repository root (the tarball's top-level folder is dropped).
- `go_imports`: for each directory holding `.go` files, the module
  directories its `import` declarations name (prefix `go_module`, `.` for
  the root), sorted; a directory importing itself is left out.
- `ex_defs`: for each `lib/**/*.ex`, the names written after `defmodule`.
  Nested modules are recorded as written, not prefixed with the parent.
- `ex_refs`: for each `test/**/*_test.exs`, the dotted module names it
  mentions (`[A-Z][A-Za-z0-9_]*(\\.[A-Z][A-Za-z0-9_]*)+`).
"""

import io
import posixpath
import re
import tarfile

# Go import declarations sit between the package clause and the first
# top-level declaration.
_GO_FIRST_DECL = re.compile(r"^(?:func|type|var|const)\b", re.MULTILINE)
_GO_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_GO_LINE_COMMENT = re.compile(r"//[^\n]*")
_GO_IMPORT_GROUP = re.compile(r"\bimport\s*\(([^)]*)\)")
_GO_IMPORT_SINGLE = re.compile(r"\bimport\s+(?:[A-Za-z_.][A-Za-z0-9_]*\s+)?\"([^\"]+)\"")
_GO_PATH = re.compile(r"\"([^\"]+)\"")

_EX_DEFMODULE = re.compile(r"^\s*defmodule\s+([A-Z][A-Za-z0-9_]*(?:\.[A-Z][A-Za-z0-9_]*)*)", re.MULTILINE)
_EX_DOTTED = re.compile(r"(?<![A-Za-z0-9_.])[A-Z][A-Za-z0-9_]*(?:\.[A-Z][A-Za-z0-9_]*)+")


def _strip_top(name: str) -> str | None:
    """`owner-repo-abc123/path/x.go` -> `path/x.go`; None for the folder itself."""
    parts = name.split("/", 1)
    if len(parts) < 2 or not parts[1]:
        return None
    return parts[1]


def go_import_paths(source: str) -> list[str]:
    """Import paths of a Go source file, in order of appearance."""
    m = _GO_FIRST_DECL.search(source)
    header = source[: m.start()] if m else source
    header = _GO_LINE_COMMENT.sub("", _GO_BLOCK_COMMENT.sub("", header))
    paths = []
    for group in _GO_IMPORT_GROUP.finditer(header):
        paths.extend(_GO_PATH.findall(group.group(1)))
    paths.extend(_GO_IMPORT_SINGLE.findall(_GO_IMPORT_GROUP.sub("", header)))
    return paths


def module_dir(import_path: str, go_module: str) -> str | None:
    """Directory of `import_path` relative to `go_module`, or None if the
    import is outside the module."""
    if import_path == go_module:
        return "."
    if import_path.startswith(go_module + "/"):
        return import_path[len(go_module) + 1 :]
    return None


def go_dir(path: str) -> str:
    return posixpath.dirname(path) or "."


def is_ex_lib(path: str) -> bool:
    return path.startswith("lib/") and path.endswith(".ex")


def is_ex_test(path: str) -> bool:
    return path.startswith("test/") and path.endswith("_test.exs")


def ex_modules(source: str) -> list[str]:
    return sorted(set(_EX_DEFMODULE.findall(source)))


def ex_references(source: str) -> list[str]:
    return sorted(set(_EX_DOTTED.findall(source)))


def build_index(tarball: bytes, ref_sha: str, committed_at: str, go_module: str | None) -> dict:
    """Index of a `.tar.gz` (or plain `.tar`) repository archive."""
    files: set[str] = set()
    go_imports: dict[str, set[str]] = {}
    ex_defs: dict[str, list[str]] = {}
    ex_refs: dict[str, list[str]] = {}
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:*") as tar:
        for member in tar:
            if not (member.isfile() or member.issym()):
                continue
            path = _strip_top(member.name)
            if path is None:
                continue
            files.add(path)
            wants_go = go_module is not None and path.endswith(".go")
            if not member.isfile() or not (wants_go or is_ex_lib(path) or is_ex_test(path)):
                continue
            f = tar.extractfile(member)
            if f is None:
                continue
            source = f.read().decode("utf-8", errors="replace")
            if wants_go:
                d = go_dir(path)
                deps = go_imports.setdefault(d, set())
                for imp in go_import_paths(source):
                    target = module_dir(imp, go_module)
                    if target is not None and target != d:
                        deps.add(target)
            elif is_ex_lib(path):
                ex_defs[path] = ex_modules(source)
            else:
                ex_refs[path] = ex_references(source)
    return {
        "committed_at": committed_at,
        "ex_defs": ex_defs,
        "ex_refs": ex_refs,
        "files": sorted(files),
        "go_imports": {d: sorted(deps) for d, deps in go_imports.items()},
        "ref_sha": ref_sha,
    }
