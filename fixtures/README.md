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

`go/golden.sh ID VARIANTE` (GNU sed, grep y awk, `LC_ALL=C`) quita el BOM, la marca de tiempo y las secuencias ANSI; se queda con las líneas de resultado (`--- PASS|FAIL|SKIP: <nombre> (<s>s)`, o sin la duración cuando GitHub enmascaró el final de la línea como secreto: `--- PASS: TestExtractBearerTokenCaseInsensitive/***` aparece en los tres logs con pruebas y da `duration_ms` null) y las de paquete (`ok`/`FAIL` del módulo con duración); y asigna a cada resultado el paquete de la siguiente línea de paquete. Los resultados sin línea de paquete al final se descartan. Escapa `"` y `\` de los nombres (hay subpruebas como `TestParse/vuln_"01"_is_malformed`).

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
| LC_ALL=C grep -E '^[[:space:]]*--- (PASS|FAIL|SKIP): [^ ]+( \([0-9]+\.[0-9]+s\))?$|^(ok|FAIL)[[:space:]]+github\.com/supabase/auth[^[:space:]]*[[:space:]]+[0-9.]+s$' \
| LC_ALL=C awk -v variant="$2" -v mod="github.com/supabase/auth" '
  BEGIN { n = 0 }
  $1 == "---" {
    result = tolower(substr($2, 1, length($2) - 1)); name = $3
    gsub(/[\\"]/, "\\\\&", name)
    ms = ($4 == "") ? "null" : int(substr($4, 2, length($4) - 3) * 1000 + 0.5)
    slash = index(name, "/")
    subtest = slash ? "\"" substr(name, slash + 1) "\"" : "null"
    head[n] = "{\"duration_ms\":" ms ",\"name\":\"" name "\",\"result\":\"" result "\",\"subtest\":" subtest ",\"unit\":\""
    tail[n++] = "\",\"variant\":\"" variant "\"}"
    next
  }
  {
    unit = ($2 == mod) ? "." : substr($2, length(mod) + 2)
    for (i = 0; i < n; i++) print head[i] unit tail[i]
    n = 0
  }' > "fixtures/go/$1.golden.jsonl"
```

Resultado: 2542, 2482, 2580 y 0 registros. El de 138410422301 está vacío.

### Revisión contra el log

- El número de registros de cada dorado es igual al número de líneas del log que contienen `--- (PASS|FAIL|SKIP): ` (`grep -cE`), así que ningún resultado quedó sin paquete.
- Cada log de las pruebas tiene una línea `--- PASS: TestExtractBearerTokenCaseInsensitive/***`, donde GitHub enmascaró un secreto y se comió la duración. Es un registro con ese nombre, `subtest` `***` y `duration_ms` null (§8.1; ver `LIMITATIONS.md`).
- Fallas, comparadas a mano con el log: en 133354826021, `TestWatchNotify` (10.04 s), `TestWatchNotify/PollerFallbackOnAddDirError` (9.62 s) y `TestWatchNotify/EndToEnd` (0.04 s), en `internal/reloader` (`FAIL github.com/supabase/auth/internal/reloader 11.778s`); en 125959204220, `TestWatchNotify` (0.51 s) y `TestWatchNotify/BrokenWatcher` (0.02 s), en `internal/reloader`. 138410421703 no tiene `fail`.
- 138410422301 corre `make -j4 release-test`: `staticcheck` falla con `exit code 2` antes de cualquier `go test`, y el log no tiene líneas de resultado.

## `exunit/`: logs reales de `supabase/realtime`

| job | `job_name` | variante | partición | qué cubre |
| --- | --- | --- | --- | --- |
| 141613741501 | `Tests (orioledb17 - Partition 4)` | `orioledb17` | 4 | reintento que pasa |
| 135988439684 | `Tests (pg15 - Partition 1)` | `pg15` | 1 | reintento que falla |
| 140462596528 | `Tests (pg17 - Partition 4)` | `pg17` | 4 | reintento inconcluso (`There are no tests to run`), falla con `Parameters:` |
| 141613741734 | `Tests (orioledb17 - Partition 3)` | `orioledb17` | 3 | sin fallas; misma ejecución (46347684108) que 141613741501 |

Los metadatos de cada job están en `exunit/fixtures.json`. 141613741501 y 141613741734 son de la ejecución 46347684108, intento 1; 135988439684 es de la ejecución 44645950905 y 140462596528 de la 45986275110, ambas en el intento 1.

### Descarga (2 dic 2026)

```sh
mkdir -p /tmp/k104dl
for id in 141613741501 135988439684 140462596528 141613741734; do
  gh api --allow-escape-sequences "repos/supabase/realtime/actions/jobs/$id/logs" > "/tmp/k104dl/$id.log"
done
for id in 141613741501 135988439684 140462596528 141613741734; do
  xz -9e -k -c "/tmp/k104dl/$id.log" > "fixtures/exunit/$id.log.xz"
done
```

SHA-256 de los logs sin comprimir:

