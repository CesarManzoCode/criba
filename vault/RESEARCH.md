# Investigación de criba

Fuentes primarias con su revisión fijada. Todo lo que el contrato afirma de una herramienta externa sale de aquí. Consultado el 30 nov 2026. Las páginas de docs.github.com no muestran fecha de revisión; se fijan por fecha de consulta y versión de API (`X-GitHub-Api-Version: 2026-03-10`, la de sus ejemplos).

## 1. API de GitHub

| Fuente | Revisión | Qué fija |
| --- | --- | --- |
| https://docs.github.com/en/rest/actions/workflow-runs | consulta 2026-11-30, API 2026-03-10 | `GET .../actions/workflows/{workflow}/runs` (`per_page` máx. 100, filtro `created`); tope de 1000 resultados en búsquedas filtradas; `GET .../runs/{id}/attempts/{n}`; campos `id`, `run_attempt`, `head_sha`, `event`, `status`, `conclusion`, `created_at`, `run_started_at` |
| https://docs.github.com/en/rest/actions/workflow-jobs | consulta 2026-11-30, API 2026-03-10 | `GET .../runs/{id}/attempts/{n}/jobs` (`per_page` máx. 100); `GET .../actions/jobs/{job_id}/logs` → 302, enlace que caduca en 1 minuto, texto plano; campos de job y `steps[]` |
| https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api | consulta 2026-11-30, API 2026-03-10 | 60 solicitudes/h sin token, 5000/h con token personal; cabeceras `x-ratelimit-remaining`, `x-ratelimit-reset`; `retry-after` en límites secundarios; esperar al menos un minuto si no hay cabecera |
| https://docs.github.com/en/rest/using-the-rest-api/using-pagination-in-the-rest-api | consulta 2026-11-30, API 2026-03-10 | cabecera `link` con `rel="next"` |
| https://docs.github.com/en/rest/commits/commits | consulta 2026-11-30, API 2026-03-10 | `GET .../commits/{ref}` con `files[]` (paginación sobre 300, tope 3000); `GET .../compare/{base}...{head}` con hasta 300 archivos; `GET .../commits?sha=&until=&per_page=` |
| https://docs.github.com/en/rest/repos/contents#download-a-repository-archive-tar | consulta 2026-11-30, API 2026-03-10 | `GET .../tarball/{ref}` → 302 |
| https://github.blog/changelog/2026-08-27-actions-retention-will-cover-checks-workflow-runs-and-statuses | 2026-08-27 | desde el 1 oct 2026 las ejecuciones también caen con la retención de 90 días en repos públicos |
| https://docs.github.com/en/organizations/managing-organization-settings/configuring-the-retention-period-for-github-actions-artifacts-and-logs-in-your-organization | consulta 2026-11-30 | logs y artefactos: máximo 90 días en repos públicos |

## 2. CI de Supabase

| Fuente | Revisión | Qué fija |
| --- | --- | --- |
| `supabase/auth` `.github/workflows/test.yml` | commit `93a086d4fafe4a1bf0b28bc45d52aa3a4a955f12` (último que lo tocó; `master` en `0725a1d90cd9fbbb2a26f3baf18afd400a436f66`) | jobs `Test / Postgres` (`make -j release-test`), `Test / OrioleDB` y `Test / Multigres` (`go test ./... -p 1 -race -v -count=1`) |
| `supabase/auth` `Makefile` | commit `9a7116bb1b8e9f5a055dd677751907405eaa8192` | `release-test: lint test`; `test` = `go test -failfast ... -p 1 -race -v -count=1` |
| `supabase/auth` `go.mod` | commit `a7e97d665b9ea03853edb66d014bcde323f7894b` | módulo `github.com/supabase/auth` |
| `supabase/realtime` `.github/workflows/tests.yml` | commit `32e0da169b69d65726f779d094c95761f0d32a8d` (`main` en `74f1551f89937e074e579a7e9b96927a1015a25f`) | matriz 4 particiones × `pg14, pg15, pg15_latest, pg17, orioledb17, multigres`; nombre `Tests (<pg> - Partition <n>)`; filtro `paths` en PR; `concurrency` con `cancel-in-progress` |
| `supabase/realtime` `.github/scripts/run_tests_with_retry.sh` | commit `260ca0ec7b13c20d59c1dd5f2e24e9a1e4864f37` | `mix test --partitions 4` sin `--trace`; si sale con 2, un reintento `mix test --failed`; mensajes `Tests failed, retrying only the failed tests once`, `Retry passed - the original failure was a flake`, `Retry also failed`, `There are no tests to run` → falla |
| https://raw.githubusercontent.com/supabase/realtime/main/.github/workflows/flaky-digest.yml | `main` en `74f1551f89937e074e579a7e9b96927a1015a25f` | el digest borra los artefactos `flaky-*` ya reportados: no sirven como fuente histórica |

## 3. Formatos de prueba

| Fuente | Revisión | Qué fija |
| --- | --- | --- |
| https://mix.hexdocs.pm/1.19.7/Mix.Tasks.Test.html | Mix 1.19.7 (la de realtime) | `--failed`, `--partitions` + `MIX_TEST_PARTITION`, "test files are sorted upfront in a round-robin fashion", salida por defecto 2 al fallar, un punto por prueba aprobada, formato `1) test <nombre> (<Módulo>)` y resumen `Finished in ...` / `N doctests, M tests, K failures` |
| https://ex-unit.hexdocs.pm/1.19.7/ExUnit.Case.html | ExUnit 1.19.7 | `:parameterize` (desde 1.18) |
| https://pkg.go.dev/cmd/go#hdr-Testing_flags | go1.27.4 | `-v`, `-count`, `-json`; `-p` en flags de build |
| https://pkg.go.dev/testing | go1.27.4 | nombres de subprueba unidos con `/` y sufijo de desambiguación |

