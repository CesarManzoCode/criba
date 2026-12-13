# Contrato de criba

Fuente única de lo que el sistema debe hacer y de las decisiones cerradas en K0. Las fuentes de cada dato externo están en `vault/RESEARCH.md`; los límites, solo en `LIMITATIONS.md`. Etiquetas: **[hecho]** observado en esta máquina o en la API el 30 nov 2026; **[diseño]** decidido aquí; **[hipótesis]** sin confirmar.

## 1. Qué es

criba es una herramienta de línea de comandos, local, gratuita y de código abierto, que:

1. descarga de la API pública de GitHub el historial de GitHub Actions de `supabase/auth` (workflow `test.yml`, Go) y `supabase/realtime` (workflow `tests.yml`, Elixir/ExUnit) en una ventana de tiempo, y lo congela en una instantánea local;
2. extrae resultados por prueba de los logs de los jobs;
3. detecta pruebas intermitentes con evidencia verificable;
4. elige, para cada cambio, el subconjunto de pruebas a correr, con la razón de cada una;
5. reproduce el historial en orden temporal y mide tiempo de CI ahorrado y fallas reales escapadas;
6. informa el costo de la intermitencia.

Todo, salvo la descarga, corre sin red, sin sudo y en menos de 1 GiB de memoria residente.

## 2. Lenguaje, dependencias y estructura del repositorio [diseño]

- Python ≥ 3.12, **solo biblioteca estándar** (urllib, json, lzma, tarfile, hashlib, re, tomllib, unittest). Sin `pip install`.
- `criba/`: el producto (`python3 -m criba <comando>`).
- `verify/`: scripts independientes que deciden los criterios C3–C14. **Nunca importan `criba`**: lo corren como subproceso y leen sus archivos de salida. Un test lo comprueba.
- `tests/`: pruebas `unittest` (`tests/test_*.py`), sin red.
- `schemas/`: esquemas JSON versionados de los informes.
- `fixtures/`: datos fijos versionados (logs reales y dorados de C3/C4, historial sintético de C5).
- `snapshots/real/`: la instantánea real congelada versionada (C8).
- `criba.toml`: configuración de los dos repositorios (§4).
- `Makefile`: `make check` (comando único de chequeo: compila y corre `tests/`) y `make accept` (comando único de criterios, C14).
- Rutas ignoradas por git además de las privadas: `/data/` (descargas completas) y `/out/` (salidas).

## 3. Interfaz de línea de comandos [diseño]

| Comando | Entrada | Salida |
| --- | --- | --- |
| `download --since ISO --until ISO --out DIR [--repo OWNER/NAME]...` | red y `GITHUB_TOKEN` | instantánea completa en `DIR` |
| `freeze --from DIR --out DIR` | instantánea | instantánea reducida (§5.4) |
| `parse-log --lang go\|exunit --variant V [--partition N] FILE` | un log (`.log` o `.log.xz`) | registros de §7 `results` en JSONL por stdout, en orden de aparición |
| `normalize --snapshot DIR --out DIR` | instantánea | modelo normalizado (§7) |
| `detect --normalized DIR --out FILE` | modelo | `flaky-report.json` |
| `select --normalized DIR --out FILE` | modelo | `selections.jsonl` |
| `replay --normalized DIR --flaky FILE --selections FILE --out FILE` | | `replay-report.json` |
| `cost --normalized DIR --flaky FILE --out FILE` | | `cost-report.json` |
| `run --snapshot DIR --out DIR` | instantánea | todo lo anterior en `DIR` más `flaky-report.md` y `replay-report.md` |

- Códigos de salida: 0 éxito; 1 error; 2 uso incorrecto; **77** si `download` no tiene token (`GITHUB_TOKEN` ausente o vacío) o no tiene red (falla la conexión a `https://api.github.com/rate_limit` antes de descargar nada).
- Sin `--repo`, `download` usa los dos repositorios de `criba.toml`. Descargar en un `DIR` existente añade objetos y la entrada del repositorio al manifiesto; así una instantánea puede tener una ventana distinta por repositorio.
- `run` escribe en `DIR`: `normalized/`, `flaky-report.json`, `selections.jsonl`, `replay-report.json`, `cost-report.json`, `flaky-report.md`, `replay-report.md`.
- Determinismo: toda salida JSON se escribe con `sort_keys=True`, `ensure_ascii=False`, separadores fijos y salto de línea final; listas en orden definido; ninguna salida contiene la hora de ejecución, rutas absolutas ni datos del entorno. Dos corridas sobre la misma instantánea producen bytes idénticos.

## 4. Configuración `criba.toml` [diseño]

Una tabla por repositorio, con exactamente estos campos:

