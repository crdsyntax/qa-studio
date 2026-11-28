# QA Studio — interfaz local del motor

`qa/studio/` es una aplicación local de una sola página y un servidor HTTP de la biblioteca
estándar que expone el motor (`qa/engine/`), el registro de casos (`registry.db`) y el historial
de corridas (`results.json`/`metrics.json`) sin añadir dependencias.

El Studio **no ejecuta lógica de negocio del motor**: arma una lista blanca de verbos y flags,
lanza `qa/engine/cli.py` como subproceso y muestra su salida literal. El navegador nunca recibe
tokens, rutas de credenciales ni el contenido de `project.json` que no sea operativo.

## Arranque

Desde la raíz de `qa-studio`:

```bash
python3 studio/server.py
```

Sin argumentos escucha en `http://127.0.0.1:8765` y descubre tanto los proyectos del catálogo
central (`projects/*/project.json`) como las rutas externas registradas en `projects/external.json`.

| Argumento | Valor por defecto | Efecto |
| --- | --- | --- |
| `--port` | `8765` | Puerto local; `0` elige uno efímero (pruebas) |
| `--host` | `127.0.0.1` | Solo se aceptan `127.0.0.1`, `::1` o `localhost` |
| `--projects-root` | `projects` | Directorio del catálogo central de proyectos |
| `--extra-project` | vacío | Ruta adicional a un directorio o `project.json` externo (repetible) |
| `--quiet` | desactivado | No registra cada petición HTTP |

El servidor reutiliza `httpserver.ThreadingHTTPServer`, escribe solo en las rutas que el motor
declara (`outputRoot`, modelos y plan del proyecto) y se detiene con `Ctrl+C`. Los subprocesos
heredan `PATH`, `ADB_BIN`, `MAESTRO_BIN` y `JAVA_HOME` del proceso que arranca el Studio; ninguno
de esos valores se publica en la API.

No se requiere `npm`, `pnpm`, `bun`, build, CDN ni conexión de red: `web/index.html`,
`web/app.js` y `web/styles.css` se sirven como archivos estáticos.

## Flujo completo

1. **Alta por ID** — el formulario individual ejecuta `cases new`; la carga masiva acepta IDs
   separados por coma o salto de línea, o un CSV con `id,title,module,parent,status,priority`.
   El alta crea un esqueleto sin pasos y una entrada `not_implemented` en `plan.json`.
2. **Casos** — tabla filtrable del registro; acciones `ver` (abre un modal con `cases show`),
   `validar` (`cases validate --strict`) y `compilar` (`cases compile --case ID`). Los casos
   `manual`, `not_implemented` y `deprecated` muestran su `reason` y no permiten compilar: el
   motor los devuelve como `skipped` con su motivo y el Studio lo presenta como aviso, no como
   error.
3. **Validar el proyecto** — ejecuta `list`; un contrato inválido se muestra con el mensaje del
   motor y su código de salida.
4. **Dispositivo** — lectura completa por `adb` (conexión, identidad, pantalla, batería,
   almacenamiento, app y entorno), snapshot persistido y antigüedad de la caché.
5. **Ejecución** — elige tier, módulos, IDs, modo, capturas y `dry-run`. La corrida se encola y
   el log se transmite por polling incremental.
6. **Resultados** — historial de `<outputRoot>/<runPrefix>-*/results.json`, con recuentos,
   media/mediana/p95 y detalle por caso con evidencia enlazada.

## Pantallas (descripción de capturas)

No se publican capturas binarias en el repositorio; esta es la composición esperada de cada
pantalla. Todas las tablas viven en un contenedor con scroll horizontal; la columna del
identificador queda fija a la izquierda y la del estado a la derecha en ventanas estrechas.

### 1. Proyectos

