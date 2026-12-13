"""Reader for `criba.toml` (CONTRACT §4)."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "criba.toml"

LANGUAGES = ("go", "exunit")
_COMMON = {"workflow", "language", "test_job", "test_glob", "run_all"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class RepoConfig:
    name: str
    workflow: str
    language: str
    test_job: re.Pattern
    go_module: str | None
    test_glob: str
    run_all: tuple[str, ...]

    @property
    def owner(self) -> str:
        return self.name.split("/", 1)[0]

    @property
    def repo(self) -> str:
        return self.name.split("/", 1)[1]

    @property
    def slug(self) -> str:
        """Directory name under `objects/`: `<owner>__<name>`."""
        return f"{self.owner}__{self.repo}"

    def match_job(self, job_name: str) -> dict | None:
        """Return `{"variant", "partition"}` if `job_name` is a test job, else None.

        The variant is lower-cased; the partition is an int or None.
        """
        m = self.test_job.search(job_name)
        if m is None:
            return None
        groups = m.groupdict()
        variant = groups.get("variant")
        partition = groups.get("partition")
        return {
            "variant": variant.lower() if variant is not None else None,
            "partition": int(partition) if partition is not None else None,
        }


def load_config(path: Path | str = DEFAULT_PATH) -> dict[str, RepoConfig]:
    path = Path(path)
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except OSError as e:
        raise ConfigError(f"cannot read {path.name}: {e.strerror}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid {path.name}: {e}") from e
    repos = {}
    for name in sorted(data):
        table = data[name]
        if not isinstance(table, dict) or name.count("/") != 1:
            raise ConfigError(f"{name!r}: expected a table named OWNER/NAME")
        language = table.get("language")
        if language not in LANGUAGES:
            raise ConfigError(f"{name}: language must be one of {', '.join(LANGUAGES)}")
        expected = _COMMON | ({"go_module"} if language == "go" else set())
        if set(table) != expected:
            missing = sorted(expected - set(table))
            extra = sorted(set(table) - expected)
            raise ConfigError(f"{name}: missing fields {missing}, unknown fields {extra}")
        run_all = table["run_all"]
        if not isinstance(run_all, list) or not all(isinstance(g, str) for g in run_all):
            raise ConfigError(f"{name}: run_all must be a list of strings")
        try:
            test_job = re.compile(table["test_job"])
        except (re.error, TypeError) as e:
            raise ConfigError(f"{name}: invalid test_job: {e}") from e
        repos[name] = RepoConfig(
            name=name,
            workflow=table["workflow"],
            language=language,
            test_job=test_job,
            go_module=table.get("go_module"),
            test_glob=table["test_glob"],
            run_all=tuple(run_all),
        )
    if not repos:
        raise ConfigError(f"{path.name}: no repositories")
    return repos