| Campo | `supabase/auth` | `supabase/realtime` |
| --- | --- | --- |
| `workflow` | `test.yml` | `tests.yml` |
| `language` | `go` | `exunit` |
| `test_job` (regex sobre el nombre del job) | `^Test / (?P<variant>Postgres\|OrioleDB\|Multigres)$` | `^Tests \((?P<variant>[a-z0-9_]+) - Partition (?P<partition>[0-9]+)\)$` |
| `go_module` | `github.com/supabase/auth` | — |
| `test_glob` | `**/*_test.go` | `test/**/*_test.exs` |
| `run_all` (globs que obligan a correr todo) | `go.mod`, `go.sum`, `Makefile`, `.github/**`, `migrations/**`, `hack/**`, `**/*.sql`, `docker-compose*.yml` | `mix.exs`, `mix.lock`, `config/**`, `priv/**`, `test/support/**`, `test/test_helper.exs`, `.github/**`, `compose*.yml`, `Dockerfile`, `native/**`, `rel/**` |

La variante se guarda en minúsculas (`postgres`, `orioledb`, `multigres`; `pg14`, `pg15`, `pg15_latest`, `pg17`, `orioledb17`, `multigres`). Los jobs que no casan con `test_job` (por ejemplo `Asset Tests`, `CRAP Report`) se registran en metadatos pero no se descargan sus logs.

## 5. Descarga e instantánea

### 5.1 Qué se descarga [hecho: endpoints verificados]

Por repositorio, para las ejecuciones del workflow con `created_at` en `[since, until)`:

1. `GET /repos/{o}/{r}/actions/workflows/{workflow}/runs?created=A..B&per_page=100` paginado por `Link: rel="next"`. La API devuelve como máximo 1000 resultados por búsqueda filtrada [hecho: realtime devolvió exactamente 1000 para sep–nov], así que la ventana se parte en días UTC y un día con 1000 resultados se parte en horas.
2. Solo ejecuciones con `status == "completed"`. Para cada intento `n` en `1..run_attempt`: `GET .../runs/{id}/attempts/{n}` y `GET .../runs/{id}/attempts/{n}/jobs?per_page=100`.
3. Log de texto de cada job de prueba ejecutado: `GET .../actions/jobs/{job_id}/logs` (302 a un enlace que caduca en 1 minuto; se sigue de inmediato). Un job está **arrastrado** (carried over) si su `started_at` es anterior al `run_started_at` de su intento: GitHub copia con id nuevo los jobs no re-ejecutados [hecho: run 46368472517 de realtime]. Los arrastrados no se descargan ni cuentan como observación.
4. Archivos cambiados de cada cambio (§6): `GET /repos/{o}/{r}/compare/{base}...{head}` para un cambio de PR y `GET /repos/{o}/{r}/commits/{sha}` para un push. Si la lista llega a 300 archivos se marca `files_truncated: true` [hecho: límite documentado].
5. Árbol de referencia: el commit de la rama por defecto anterior a `since` (`GET /repos/{o}/{r}/commits?sha={rama}&until={since}&per_page=1`) y su tarball (`GET /repos/{o}/{r}/tarball/{sha}`). Del tarball se deriva en la descarga un índice (§5.3); el tarball no se guarda.
6. Las ejecuciones `action_required` sin jobs y los intentos sin jobs se guardan solo como metadatos.

Límite de la API: con token, 5000 solicitudes por hora [hecho]. Antes de cada solicitud, si `x-ratelimit-remaining` es 0 se duerme hasta `x-ratelimit-reset`; ante 403/429 con `retry-after` se espera ese tiempo; sin cabecera, 60 s con espera creciente y 5 intentos como máximo antes de fallar con código 1. Las solicitudes son seriales.

### 5.2 Formato `criba-snapshot/1` [diseño]

```
DIR/manifest.json
DIR/objects/<owner>__<name>/runs/<run_id>-<attempt>.json      # objeto del intento
DIR/objects/<owner>__<name>/jobs/<run_id>-<attempt>.json      # lista de jobs del intento
DIR/objects/<owner>__<name>/logs/<job_id>.log.xz             # log del job (xz)
DIR/objects/<owner>__<name>/changes/<tested_sha>.json        # archivos cambiados
DIR/objects/<owner>__<name>/tree/<ref_sha>.json              # índice del árbol de referencia
```

`manifest.json`: `{"format": "criba-snapshot/1", "repos": [{"name", "since", "until", "ref_sha"}], "objects": [{"key", "kind", "repo", "path", "sha256", "bytes", "source", "slim"}], "last_download": {"new": N, "present": M}}`. `key` es la ruta relativa; `kind` es `run`, `jobs`, `log`, `changes` o `tree` según la carpeta; `sha256` y `bytes` son los del archivo guardado; `source` es la URL de la API; `slim` es `true` solo en logs y listas de jobs reducidos (§5.4), que además llevan `source_sha256` del objeto completo. Los objetos son inmutables: una segunda descarga de la misma ventana no vuelve a pedir ningún objeto cuya `key` ya está en el manifiesto y deja `last_download.new == 0`. Los listados de ejecuciones, el repositorio y el commit de referencia se vuelven a pedir siempre (no son objetos).

`changes/<tested_sha>.json`: `{"tested_sha", "head_sha", "base_sha", "files": [{"filename", "previous_filename", "status"}], "files_truncated"}`, con `files` ordenados por `filename`. Si la API responde 404 o 422 al pedir los archivos, el cambio queda sin objeto y se avisa por stderr.

### 5.3 Índice del árbol de referencia [diseño]