```
60f800a5106a7a803df5a97962e250b6632c0688d80478c35c2ff908b4ae93b5  135988439684.log
e037a39bddec0d28a7d8f1ec5b2a9ccce1887da094f4e6ab5b4f759133b29b2a  140462596528.log
52656ccbb73e319fd0158143f66a266fbc5e6e8c2a19b7067db523b8146877d0  141613741501.log
a59e2cb786a44ef8032da126d9ecafc2ac8314d95742409e9807068fc67a383f  141613741734.log
```

### Dorados

`exunit/golden.sh ID VARIANTE PARTICIÓN` (GNU sed y awk, `LC_ALL=C`) quita el BOM, el retorno de carro, la marca de tiempo y las secuencias ANSI, y en una sola pasada de awk:

- parte el log en intento 1 e intento 2 por la línea `retrying only the failed tests`;
- toma cada cabecera de falla `N) test ... (Módulo)` (o `N) Módulo: failure on setup_all callback`), con `Parameters:` de la línea siguiente como `subtest` y la primera línea `test/...exs:N` del bloque como `unit`; el bloque se cierra en `Finished in` o en la línea de resumen, así que la salida registrada después no cuenta;
- escribe las fallas del intento 1 (`retry_attempt` 1); si el intento 2 imprime `There are no tests to run` o `Retry selected no tests`, nada más; si no, las fallas del intento 2 (`retry_attempt` 2) y, si el intento 2 tiene línea de resumen, un `pass` inferido con `retry_attempt` 2 por cada falla del intento 1 que no reaparece.

Cada intento de cada prueba es un registro aparte, en orden de aparición (las inferidas van en la línea del resumen del intento 2, después de las fallas de ese intento).

```sh
sh fixtures/exunit/golden.sh 141613741501 orioledb17 4
sh fixtures/exunit/golden.sh 135988439684 pg15 1
sh fixtures/exunit/golden.sh 140462596528 pg17 4
sh fixtures/exunit/golden.sh 141613741734 orioledb17 3
```

Contenido de `exunit/golden.sh`:

```sh
#!/bin/sh
# Independent golden extraction (fixtures/README.md). Usage, from the repository root: golden.sh JOB_ID VARIANT PARTITION
xz -dc "fixtures/exunit/$1.log.xz" \
| LC_ALL=C sed -E '1s/^\xEF\xBB\xBF//; s/\r$//; s/^[^ ]+Z //; s/\x1B\[[0-9;?]*[A-Za-z]//g' \
| LC_ALL=C awk -v variant="$2" -v partition="$3" '
  function esc(s) { gsub(/[\\"]/, "\\\\&", s); return s }
  function rec(i, result, attempt, inferred) {
    sub_ = (subtest[i] == "") ? "null" : "\"" esc(subtest[i]) "\""
    return "{\"inferred\":" inferred ",\"name\":\"" esc(name[i]) "\",\"partition\":" partition \
      ",\"result\":\"" result "\",\"retry_attempt\":" attempt ",\"subtest\":" sub_ \
      ",\"unit\":\"" esc(unit[i]) "\",\"variant\":\"" variant "\"}"
  }
  BEGIN { att = 1; n = 0; open = 0 }
  att == 1 && /retrying only the failed tests/ { att = 2; open = 0; next }
  att == 2 && (/There are no tests to run/ || /Retry selected no tests/) { inconclusive = 1; open = 0; next }
  /^ +[0-9]+\) (doc)?test .* \([A-Za-z0-9_.]+\)$/ {
    line = $0; sub(/^ +[0-9]+\) /, "", line)
    module = line; sub(/.* \(/, "", module); sub(/\)$/, "", module)
    title = substr(line, 1, length(line) - length(module) - 3)
    n++; name[n] = module " " title; subtest[n] = ""; unit[n] = "?"; attempt[n] = att
    open = 1; hdr = NR; want_unit = 1; next
  }
  /^ +[0-9]+\) [A-Z][A-Za-z0-9_.]*: failure on setup_all callback/ {
    module = $2; sub(/:$/, "", module)
    n++; name[n] = module " setup_all"; subtest[n] = ""; unit[n] = "?"; attempt[n] = att
    open = 1; hdr = NR; want_unit = 0; next
  }
  /^Finished in / { open = 0; next }
  /^([0-9]+ doctests?, )?[0-9]+ tests?, [0-9]+ failures?/ { open = 0; if (att == 2) done2 = 1; next }
  open && NR == hdr + 1 && /^ +Parameters: / { p = $0; sub(/^ +Parameters: /, "", p); subtest[n] = p; next }
  open && want_unit && /^ +test\/[^ ]+\.exs:[0-9]+$/ { u = $0; sub(/^ +/, "", u); sub(/:[0-9]+$/, "", u); unit[n] = u; want_unit = 0 }
  END {
    for (i = 1; i <= n; i++) if (attempt[i] == 1) print rec(i, "fail", 1, "false")
    if (inconclusive) exit
    for (i = 1; i <= n; i++) if (attempt[i] == 2) { print rec(i, "fail", 2, "false"); again[name[i] SUBSEP subtest[i] SUBSEP unit[i]] = 1 }
    if (!done2) exit
    for (i = 1; i <= n; i++) {
      k = name[i] SUBSEP subtest[i] SUBSEP unit[i]
      if (attempt[i] == 1 && !(k in again) && !(k in passed)) { print rec(i, "pass", 2, "true"); passed[k] = 1 }
    }
  }' > "fixtures/exunit/$1.golden.jsonl"
```

