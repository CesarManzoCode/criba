"""Reference tree index from a tarball built in memory (CONTRACT §5.3)."""

import io
import tarfile
import unittest

from criba.tree import build_index, go_import_paths

REF = "b" * 40
DATE = "2026-11-01T12:00:00Z"
MODULE = "github.com/supabase/auth"

GO_FILES = {
    "go.mod": "module github.com/supabase/auth\n\ngo 1.25\n",
    "main.go": (
        "// Package main starts the server.\n"
        "package main\n\n"
        'import "github.com/supabase/auth/cmd"\n\n'
        "func main() { cmd.Execute() }\n"
    ),
    "cmd/serve.go": (
        "//go:build linux\n\n"
        "package cmd\n\n"
        "import (\n"
        '\t"context"\n'
        "\t// a comment that names \"github.com/supabase/auth/ignored\"\n"
        '\tapi "github.com/supabase/auth/internal/api"\n'
        '\t_ "github.com/supabase/auth/internal/storage"\n'
        "\t/* \"github.com/supabase/auth/also_ignored\" */\n"
        '\t"github.com/supabase/auth/internal/api"\n'
        ")\n\n"
        "func serve(ctx context.Context) { api.New() }\n"
    ),
    "internal/api/api.go": (
        "package api\n\n"
        'import . "github.com/supabase/auth/internal/conf"\n\n'
        "var x = 1\n\n"
        'func f() string { return "import \\"github.com/supabase/auth/late\\"" }\n'
    ),
    "internal/api/api_test.go": (
        "package api_test\n\n"
        "import (\n"
        '\t"testing"\n\n'
        '\t"github.com/supabase/auth/internal/api"\n'
        '\t"github.com/supabase/auth/internal/conf"\n'
        '\t"github.com/stretchr/testify/require"\n'
        ")\n\n"
        "func TestX(t *testing.T) { require.NotNil(t, api.New) }\n"
    ),
    "internal/conf/conf.go": "package conf\n",
    "internal/storage/storage.go": 'package storage\n\nimport "github.com/supabase/auth/internal/conf"\n',
    "README.md": "# auth\n",
}

EX_FILES = {
    "mix.exs": "defmodule Realtime.MixProject do\nend\n",
    "lib/realtime/tenants.ex": (
        "defmodule Realtime.Tenants do\n"
        "  defmodule Cache do\n"
        "  end\n"
        "end\n"
        "defmodule Realtime.Tenants.Connect do\nend\n"
    ),
    "lib/realtime_web.ex": "defmodule RealtimeWeb do\nend\n",
    "lib/extensions/postgres_cdc_rls/cdc_rls.ex": "  defmodule Extensions.PostgresCdcRls do\n  end\n",
    "test/realtime/tenants_test.exs": (
        "defmodule Realtime.TenantsTest do\n"
        "  use Realtime.DataCase, async: true\n"
        "  alias Realtime.Tenants\n"
        "  alias Realtime.Tenants.Connect\n"
        "  test \"x\" do\n"
        "    assert %Tenants{} = Realtime.Tenants.get(\"t\")\n"
        "    assert {:ok, _} = Connect.lookup(\"t\")\n"
        "    assert Map.get(%{}, :x) == nil\n"
        "  end\n"
        "end\n"
    ),
    "test/support/data_case.ex": "defmodule Realtime.DataCase do\nend\n",
    "test/test_helper.exs": "ExUnit.start()\n",
}


def _tarball(files: dict[str, str], top: str, symlink: tuple[str, str] | None = None) -> bytes:
    """A gzip tarball shaped like GitHub's: a pax global header, a top-level
    folder and every file under it."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT, pax_headers={"comment": REF}) as tar:
        root = tarfile.TarInfo(top + "/")
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for path in sorted(files):
            data = files[path].encode()
            info = tarfile.TarInfo(f"{top}/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if symlink is not None:
            info = tarfile.TarInfo(f"{top}/{symlink[0]}")
            info.type = tarfile.SYMTYPE
            info.linkname = symlink[1]
            tar.addfile(info)
    return buf.getvalue()


class GoTreeTest(unittest.TestCase):
    def setUp(self):
        tarball = _tarball(GO_FILES, f"supabase-auth-{REF[:7]}", symlink=("docs/link.go", "../main.go"))
        self.index = build_index(tarball, REF, DATE, MODULE)

    def test_header(self):
        self.assertEqual(self.index["ref_sha"], REF)
        self.assertEqual(self.index["committed_at"], DATE)
        self.assertEqual(
            sorted(self.index),
            ["committed_at", "ex_defs", "ex_refs", "files", "go_imports", "ref_sha"],
        )

    def test_files_are_sorted_and_relative(self):
        self.assertEqual(self.index["files"], sorted(list(GO_FILES) + ["docs/link.go"]))

    def test_go_imports(self):
        self.assertEqual(
            self.index["go_imports"],
            {
                ".": ["cmd"],
                "cmd": ["internal/api", "internal/storage"],
                # api_test.go imports its own package: not an edge.
                "internal/api": ["internal/conf"],
                "internal/conf": [],
                "internal/storage": ["internal/conf"],
            },
        )

    def test_no_elixir_entries(self):
        self.assertEqual(self.index["ex_defs"], {})
        self.assertEqual(self.index["ex_refs"], {})

    def test_import_paths_skip_comments_and_bodies(self):
        paths = go_import_paths(GO_FILES["cmd/serve.go"])
        self.assertEqual(
            paths,
            [
                "context",
                "github.com/supabase/auth/internal/api",
                "github.com/supabase/auth/internal/storage",
                "github.com/supabase/auth/internal/api",
            ],
        )
        self.assertEqual(go_import_paths(GO_FILES["internal/api/api.go"]), ["github.com/supabase/auth/internal/conf"])


class ElixirTreeTest(unittest.TestCase):
    def setUp(self):
        self.index = build_index(_tarball(EX_FILES, f"supabase-realtime-{REF[:7]}"), REF, DATE, None)

    def test_files(self):
        self.assertEqual(self.index["files"], sorted(EX_FILES))
        self.assertEqual(self.index["go_imports"], {})

    def test_ex_defs_only_from_lib(self):
        self.assertEqual(
            self.index["ex_defs"],
            {
                "lib/extensions/postgres_cdc_rls/cdc_rls.ex": ["Extensions.PostgresCdcRls"],
                "lib/realtime/tenants.ex": ["Cache", "Realtime.Tenants", "Realtime.Tenants.Connect"],
                "lib/realtime_web.ex": ["RealtimeWeb"],
            },
        )

    def test_ex_refs_only_from_test_files(self):
        self.assertEqual(
            self.index["ex_refs"],
            {
                "test/realtime/tenants_test.exs": [
                    "Realtime.DataCase",
                    "Realtime.Tenants",
                    "Realtime.Tenants.Connect",
                    "Realtime.TenantsTest",
                ],
            },
        )

    def test_deterministic(self):
        again = build_index(_tarball(EX_FILES, f"supabase-realtime-{REF[:7]}"), REF, DATE, None)
        self.assertEqual(again, self.index)


if __name__ == "__main__":
    unittest.main()