Cabecera fija con el nombre del producto y dos selectores: **proyecto** y **destino** (`targets[]`,
android o web). La nota resume id, número de destinos, plataformas y módulos. Debajo, una tabla con
**ID, nombre, plataformas, paquete, dispositivos (etiqueta y serial) más destinos web (navegador y
URL), appRoot (sí/no y valor declarado), casos (total, smoke e implementados) y último resultado
(aprobados/automatizados y fecha)**. Cada fila ofrece `Seleccionar`, `Validar` y, si hay historial,
`Resultados`. Al validar, un panel inferior muestra la salida literal de `list`.

### 2. Casos

Barra de filtros con **módulo, estado, origen (`yaml|model`) y búsqueda libre**, más los botones
`Aplicar`, `Limpiar`, `Validar proyecto` y `Compilar (--check)`. La tabla muestra **ID, módulo,
estado, origen, último estado, duración y Jira**, con las acciones `Ver`, `Validar` y `Compilar`.
En los casos `manual`, `not_implemented` y `deprecated` la fila muestra el `reason` completo,
`Compilar` queda deshabilitado con el texto explicativo y, si no existe modelo, aparece
`Convertir en automatizado`.

`Ver` abre un `<dialog>` nativo con `showModal()`; no navega ni desplaza la página. El modal
muestra ID, módulo, título, estado, origen, Jira (clave y padre), prioridad, rutas del modelo y del
YAML, último estado, duración, última corrida y el `reason` completo. Sus acciones son `Validar`,
`Compilar` (deshabilitado para casos no automatizados), `Convertir en automatizado` (cuando aplica)
y `Copiar ruta YAML` / `Copiar ruta del modelo`. El detalle de `cases show` y la salida de
validación o compilación quedan en un bloque plegable. El cierre por botón, tecla `Escape` o clic
en el fondo devuelve el foco al botón `Ver` y conserva el scroll de la tabla. Si la API falla, el
error se muestra dentro del modal con `Reintentar`, sin cerrarlo.

### 3. Alta por ID

Dos paneles: **Caso individual** (ID, módulo, título, Jira padre, prioridad y simulación) y **Carga
masiva** (IDs o CSV, módulo por defecto, prioridad, Jira padre y simulación). Un aviso permanente
recuerda que el alta no inventa pasos ni modifica Jira. El panel **Resultado por ID** lista, para
cada identificador solicitado, el estado (`created`, `dry-run` o `error`) y la ruta o el mensaje
del motor. Incluye un acceso directo a `Validar proyecto`. La acción `Convertir en automatizado`
del modal de Casos abre este formulario con el ID, el módulo y el título precargados; si el caso
era `manual` o `not_implemented` y no tenía modelo ni YAML, el alta crea el esqueleto y actualiza
el plan a `source: model`.

### 4. Dispositivo

Cabecera con los botones `Actualizar` (`refresh=1`), `Guardar snapshot` y `Copiar JSON`. Un banner
indica si el serial declarado está conectado o si se muestran los datos del último snapshot con su
antigüedad. Ocho tarjetas presentan **Conexión** (serial, estado, transporte, modelo, producto,
`transport_id`), **Identidad** (fabricante, modelo, marca, Android, SDK, build, ABI, núcleos,
locale y zona horaria), **Pantalla** (tamaño físico y override, densidad y override, orientación,
dp, navegación, escala de fuente y refresco), **Batería** (nivel, estado, temperatura, voltaje y
carga), **Almacenamiento** (datos y memoria), **App** (instalada, versión, SDK mínimo y objetivo,
`debuggable` y fechas), **Entorno** (pantalla, `stay_awake`, escalas de animación, heads-up y
actividad en primer plano) y **Herramientas** (versión de `adb`, Maestro y `JAVA_HOME`). La barra
de estado muestra `collected_at`, el origen (`lectura en vivo` o `caché`), la antigüedad, el TTL y
el nombre del snapshot; las advertencias de comandos fallidos aparecen listadas y el JSON completo
se muestra en un panel inferior. En un destino web no hay tarjetas de teléfono: se muestran
**Destino** (target, URL, navegador, headless, viewport y disponibilidad de Maestro) y
**Herramientas** (Maestro y `JAVA_HOME`); `Guardar snapshot` responde `409` porque no aplica.

