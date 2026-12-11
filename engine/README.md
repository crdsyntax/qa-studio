# Motor QA — arquitectura de módulos

Motor genérico para suites funcionales de Maestro sobre Android y navegadores web. Python
3.10+, solo biblioteca estándar. No contiene rutas, paquetes, seriales ni identificadores de
ningún proyecto: todo se declara en `project.json`. Un proyecto declara uno o varios destinos en
`targets[]`; cada corrida se ejecuta sobre un único destino (`--target`).

## Módulos

| Módulo | Responsabilidad | Depende de |
| --- | --- | --- |
| `engine/__init__.py` | Errores públicos (`RunnerError`, `SessionError`, `ProjectError`) y versión | — |
| `engine/cli.py` | Parser, verbo (`run`, `list`, `plan`, `lint`) y despacho de `cases`/`registry`; códigos de salida | `project`, `plan`, `runner`, `casecli`, `registrycli` |
| `engine/project.py` | Carga y validación de `project.json`; resuelve cada ruta contra su directorio | `__init__` |
| `engine/plan.py` | Plan, niveles, cuarentena, mapeo de módulos, `git diff` y selección de casos | `project`, `device` |
| `engine/device.py` | `adb`, preflight Android, preparación/restauración, sesión, flags de destino de Maestro y resolución de binarios | `project` |
| `engine/deviceinfo.py` | Identidad, pantalla, batería, almacenamiento, app y entorno por `adb`; snapshot, TTL y variables de pantalla | `device`, `project` |
| `engine/appscan.py` | Escaneo de solo lectura de una app instalada: jerarquía de `uiautomator`, captura e inventario de selectores | `device`, `deviceinfo`, `project` |
| `engine/devicenav.py` | Navegación por selector (`tap`, `input`, `back`, `swipe`) y grabación de sesión a modelo | `appscan`, `casemodel`, `yamllite`, `device`, `project` |
| `engine/devicecli.py` | Verbos `device info`, `device scan`, `device tap`, `device record`, ADB Wi-Fi y snapshot | `deviceinfo`, `appscan`, `devicenav`, `project` |
| `engine/workspace.py` | Árbol temporal, eliminación de `takeScreenshot`, inyección de `env` y de `timeout` | `plan`, `project` |
| `engine/batch.py` | Ejecución por lote o por caso, JUnit, atribución por identificador y reintentos | `device`, `plan`, `project` |
| `engine/report.py` | Agregación, métricas, CSV, reporte Markdown y comparación con la corrida previa | `project` |
| `engine/runner.py` | Orquestación: selección, preflight, dispositivos, artefactos y código de salida | todos los anteriores |
| `engine/sanitize.py` | Enmascaramiento de datos sensibles en los artefactos de una corrida | `project` |
| `engine/yamllite.py` | Parser/emisor del subconjunto YAML usado por el modelo y por Maestro; conserva líneas | — |
| `engine/casemodel.py` | Esquema declarativo, carga, validación, variables y esqueletos | `yamllite`, `project` |
| `engine/compiler.py` | Modelo → YAML de Maestro, hash, `--check` e integración con `plan.json` | `casemodel`, `yamllite` |
| `engine/registry.py` | Inventario y registro SQLite: deduplicación, `results.json` y búsquedas | `casemodel`, `compiler` |
| `engine/validate.py` | Agrega incidencias de esquema, deduplicación y divergencia con salida legible | `registry` |
| `engine/casecli.py` | Verbos `cases list|show|new|import|validate|compile` | `casemodel`, `compiler`, `registry`, `validate` |
| `engine/registrycli.py` | Verbos `registry sync|search` | `registry` |
| `engine/tests/` | Pruebas unitarias y corrida simulada con `maestro` falso | — |

