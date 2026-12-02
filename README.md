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
| K1 | Ingesta: descarga, parsers Go y ExUnit, modelo normalizado, instantánea real congelada | pendiente |
| K2 | Análisis: intermitencia con evidencia, costo, selección, reproducción, flujo sin red | pendiente |

## Resultados

Todavía no hay resultados medidos. Se publican aquí al cerrar K2.

## Documentos

- Contrato y decisiones: [`vault/CONTRACT.md`](vault/CONTRACT.md)
- Fuentes: [`vault/RESEARCH.md`](vault/RESEARCH.md)
- Límites: [`LIMITATIONS.md`](LIMITATIONS.md)
- Cambios: [`CHANGELOG.md`](CHANGELOG.md)

Licencia MIT.