Resultado: 2, 2, 1 y 0 registros.

### Revisión contra el log

- 141613741501: intento 1 con una falla, `test regional broadcasting untagged broadcasts fan out across regions (Realtime.GenRpcPubSubTest)` en `test/realtime/gen_rpc_pub_sub_test.exs:124`, seguida de la salida registrada de la prueba; resumen `1 doctest, 651 tests, 1 failure (35 excluded)`. El intento 2 imprime `1 test, 0 failures` y `Retry passed`: dorado = la falla y su `pass` inferido.
- 135988439684: la misma falla de `Realtime.PresenceTest` (`test/realtime/presence_test.exs:434`) en los dos intentos; el intento 2 imprime `1 test, 1 failure` y `Retry also failed`: dorado = dos `fail`, intento 1 y 2.
- 140462596528: una falla de `Realtime.Tenants.AuthorizationTest` con `Parameters: %{authorize_function: false}` (`test/realtime/tenants/authorization_test.exs:420`); el intento 2 imprime `There are no tests to run` y `Retry selected no tests`: dorado = solo el `fail` del intento 1.
- 141613741734: `18 doctests, 916 tests, 0 failures (1 excluded)` y sin reintento: dorado vacío.
- Ningún log tiene fallas de `setup_all` ni de doctests.

## Comparación

```sh
python3 verify/compare_golden.py go
python3 verify/compare_golden.py exunit
```

## `synthetic/`: historial sintético con verdad sembrada (C5)

`synthetic/generate.py` escribe `synthetic/snapshot/` (formato `criba-snapshot/1`, con `criba.snapshot`) y `synthetic/seeded.json`. No usa azar ni reloj: los SHA son SHA-1 de etiquetas fijas, los ids son contadores y las horas salen de una base fija. Para regenerar en el sitio:

```sh
python3 fixtures/synthetic/generate.py            # o: generate.py OUT, escribe OUT/snapshot y OUT/seeded.json
```

Cubre `supabase/auth` (jobs `Test / Postgres|OrioleDB|Multigres`, logs de `go test -v`) y `supabase/realtime` (jobs `Tests (pg15|pg17|orioledb17 - Partition 1|2)`, logs de ExUnit con puntos, bloques `N) test`, resumen y reintento de `run_tests_with_retry.sh`), con líneas de `actions/checkout` (push y PR con commit de fusión), objetos `changes/` y `tree/`, un job que no es de prueba por ejecución y jobs arrastrados en las re-ejecuciones. Las particiones de ExUnit reparten los archivos de prueba ordenados en round-robin.

Casos sembrados, cada uno en su propio commit probado:

| categoría | auth (Go) | realtime (ExUnit) |
| --- | --- | --- |
| `flaky`, `same_commit` | `TestWatchNotify` y `TestWatchNotify/EndToEnd` en `orioledb`: dos ejecuciones del mismo commit de fusión, falla en la primera | `RealtimeChannelTest` "join with an expired token" con `Parameters: %{adapter: :gen_rpc}` en `pg17` |
| `flaky`, `rerun_pass` | `TestTokenRefreshConcurrent` en `postgres`: el intento 2 de la ejecución pasa | `PresenceTest` "presence diff" en `pg15`: el reintento interno falla, el intento 2 pasa |
| `flaky`, `retry_pass` | — | `GenRpcPubSubTest` "untagged broadcasts" en `orioledb17`: el reintento interno pasa |
| `deterministic` | `TestFindUserByEmail` falla en las tres variantes y otra vez en la re-ejecución; `TestLoadGlobal` falla una vez por variante y no vuelve a correr en ese commit (no es intermitente) | `MessagesTest` "delete_old_messages" falla en las tres variantes, en el reintento y en la re-ejecución |
| `variant_only` | `TestMFAVerify` solo en `multigres` (también en la re-ejecución) | `ConnectTest` "starts replication" solo en `orioledb17` |
| `ignored` | 22 fallas de nivel superior de `internal/api` en `postgres` (`mass_failure`) y `TestHookTimeout` en un job `OrioleDB` cancelado; la re-ejecución pasa | 22 fallas en `pg15` partición 2 (`mass_failure`, el reintento pasa) y `PresenceTest` "track with metadata" en un job `pg17` cancelado; la re-ejecución pasa |

Las identidades de `ignored` fallan solo en jobs no utilizables y aprueban después en el mismo commit y variante: si esos jobs contaran, serían intermitentes. La verdad de `seeded.json` está escrita a mano en el generador; no la calcula criba. `tests/test_synthetic.py` comprueba que regenerar da los mismos bytes y que cada identidad sembrada aparece en `results.jsonl` de `normalize`.