## 4. Logs reales observados (job id inmutable)

| Job | Repo, variante | Qué muestra |
| --- | --- | --- |
| 133354826021 | auth, OrioleDB | `--- FAIL: TestWatchNotify` con subpruebas; `FAIL\tgithub.com/supabase/auth/internal/reloader\t11.778s`; `ok  \t<pkg>\t<dur>s`; checkout imprime `HEAD is now at cd43def Merge c1652fc… into 52e120c…` y el SHA tras `git log -1 --format=%H` |
| 125959204220 | auth, Multigres | `--- FAIL: TestWatchNotify/BrokenWatcher` |
| 138410421703 | auth, OrioleDB | 2572 `--- PASS`, 0 fallas |
| 138410422301 | auth, Postgres | falla en `Run linters and tests` sin ninguna línea de prueba |
| 139935208495 | auth, Postgres | `go test -failfast ...` intercalado con linters, 2627 `--- PASS` |
| 141613741501 | realtime, orioledb17 p4 | falla en intento 1, `1 test, 0 failures` en el reintento, `Retry passed` |
| 135988439684 | realtime | reintento con la misma falla: `Retry also failed with exit code 2` |
| 140462596528 | realtime, pg17 p4 | `Parameters: %{authorize_function: false}`; reintento `There are no tests to run` → falla |
| run 46368472517 | realtime | el intento 2 lista 27 jobs con ids nuevos; los no re-ejecutados conservan `started_at` anterior al `run_started_at` del intento |
| run 41643239608 | auth | intento 1 `action_required` sin jobs, intento 2 con jobs tras aprobación |

## 5. Volumen medido (API, 30 nov 2026)

- auth `test.yml`, creadas desde 2026-09-01: 720 ejecuciones (470 success, 197 failure, 52 action_required, 1 cancelled), 16 con `run_attempt > 1`. En `[2026-11-02, 2026-11-30)`: 96 success, 18 failure, 51 action_required, 8 re-ejecutadas.
- realtime `tests.yml`, desde 2026-09-01: la búsqueda tocó el tope de 1000 (720 success, 155 failure, 101 cancelled, 24 action_required; 123 re-ejecutadas). En `[2026-11-23, 2026-11-30)`: 87 success, 6 failure, 6 cancelled, 8 action_required, 8 re-ejecutadas. En 4 ejecuciones de push exitosas, 5 de 96 jobs tuvieron reintento interno.
- Las ejecuciones anteriores a 90 días siguen listadas (1221 antes del 1 sep en auth): la limpieza es gradual; los logs viejos pueden no existir.
- Tamaño: log de Go ~950 KB (96 KB en xz; reducido 33 KB en xz); log de realtime ~120 KB (18 KB en xz; reducido ~3 KB).
- Árbol de realtime en `4c506240cf86fda922424360795e42dcdee7cb28`: 184 archivos `test/**/*_test.exs`, 285 `lib/**/*.ex`, 131 con espejo `lib→test`. Árbol de auth en `a7e97d665b9ea03853edb66d014bcde323f7894b`: 408 archivos `.go`, 41 directorios con `*_test.go`.

## 6. Herramientas locales (Arch Linux, x86_64, verificadas con `--version`)

| Herramienta | Versión | Uso |
| --- | --- | --- |
| Python | 3.14.10 | producto, checkers (stdlib; `pytest` y `jsonschema` no instalados) |
| GNU Make | 4.4.1 | `make check`, `make accept` |
| git | 2.56.1 | historial |
| util-linux `unshare` | 2.42.4 | `unshare -cn`: sin privilegios, solo `lo`, conexión externa → ENETUNREACH (101); `-c` conserva el uid |
| GNU time | 1.10 | `/usr/bin/time -v` → `Maximum resident set size (kbytes)` |
| gh | 2.104.0 | token para checkers (`gh auth token`) |
| Go | go1.27.4 | no se usa en el producto |
| Elixir | no instalado | no se usa |

## 7. CI de criba

| Fuente | Revisión | Qué fija |
| --- | --- | --- |
| https://github.com/actions/checkout | `v7.0.1` = `3d3c42e5aac5ba805825da76410c181273ba90b1` (2026-07-20) | checkout |
| https://github.com/actions/setup-python | `v7.1.0` = `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` (2026-10-22) | entrada `python-version`; `3.14.10` publicada en actions/python-versions |

## 8. Herramientas comparables (contexto, no se usan)

Trunk Flaky Tests (https://docs.trunk.io/flaky-tests/detection/pass-on-retry-monitor), Harness CI y BuildPulse (https://www.harness.io/blog/flaky-test-tooling-landscape-2026), Launchable (https://help.launchableinc.com/features/predictive-test-selection/how-launchable-selects-tests/), Facebook Predictive Test Selection (https://engineering.fb.com/developer-tools/predictive-test-selection/), Nx affected (https://nx.dev/docs/features/ci-features/affected), Develocity (https://docs.gradle.com/enterprise/flaky-test-detection). Consultadas por la investigación del laboratorio el 30 nov 2026.
