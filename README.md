# criba

criba descarga el historial público de GitHub Actions de `supabase/auth` (Go) y `supabase/realtime` (Elixir), lo congela en una instantánea local y, sin red, extrae resultados por prueba de los logs, detecta pruebas intermitentes con evidencia verificable, elige para cada cambio el subconjunto de pruebas a correr y mide, reproduciendo el historial en orden temporal, cuánto tiempo de CI se ahorraría y cuántas fallas reales escaparían.

Es local, gratuito y de código abierto: Python 3.12+ con solo la biblioteca estándar, sin servicios de pago.

## Uso

```sh
make check                                   # compila y corre las pruebas
GITHUB_TOKEN=... python3 -m criba download --since 2026-11-23T00:00:00Z --until 2026-11-30T00:00:00Z --out data/snap
python3 -m criba freeze --from data/snap --out data/slim   # instantánea reducida, sin red
python3 -m criba run --snapshot snapshots/real --out out/real   # sin red
make accept                                  # todos los criterios sin red, con pico de memoria
```

## Estado

| Fase | Contenido | Estado |
| --- | --- | --- |
| K0 | Fundación: contrato, investigación, plan | terminada |
| K1 | Ingesta: descarga, parsers Go y ExUnit, modelo normalizado, instantánea real congelada | Cerrada |
| K2 | Análisis: intermitencia con evidencia, costo, selección, reproducción, flujo sin red | en curso |

### K1: instantánea real (`snapshots/real/`)

Conteos de objetos que lista `snapshots/real/manifest.json`:

| Repositorio | Ventana | Ejecuciones | Intentos (`run_attempt > 1`) | Jobs | Logs |
| --- | --- | --- | --- | --- | --- |
| `supabase/auth` | 2026-11-02 a 2026-11-30 | 165 | 173 (8) | 345 | 345 |
| `supabase/realtime` | 2026-11-23 a 2026-11-30 | 107 | 116 (9) | 2781 | 2404 |

Jobs son todos los de las listas de jobs de cada intento; logs son los de jobs de prueba ejecutados, reducidos por `freeze`. Las listas de jobs van sin el campo `steps` de cada job, que `freeze` quita. La instantánea pesa 21 551 209 bytes (20,55 MiB) en archivos.

## Resultados

### K1 (medidos en la verificación del cierre)

- `make check`: 105 pruebas, todas pasan.
- Los 8 criterios de salida de K1 pasan:
  - descarga real de ambos repositorios con manifiesto SHA-256 (C1);
  - segunda descarga sin objetos nuevos (C2);
  - salida 77 sin token o sin red;
  - parsers de Go (C3) y ExUnit (C4) iguales a sus dorados sobre los logs reales; la comparación falla con un dorado alterado;
  - `snapshots/real/` válida y con re-ejecuciones y reintentos internos;
  - `normalize` determinista sobre `snapshots/real/`.
- `snapshots/real/` pesa 21 551 209 bytes, bajo el tope de 30 MiB.

### K2: flujo completo sobre `snapshots/real/`

Una corrida de `python3 -m criba run --snapshot snapshots/real --out out/real` el 2 dic 2026, sobre la instantánea de `supabase/auth` (2026-11-02 a 2026-11-30) y `supabase/realtime` (2026-11-23 a 2026-11-30), con manifiesto `94ecef284ae5ee18583ef6b3519ce5f39e285f9b7ce455d3a2642ce70dbd962c`. Salió con 0 en 37,69 s.

- Pruebas intermitentes (`flaky-report.json`): 49 (2 de auth, 47 de realtime).
- Costo de la intermitencia (`cost-report.json`, `totals`): 84 reintentos internos y 3 re-ejecuciones con alguna prueba intermitente; 1 173 188 ms atribuidos (19,55 min).
- Reproducción (`replay-report.json`, `totals`):

| Cifra | Total | `supabase/auth` | `supabase/realtime` |
| --- | --- | --- | --- |
| Cambios reproducidos | 178 | 89 | 89 |
| Tiempo de pruebas sin selección (ms) | 411 753 177 | 41 455 077 | 370 298 100 |
| Tiempo ahorrado (ms) | 233 052 740 | 12 759 401 | 220 293 339 |
| `saving_ratio` | 0.566001 | 0.307789 | 0.594908 |
| Fallas reales | 14 | 7 | 7 |
| Fallas escapadas | 4 | 4 | 0 |
| Cambios con falla real | 5 | 3 | 2 |
| Cambios con escape | 2 | 2 | 0 |
| `escape_rate` | 0.4 | 0.666667 | 0.0 |

Cambios excluidos de la reproducción: 13 `no_first_attempt`, 11 `no_test_results`, 4 `cancelled`.

El ahorro pasa el umbral (`saving_ratio ≥ 0.20`); la tasa de escape no (`escape_rate ≤ 0.10`). En la misma corrida GNU time midió un pico de memoria residente de 1 814 168 KiB, por encima del tope de 1 GiB. Ambos resultados negativos están en `LIMITATIONS.md`. `make accept` no se corrió en este mini sprint.

## Documentos

- Contrato y decisiones: [`vault/CONTRACT.md`](vault/CONTRACT.md)
- Fuentes: [`vault/RESEARCH.md`](vault/RESEARCH.md)
- Límites: [`LIMITATIONS.md`](LIMITATIONS.md)
- Cambios: [`CHANGELOG.md`](CHANGELOG.md)

Licencia MIT.