Dirección de dependencias: `cli → runner → {plan, batch, workspace, report, device, deviceinfo} → project`.
`cli → {casecli, registrycli, devicecli} → {casemodel, compiler, registry, validate, deviceinfo}`. No hay dependencias
inversas ni estado global de proyecto. Las pruebas sustituyen funciones de módulo
(`device.run_command`, `device.probe_device`, etc.), por lo que los módulos se invocan siempre a
través de su módulo (`device.adb(...)`), nunca con imports de símbolos sueltos.

## Contrato `project.json`

### Obligatorio

| Clave | Tipo | Validación |
| --- | --- | --- |
| `id` | texto | no vacío |
| `name` | texto | no vacío; usado en mensajes y título por defecto del reporte |
| `appRoot` | ruta | debe existir y ser directorio; base de `git diff` |
| `outputRoot` | ruta | directorio (puede no existir todavía) |
| `modules` | lista | al menos uno; cada módulo debe tener directorio bajo `paths.cases` |
| `paths.plan` | ruta | archivo JSON existente |
| `paths.tiers` | ruta | archivo JSON existente |
| `paths.quarantine` | ruta | archivo JSON existente |
| `paths.moduleMap` | ruta | archivo JSON existente |
| `paths.cases` | ruta | directorio existente |
| `paths.flows` | ruta | directorio existente |

Sin `targets`, el contrato legacy exige además `platform` (`android` \| `ios` \| `web`), `package` y
`devices` en la raíz; el motor los convierte en un único destino con `id` igual a la plataforma.
`ios` carga pero bloquea `run`.

### Destinos (`targets`)

`targets` es una lista no vacía con `id` único (minúsculas, dígitos, `.`, `-`, `_`; por defecto la
plataforma). Cada destino hereda de la raíz `package`, `devices`, `adb`, `deviceSetup`, `session` y
`deviceInfo` si no los declara.

| Clave | Plataforma | Validación |
| --- | --- | --- |
| `id` | todas | opcional y único; por defecto `platform` |
| `label` | todas | texto para la UI y el reporte |
| `platform` | todas | `android`, `ios` o `web`; `ios` está declarado y bloqueado |
| `package` | android, ios | obligatorio; se verifica con `pm list packages` |
| `devices` | android, ios | al menos uno; `serial` obligatorio y único |
| `adb.binary` | android | `ADB_BIN` o `adb` del `PATH` |
| `deviceSetup` | android | por defecto animaciones, `stay_on` y heads-up |
| `session.mode`, `session.flow` | todas | `none` o `preauthenticated` con flujo existente |
| `deviceInfo.snapshot`, `cache_ttl_s` | android | `device-info.json` y `300` |
| `baseUrl` | web | obligatorio; URL `http(s)` sin credenciales |
| `browser` | web | solo `chromium` |
| `headless` | web | booleano, por defecto `true` |
| `viewport` | web | `<ancho>x<alto>`, por ejemplo `1280x800`; se traduce a `--screen-size` |

Los destinos web no invocan `adb`, no aplican `deviceSetup` ni snapshot y no exponen secciones de
teléfono. Maestro recibe `--platform web`, `--headless` y `--screen-size` en lugar de `--device`.
El árbol temporal reescribe la cabecera de cada flujo (`appId` ↔ `url`) según el destino, de modo
que los mismos YAML sirven para Android y web. En web se conserva la `url` propia del caso; los
modelos pueden declararla con la clave `url`.

Limitación conocida de Maestro 2.12 en web: `inputText` puede no confirmar el valor en inputs
controlados por React (el valor se revierte antes del envío). La navegación por query y las
aserciones siguen siendo automatizables; el tecleo en esos campos debe validarse manualmente.

Todas las rutas relativas se resuelven contra el directorio del `project.json`; `~` y las
variables de entorno se expanden.

### Opcional

