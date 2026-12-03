# Changelog

Cambios y decisiones de criba por versión, en términos del producto.

## [Sin publicar]

### Añadido
- Contrato del producto (`vault/CONTRACT.md`): instantánea `criba-snapshot/1`, parsers de Go y ExUnit, identidad de prueba con variante de base de datos, detección de intermitencia por inversión en el mismo commit, selección estructural con co-falla, reproducción temporal sin datos futuros y costo de la intermitencia.
- Fuentes con revisión fijada (`vault/RESEARCH.md`).
- Comando de chequeo `make check` y CI que lo corre.
- `download` guarda, además de ejecuciones, jobs y logs, los archivos cambiados de cada commit probado (`changes/<tested_sha>.json`, leído de las líneas de `actions/checkout` del log) y el índice del árbol de referencia (`tree/<ref_sha>.json`, derivado del tarball sin guardarlo).
- Comando `freeze`: copia una instantánea reduciendo cada log a las líneas que leen los parsers, byte a byte y en orden, y quitando de cada lista de jobs el campo `steps`, que criba no lee.
- Parser de `go test -v` y comando `parse-log --lang go`: resultados por prueba y subprueba con su paquete y duración (sin duración en las líneas que GitHub enmascaró como secreto), duración por paquete y marcas `truncated`, `no_test_results` y `mass_failure`; tolera marca de tiempo, BOM, secuencias ANSI y salida de linters intercalada.
- Comando `normalize`: escribe `runs.jsonl`, `jobs.jsonl`, `results.jsonl`, `changes.jsonl`, `tree.json` y `snapshot.json` leyendo la instantánea solo por su manifiesto y comprobando el SHA-256 de cada objeto; variante y partición del nombre del job, commit probado del log, marcas de job de §7 y aprobados inferidos entre jobs de ExUnit del mismo commit, variante y partición.
- Datos fijos de Go: cuatro logs reales de `supabase/auth` con dorados escritos por una extracción independiente (`fixtures/README.md`) y `verify/compare_golden.py` para compararlos con `parse-log`.
- Instantánea real congelada `snapshots/real/`: `supabase/auth` (2026-11-02 a 2026-11-30) y `supabase/realtime` (2026-11-23 a 2026-11-30), reducida por `freeze`, con su prueba `tests/test_real_snapshot.py`.

### Decisiones
- Python con solo la biblioteca estándar.
- Repositorios `supabase/auth` y `supabase/realtime`; instantánea congelada de noviembre de 2026.
- Umbrales: ahorro ≥ 20 % del tiempo de pruebas, escape ≤ 10 % de los cambios con falla real, memoria ≤ 1 GiB.