`tree/<ref_sha>.json`: `{"ref_sha", "committed_at", "files": [rutas ordenadas], "go_imports": {dir: [dirs del módulo que importa]}, "ex_defs": {archivo .ex: [módulos definidos]}, "ex_refs": {archivo de prueba: [nombres de módulo con punto que menciona]}}`. Go: imports de los bloques `import` de cada `.go` con prefijo `go_module`, reducidos a directorios relativos (`.` para la raíz). Elixir: `defmodule X` en `lib/**/*.ex`; en cada `test/**/*_test.exs`, tokens `[A-Z][A-Za-z0-9_]*(\.[A-Z][A-Za-z0-9_]*)+`.

### 5.4 Instantánea reducida y snapshot real congelada [diseño]

`freeze` copia todos los objetos salvo las listas de jobs, de las que quita el campo `steps` de cada job (criba no lo lee), y los logs, que reduce a las líneas que casan con alguno de estos patrones (tras quitar el prefijo de marca de tiempo `^\S+Z `), conservándolas byte a byte y en orden: líneas de resultado de Go (`--- PASS|FAIL|SKIP:` con cualquier sangría, `ok `, `FAIL`, `PASS`, `?   ` de paquete, `panic:`), líneas de ExUnit (`N) ` de cabecera de falla y las dos líneas siguientes, `Parameters:`, `Finished in`, resumen `... tests, N failures`, `Running ExUnit`, `There are no tests to run`, `retrying only the failed tests`, `Retry passed`, `Retry also failed`, `Retry selected no tests`), y líneas de workflow (`##[group]Run `, `##[error]`, `##[warning]`, `HEAD is now at`, `[command]... git log -1 --format=%H` y la línea siguiente). El parser da el mismo resultado sobre el log completo y el reducido (lo prueba un test). `source_sha256` es el `sha256` del objeto completo en el manifiesto de origen; un objeto ya reducido se copia tal cual. Quitar `steps` es lo que deja `snapshots/real/` bajo el tope: con las listas de jobs completas pesaba 32 738 936 bytes en archivos, y sin `steps`, 21 551 209 [hecho].

`snapshots/real/` es la instantánea reducida de:
- `supabase/auth`, `test.yml`, ventana `[2026-11-02T00:00:00Z, 2026-11-30T00:00:00Z)` (114 ejecuciones con jobs, 18 fallidas, 8 re-ejecutadas [hecho]);
- `supabase/realtime`, `tests.yml`, ventana `[2026-11-23T00:00:00Z, 2026-11-30T00:00:00Z)` (99 ejecuciones con jobs, 8 re-ejecutadas, reintentos internos presentes [hecho]).

Tamaño máximo en disco de `snapshots/real/`: 30 MiB.

## 6. Cambio y commit probado [diseño]

- **Commit probado** (`tested_sha`) de un job: el SHA completo que imprime `actions/checkout` en la línea siguiente a `git log -1 --format=%H`. En PR es el commit de fusión de prueba, y la línea `HEAD is now at <corto> Merge <head> into <base>` da `head_sha` y `base_sha`. Si el log no trae esas líneas, `tested_sha = head_sha` del intento y `base_sha = null`.
- **Cambio**: el par `(repo, tested_sha)`. Su instante `t` es el `created_at` más antiguo de sus ejecuciones. Sus archivos cambiados: `compare base...head` si hay `base_sha`; si no, `commits/{tested_sha}` (diff contra el primer padre).
- "Mismo commit" en toda la detección significa mismo `tested_sha`.

## 7. Modelo normalizado [diseño]

`normalize` escribe en `DIR/normalized/` archivos JSONL ordenados:

- `runs.jsonl`: `repo, run_id, run_attempt, event, head_sha, head_branch, created_at, run_started_at, conclusion`. Orden: `repo, run_id, run_attempt`.
- `jobs.jsonl`: `repo, run_id, run_attempt, job_id, name, variant, partition (int o null), conclusion, started_at, completed_at, duration_ms, tested_sha, head_sha, base_sha, flags, summary, retry_ms`. `summary` (ExUnit) = `{tests, failures, excluded, doctests, finished_ms}` del intento 1; `retry_ms` = milisegundos entre la marca de tiempo de la línea `retrying only the failed tests` y la de la siguiente línea `Retry passed`, `Retry also failed` o `Retry selected no tests` (null si no hubo reintento). `flags` ⊆ `carried_over`, `cancelled`, `no_log`, `no_test_results`, `truncated`, `mass_failure`, `retry_inconclusive`. Orden: `repo, run_id, run_attempt, job_id`.
- `results.jsonl`: `repo, run_id, run_attempt, job_id, variant, partition, tested_sha, unit, name, subtest, result (pass|fail|skip), duration_ms (int o null), retry_attempt (1|2), inferred (bool), log_line (int, 1-based sobre el log reducido por §5.4, que es el log guardado de una instantánea congelada)`. Orden: `repo, run_id, run_attempt, job_id, log_line, name`. `normalize` parsea siempre la forma reducida del log, así una instantánea completa y su versión de `freeze` dan el mismo modelo.
- `packages.jsonl`: `repo, run_id, run_attempt, job_id, unit, result (ok|fail), duration_ms, log_line`, una línea por línea de paquete de Go (§8.1) de cada job con log. Orden: `repo, run_id, run_attempt, job_id, log_line`. La reproducción (§13) toma de aquí las duraciones de paquete.
- `changes.jsonl`: `repo, tested_sha, head_sha, base_sha, event, t, run_ids, files, files_truncated`. Orden: `t, repo, tested_sha`. Un cambio sin objeto `changes/` tiene archivos desconocidos: `files` vacío y `files_truncated: true`.
- `tree.json`: índices de referencia por repo (§5.3).
- `snapshot.json`: `{"manifest_sha256"}`, el SHA-256 de `manifest.json` de la instantánea de entrada; los informes lo copian como `snapshot_sha256`.

