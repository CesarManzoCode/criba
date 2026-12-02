# Datos fijos

Datos versionados que deciden los criterios C3 y C4 (`vault/CONTRACT.md` §15, §16). Los dorados **no** salen del parser de criba: se escribieron una sola vez con la extracción independiente de abajo y se revisaron contra el log.

## `go/`: logs reales de `supabase/auth`

| job | `job_name` | variante | qué cubre |
| --- | --- | --- | --- |
| 133354826021 | `Test / OrioleDB` | `orioledb` | fallas con subpruebas (`TestWatchNotify`) |
| 125959204220 | `Test / Multigres` | `multigres` | falla |
| 138410421703 | `Test / OrioleDB` | `orioledb` | todo pasa |
| 138410422301 | `Test / Postgres` | `postgres` | falla antes de las pruebas (`staticcheck`), sin resultados |

Los metadatos de cada job están en `go/fixtures.json`.

### Descarga (2 dic 2026)

Desde la raíz del repositorio, en un directorio vacío fuera de él:

```sh
mkdir -p /tmp/k103dl
for id in 133354826021 125959204220 138410421703 138410422301; do
  gh api --allow-escape-sequences "repos/supabase/auth/actions/jobs/$id/logs" > "/tmp/k103dl/$id.log"
done
```

Se descargaron además con el cliente de criba (`criba.github.Client.get_log`, con `GITHUB_TOKEN="$(gh auth token)"`) y `cmp` no mostró diferencias con los de `gh api`. Los logs se guardan sin alterar, comprimidos:

```sh
for id in 133354826021 125959204220 138410421703 138410422301; do
  xz -9e -k -c "/tmp/k103dl/$id.log" > "fixtures/go/$id.log.xz"
done
```

SHA-256 de los logs sin comprimir:

```
0ce46c730d1ebb92d8614c9574596c697a831432a216a6c648fc386f012ec430  125959204220.log
a0f324461a5aea9f65b86f79cb86348f049afc502b7e7f96bdc48e99c69bb147  133354826021.log
c5c0a93bc1f1401628e2ec79801d169d55380bd9e4836ff37c8c30c51c1f8f68  138410421703.log
2ee76415c259b2ca6594e791622dfa2a94427e96d793798787b772089c9c022f  138410422301.log
```

### Dorados

`go/golden.sh ID VARIANTE` (GNU sed, grep y awk, `LC_ALL=C`) quita el BOM, la marca de tiempo y las secuencias ANSI; se queda con las líneas de resultado (`--- PASS|FAIL|SKIP: <nombre> (<s>s)`) y las de paquete (`ok`/`FAIL` del módulo con duración); y asigna a cada resultado el paquete de la siguiente línea de paquete. Los resultados sin línea de paquete al final se descartan. Escapa `"` y `\` de los nombres (hay subpruebas como `TestParse/vuln_"01"_is_malformed`).

```sh
sh fixtures/go/golden.sh 133354826021 orioledb
sh fixtures/go/golden.sh 125959204220 multigres
sh fixtures/go/golden.sh 138410421703 orioledb
sh fixtures/go/golden.sh 138410422301 postgres
```

Contenido de `go/golden.sh`:

```sh
#!/bin/sh
# Independent golden extraction (fixtures/README.md). Usage, from the repository root: golden.sh JOB_ID VARIANT
xz -dc "fixtures/go/$1.log.xz" \
| LC_ALL=C sed -E '1s/^\xEF\xBB\xBF//; s/^[^ ]+Z //; s/\x1B\[[0-9;?]*[A-Za-z]//g' \
| LC_ALL=C grep -E '^[[:space:]]*--- (PASS|FAIL|SKIP): [^ ]+ \([0-9]+\.[0-9]+s\)$|^(ok|FAIL)[[:space:]]+github\.com/supabase/auth[^[:space:]]*[[:space:]]+[0-9.]+s$' \
| LC_ALL=C awk -v variant="$2" -v mod="github.com/supabase/auth" '
  BEGIN { n = 0 }
  $1 == "---" {
    result = tolower(substr($2, 1, length($2) - 1)); name = $3
    gsub(/[\\"]/, "\\\\&", name)
    secs = substr($4, 2, length($4) - 3)
    slash = index(name, "/")
    subtest = slash ? "\"" substr(name, slash + 1) "\"" : "null"
    head[n] = "{\"duration_ms\":" int(secs * 1000 + 0.5) ",\"name\":\"" name "\",\"result\":\"" result "\",\"subtest\":" subtest ",\"unit\":\""
    tail[n++] = "\",\"variant\":\"" variant "\"}"
    next
  }
  {
    unit = ($2 == mod) ? "." : substr($2, length(mod) + 2)
    for (i = 0; i < n; i++) print head[i] unit tail[i]
    n = 0
  }' > "fixtures/go/$1.golden.jsonl"
```

Resultado: 2541, 2481, 2579 y 0 registros. El de 138410422301 está vacío.

### Revisión contra el log

- El número de registros de cada dorado es igual al número de líneas del log que contienen `--- (PASS|FAIL|SKIP)` y casan con la expresión de §8.1 (`grep -cE`), así que ningún resultado quedó sin paquete.
- Cada log de las pruebas tiene una línea `--- (PASS|FAIL|SKIP)` que **no** casa: `--- PASS: TestExtractBearerTokenCaseInsensitive/***`, donde GitHub enmascaró un secreto y se comió la duración. No es un registro (ver `LIMITATIONS.md`).
- Fallas, comparadas a mano con el log: en 133354826021, `TestWatchNotify` (10.04 s), `TestWatchNotify/PollerFallbackOnAddDirError` (9.62 s) y `TestWatchNotify/EndToEnd` (0.04 s), en `internal/reloader` (`FAIL github.com/supabase/auth/internal/reloader 11.778s`); en 125959204220, `TestWatchNotify` (0.51 s) y `TestWatchNotify/BrokenWatcher` (0.02 s), en `internal/reloader`. 138410421703 no tiene `fail`.
- 138410422301 corre `make -j4 release-test`: `staticcheck` falla con `exit code 2` antes de cualquier `go test`, y el log no tiene líneas de resultado.

## Comparación

```sh
python3 verify/compare_golden.py go
```