| Clave | Por defecto |
| --- | --- |
| `maestro.binary`, `maestro.javaHome` | `MAESTRO_BIN`, `PATH`, `~/.local/bin/maestro`; sin `JAVA_HOME` inyectado |
| `adb.binary` | `ADB_BIN` o `adb` del `PATH` (solo destinos Android) |
| `deviceInfo.snapshot` | `device-info.json` en el directorio del proyecto |
| `deviceInfo.cache_ttl_s` | `300` |
| `session.mode`, `session.flow` | `none`; `preauthenticated` exige un flujo existente |
| `caseIdPattern` | `([A-Z][A-Z0-9]*-\d+)`, con al menos un grupo de captura |
| `paths.defects` | sin defectos en el reporte |
| `paths.sanitize` | patrones por defecto de `sanitize.py` |
| `deviceSetup` | preparación Android (animaciones, `stay_on`, heads-up); vacía en web e `ios` |
| `timeouts.caseSeconds`, `timeouts.stepMillis` | `180` y sin inyección |
| `report.runPrefix` | `functional` |
| `report.title` | `Pruebas funcionales en dispositivo real — <name>` (`Pruebas funcionales web — <name>` si el primer destino es web) |
| `report.method`, `report.limitations` | texto genérico |

### Validación del plan

`plan.py` exige `cases` no vacío; por caso `id`, `title`, `module` y `automation`; `automation` en
`auto`, `manual` o `not_implemented`; `id` único; `module` declarado en `project.json`; y, para los
casos `auto`, un `flow` existente.

## Contrato de extensiones

- **Nuevo proyecto**: crear `projects/<id>/` con `project.json` y sus recursos; no se toca el
  motor. Ver `README.md`.
- **Nuevo verbo de CLI**: añadirlo a `VERBS` en `cli.py`, mapearlo en `normalize_args` y despachar
  en `runner.execute` (o en una función nueva del módulo adecuado).
- **Nueva plataforma**: ampliar `PLATFORMS`/`RUNNABLE_PLATFORMS` en `project.py`, implementar su
  preflight en `device.py` (`probe_target`), sus flags de Maestro en `maestro_target_flags` y, si
  aplica, el reescrito de cabecera en `workspace.apply_target_header`. `ios` está declarado y
  bloqueado; `web` está implementado con Chromium headless.
- **Nuevo identificador de caso**: cambiar sólo `caseIdPattern` en el proyecto; la atribución del
  JUnit y la selección lo respetan.
- **Nuevos patrones de sanitización**: añadirlos a `sanitize.json` del proyecto
  (`patterns`, `secretKeys`, `knownNames`, `textSuffixes`, `capturePrefixes`, `placeholders`).
- **Nuevo formato de reporte**: extender `engine/report.py`; `runner.execute` sólo escribe los
  archivos que produce ese módulo.
- **Nuevo modelo de caso**: crear `functional/models/<modulo>/<ID>.yaml` o usar `cases new`; el
  motor lo descubre por `caseModel.models`.
- **Nueva acción del modelo**: ampliar `ACTIONS`/`ACTION_KEYS` y `validate_model` en
  `casemodel.py`, y `_compile_step` en `compiler.py`, con su prueba en `test_compiler.py`.
- **Nuevo verbo de casos**: ampliar el subparser de `casecli.py` y `HANDLERS`; mantener los
  códigos `0/1/2`.

## Flujo de una corrida

1. `cli` carga y valida `project.json`, completa los valores por defecto del contrato y enlaza el
   destino indicado por `--target` (o el primero de `targets`).
2. `plan` valida el plan y calcula la selección (tier, módulos, `--changed-since`, cuarentena).
3. `list`, `plan` y `lint` terminan aquí sin tocar el destino.
4. `runner` verifica la plataforma del destino; en Android resuelve `adb` y hace preflight de cada
   serial, en web sólo resuelve Maestro.
5. Por destino: preparación Android, verificación de sesión, árbol temporal y ejecución en lote o
   por caso, con reintentos y restauración de los ajustes en `finally`.
