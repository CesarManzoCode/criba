# Límites de criba

Lo que criba no demuestra. Ningún otro archivo repite esta lista.

- **Solo dos repositorios y una ventana corta.** Los resultados valen para `supabase/auth` (`test.yml`) y `supabase/realtime` (`tests.yml`) en las ventanas de la instantánea congelada (auth: 2026-11-02 a 2026-11-30; realtime: 2026-11-23 a 2026-11-30). No se generalizan a otros repositorios ni a otros periodos.
- **Retención de GitHub.** La API solo guarda 90 días de ejecuciones y logs en repos públicos; una descarga posterior no puede reconstruir la misma ventana. Por eso la instantánea se congela y se versiona.
- **ExUnit no nombra las pruebas que pasan.** realtime corre `mix test` sin `--trace`: solo las fallidas aparecen por nombre. Los pases de ExUnit que criba registra son inferidos (reintento interno o misma partición en el mismo commit). Una prueba de realtime que nunca falló no tiene historial por prueba.
- **Duración por prueba en ExUnit.** El ahorro en realtime reparte por igual el tiempo de la suite de cada variante entre sus archivos de prueba; es una estimación, no una medida por archivo.
- **El ahorro es tiempo de ejecución de pruebas.** No incluye preparación del job (contenedores, compilación, caché) ni minutos facturados, ni tiempo de espera de los ingenieros.
- **Selección sobre un árbol de referencia fijo.** Las dependencias entre paquetes y módulos salen del árbol anterior a la ventana; paquetes o módulos creados dentro de la ventana solo se seleccionan por su directorio o por co-falla.
- **Sin verdad para lo que no corrió.** Las ejecuciones filtradas por rutas, canceladas, sin aprobar (`action_required`) o con logs truncados no aportan verdad. Las pruebas que `-failfast` no llegó a ejecutar en el job Postgres de auth no se registran.
- **Nombres de prueba enmascarados por GitHub.** Si el nombre de una prueba de Go contiene un valor que GitHub considera secreto, el log muestra `***` y pierde la duración (`--- PASS: TestExtractBearerTokenCaseInsensitive/***`). criba registra el resultado con el nombre tal como se imprime y sin duración; el nombre real de la subprueba no se recupera.
- **Las líneas citadas son del log reducido.** `log_line` y la evidencia cuentan líneas del log que guarda `freeze` (solo las líneas que leen los parsers), no del log que muestra GitHub; para ubicarlas en GitHub hay que buscar el texto de la línea.
- **La instantánea congelada no guarda todo.** `freeze` quita de los logs las líneas que los parsers no leen y de las listas de jobs el campo `steps` (tiempos por paso). Lo quitado no se recupera de `snapshots/real` y, por la retención de 90 días, tampoco de GitHub.
- **Archivos cambiados incompletos.** La API lista como máximo 300 archivos por cambio; un cambio que llega a ese tope queda con `files_truncated`. Si la API no da la lista (404 o 422), el cambio queda con `files` vacío y `files_truncated`: sus archivos son desconocidos.
- **Conteo de ejecuciones del manifiesto.** El manifiesto de `snapshots/real` cuenta todas las ejecuciones descargadas, con o sin jobs (auth 165, realtime 107); no es el número de ejecuciones con pruebas.
- **La descarga se detiene ante errores del servidor.** `download` solo reintenta las respuestas 403 y 429 de límite de tasa; un 5xx de GitHub la termina con salida 1. Volver a correrla continúa sin pedir de nuevo los objetos ya guardados.
- **Intermitencia con regla determinista.** Una sola inversión pasa/falla con el mismo commit y variante basta para marcar una prueba; no hay intervalo de confianza ni curación con el tiempo. Una falla de infraestructura que afecta a pocas pruebas (20 o menos) puede contarse como intermitencia.
- **El chequeo de fuga no compara todos los cambios.** Al truncar la instantánea en un instante `T`, un cambio anterior a `T` cuyos jobs no habían terminado no existe en la copia truncada, y uno cuya primera ejecución aún no tenía jobs terminados recibe ahí un `t` posterior. `check_no_leak.py` los cuenta como no comparables y solo compara los demás.
- **Pocas fallas reales.** En ventanas cortas hay pocos cambios con fallas reales; la tasa de escape se calcula sobre ese número pequeño.
- **No se reejecutan las suites de Supabase.** No se verifica una selección corriendo las pruebas; todo se mide contra el historial.
- **Memoria medida por proceso.** GNU time informa el máximo de memoria residente del proceso más grande, no la suma de procesos simultáneos; el flujo corre sus pasos en serie.
- **La descarga completa de 90 días es lenta.** Con 5000 solicitudes por hora, realtime (unas 25 solicitudes por ejecución) tarda horas.
- **Comprensibilidad de los informes (C15)** requiere juicio humano y no está demostrada por ningún chequeo.