Un **job utilizable** es uno sin `carried_over`, `cancelled`, `no_log`, `no_test_results`, `truncated` ni `mass_failure`. Solo sus resultados cuentan como observación.

## 8. Parsers

### 8.1 Go (`go test -v`) [hecho: formato observado en logs reales]

- Línea de resultado: `^(\s*)--- (PASS|FAIL|SKIP): (\S+)(?: \((\d+\.\d+)s\))?$` tras quitar la marca de tiempo. `name` = nombre completo (`TestWatchNotify/EndToEnd`), `subtest` = lo que sigue a la primera `/` o null, `duration_ms` = segundos × 1000 redondeado, o null si la línea no trae duración: GitHub enmascara como secreto el final de `--- PASS: TestExtractBearerTokenCaseInsensitive/***` en los logs de auth [hecho: 333 de los 345 logs de auth de `snapshots/real/` y los tres logs de `fixtures/go/` con pruebas]; esa línea es un resultado con el nombre tal como se imprime.
- Con `-p 1` los paquetes corren en serie: los resultados pendientes pertenecen al paquete de la siguiente línea `ok  \t<pkg>\t<dur>s` o `FAIL\t<pkg>\t<dur>s`. `unit` = ruta del paquete sin el prefijo `go_module/` (`.` para la raíz). Duración del paquete = la de esa línea.
- Resultados sin línea de paquete al final del log: se descartan y el job lleva `truncated`.
- Job sin ninguna línea de resultado: `no_test_results`.
- `retry_attempt` = 1 siempre; `inferred` = false.

### 8.2 ExUnit (`mix test`, sin `--trace`) [hecho: formato observado]

ExUnit sin `--trace` imprime un punto por prueba aprobada y solo nombra las fallidas; `run_tests_with_retry.sh` de realtime reintenta una vez con `mix test --failed` si la primera pasada sale con código 2.

- Cabecera de falla: `^\s+(\d+)\) (test .+) \(([A-Za-z0-9_.]+)\)$`. `name` = `"<Módulo> <test ...>"`; `subtest` = el texto tras `Parameters: ` en la línea siguiente, o null; `unit` = la ruta `test/...exs` de la primera línea `^\s+(test/\S+\.exs):\d+$` del bloque. Fallas de módulo (`N) <Módulo>: failure on setup_all callback ...`) dan `name = "<Módulo> setup_all"` y `unit` = el archivo de prueba que define ese módulo según `ex_refs`/`files`, o `"?"`.
- Intento 1: todo lo anterior a la línea `retrying only the failed tests`, con `retry_attempt` = 1 y `result` = `fail`.
- Intento 2 (si existe): fallas nombradas → `fail` con `retry_attempt` = 2; las fallas del intento 1 que no reaparecen → `pass` con `retry_attempt` = 2, `inferred` = true y `log_line` = la línea del resumen del intento 2. Si el intento 2 imprime `There are no tests to run`, no hay registros de intento 2 y el job lleva `retry_inconclusive`.
- `summary` sale del primer `Finished in X seconds` y la línea `N doctests, M tests, K failures (E excluded)`.
- **Aprobado inferido entre jobs**: para cada identidad fallida en un job utilizable con `(tested_sha, variant, partition)`, cada otro job utilizable con el mismo trío cuyo intento 1 terminó (tiene `summary`) y no nombra esa identidad recibe un registro `pass`, `retry_attempt` = 1, `inferred` = true, `log_line` = línea del resumen. Es válido porque `mix test --partitions` reparte los archivos ordenados en round-robin [hecho: documentación de Mix 1.19.7], así que el mismo commit y la misma partición corren los mismos archivos.
- `duration_ms` = null siempre.

### 8.3 Falla masiva [diseño]

Un job cuyo intento 1 tiene más de 20 fallas (Go: pruebas de nivel superior con `FAIL`; ExUnit: `failures` del resumen) lleva `mass_failure`: es infraestructura, no evidencia.

## 9. Identidad de prueba [diseño]

Identidad = `(repo, unit, name, subtest, variant)`. La variante es parte de la identidad; la partición no (es reparto, y se guarda en la evidencia). Una identidad es de **nivel superior** si `subtest` es null en Go; en ExUnit todas lo son (ahí `subtest` son los parámetros).

## 10. Detección de intermitencia [diseño]

Sobre los resultados `pass`/`fail` de jobs utilizables, agrupados por identidad y `tested_sha`:

- `retry_pass`: `fail` con `retry_attempt` 1 y `pass` con `retry_attempt` 2 en el mismo job.
- `rerun_pass`: `fail` en el intento `n` y `pass` en un intento `m > n` de la misma ejecución.
- `same_commit`: `fail` y `pass` en jobs distintos con el mismo `tested_sha` que no son lo anterior.

Una identidad es intermitente si tiene evidencia en al menos `min_distinct_commits = 1` `tested_sha`. Las `skip` se ignoran. Una falla que solo ocurre en una variante y nunca aprueba en ella no es intermitente: la variante forma parte de la identidad.

`flaky-report.json` (esquema `schemas/flaky-report.schema.json`): `{"format": "criba-flaky/1", "snapshot_sha256", "params": {"min_distinct_commits": 1, "mass_failure_threshold": 20}, "flaky": [{"repo", "unit", "name", "subtest", "variant", "fail_count", "pass_count", "commits", "evidence": [{"kind", "repo", "tested_sha", "variant", "observations": [{"run_id", "run_attempt", "job_id", "partition", "retry_attempt", "result", "inferred", "log_line"}]}]}]}`. Cada evidencia tiene al menos una observación `pass` y una `fail`. `snapshot_sha256` = SHA-256 de `manifest.json`.

## 11. Falla real (verdad de la reproducción) [diseño]

Una falla real del cambio `c` es una identidad de nivel superior, en una variante, que en los jobs utilizables de `c` tiene al menos un `fail`, ningún `pass` (explícito o inferido) y cuya identidad sin variante `(repo, unit, name, subtest)` no está en `flaky` del informe de la instantánea completa en ninguna variante. Su clave es `(repo, tested_sha, variant, unit, name, subtest)`. La verdad puede usar todo el historial; la selección no. Cambio del 3 dic 2026, hecho después de ver el resultado de la reproducción: ver `LIMITATIONS.md`.

## 12. Selección [diseño]

Para el cambio `c` con instante `t`, con datos **solo** de: sus archivos cambiados, el índice de referencia y los jobs con `completed_at < t`:

1. **Universo**: unidades de prueba del índice (Go: directorios con `*_test.go`; ExUnit: archivos `test/**/*_test.exs`) ∪ unidades vistas en resultados de jobs con `completed_at < t` ∪ unidades de archivos de prueba añadidos o modificados por `c`.
2. **Todo**: si un archivo cambiado casa con `run_all` o `files_truncated` es true, se elige todo el universo con razón `run_all:<glob o files_truncated>`.
3. **Estructural Go**: cada archivo cambiado dentro del directorio `d` elige `d` si es unidad (`changed_package`) y cada unidad que importa `d` de forma transitiva según `go_imports` (`imports:<d>`).
4. **Estructural ExUnit**: un archivo de prueba cambiado se elige a sí mismo (`changed_test_file`); un `lib/x/y.ex` cambiado elige `test/x/y_test.exs` si es unidad (`mirror:<archivo>`) y cada archivo de prueba cuya lista `ex_refs` contiene un módulo que ese archivo define (`references:<Módulo>`).
5. **Co-falla**: cada unidad con una falla (fail sin pass en el mismo `tested_sha` y variante, calculado solo con jobs con `completed_at < t`) en un cambio anterior que compartía algún archivo cambiado con `c` (`cofailure:<archivo>`).
6. **Base**: la base de `c` es el cambio anterior (`t' < t`) cuyo `tested_sha` es el `base_sha` de `c` (un PR prueba el commit de fusión, que hereda el código de la base). La base está **verificada en `t`** si, para cada par `(variante, partición)` de los jobs del repositorio terminados antes de `t`, un job utilizable de su commit con ese par terminó antes de `t`. Mientras no esté verificada, sus archivos cuentan como archivos cambiados de `c`: las reglas 1–5 se aplican también a ellos con la razón precedida de `base:` (por ejemplo `base:changed_package`), y la co-falla no se compara con la propia base. Además, cada unidad con una falla del commit base (como en la regla 5, solo con jobs con `completed_at < t`) se elige con razón `base_failure:<base_sha>`.
7. Archivos que no elijan nada (documentación, por ejemplo) no añaden pruebas.

`selections.jsonl` (orden `t, repo, tested_sha`): `{"repo", "tested_sha", "t", "universe": [unidades ordenadas], "selected": [{"unit", "reasons": [ordenadas]}], "run_all": bool}`. Cada unidad elegida está en el universo y tiene al menos una razón.

## 13. Reproducción y métricas [diseño]

- **Conjunto de reproducción**: cambios cuya ejecución más antigua tiene, en su primer intento con jobs, al menos un job de prueba por variante y todos sus jobs de prueba utilizables. Un intento sin jobs no ejecutó nada: el PR de un fork espera aprobación como intento 1 `action_required` sin jobs y corre como intento 2 [hecho: 13 cambios de `snapshots/real/`, 7 de auth y 6 de realtime]. Los demás se excluyen y se cuentan por motivo.
- **Unidad de ahorro**: milisegundos de ejecución de pruebas de ese primer intento con jobs de la ejecución más antigua del cambio.
  - Go: base = suma de las duraciones de paquete de todos los jobs; ahorro = suma de las duraciones de los paquetes no elegidos.
  - ExUnit (sin duración por prueba): por variante, `suite_ms` = suma de `summary.finished_ms` de sus particiones; ahorro de la variante = `suite_ms × |universo − elegidas| // |universo|` (división entera); base = suma de `suite_ms`.