6. `report` agrega registros y escribe `results.json`, `metrics.json`, `resumen.csv` y `report.md`
   con `platform`, `target` y, en web, la URL. La comparación de rendimiento no cruza plataformas.
7. Código de salida: `0` sin fallos, `1` fallos o `error_infra`, `2` preflight o proyecto inválido,
   `130` interrupción.

## Modelo de caso declarativo

Un modelo vive en `caseModel.models` (por convención `functional/models/<modulo>/<ID>.yaml`) y es
independiente del formato de Maestro. El identificador del archivo debe coincidir con `id`.

```yaml
id: TC-796
title: Consultar un elemento de demostración
module: solicitudes
jira:
  key: TC-796
  parent: TC-9
priority: alta
status: not_implemented          # opcional; manual | deprecated
preconditions: [session, entorno-demo]
env:
  ITEM_CODE: "001"
url: /contenido                   # opcional; ruta web relativa a baseUrl o URL absoluta
steps:
  - open: { testId: demo-nav-contenido }
  - type: { testId: demo-search-input, value: "{{ITEM_CODE}}" }
  - tap: { testId: demo-item-02 }
  - assert: { testId: demo-result-row, state: visible }
teardown: [clear-state, discard-draft]
```

### Campos

| Campo | Obligatorio | Validación |
| --- | --- | --- |
| `id` | sí | debe cumplir `caseIdPattern` del proyecto |
| `title` | sí | no vacío |
| `module` | sí | declarado en `modules` de `project.json` |
| `priority` | sí | `critico`, `alta`, `media`, `baja` |
| `jira.key`, `jira.parent` | no | `jira.key` debe coincidir con `id` (si difiere: advertencia) |
| `preconditions` | no | lista de nombres; si el proyecto declara `caseModel.preconditions`, un nombre ausente produce advertencia |
| `env` | no | mapa de variables; claves recomendadas `MAYUSCULAS_CON_GUION_BAJO` |
| `url` | no | solo destinos web: ruta absoluta (`/contenido`) relativa a `baseUrl` o URL `http(s)` completa; en otras plataformas se ignora con advertencia |
| `steps` | sí | puede estar vacío solo si el estado derivado es `not_implemented` |
| `teardown` | no | cada nombre debe resolver a un flujo existente |
| `status` | no | `not_implemented`, `manual`, `deprecated`; `manual`/`deprecated` excluyen la compilación |
| `tags`, `note` | no | metadatos |

El estado se deriva: `manual`/`deprecated` si se declaran; `implemented` si hay pasos; en caso
contrario `not_implemented`.

### Vocabulario de acciones

Cada paso es un mapa con una sola acción. Las acciones con selector exigen `testId` o `text`
justificado.

| Acción | Cuerpo | Maestro generado |
| --- | --- | --- |
| `open` | `{testId}` o vacío | `tapOn` por id, o `launchApp` si no hay selector |
| `tap` | `{testId}` / `{text, allowText, reason}` | `tapOn` |
| `type` | `{testId, value}` | `tapOn` + `inputText` |
| `assert` | `{testId, state}` | `assertVisible`, `assertNotVisible` o `assertVisible` con `enabled` |
| `waitFor` | `{testId, state, timeout?}` | `extendedWaitUntil` con `visible`/`notVisible` y `timeout` |
| `scroll` | `{testId, direction?, timeout?}` | `scrollUntilVisible` |
| `swipe` | `{direction}` o `{start, end, duration?}` | `swipe` |
| `back` | — | `back` |
| `screenshot` | nombre o `{name}` | `takeScreenshot` |
| `runFlow` | nombre/ruta o `{flow, env?}` | `runFlow` con ruta relativa al YAML compilado |
| `setOffline` / `setOnline` | — | `runFlow` del flujo declarado en `caseModel.flows` |

`state` admite `visible`, `notVisible`, `enabled`, `disabled`; `waitFor` solo admite los dos
primeros y `enabled`/`disabled` exigen `testId`.