### 5. Ejecución

Un banner de destino indica si el serial declarado aparece conectado por `adb` o, en web, si Maestro
está disponible para lanzar Chromium; si no, explica que la corrida real está bloqueada y que
`dry-run` sigue disponible. En Android una fila de tarjetas resume **serial, modelo, Android,
pantalla, dpi, batería y origen**; en web resume **target, URL, navegador, headless, viewport y
origen**. El botón `Lanzar
corrida` se deshabilita mientras el destino no esté disponible; `Solo simular` permanece activo. El
formulario ofrece **target, tier (`smoke|module|full`), módulos, IDs concretos, capturas
(`on-fail|always|never`), modo (`batch|single`), incluir cuarentena y dry-run**. El panel del
trabajo muestra estado, posición en la cola, comando, tarjetas de resumen, tabla de casos con
estado y duración, y el log en vivo. La tabla de trabajos recientes permite reabrir un trabajo de
la sesión.

### 6. Resultados

Tabla de historial con **corrida, fecha, tier, destino, total, pass, pass_flaky, fail, no
implementados, manuales, cuarentena, media, mediana y p95**. `Abrir` despliega el detalle: tarjetas
de resumen, run_id, fechas, destino (dispositivo Android o URL web), duración total, fuente de las
duraciones, código de salida, enlace al `report.md` y tabla de casos con intentos, motivo del fallo
y enlaces a la evidencia.

## API

Todas las respuestas son JSON UTF-8 salvo los archivos estáticos y la evidencia. Los errores usan
`{"error": {"code": "...", "message": "...", "field": "..."}}`; `field` solo aparece cuando aplica.

| Método | Ruta | Cuerpo / consulta | Resultado |
| --- | --- | --- | --- |
| GET | `/api/health` | — | Versión, disponibilidad del CLI y del directorio de proyectos |
| GET | `/api/update` | — | Consulta `latest.json` en Cloudflare y reporta `update_available`, `sha256` y `can_pkexec` |
| POST | `/api/update/download` | `{"force": bool}` | Descarga y verifica `SHA-256` + metadatos Debian en `$XDG_CACHE_HOME/qa-studio/updates` |
| POST | `/api/update/apply` | `{}` | Descarga, verifica `SHA-256` e instala el `.deb` mediante `pkexec dpkg -i` |
| GET | `/api/projects` | — | Resumen de cada `project.json` (catálogo central y rutas externas) |
| POST | `/api/projects` | `{"id","name","platform","modules",...}` | Inicializa un proyecto nuevo mediante `cli.py init` (central o `external_dir`) |
| POST | `/api/projects/register` | `{"path"}` | Vincula un `project.json` externo existente en `projects/external.json` |
| GET | `/api/projects/{id}` | — | `{"project": {...}}` |
| POST | `/api/projects/{id}/unregister` | `{}` | Desvincula un proyecto externo sin borrar archivos en disco |
| POST | `/api/projects/{id}/validate` | `{}` | `list` literal: `valid`, `exit_code`, `output` |
| GET | `/api/projects/{id}/cases` | `module,state,source,q,limit` | Casos del registro |
| GET | `/api/projects/{id}/cases/{caseId}` | — | Fila del registro y salida de `cases show` |
| POST | `/api/projects/{id}/cases/validate` | `{"strict": bool}` | Incidencias parseadas, `skipped` y `skipped_cases` con el motivo de cada caso manual/no implementado, y salida literal |
| POST | `/api/projects/{id}/cases/compile` | `{"check": bool, "case_ids": [], "dry_run": bool}` | Filas `id/status/path/reason`, conteo `skipped` y salida |
| POST | `/api/projects/{id}/cases/new` | `{"id","module","title","jira_parent","priority","dry_run","no_plan"}` | Resultado por ID |
| POST | `/api/projects/{id}/cases/import` | `{"ids": [], "module", "csv", "jira_parent", "priority", "dry_run", "no_plan"}` | Resultado por ID |
| POST | `/api/projects/{id}/registry/sync` | `{}` | Salida de `registry sync` |
| GET | `/api/projects/{id}/device` | `target` | Estado de `adb devices` para Android o descriptor del navegador en web (compatibilidad) |
| GET | `/api/projects/{id}/device/info` | `refresh=0\|1`, `target` | Lectura completa, snapshot o `none` con `available`, `source`, `age_s`, `info` y `warnings`; en web devuelve `platform=web` y la URL |
| POST | `/api/projects/{id}/device/snapshot` | `{"target"}` | Guarda `device-info.json`; `409` si no hay dispositivo conectado o el destino es web |
| POST | `/api/projects/{id}/runs` | Ver abajo | `202` con el trabajo y la selección prevista |
| GET | `/api/projects/{id}/runs` | `limit` (1–200) | Historial normalizado |
| GET | `/api/projects/{id}/runs/{run}` | — | Detalle con casos, cuarentena y reporte |
| GET | `/api/projects/{id}/runs/{run}/file` | `path` relativo | Evidencia o `report.md` |
| GET | `/api/projects/{id}/jobs` | — | Trabajos de la sesión para el proyecto |
| GET | `/api/jobs/{job}` | `since` | Estado, casos, resumen y líneas con `seq > since` |
| GET | `/api/jobs/{job}/log` | `since` | Solo las líneas nuevas |
| GET | `/`, `/projects`, `/cases`, `/intake`, `/device`, `/run`, `/results` | — | Página única con la vista activa |
| GET | `/app.js`, `/styles.css` | — | Recursos estáticos locales |

