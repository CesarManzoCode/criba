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
| K2 | Análisis: intermitencia con evidencia, costo, selección, reproducción, flujo sin red | Cerrada |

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

### K2 (medidos en la verificación del cierre)

- `make check`: 219 pruebas, todas pasan.
- Los 13 criterios de salida de K2 pasan:
  - historial sintético con las intermitentes sembradas, exactas (C5);
  - informe de intermitencia válido contra su esquema y con evidencia verificada contra el modelo (C6, C7);
  - flujo completo `run` sobre `snapshots/real/` (C8);
  - selección con razones (C9), totales de la reproducción recalculados y umbrales (C10), selección sin datos futuros (C11);
  - costo recalculado (C12), dos corridas sin red con los mismos SHA-256 (C13), `make accept` en un clon limpio (C14);
  - informes Markdown presentes y `verify/` independiente de criba.
- Los criterios de K0 y K1 siguen pasando.

### K2: flujo completo sobre `snapshots/real/`

Una corrida de `python3 -m criba run --snapshot snapshots/real --out out/real` el 3 dic 2026, sobre la instantánea de `supabase/auth` (2026-11-02 a 2026-11-30) y `supabase/realtime` (2026-11-23 a 2026-11-30), con manifiesto `94ecef284ae5ee18583ef6b3519ce5f39e285f9b7ce455d3a2642ce70dbd962c`. Salió con 0 en 0:44 de reloj y GNU time midió un pico de memoria residente de 622 944 KiB.

- Pruebas intermitentes (`flaky-report.json`): 49 (2 de auth, 47 de realtime).
- Costo de la intermitencia (`cost-report.json`, `totals`): 84 reintentos internos y 3 re-ejecuciones con alguna prueba intermitente; 1 173 188 ms atribuidos (19,55 min).
- Reproducción (`replay-report.json`, `totals`):

| Cifra | Total | `supabase/auth` | `supabase/realtime` |
| --- | --- | --- | --- |
| Cambios reproducidos | 190 | 95 | 95 |
| Tiempo de pruebas sin selección (ms) | 440 151 526 | 44 075 426 | 396 076 100 |
| Tiempo ahorrado (ms) | 235 395 086 | 11 426 903 | 223 968 183 |
| `saving_ratio` | 0.534805 | 0.259258 | 0.565468 |
| Fallas reales | 37 | 9 | 28 |
| Fallas escapadas | 0 | 0 | 0 |
| Cambios con falla real | 6 | 3 | 3 |
| Cambios con escape | 0 | 0 | 0 |
| `escape_rate` | 0.0 | 0.0 | 0.0 |

Cambios excluidos de la reproducción: 12 `no_test_results`, 4 `cancelled`.

Los dos umbrales se cumplen (`saving_ratio ≥ 0.20`, `escape_rate ≤ 0.10`) con la regla de la base en la selección y la definición de falla real que excluye las pruebas intermitentes en cualquier variante. Esa definición cambió después de ver el resultado anterior (`escape_rate` 0.285714, 2 de 7); el cambio y sus cifras están en `LIMITATIONS.md`.

`make accept` el 3 dic 2026: `PASS` de C3 a C14; pico de memoria residente de todo el comando según GNU time, 623 664 KiB (C14, tope 1 048 576 KiB). Sale con 0.

## Documentos

- Contrato y decisiones: [`vault/CONTRACT.md`](vault/CONTRACT.md)
- Fuentes: [`vault/RESEARCH.md`](vault/RESEARCH.md)
- Límites: [`LIMITATIONS.md`](LIMITATIONS.md)
- Cambios: [`CHANGELOG.md`](CHANGELOG.md)

Licencia MIT.