- **Escape**: falla real del cambio (§11) cuya `unit` no fue elegida.
- `replay-report.json` (esquema `schemas/replay-report.schema.json`): `{"format": "criba-replay/1", "snapshot_sha256", "changes": [{"repo", "tested_sha", "t", "baseline_ms", "saved_ms", "selected": N, "universe": N, "real_failures": [claves], "escaped": [claves]}], "excluded": {motivo: N}, "totals": {"changes", "baseline_ms", "saved_ms", "saving_ratio", "real_failures", "escaped_failures", "changes_with_real_failure", "changes_with_escape", "escape_rate"}, "by_repo": {repo: mismos totales}}`. `saving_ratio = saved_ms / baseline_ms` y `escape_rate = changes_with_escape / changes_with_real_failure` (0 si el denominador es 0), ambos redondeados a 6 decimales.
- **Umbrales** sobre `snapshots/real/`, en total: `saving_ratio ≥ 0.20` y `escape_rate ≤ 0.10`.

## 14. Costo de la intermitencia [diseño]

- **Reintento interno**: job con `retry_ms`; su costo `retry_ms` se reparte entre las identidades fallidas de su intento 1.
- **Re-ejecución**: intento `m > 1` de una ejecución cuyo intento `m−1` tiene fallas; su costo = suma de `duration_ms` de los jobs de prueba no arrastrados del intento `m`, repartido entre las identidades fallidas de los jobs de prueba del intento `m−1`.
- **Reparto exacto**: costo `C` entre `k` identidades ordenadas: cada una recibe `C // k` y las primeras `C % k` reciben 1 ms más. Se atribuye a intermitencia la parte de las identidades intermitentes.
- `cost-report.json` (esquema `schemas/cost-report.schema.json`): `{"format": "criba-cost/1", "snapshot_sha256", "per_test": [{"repo", "unit", "name", "subtest", "variant", "retries", "reruns", "attributed_ms"}], "totals": {"retries", "reruns", "attributed_ms", "attributed_minutes"}}`. `retries` y `reruns` totales = número de reintentos y re-ejecuciones con al menos una identidad intermitente; `attributed_minutes = round(attributed_ms / 60000, 2)`.

## 15. Datos fijos [diseño]

- `fixtures/<lang>/fixtures.json`: por job, `repo`, `job_name`, `variant` y `partition`.
- `fixtures/go/<job_id>.log.xz`: logs reales completos de los jobs de auth 133354826021 (OrioleDB, fallas con subpruebas), 125959204220 (Multigres, falla), 138410421703 (OrioleDB, todo pasa) y 138410422301 (Postgres, falla antes de las pruebas). Dorado: `fixtures/go/<job_id>.golden.jsonl`, un registro por línea con `name, subtest, variant, result, duration_ms, unit`, en orden de aparición.
- `fixtures/exunit/<job_id>.log.xz`: logs reales de realtime 141613741501 (reintento que pasa), 135988439684 (reintento que falla), 140462596528 (reintento inconcluso) y uno sin fallas de la misma ejecución que 141613741501. Dorado con `name, subtest, variant, partition, result, retry_attempt, inferred, unit`.
- Los dorados no se generan con el parser de criba: se escriben con una extracción independiente de una sola vez (comandos `grep`/`sed` documentados en `fixtures/README.md`) y se revisan contra el log.
- `fixtures/synthetic/snapshot/`: historial sintético en formato `criba-snapshot/1` con los nombres de repositorio y de job de `criba.toml`, generado por `fixtures/synthetic/generate.py` (determinista, sin azar) con logs en formato Go y ExUnit reales. Siembra, en ambos repos: intermitentes por `same_commit`, por `rerun_pass` y por `retry_pass`; fallas deterministas (fallan siempre en todas las variantes); fallas solo de una variante (fallan siempre en ella y pasan en las demás); un job cancelado y un job con falla masiva cuyas fallas no deben contar. `fixtures/synthetic/seeded.json` lista el conjunto exacto de identidades intermitentes sembradas y las demás categorías.

## 16. Verificación de criterios [diseño]