Cuerpo de `POST /api/projects/{id}/runs`:

```json
{
  "target": "web",
  "tier": "smoke",
  "modules": ["contenido"],
  "cases": ["TC-355"],
  "screenshots": "on-fail",
  "mode": "batch",
  "include_quarantine": false,
  "dry_run": true
}
```

### Información del dispositivo

`GET .../device/info` devuelve:

```json
{
  "project": "demo-mobile",
  "available": true,
  "source": "live",
  "snapshot": "device-info.json",
  "cache_ttl_s": 300,
  "collected_at": "2026-11-19T18:04:11Z",
  "age_s": 0.4,
  "info": {
    "connection": {"serial": "...", "state": "device", "transport": "usb", "model": "...", "product": "...", "transport_id": "3"},
    "identity": {"manufacturer": "...", "model": "...", "android_release": "14", "sdk": 34, "cpu_cores": 8, "locale": "es-MX", "timezone": "America/Mexico_City"},
    "display": {"width": 1080, "height": 2400, "density": 440, "dp_width": 392.7, "dp_height": 872.7, "orientation": "portrait", "nav_mode": "gesture"},
    "battery": {"level": 78, "status": "charging", "temperature": 31.2, "voltage": 4210, "charging": true},
    "storage": {"data_total_mb": 112640.0, "data_free_mb": 65536.4, "mem_total_mb": 7541.5, "mem_available_mb": 3108.6},
    "app": {"installed": true, "versionName": "0.5.11", "versionCode": "26", "targetSdk": 34, "debuggable": true},
    "environment": {"screen_on": true, "stay_awake": true, "foreground_activity": "com.example.demo/.MainActivity"},
    "tools": {"adb_version": "1.0.41", "maestro_present": true, "maestro_version": "2.0.0", "java_home": "/home/operator/jdk17"}
  },
  "warnings": []
}
```

