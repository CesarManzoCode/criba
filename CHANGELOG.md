# Changelog

Cambios y decisiones de criba por versión, en términos del producto.

## [Sin publicar] — K2: análisis

### Añadido
- Historial sintético determinista `fixtures/synthetic/` (generador, instantánea versionada y `seeded.json`) con intermitentes por `same_commit`, `rerun_pass` y `retry_pass`, fallas deterministas, fallas de una sola variante y fallas de jobs cancelados o con falla masiva que no deben contar.
- Comando `detect`: escribe `flaky-report.json` (`criba-flaky/1`) con las identidades intermitentes y su evidencia `retry_pass`, `rerun_pass` o `same_commit`, tomada solo de jobs utilizables; cada evidencia cita las observaciones `pass` y `fail` que la sostienen. Acepta como `--normalized` la carpeta `normalized/` o la que la contiene.
- Esquema `schemas/flaky-report.schema.json` (JSON Schema 2020-12, todos los objetos cerrados).
- Verificadores sin dependencias: `verify/jsonschema_lite.py` (subconjunto de C6), `verify/validate_schema.py` y `verify/check_seeded.py` (C5: compara lo marcado con `seeded.json`).
- Comando `cost`: escribe `cost-report.json` (`criba-cost/1`) con los reintentos internos, las re-ejecuciones y los milisegundos atribuibles a cada prueba intermitente y en total, con el reparto exacto de §14 (`C // k` y 1 ms más a las primeras `C % k` identidades en orden). Esquema `schemas/cost-report.schema.json`.
- `verify/check_evidence.py` (C7): comprueba cada evidencia de `flaky-report.json` contra `results.jsonl` y `jobs.jsonl` sin usar el código del detector, e imprime las evidencias falsas y las pruebas marcadas sin evidencia.
- `verify/recompute_cost.py` (C12): recalcula el costo de forma independiente y lo compara exacto, por prueba y en totales.
- Comando `select`: escribe `selections.jsonl` con, para cada cambio en orden de `t`, el universo de unidades de prueba y las elegidas con sus razones (`run_all:<glob>`, `run_all:files_truncated`, `changed_package`, `imports:<dir>`, `changed_test_file`, `mirror:<archivo>`, `references:<Módulo>`, `cofailure:<archivo>`), usando solo los archivos cambiados, el índice de referencia y los jobs terminados antes de `t`. La función que decide un cambio rechaza cualquier dato posterior a `t`.
- `verify/check_selection.py` (C9): comprueba cada selección contra el modelo normalizado y `criba.toml` sin usar el código de criba, e imprime los cambios que incumplen alguna regla.

### Decisiones
- En cada entrada de `flaky`, `commits` es el número de `tested_sha` distintos con evidencia, y `fail_count` y `pass_count` cuentan todas las observaciones `fail` y `pass` de la identidad en jobs utilizables.
- Un `pass` en un intento anterior seguido de un `fail` en un intento posterior de la misma ejecución cuenta como `same_commit` (no es `rerun_pass`, pero sí es inversión en el mismo commit).
- `jsonschema_lite` rechaza el esquema si usa una palabra clave fuera del subconjunto, en vez de ignorarla.
- El costo cuenta los resultados de todos los jobs, tengan o no banderas: mide tiempo gastado por CI, no observaciones. Los jobs arrastrados no suman tiempo ni cuentan como reintento; un `duration_ms` nulo suma 0.
- En Go, solo los archivos `.go` cambiados eligen su paquete; un archivo de prueba (`_test.go`) elige su paquete pero no a sus dependientes, porque nadie lo importa.
- El universo toma las unidades de resultados de cualquier job terminado antes de `t`, tenga o no banderas; la co-falla cuenta solo fallas de jobs utilizables. `?` no es unidad.
- Un archivo renombrado se lee con su nombre nuevo y el anterior para `run_all` y las reglas estructurales; la co-falla compara solo el nombre nuevo.
- Un reintento o una re-ejecución sin identidades fallidas (por ejemplo, el intento anterior no tiene ningún `fail`) no reparte costo y no se cuenta.
- `per_test` del costo lista todas las identidades del informe de intermitencia, también las de costo 0.
- `check_evidence.py` cuenta una prueba como marcada sin evidencia si sus evidencias válidas cubren menos `tested_sha` distintos que `params.min_distinct_commits`.

