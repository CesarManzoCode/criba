# Changelog

Cambios y decisiones de criba por versión, en términos del producto.

## [Sin publicar]

### Añadido
- Contrato del producto (`vault/CONTRACT.md`): instantánea `criba-snapshot/1`, parsers de Go y ExUnit, identidad de prueba con variante de base de datos, detección de intermitencia por inversión en el mismo commit, selección estructural con co-falla, reproducción temporal sin datos futuros y costo de la intermitencia.
- Fuentes con revisión fijada (`vault/RESEARCH.md`).
- Comando de chequeo `make check` y CI que lo corre.

### Decisiones
- Python con solo la biblioteca estándar.
- Repositorios `supabase/auth` y `supabase/realtime`; instantánea congelada de noviembre de 2026.
- Umbrales: ahorro ≥ 20 % del tiempo de pruebas, escape ≤ 10 % de los cambios con falla real, memoria ≤ 1 GiB.