`source` es `live` (lectura actual), `cache` (snapshot guardado, dentro o fuera del TTL) o `none`
(sin dispositivo ni snapshot). `available` refleja la conexión real, no el contenido del snapshot.
Con `refresh=0` se usa el snapshot dentro del TTL y se comprueba `adb devices` para informar la
conexión; `refresh=1` fuerza la lectura. Con el dispositivo desconectado se conservan los datos del
último snapshot, `age_s` indica su antigüedad y `warnings` explica que la lectura es en caché. Los
campos sin dato son `null`; ningún valor se inventa.

`POST .../device/snapshot` exige `state == device` y escribe
`qa/projects/<id>/device-info.json` (ignorado por Git). El cuerpo del snapshot solo contiene
`collected_at`, `project`, `info` y `warnings`.

### Validación de parámetros

- `tier`: `smoke`, `module` o `full`. `module` exige al menos un módulo.
- `modules`: deben existir en `modules` de `project.json`.
- `cases`: deben cumplir `caseIdPattern`; se admiten hasta 200.
- `screenshots`: `on-fail`, `always` o `never`. `mode`: `batch` o `single`.
- `priority`: `critico`, `alta`, `media` o `baja`.
- En `cases/import`, `ids` y `csv` son excluyentes; el CSV exige las columnas `id`, `title` y
  `module` y admite `parent`, `status` y `priority`.
- Los campos desconocidos se rechazan con `400` y `error.field`.
- Los identificadores de proyecto y caso, los nombres de corrida y las rutas de evidencia se
  validan contra expresiones regulares y se resuelven contra su raíz; `..` y rutas absolutas se
  rechazan.

### Ejecución y cola

El Studio lanza `python3 qa/engine/cli.py --project ... run` con los flags construidos en
`studio/commands.py`. No acepta `--project`, `--serial`, `--devices`, `--package`, `--maestro`,
`--changed-since`, `--label` ni `--out` desde el cliente: el directorio de salida lo genera el
servidor como `<runPrefix>-<fecha>-studio-<jobId>` y lo pasa como `--out` relativo a `outputRoot`.
`--target` sí se acepta y se valida contra `targets[]`; el trabajo registra su destino y plataforma.

Un único hilo trabajador ejecuta una corrida a la vez. El resto queda en `queued` con su posición
(1 = siguiente); la UI lo indica. Estados del trabajo: `queued`, `running`, `done` (exit 0),
`failed` (exit distinto de 0, error de entorno o del motor). Códigos del motor: `0` correcto,
`1` hallazgos o casos fallidos, `2` configuración o entorno inválido, `124` timeout del Studio,
`127` CLI inejecutable. Un `POST .../runs` sin `dry_run` se rechaza con `409` y
`error.code=device` cuando el destino Android no tiene su serial en estado `device` o cuando el
destino web no encuentra Maestro para lanzar Chromium; `dry-run` sigue disponible en ambos casos.
El destino `ios` declarado se rechaza como no ejecutable.

Antes de encolar, el Studio ejecuta `plan` con la misma selección para sembrar la tabla de casos y
rechazar combinaciones inválidas con `422`. `dry-run` no crea directorio ni entrada de historial.
El log se entrega por líneas numeradas (`seq`) para que el cliente pida solo lo nuevo; la UI
consulta cada 1,5 s mientras el trabajo está activo.

### Historial

El historial se construye leyendo `<outputRoot>/<runPrefix>-*/results.json`. Si existe
`metrics.json`, sus duraciones (`durations_s`) tienen prioridad; si no, el Studio calcula media,
mediana y p95 sobre los casos automatizados con estado ejecutado. Se normalizan los estados de las
corridas históricas (`pass`, `pass_flaky`, `fail`, `error_infra`, `blocked`, `manual`,
`not_implemented`, `quarantined`) y se conserva el `summary` original cuando existe. El detalle por
caso incluye motivo, mensaje de fallo, intentos, log y artefactos.

La evidencia se sirve solo bajo el directorio de la corrida, con sufijos permitidos
(`.md .json .xml .txt .csv .log .yaml .yml .png .jpg .jpeg`) y un límite de 5 MB. No se sirven
archivos del proyecto ni del sistema.