## [Sin publicar] — K1: ingesta

### Añadido
- Comando `download`: baja de la API de GitHub las ejecuciones completadas de cada repositorio de `criba.toml` en una ventana, con todos sus intentos, sus listas de jobs y los logs de los jobs de prueba ejecutados, y los guarda como instantánea `criba-snapshot/1` con manifiesto SHA-256. Una segunda descarga de la misma ventana no vuelve a pedir objetos guardados y reporta 0 nuevos. Sin `GITHUB_TOKEN` o sin red sale con 77 antes de escribir nada.
- `download` guarda, además, los archivos cambiados de cada commit probado (`changes/<tested_sha>.json`, leído de las líneas de `actions/checkout` del log) y el índice del árbol de referencia (`tree/<ref_sha>.json`, derivado del tarball sin guardarlo).
- Comando `freeze`: copia una instantánea reduciendo cada log a las líneas que leen los parsers, byte a byte y en orden, y quitando de cada lista de jobs el campo `steps`, que criba no lee.
- Parser de `go test -v` y comando `parse-log --lang go`: resultados por prueba y subprueba con su paquete y duración (sin duración en las líneas que GitHub enmascaró como secreto), duración por paquete y marcas `truncated`, `no_test_results` y `mass_failure`; tolera marca de tiempo, BOM, secuencias ANSI y salida de linters intercalada.
- Parser de ExUnit y comando `parse-log --lang exunit`: un registro por intento de cada prueba nombrada; las fallas del primer intento que no reaparecen en el reintento interno cuentan como aprobado inferido, y un reintento que no corre pruebas marca el job `retry_inconclusive`.
- Comando `normalize`: escribe `runs.jsonl`, `jobs.jsonl`, `results.jsonl`, `changes.jsonl`, `tree.json` y `snapshot.json` leyendo la instantánea solo por su manifiesto y comprobando el SHA-256 de cada objeto; variante y partición del nombre del job, commit probado del log, marcas de job de §7 y aprobados inferidos entre jobs de ExUnit del mismo commit, variante y partición. Dos corridas dan los mismos bytes.
- Datos fijos de Go y ExUnit: cuatro logs reales de `supabase/auth` y cuatro de `supabase/realtime` con dorados escritos por una extracción independiente (`fixtures/README.md`), y `verify/compare_golden.py` para compararlos con `parse-log`.
- Instantánea real congelada `snapshots/real/`: `supabase/auth` (2026-11-02 a 2026-11-30) y `supabase/realtime` (2026-11-23 a 2026-11-30), reducida por `freeze`, con su prueba `tests/test_real_snapshot.py`.

### Decisiones
- Las líneas citadas (`log_line`) se cuentan sobre el log reducido por `freeze`, para que una instantánea completa y su versión congelada den el mismo modelo.
- La duración de una línea de resultado de Go es opcional: las líneas enmascaradas por GitHub se registran con el nombre impreso y sin duración.
- `freeze` también reduce las listas de jobs, para que la instantánea real quepa en el tope de 30 MiB sin cambiar las ventanas.
- Un cambio sin lista de archivos de la API queda con `files` vacío y marcado `files_truncated`.

## [Sin publicar] — K0: fundación

### Añadido
- Contrato del producto (`vault/CONTRACT.md`): instantánea `criba-snapshot/1`, parsers de Go y ExUnit, identidad de prueba con variante de base de datos, detección de intermitencia por inversión en el mismo commit, selección estructural con co-falla, reproducción temporal sin datos futuros y costo de la intermitencia.
- Fuentes con revisión fijada (`vault/RESEARCH.md`).
- Comando de chequeo `make check` y CI que lo corre.

### Decisiones
- Python con solo la biblioteca estándar.
- Repositorios `supabase/auth` y `supabase/realtime`; instantánea congelada de noviembre de 2026.
- Umbrales: ahorro ≥ 20 % del tiempo de pruebas, escape ≤ 10 % de los cambios con falla real, memoria ≤ 1 GiB.