| Criterio | Script (`verify/`) | Pasa si |
| --- | --- | --- |
| C1, C2 | (red) lo decide el checker de K1 corriendo `download` dos veces sobre la ejecución más reciente de cada repo | 0 y manifiesto completo; segunda vez `new == 0`; sin token o sin red, 77 |
| C3 | `compare_golden.py go [DIR]` (por defecto `fixtures/go`; corre `criba parse-log` por cada log con los metadatos de `DIR/fixtures.json`) | 0 si coincide exacto, 1 si no |
| C4 | `compare_golden.py exunit [DIR]` | ídem |
| C5 | `check_seeded.py [DIR]` (por defecto `fixtures/synthetic`; corre `normalize` y `detect` sobre `DIR/snapshot`) | conjunto marcado = sembrado en `DIR/seeded.json` |
| C6 | `validate_schema.py <esquema> <json>` con `jsonschema_lite.py` (subconjunto de JSON Schema 2020-12: `type`, `properties`, `required`, `items`, `enum`, `const`, `minimum`, `minItems`, `pattern`, `additionalProperties`) | 0 |
| C7 | `check_evidence.py <normalized> <flaky-report>` | 0 evidencias falsas y 0 marcadas sin evidencia |
| C8 | `make accept` corre `criba run` sobre `snapshots/real` y valida los dos informes | 0 |
| C9 | `check_selection.py <normalized> <selections>` | todas las reglas en todos los cambios |
| C10 | `recompute_replay.py <replay-report>` | totales exactos y umbrales de §13 |
| C11 | `check_no_leak.py <snapshot>` | selecciones idénticas al truncar en 3 instantes (cuartiles de `t`) |
| C12 | `recompute_cost.py <normalized> <flaky-report> <cost-report>` | coincide exacto |
| C13 | `check_offline.py <snapshot>` | dos corridas de `criba run` bajo `unshare -cn` dan los mismos SHA-256; 77 si `unshare -cn true` falla |
| C14 | `make accept` | imprime una línea por criterio, `PASS C<n>`, `FAIL C<n>: <motivo>` o `SKIP C<n>: 77`, para C3–C13 y luego C14 con el pico de memoria; sale con 0 solo si no hay `FAIL` |

`make accept` corre `/usr/bin/time -v -o out/accept.time python3 verify/accept.py` y después `python3 verify/peak_rss.py out/accept.time 1048576`, que lee `Maximum resident set size (kbytes)` y pasa si es ≤ 1048576 KiB (1 GiB). C15 no es mecánico y no entra en el pasa/falla.

## 17. Decisiones cerradas

Cada decisión delegada en `decisiones_delegadas_al_k0` y las que abrió el diseño. Una línea de decisión y una de razón.

**D1. Lenguaje.**
Decisión: Python ≥ 3.12 solo con biblioteca estándar; Go y ExUnit solo se parsean.
Razón: está instalado (3.14.10), no exige instalar nada, la vacante lo lista y es lo más rápido de construir.

**D2. Arquitectura y almacenamiento.**
Decisión: instantánea `criba-snapshot/1` de objetos inmutables (JSON y logs `.log.xz`) con manifiesto SHA-256; modelo normalizado en JSONL ordenado; informes JSON con esquema.
Razón: texto ordenado da bytes reproducibles (C13) sin SQLite, cuyo archivo no garantiza bytes idénticos, y todo cabe en memoria.

**D3. Orden de fases.**
Decisión: dos K: K1 ingesta (descarga, parsers, normalización, instantánea real congelada) y K2 análisis (sintético, detección, evidencia, costo, selección, reproducción, flujo sin red, comando único).
Razón: K2 no se puede medir sin datos ciertos; dos cierres es el mínimo que aísla la ingesta.

**D4. Repositorios y ventana.**
Decisión: `supabase/auth` (`test.yml`) y `supabase/realtime` (`tests.yml`); instantánea congelada con auth en `[2026-11-02, 2026-11-30)` y realtime en `[2026-11-23, 2026-11-30)`; `download` acepta cualquier ventana.
Razón: entre sep y nov la API dio 720 ejecuciones de auth (197 fallidas, 16 re-ejecutadas) y más de 1000 de realtime (155 fallidas, 123 re-ejecutadas), con fallas reales en logs; realtime cuesta unas 25 solicitudes por ejecución, y 7 días caben en una hora de cuota.

**D5. Tamaño y contenido de la instantánea versionada.**
Decisión: instantánea reducida por `freeze` (§5.4: logs reducidos en xz y listas de jobs sin `steps`), máximo 30 MiB.
Razón: un log de Go completo pesa ~950 KB (96 KB en xz) y reducido ~33 KB en xz; los logs completos de la ventana pasarían de 40 MB.

**D6. Mapeo cambio-prueba.**
Decisión: reglas `run_all`, estructural (Go: paquete y dependientes por imports; ExUnit: espejo `lib→test` y referencias de módulo), co-falla histórica y herencia de la base de un PR (archivos de una base aún no verificada y unidades que ya fallaron en la base), sobre un árbol de referencia anterior a la ventana.
Razón: es local y barato; el árbol anterior a la ventana no filtra datos futuros, y la co-falla cubre lo que la estructura no ve. La herencia de la base se añadió el 3 dic 2026: el commit de fusión de un PR también prueba el código de su base, y el PR `7c7f978e` de auth dejó escapar `TestOtp`, roto por su base `004f767f`, cuyos jobs no habían terminado en `t`.

**D7. Prueba de intermitencia.**
Decisión: regla determinista: al menos una inversión fail/pass con mismo `tested_sha` y variante (`min_distinct_commits = 1`), excluyendo jobs con falla masiva (> 20 fallas); sin intervalo binomial.
Razón: una inversión con el mismo código y la misma variante prueba no determinismo; con 1–3 corridas por commit un intervalo no tiene potencia; es la regla de Trunk y de Harness.