## Seguridad

- Escucha exclusivamente en loopback; un `--host` distinto se rechaza al arrancar.
- Sin autenticación: el modelo de confianza es el usuario local, igual que el CLI.
- Cabeceras `Content-Security-Policy` (sin `unsafe-inline`), `X-Content-Type-Options`,
  `X-Frame-Options`, `Referrer-Policy`, `Cross-Origin-Opener-Policy` y `Permissions-Policy`.
- El frontend no contiene tokens ni rutas de credenciales; `project.json` se expone solo con
  datos operativos (paquete, módulos, dispositivos y appRoot relativo).
- La API rechaza JSON inválido (`400`), cuerpos mayores de 1 MB (`413`), tipos de contenido
  distintos de `application/json` (`415`) y métodos no previstos (`405`).
- El frontend depura las trazas de Python y recorta las rutas absolutas de la salida del motor
  antes de mostrarla; el JSON original del endpoint conserva la salida para diagnóstico local.

## Pruebas

Sin dispositivo, `adb` ni Maestro reales:

```bash
python3 -m unittest discover -s qa/studio/tests -t qa/studio/tests
```

Las pruebas copian `qa/projects/_fixture` a un directorio temporal con su propio `outputRoot`,
crean un `adb` y un `maestro` falsos en `PATH`, arrancan el servidor en un puerto efímero y cubren:
arranque, las seis pantallas, recursos estáticos y CSP, proyectos, casos y filtros, alta individual
y masiva (IDs y CSV), validación y compilación, `skipped` de casos manuales/no implementados con su
`reason`, modal de detalle (`<dialog>`, `Escape`, foco devuelto), rechazo de comandos y parámetros,
sonda de dispositivo, información completa del dispositivo con `adb` falso, snapshot y caché con su
TTL, pantalla sin dispositivo con y sin snapshot, bloqueo de la corrida real y `dry-run`, una
corrida simulada real con su entrada en el historial, la cola por dispositivo, el historial sin
`metrics.json` y el rechazo de rutas de evidencia fuera de la corrida. Las pruebas de destinos
copian `qa/projects/_fixture-web` y cubren resumen con `targets[]`, sonda e información web sin
`adb`, rechazo de destino desconocido, snapshot web `409`, `dry-run` web, corrida real en Chromium
y bloqueo del destino Android sin dispositivo. Una prueba adicional copia
el proyecto real, restaura el `TC-55` manual original y comprueba que la API responde `skipped`
sin error.

## Límites del MVP

- Una sola corrida activa en todo el Studio (equivale a una por destino); no hay paralelismo
  entre destinos ni reparto de casos entre Android y web.
- Cada corrida usa un único destino: no hay corrida consolidada multi-plataforma.
- Los trabajos viven en memoria: al reiniciar el servidor se pierden el log y la cola; el
  historial publicado en disco permanece.
- No hay cancelación de una corrida en curso desde la UI.
- La edición de pasos no está en la UI: el alta crea el esqueleto y los pasos se escriben en el
  YAML del modelo.
- No se editan cuarentena, patrones de sanitización, tiers ni el plan.
- No hay comparación entre corridas ni galería de capturas; la evidencia se abre como archivo.
- El historial depende de `results.json`; corridas antiguas sin `metrics.json` calculan las
  duraciones desde los casos.
- Sin autenticación ni CSRF: no debe exponerse fuera de loopback.

## Fuera de alcance para 1.0

- Constructor/editor visual de pasos con validación en línea y vista previa del YAML.
- Multi-dispositivo con una cola por serial, reparto de módulos y consolidación.
- Autenticación local, sesiones y CSRF si el Studio se publica más allá de loopback.
- Persistencia de trabajos, cancelación y reprogramación.
- Comparación entre corridas (regresiones, duraciones, casos nuevos).
- Gestión de cuarentena y de patrones de sanitización desde la UI.
- Galería de capturas y visor de jerarquías con enmascaramiento.