### Selectores y variables

- `testId` es obligatorio por defecto.
- `text` solo es válido con `allowText: true` y `reason` no vacío. Sin justificación es **error**
  (`selector-text-justification`); con justificación es **advertencia** (`selector-text`).
- `{{VAR}}` se resuelve desde `env`. Una variable no definida es error (`variable-undefined`); los
  ciclos entre variables son error (`variable-cycle`).
- Los subflujos de `teardown` y `runFlow` se resuelven contra `functional/flows` y el directorio del
  proyecto; si no existen, error (`teardown-missing-flow`, `flow-missing`).

## Información del dispositivo

`deviceinfo.py` consulta el dispositivo declarado con comandos `adb` de solo lectura. Cada
comando usa un timeout de 5 s como máximo, se ejecuta con una lista de argumentos (sin
`shell=True`) y, si falla, deja la sección (o el campo que alimenta) en `null` y agrega
`{"command", "error"}` a `warnings`. No inventa valores: un dato no disponible es `null`.

| Sección | Campos |
| --- | --- |
| `connection` | `serial`, `state` (`device`, `offline`, `unauthorized`), `transport` (`usb`, `tcpip`), `model`, `product`, `transport_id` |
| `identity` | `manufacturer`, `model`, `brand`, `device`, `android_release`, `sdk`, `build_id`, `abi`, `cpu_cores`, `locale`, `timezone` |
| `display` | `physical_width`, `physical_height`, `override_width`, `override_height`, `width`, `height`, `physical_density`, `override_density`, `density`, `orientation`, `dp_width`, `dp_height`, `nav_mode`, `font_scale`, `display_refresh_rate` |
| `battery` | `level`, `status` (`charging`, `discharging`, `full`, `not_charging`, `unknown`), `temperature` (°C), `voltage` (mV), `charging` |
| `storage` | `data_total_mb`, `data_free_mb` (`df -k /data`), `mem_total_mb`, `mem_available_mb` (`/proc/meminfo`) |
| `app` | `installed`, `versionName`, `versionCode`, `minSdk`, `targetSdk`, `debuggable`, `first_install`, `last_update` |
| `environment` | `screen_on`, `stay_awake`, `window_animation_scale`, `transition_animation_scale`, `animator_duration_scale`, `heads_up_enabled`, `foreground_activity` |
| `tools` | `adb_version`, `maestro_present`, `maestro_version`, `java_home` |

`width`, `height` y `density` son los valores efectivos (override si existe, si no el físico);
`dp_width` y `dp_height` se calculan como `px * 160 / dpi`.

### Snapshot y caché

```bash
P="python3 engine/cli.py --project projects/<proyecto>"

$P device info --json --save
$P device info --save --serial SERIAL-DEMO-01
$P device info --cached --json
```

`--save` escribe `projects/<id>/device-info.json` con `collected_at`, `project`, `info` y
`warnings`. `--cached` lee ese archivo sin consultar `adb`, por lo que funciona con el teléfono
desconectado. `deviceInfo.cache_ttl_s` decide si el snapshot es vigente; al vencer, la lectura de
pantalla se hace en vivo si hay dispositivo. Códigos de salida: `0` con datos, `1` sin dispositivo
y sin snapshot, `2` proyecto inválido o combinación de opciones no válida.

### Escaneo de app instalada

`device scan` lee la pantalla visible de una app Android ya instalada con `uiautomator dump`,
`dumpsys` y `screencap`. No compila, no instala y no navega la app: devuelve un inventario de
selectores para que un agente o un analista redacte el modelo del caso.

```bash
P="python3 engine/cli.py --project projects/<proyecto>"

$P device scan --serial SERIAL --package com.empresa.app --launch --label inicio --json
$P device scan --serial SERIAL --label carrito --out scan/carrito
```

Escribe en `<outputRoot>/scan/<AAAAMMDD-HHMMSS>-<label>/` (o en `--out`):

