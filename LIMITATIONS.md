# Límites de criba

Lo que criba no demuestra. Ningún otro archivo repite esta lista.

- **Solo dos repositorios y una ventana corta.** Los resultados valen para `supabase/auth` (`test.yml`) y `supabase/realtime` (`tests.yml`) en las ventanas de la instantánea congelada (auth: 2026-11-02 a 2026-11-30; realtime: 2026-11-23 a 2026-11-30). No se generalizan a otros repositorios ni a otros periodos.
- **Retención de GitHub.** La API solo guarda 90 días de ejecuciones y logs en repos públicos; una descarga posterior no puede reconstruir la misma ventana. Por eso la instantánea se congela y se versiona.
- **ExUnit no nombra las pruebas que pasan.** realtime corre `mix test` sin `--trace`: solo las fallidas aparecen por nombre. Los pases de ExUnit que criba registra son inferidos (reintento interno o misma partición en el mismo commit). Una prueba de realtime que nunca falló no tiene historial por prueba.
- **Duración por prueba en ExUnit.** El ahorro en realtime reparte por igual el tiempo de la suite de cada variante entre sus archivos de prueba; es una estimación, no una medida por archivo.
- **El ahorro es tiempo de ejecución de pruebas.** No incluye preparación del job (contenedores, compilación, caché) ni minutos facturados, ni tiempo de espera de los ingenieros.
- **Selección sobre un árbol de referencia fijo.** Las dependencias entre paquetes y módulos salen del árbol anterior a la ventana; paquetes o módulos creados dentro de la ventana solo se seleccionan por su directorio o por co-falla.
- **Sin verdad para lo que no corrió.** Las ejecuciones filtradas por rutas, canceladas, sin aprobar (`action_required`) o con logs truncados no aportan verdad. Las pruebas que `-failfast` no llegó a ejecutar en el job Postgres de auth no se registran.
- **Nombres de prueba enmascarados por GitHub.** Si el nombre de una prueba de Go contiene un valor que GitHub considera secreto, el log muestra `***` y pierde la duración (`--- PASS: TestExtractBearerTokenCaseInsensitive/***`); esa línea no es un resultado y la prueba no se registra.
- **Intermitencia con regla determinista.** Una sola inversión pasa/falla con el mismo commit y variante basta para marcar una prueba; no hay intervalo de confianza ni curación con el tiempo. Una falla de infraestructura que afecta a pocas pruebas (20 o menos) puede contarse como intermitencia.
- **Pocas fallas reales.** En ventanas cortas hay pocos cambios con fallas reales; la tasa de escape se calcula sobre ese número pequeño.
- **No se reejecutan las suites de Supabase.** No se verifica una selección corriendo las pruebas; todo se mide contra el historial.
- **Memoria medida por proceso.** GNU time informa el máximo de memoria residente del proceso más grande, no la suma de procesos simultáneos; el flujo corre sus pasos en serie.
- **La instantánea real pasa del tope de 30 MiB.** `snapshots/real/` pesa 32 738 936 bytes (31,22 MiB) en archivos; el contrato (§5.4, D5) fija 30 MiB como máximo. Casi todo el exceso son listas de jobs de realtime (12,54 MiB en el manifiesto), que `freeze` copia sin reducir. No se cambió la ventana ni el límite; la prueba de tamaño falla hasta que se resuelva.
- **La descarga completa de 90 días es lenta.** Con 5000 solicitudes por hora, realtime (unas 25 solicitudes por ejecución) tarda horas.
- **Comprensibilidad de los informes (C15)** requiere juicio humano y no está demostrada por ningún chequeo.