**D8. Falla real e identidad.**
Decisión: identidad `(repo, unit, name, subtest, variant)` sin partición; falla real = fail sin ningún pass en el mismo cambio y variante, y que la prueba no esté marcada como intermitente en ninguna variante.
Razón: la variante separa fallas de configuración de la intermitencia; la partición es solo reparto. La exclusión por intermitencia en cualquier variante se añadió el 3 dic 2026, después de ver el resultado: `TestWatchNotify` falló una sola vez en `multigres` (PR `b8c578f4`) y pasó en las otras variantes del mismo commit, y con la variante como parte de la identidad contaba como falla real aunque la prueba es intermitente en `postgres`. La detección (§10) y el costo (§14) siguen por variante.

**D9. Unidad de ahorro.**
Decisión: Go, milisegundos de paquete del log; ExUnit, tiempo de suite por variante repartido por igual entre archivos de prueba del universo.
Razón: Go imprime duración por paquete; ExUnit sin `--trace` solo da el tiempo de la partición.

**D10. Umbrales.**
Decisión: `saving_ratio ≥ 0.20`, `escape_rate ≤ 0.10` y pico de memoria residente ≤ 1 GiB.
Razón: menos de 20 % no justifica seleccionar; más de un cambio fallido de cada diez escapado no es seguro; los datos ocupan decenas de MB y 1 GiB deja margen sin ocultar una fuga.

**D11. Aislar la red y medir memoria.**
Decisión: `unshare -cn` (util-linux 2.42.4) para C13 y GNU time 1.10 `-v` para C14.
Razón: `unshare -cn` funciona sin privilegios aquí (solo `lo`, conexión externa da ENETUNREACH) y conserva el uid; `time -v` da `Maximum resident set size` sin instalar nada.

**D12. Sintético y dorados.**
Decisión: generador determinista en `fixtures/synthetic/` con verdad sembrada; dorados de logs reales escritos con extracción independiente del parser.
Razón: la verdad no puede venir del código que se mide.

**D13. Canceladas, `action_required` y truncados.**
Decisión: jobs cancelados, arrastrados, sin log, sin resultados o truncados no son observación; `action_required` sin jobs queda solo en metadatos; reintento sin pruebas (`There are no tests to run`) es inconcluso.
Razón: ninguno de ellos ejecutó la prueba completa, y contarlos inventaría pases o fallas.

**D14. Salida para agentes de IA.**
Decisión: no se añade una salida aparte; los informes JSON con esquema versionado son la interfaz para agentes.
Razón: ya son legibles por máquina y validados; otra salida es alcance sin criterio.

**D15. Huecos de la investigación.**
Decisión: volumen medido (D4); `run_tests_with_retry.sh` leído (§8.2); `supabase/storage` fuera de alcance; el proceso de entrevista no afecta al producto y queda sin dato.
Razón: solo los dos primeros cambian el diseño.

**D16. Token.**
Decisión: `download` lee solo `GITHUB_TOKEN`; sin él sale con 77. Los checkers lo toman de `GITHUB_TOKEN` o de `gh auth token`.
Razón: sin token la cuota es 60 solicitudes por hora, inservible.

**D17. Archivos cambiados.**
Decisión: del commit probado que imprime `actions/checkout`: `compare base...head` en PR y `commits/{sha}` en push; ≥ 300 archivos → `run_all`.
Razón: en PR el CI prueba el commit de fusión, así que el cambio real es todo el PR, no su último commit.

**D18. Licencia.**
Decisión: MIT, repositorio público.
Razón: la idea exige código abierto y el repositorio es evidencia pública para la vacante.

**D19. Comando de chequeo.**
Decisión: `make check` = `python3 -m compileall -q criba verify` más `python3 -m unittest discover -s tests -t .` si hay tests.
Razón: no hay formateador ni verificador de tipos instalado y no se instala nada; en K0 todavía no hay tests.

**D20. Independencia de los verificadores.**
Decisión: `verify/` nunca importa `criba`.
Razón: C7, C10 y C12 piden recalcular de forma independiente.

**D21. Checkers.**
Decisión: los checkers de K leen salidas crudas, corren los scripts de `verify/` y además los alteran en copias temporales para comprobar que fallan.
Razón: un script de verificación que no puede fallar no verifica nada.

## 18. Contradicciones resueltas

- La idea pide resultados "por prueba" en ExUnit, pero los logs de realtime solo nombran las fallidas [hecho]. Se registra cada intento de cada prueba que aparece, más pases inferidos (§8.2); los pases no nombrados no se registran. El límite va en LIMITATIONS.md.
- C14 pide un comando único de criterios y el método pide un comando único de chequeo que corre los tests. Son dos: `make check` (kiln y CI) y `make accept` (criterios).
- El método menciona un archivo de evidencia por K; los formatos de kiln no lo piden de los mini sprints. Lo produce el cierre de K, no un prompt.
- La investigación suponía `go test -v` con duración por prueba en todos los jobs: es cierto, pero el job Postgres de auth corre además linters en paralelo (`make -j release-test`) y `-failfast` [hecho]; el parser trabaja por línea y las pruebas no ejecutadas por `-failfast` no se registran.