| Archivo | Contenido |
| --- | --- |
| `scan.json` | `schema`, dispositivo, app, pantalla, `elements[]` y `stats` |
| `hierarchy.xml` | XML crudo de `uiautomator` |
| `screen.png` | Captura de la pantalla; se omite si `screencap` falla |
| `scan.md` | Tabla de selectores y comandos `adb` de navegación |

Cada elemento incluye `resource_id`, `test_id`, `text`, `content_desc`, `bounds`, flags de
interacción, `selectors[]` con `confidence` y un `recommended`. La recomendación prioriza el
`testId` corto único, luego el `resource-id` completo, luego `content-desc`/texto y, como último
recurso, `bounds`. Los elementos sin `testId` se modelan con `text` justificado; `bounds` no es
un selector válido del vocabulario.

Códigos de salida: `0` con inventario, `1` sin dispositivo, paquete ausente o fallo de
`uiautomator`, `2` destino no Android o parámetros inválidos. El procedimiento completo para un
agente está en `.agents/skills/qa-studio-app-scan/SKILL.md`.

### Navegación y grabación

`device tap|input|back|swipe` ejecutan acciones puntuales resolviendo el selector contra la
jerarquía visible. No reciben coordenadas salvo que se indique `--at` (no modelable):

```bash
P="python3 engine/cli.py --project projects/<proyecto>"

$P device tap --serial SERIAL --id demo-button
$P device tap --serial SERIAL --text "Confirmar"
$P device input --serial SERIAL --id demo-search --value "hola mundo"
$P device back --serial SERIAL
$P device swipe --serial SERIAL --from "80%,50%" --to "20%,50%" --duration 400
```

`--index <n>` desambigua coincidencias. `device record start` abre una sesión en
`<outputRoot>/record/<fecha>-<label>/record.json`; cada comando con `--record <sesión>` anota su
acción. `device record stop` escribe `functional/models/<módulo>/<ID>.yaml`:

```bash
SESSION=$($P device record start --label carrito --id TC-901 --module pedidos --priority alta \
  --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["session"])')

$P device tap --id demo-button --record "$SESSION"
$P device input --id demo-search --value "001" --record "$SESSION"
$P device back --record "$SESSION"
$P device record stop --session "$SESSION"
```

El modelo generado empieza con `open: {}`, usa `testId` o `text` justificado, reemplaza cada
`input` por `{{VALUE_n}}` en `env` y omite las acciones por coordenadas dejando constancia en
`note`. No agrega el caso a `plan.json`: se registra con `cases compile --register` o con el alta
por ID. Los asserts y las precondiciones se completan a mano. No grabar credenciales ni datos
personales: `record.json` y `env` conservan los valores de input en claro.

Códigos: `0` correcto, `1` error de dispositivo o modelo existente sin `--force`, `2` parámetros
inválidos o acción no modelable.

### Variables de pantalla en los casos

Antes de construir el árbol temporal, el motor resuelve el snapshot vigente o una lectura en vivo
y añade al `env` de cada caso:

| Variable | Valor |
| --- | --- |
| `DEVICE_SCREEN_WIDTH` | ancho efectivo en píxeles |
| `DEVICE_SCREEN_HEIGHT` | alto efectivo en píxeles |
| `DEVICE_DENSITY_DPI` | densidad efectiva |
| `DEVICE_DP_WIDTH` | ancho en dp (`px * 160 / dpi`) |
| `DEVICE_DP_HEIGHT` | alto en dp |
| `DEVICE_ORIENTATION` | `portrait` o `landscape` |

La inyección no sobrescribe una variable declarada por el caso. Si no hay snapshot vigente ni
dispositivo, no se inyecta ninguna y la corrida registra la advertencia.

En un modelo se referencian con la sintaxis habitual:

```yaml
steps:
  - swipe: {direction: UP}
  - type: {testId: demo-search-input, value: "{{DEVICE_ORIENTATION}}"}
```

Para gestos proporcionales, Maestro acepta porcentajes y no necesita aritmética en el YAML:

```yaml
- swipe:
    start: "80%,50%"
    end: "20%,50%"
    duration: 400
- scrollUntilVisible:
    element: {testId: demo-result-row}
    direction: DOWN
    timeout: 20000
```

Las variables describen la geometría del equipo para documentar y calcular márgenes: con
`DEVICE_DP_WIDTH` un margen fijo de `N` dp equivale al porcentaje `100 * N / DEVICE_DP_WIDTH`.
Maestro no evalúa aritmética en el YAML, así que el porcentaje resultante se escribe en el flujo,
mientras las variables quedan disponibles para el modelo, los reportes y los comandos que reciben
`-e`. La conversión base es `dp = px * 160 / dpi`.

## Compilador

`compiler.py` escribe `functional/cases/<modulo>/<ID>.yaml` **solo** para casos con modelo y pasos.
Los YAML históricos no se reescriben ni se migran. La cabecera identifica el artefacto:

```yaml
# GENERATED: archivo generado por engine/compiler.py; no editar a mano.
# model: functional/models/solicitudes/TC-818.yaml
# model-sha256: 54d6d2...
```

- La salida es determinista: mismo modelo, mismo texto.
- El `appId` proviene de `package` en `project.json`; `env` resuelto se inyecta en la cabecera.
- `preconditions` se traducen a `runFlow` solo si el proyecto las declara.
- `cases compile --check` regenera en memoria y compara; devuelve `1` si falta un archivo o si el
  contenido diverge (`missing`, `stale`), sin escribir nada.
- Si el caso ya existe en `plan.json`, la compilación actualiza `flow`, `automation: auto`,
  `source: model` y `env`. Un modelo no indexado no se añade salvo `--register`.
- Un caso seleccionado con `--case` que no tiene modelo declarativo no es un error: se informa
  como `skipped` con su motivo y el comando termina con `0`.
  - `manual`: `caso manual: sin modelo que compilar`.
  - `not_implemented`: `caso no implementado`.
  - `deprecated`: `caso obsoleto: sin modelo que compilar`.
  - YAML historico sin modelo: `caso YAML sin modelo declarativo`.
  Un identificador que no existe ni en el plan ni como modelo sigue siendo error (`2`).
- La salida de `--check` resume `ok`, `skipped` y `divergentes`; `skipped` no cuenta como
  divergencia ni como error. Un lote mixto solo falla si un caso automatizado tiene el YAML
  `missing` o `stale`.

## Registro

`registry.py` reconstruye el inventario desde `plan.json`, los modelos y `functional/cases`, y lo
persiste en `projects/<id>/registry.db` (SQLite, generado, no versionado).

- `sync` es idempotente: borra y reinserta el contenido dentro de una transacción.
- Un `id` es único por proyecto. Es error que aparezca en dos YAML, en dos modelos, o que un modelo
  colisione con un caso YAML del plan.
- Un modelo sin entrada en el plan se registra con `in_plan=0`; no altera la selección de ejecución.
- `results.json` de `outputRoot` aporta `last_status`, `last_duration_s`, `last_run_id` y
  `last_run_at` (se conserva la corrida más reciente por caso).
- `search` filtra por `id` exacto, módulo, estado o texto libre sobre id, título, módulo y Jira.

## CLI de casos y registro

```bash
P="python3 engine/cli.py --project projects/<proyecto>"

$P cases list --module solicitudes --state implemented --search demo
$P cases show TC-796
$P cases new TC-900 --module solicitudes --title "Nuevo caso" --jira-parent TC-9
$P cases import --ids TC-901,TC-902 --module solicitudes
$P cases import --csv alta.csv
$P cases validate [--strict]
$P cases compile [--check] [--case TC-900] [--register] [--no-plan] [--dry-run]
$P registry sync
$P registry search --text demo --module solicitudes
```

Códigos de salida: `0` correcto; `1` hallazgos (errores de validación, divergencia de compilación,
colisión de identificadores); `2` error de configuración o petición inválida (proyecto, id, módulo,
CSV). `--dry-run` está disponible en `cases new`, `cases import`, `cases compile` y
`registry sync`.

`cases validate` incluye en su salida una línea `omitido <ID> <estado>: <motivo>` por cada caso
`manual`, `not_implemented` o `deprecated`, usando el `reason` de `plan.json` cuando existe, y un
resumen `errores=N advertencias=N omitidos=N`. Los casos omitidos no cuentan como error ni como
advertencia, tampoco con `--strict`.

`cases new` e `cases import` crean esqueletos sin pasos, en estado derivado `not_implemented`, y los
registran en `plan.json` salvo `--no-plan`. No inventan pasos ni modifican Jira. Si el ID ya existe
en el plan como `manual` o `not_implemented` y no tiene modelo ni YAML propio, el alta lo convierte:
crea el esqueleto y reemplaza la entrada del plan por `source: model`, `automation: not_implemented`
y `model`, sin conservar el `reason` anterior. Un caso automatizado o con YAML propio sigue
rechazándose como duplicado.

## Pruebas

```bash
python3 -m unittest discover -s engine/tests -t engine/tests
```

- `test_runner_logic.py`: parseo y atribución de JUnit, selección, cuarentena, `--changed-since`,
  árbol temporal, percentiles, agregación, reintentos, reparto entre dispositivos y el flujo
  batch/single con funciones de dispositivo sustituidas.
- `test_project_config.py`: carga, resolución de rutas, valores por defecto y rechazo de
  `project.json` inválidos (archivo, JSON, claves, módulos, `appRoot`, seriales, plataforma,
  sesión, patrón de identificador) más validación del plan.
- `test_fixture_pipeline.py`: corrida completa del proyecto ficticio `projects/_fixture` con un
  `maestro` falso (batch, single, smoke, filtro por caso, `--out` y paridad de `--list` entre el CLI
  del motor y el envoltorio del proyecto).
- `test_yamllite.py`: mapas y secuencias en bloque y en línea, comentarios, líneas, errores de
  sintaxis y emisión determinista.
- `test_casemodel.py`: campos obligatorios, prioridad, módulo, patrón de id, acciones y estados,
  selectores por texto, variables no definidas y ciclos, `runFlow`/`teardown` y líneas de error.
- `test_compiler.py`: cabecera y hash, determinismo, mapeo de todo el vocabulario, resolución de
  `env`, `--check` (`missing`/`ok`/`stale`), esqueletos omitidos, plan y `--dry-run`.
- `test_registry.py`: inventario, modelo fuera del plan, idempotencia, colisiones plan/YAML/modelo,
  YAML huérfano, divergencia, `reason` del plan, búsquedas y último resultado.
- `test_cli_cases.py`: alta por ID y CSV, `--dry-run`, `--no-plan`, códigos de salida, `validate`,
  `compile --check` con lotes mixtos (`auto` + `manual` + `not_implemented`), `skipped` sin error,
  divergencia real, `registry sync/search` y ciclo completo en una copia de `_fixture`
  (alta → compilación → corrida simulada). Incluye la comprobación de un caso manual sin modelo
  sobre una copia de proyecto.
- `test_deviceinfo.py`: parseo de cada bloque con fixtures de texto de `adb` (`wm size` con y sin
  override, densidad con override, batería en carga y descarga, paquete presente y ausente),
  `collect` con `adb` falso (secciones completas, dispositivo ausente, `unauthorized`, `adb`
  inexistente y timeout), snapshot/`--cached`, TTL, configuración `deviceInfo` e inyección de
  variables `DEVICE_*` sin sobrescribir las del caso.
