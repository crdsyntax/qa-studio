# QA Studio — motor desacoplado multi-proyecto y multi-plataforma

Repositorio autónomo que integra el motor declarativo de suites funcionales (`engine/`), la interfaz
web local (`studio/`) y el catálogo híbrido de proyectos (`projects/`). Ejecuta suites de Maestro
sobre Android y navegadores web (Chromium), en lote o caso por caso, y genera resultados, métricas
estadísticas y reportes formales sin acoplamiento a un cliente o repositorio específico.

```
qa-studio/
├── engine/                     Motor genérico (Python 3.10+, solo biblioteca estándar)
│   ├── cli.py                  Punto de entrada CLI (run, list, plan, lint, init, cases, registry, device)
│   ├── scaffold.py             Inicializador declarativo de proyectos nuevos
│   └── tests/                  Suite unitaria autocontenida
├── studio/                     Interfaz web local: servidor HTTP loopback y SPA sin etapa de build
│   ├── server.py
│   ├── web/                    index.html, app.js, styles.css
│   └── tests/                  Suite unitaria de API, comandos, vistas y registro híbrido
├── projects/                   Catálogo central y registro de rutas externas
│   ├── external.json           Registro local de suites alojadas en repositorios externos (no versionado)
│   ├── _fixture/               Fixture Android de validación interna
│   ├── _fixture-web/           Fixture multiplataforma (Android + Web)
│   └── <proyecto>/             Definiciones alojadas en el catálogo central
└── reviews/                    Directorio local por defecto de artefactos y reportes (no versionado)
```

El motor **no contiene valores de ningún proyecto**: ni rutas absolutas, ni paquetes, ni seriales,
ni identificadores de caso. Todo proviene de `project.json`.

## Ejecución

Desde la raíz de `qa-studio`:

```bash
# Inicializar un proyecto nuevo (web o android)
python3 engine/cli.py init projects/MiApp-Web \
  --id MiApp-Web --name "Mi Aplicación Web" --platform web \
  --modules acceso,contenido --base-url http://127.0.0.1:3000

# Listar la selección (no toca el dispositivo ni el navegador)
python3 engine/cli.py --project projects/MiApp-Web list

# Ver qué se ejecutaría
python3 engine/cli.py --project projects/MiApp-Web plan --tier smoke

# Ejecutar el subconjunto de humo
python3 engine/cli.py --project projects/MiApp-Web run --tier smoke

# Inventariar esperas sin timeout
python3 engine/cli.py --project projects/MiApp-Web lint
```

Verbos: `run` (por defecto), `list`, `plan` (equivalente a `--dry-run`) y `lint`
(equivalente a `--lint-waits`). Los flags históricos (`--tier`, `--module`, `--case`,
`--batch/--no-batch`, `--screenshots`, `--attempts`, `--case-timeout`, `--module-timeout`,
`--step-timeout`, `--changed-since`, `--include-quarantine`, `--no-device-setup`,
`--lint-waits`, `--dry-run`, `--devices`, `--label`, `--out`, `--serial`, `--package`,
`--maestro`, `--target`, `--list`) siguen disponibles con el mismo significado. `--target` elige
el destino declarado en `targets[]`; sin él se usa el primero.

Los verbos `cases`, `registry` y `device` gestionan el modelo declarativo, el registro y la
información del dispositivo:

```bash
P="python3 engine/cli.py --project projects/<id>"

$P cases list --module contenido --state implemented
$P cases show TC-01
$P cases validate --strict
$P cases compile --check
$P registry sync
$P registry search --text login
$P device info --json --save
$P device info --cached
```

También se puede ejecutar el módulo con `python3 -m engine.cli` desde `qa-studio/`.

`--out` admite una ruta absoluta o una relativa; las relativas se resuelven contra `outputRoot`
del proyecto. Sin `--out`, el directorio de la corrida es
`<outputRoot>/<runPrefix>-<YYYYMMDD-HHMM>[-etiqueta]/` con `results.json`, `metrics.json`,
`resumen.csv`, `report.md` y `raw/`.

La misma operación está disponible en el **QA Studio** (`studio/`), una interfaz local que
lanza el CLI como subproceso, permite dar de alta o vincular proyectos externos, muestra el log en vivo y publica el historial:

```bash
python3 studio/server.py          # http://127.0.0.1:8765
```

## Crear un proyecto nuevo

1. Crear el árbol de recursos. Los nombres de carpeta son una convención, no una imposición:
   la ruta real se declara en `paths`.

   ```bash
   mkdir -p projects/mi-app/functional/{cases/demo,flows,data}
   ```

2. Declarar el plan. `functional/data/plan.json`:

   ```json
   {
     "cases": [
       {
         "id": "DEMO-01",
         "title": "Caso de ejemplo",
         "module": "demo",
         "automation": "auto",
         "flow": "cases/demo/DEMO-01.yaml",
         "env": { "ITEM_CODE": "001" }
       }
     ]
   }
   ```

   - `automation`: `auto`, `manual` o `not_implemented`.
   - `flow` se resuelve contra el directorio padre de `paths.cases` y, si no existe ahí, contra el
     directorio del `project.json`.
   - Los casos `manual` y `not_implemented` se informan pero no se ejecutan.

3. Declarar niveles (`functional/data/tiers.json`), cuarentena
   (`functional/data/quarantine.json`) y mapeo de cambios
   (`functional/data/module_map.json`). Los tres admiten listas vacías:

   ```json
   { "tiers": { "smoke": { "cases": [] }, "module": {}, "full": {} } }
   { "cases": [] }
   { "mappings": [] }
   ```

4. Escribir el flujo compartido `functional/flows/inicio.yaml` y un YAML por caso. Los subflujos
   se referencian en relativo al propio YAML (`../../flows/inicio.yaml`); el runner conserva esa
   estructura en el árbol temporal.

5. Crear `projects/mi-app/project.json` (contrato mínimo):

   ```json
   {
     "id": "mi-app",
     "name": "Mi App",
     "platform": "android",
     "package": "com.example.miapp",
     "appRoot": "../../../mi-app",
     "outputRoot": "../../../docs/reviews/mi-app",
     "devices": [{ "serial": "SERIAL", "label": "Equipo", "role": "primary" }],
     "modules": ["demo"],
     "paths": {
       "plan": "functional/data/plan.json",
       "tiers": "functional/data/tiers.json",
       "quarantine": "functional/data/quarantine.json",
       "moduleMap": "functional/data/module_map.json",
       "cases": "functional/cases",
       "flows": "functional/flows"
     }
   }
   ```

   Todas las rutas se resuelven contra el directorio del `project.json`. En el ejemplo el archivo
   vive en `projects/mi-app/`, por eso `appRoot` y `outputRoot` suben tres niveles.

6. Validar sin dispositivo y ejecutar:

   ```bash
   python3 engine/cli.py --project projects/mi-app list
   python3 engine/cli.py --project projects/mi-app plan --target web
   python3 engine/cli.py --project projects/mi-app run --tier smoke --target web
   ```

   `list` y `plan` no invocan `adb` ni Maestro. La validación es estricta: archivo inexistente,
   JSON inválido, clave faltante, módulo sin directorio de casos, `appRoot` inexistente, serial
   repetido o flujo de caso ausente abortan con un mensaje que nombra la clave y la ruta.

### Destinos

Un proyecto puede declarar Android y web en el mismo `project.json`; los casos y el plan son
compartidos. El árbol temporal convierte la cabecera `appId` en `url` (o al revés) según el destino.

```json
"targets": [
  { "id": "android", "platform": "android", "package": "com.example.miapp",
    "devices": [{ "serial": "SERIAL", "label": "Equipo" }] },
  { "id": "web", "platform": "web", "baseUrl": "https://app.example.com",
    "browser": "chromium", "headless": true, "viewport": "1280x800" }
]
```

Sin `targets`, el contrato legacy (`platform`, `package`, `devices` en la raíz) se interpreta como
un único destino. `platform: "ios"` se carga y valida, permite `list`, `plan` y `lint`, y bloquea
`run` con un mensaje explícito hasta que exista implementación iOS.

### Claves opcionales

| Clave | Efecto |
| --- | --- |
| `maestro.binary`, `maestro.javaHome` | Binario y `JAVA_HOME` usados al invocar Maestro; `--maestro` y `MAESTRO_BIN` tienen prioridad sobre el binario |
| `adb.binary` | Ruta de `adb`; si no existe se usa `ADB_BIN` o `adb` del `PATH` |
| `session.mode` | `preauthenticated` exige `session.flow`; `none` omite la verificación |
| `caseIdPattern` | Expresión regular con un grupo de captura para atribuir el JUnit; por defecto `([A-Z][A-Z0-9]*-\d+)` |
| `paths.defects` | JSON de defectos de flujo que se incluye en el reporte |
| `paths.sanitize` | JSON de patrones de enmascaramiento |
| `deviceSetup` | Lista `[namespace, clave, valor]` aplicada al dispositivo (por defecto la preparación Android) |
| `timeouts.caseSeconds`, `timeouts.stepMillis` | Valores por defecto de `--case-timeout` y `--step-timeout` |
| `report.runPrefix` | Prefijo del nombre de corrida y de los reportes (por defecto `functional`) |
| `report.title`, `report.method`, `report.limitations` | Textos propios en `report.md` |

## Reportes

Cada corrida publica en `outputRoot`:

| Archivo | Contenido |
| --- | --- |
| `results.json` | Dispositivo, versión, sesión, selección, resumen y detalle por caso |
| `metrics.json` | Duraciones por caso y módulo, total, media, mediana, p95, `setup_s`, `overhead_s` |
| `resumen.csv` | Una fila por caso con estado, intentos, evidencia y motivo |
| `report.md` | Reporte formal: rendimiento, cuarentena, método, resultados, estabilidad, fallos, errores de infraestructura y casos manuales |
| `raw/` | `maestro.log`, `junit.xml`, capturas de fallo y jerarquías por caso o por lote |

## Pruebas

Sin dispositivo, `adb` ni Maestro real:

```bash
python3 -m unittest discover -s engine/tests -t engine/tests
```

El proyecto `projects/_fixture` demuestra que el motor funciona con un paquete, módulos e
identificadores inventados; nunca debe ejecutarse contra el teléfono.

## Alta de un caso nuevo por ID

El alta no inventa pasos ni modifica Jira. Crea un modelo esqueleto y, salvo `--no-plan`, una
entrada `not_implemented` en `plan.json`.

```bash
P="python3 engine/cli.py --project projects/<proyecto>"

# 1. Crear el esqueleto (id unico, modulo declarado, titulo y padre Jira opcional)
$P cases new TC-900 --module solicitudes --title "Consultar elementos desde el modelo" \
  --jira-parent TC-9 --priority alta

# 2. Editar functional/models/solicitudes/TC-900.yaml:
#    completar env, preconditions, steps y teardown segun el vocabulario documentado
#    en engine/README.md. Los selectores son testId; text exige allowText y reason.

# 3. Validar y compilar
$P cases validate
$P cases compile

# 4. Verificar el plan y el registro
$P cases show TC-900
$P registry sync
$P registry search --id TC-900

# 5. Ejecutar solo ese caso (requiere dispositivo y Maestro reales)
$P run --case TC-900
```

La compilación escribe `functional/cases/<modulo>/<ID>.yaml` con cabecera generada y hash del
modelo, y actualiza la entrada del plan a `automation: auto` con su `flow`. Si el caso se creó con
`--no-plan`, la compilación no lo indexa salvo `cases compile --register`.

Alta masiva sin pasos:

```bash
$P cases import --ids TC-901,TC-902 --module solicitudes
$P cases import --csv alta.csv     # columnas: id,title,module,parent,status
$P cases import --ids TC-903 --module solicitudes --dry-run
```

## Escaneo de una app instalada (sin código fuente)

`device scan` permite trabajar con una app Android ya instalada, sin repositorio ni build
propio. Lee la jerarquía real por USB (`uiautomator dump`), captura la pantalla y publica los
selectores que expone la app:

```bash
P="python3 engine/cli.py --project projects/<id>"

$P device scan --serial SERIAL --package com.empresa.app --launch --label inicio --json
$P device scan --serial SERIAL --label carrito --out scan/carrito
```

Cada escaneo escribe `<outputRoot>/scan/<fecha>-<label>/` con `scan.json`, `hierarchy.xml`,
`screen.png` y `scan.md`. El agente usa `scan.json` para redactar el modelo, prefiere `testId` y,
si la app no lo expone, usa `text` con `allowText` y `reason`.

La navegación se hace por selector, sin coordenadas manuales, y puede grabarse para emitir el
modelo:

```bash
$P device tap --serial SERIAL --id demo-button
$P device input --serial SERIAL --id demo-search --value "hola mundo"
$P device back --serial SERIAL

SESSION=$($P device record start --label carrito --id TC-901 --module pedidos --priority alta \
  --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["session"])')
$P device tap --id demo-button --record "$SESSION"
$P device input --id demo-search --value "001" --record "$SESSION"
$P device record stop --session "$SESSION"
```

`record stop` escribe `functional/models/<módulo>/<ID>.yaml` con `open`, los selectores
observados, `{{VALUE_n}}` para los textos y una nota con las acciones que no se pudieron modelar.
Los asserts se completan después.

El procedimiento operativo para un agente de IA está en
`.agents/skills/qa-studio-app-scan/SKILL.md`; el detalle técnico en `engine/README.md`.

## Migración opcional de un YAML existente

Los YAML históricos existentes siguen siendo fuente de verdad de sí mismos y **no se migran en bloque**.
Un caso puntual puede convertirse en modelo si se necesita editar sus pasos de forma declarativa:

1. Crear el modelo con el mismo `id`, `module`, `title` y `priority`.
2. Copiar los pasos del YAML al vocabulario del modelo (una acción por paso).
3. Retirar el YAML histórico y su `flow` del plan, o marcar el caso como `source: model`.
4. Ejecutar `cases validate`, `cases compile --register` y `cases compile --check`.
5. Confirmar que `list` conserva el número de casos y que `tier smoke` y la cuarentena no cambian.

La deduplicación impide que un mismo `id` exista a la vez como YAML propio y como modelo: el
registro falla con `id-collision` hasta completar el corte.

## `--check` en CI

El chequeo detecta artefactos generados ausentes o desincronizados respecto de su modelo, sin
escribir archivos ni tocar el dispositivo:

```bash
python3 engine/cli.py --project projects/<proyecto> cases validate --strict
python3 engine/cli.py --project projects/<proyecto> cases compile --check
python3 engine/cli.py --project projects/<proyecto> registry sync --dry-run
```

Códigos: `0` correcto, `1` hallazgos (validación, divergencia o colisión), `2` configuración
inválida. En CI basta con ejecutar `cases validate --strict` y `cases compile --check` después de
cada cambio en `functional/models/` o en los YAML generados. `cases compile --check` emite
`missing`, `stale` u `ok` por caso; el job falla con cualquier `missing`/`stale`.

## Registro de casos

`projects/<id>/registry.db` es un almacén SQLite generado, no versionado. Se reconstruye con
`registry sync` desde `plan.json`, los modelos y `functional/cases`, e incorpora el último estado y
la duración de `results.json`. Un modelo sin entrada en el plan queda registrado con
`in_plan=0`: aparece en el registro y en `cases list`, pero no altera la selección de ejecución.

## QA Studio (interfaz local)

`studio/` es una GUI local sobre el motor y el registro. El servidor usa
`http.server.ThreadingHTTPServer`, escucha solo en `127.0.0.1` y no instala dependencias; el
frontend es una página HTML con JavaScript vanilla, sin CDN ni build. La documentación completa
(API, pantallas, seguridad y límites) está en `studio/README.md`.

```bash
python3 studio/server.py                 # 127.0.0.1:8765
python3 studio/server.py --port 8800     # otro puerto
```

Cinco pantallas:

1. **Proyectos** — contratos descubiertos en `projects`, dispositivos, `appRoot`, casos y
   último resultado; botón para validar el proyecto con `list`.
2. **Casos** — tabla del registro con filtros por módulo, estado, origen y texto; acciones
   `ver`, `validar` y `compilar` por caso.
3. **Alta por ID** — `cases new` y `cases import` (IDs o CSV), con resultado por ID; el alta no
   inventa pasos.
4. **Ejecución** — tier, módulos, IDs, modo, capturas y `dry-run`; log en vivo con estado y
   duración por caso. Una sola corrida activa: el resto queda en cola con su posición.
5. **Resultados** — historial desde `<outputRoot>/<runPrefix>-*` con recuentos, media, mediana,
   p95 y detalle por caso con evidencia.

Flujo recomendado: **alta por ID → validar (`cases validate --strict`) → compilar
(`cases compile`) → ejecutar (tier smoke) → revisar resultados**. El Studio ejecuta cada paso con
el mismo CLI documentado arriba y muestra la salida del motor sin reinterpretarla.

La API JSON interna (`/api/projects`, `/api/projects/<id>/cases`, `/api/projects/<id>/runs`,
`/api/jobs/<job>`, etc.) está documentada en `studio/README.md`; el servidor solo acepta verbos
del motor con una lista blanca de flags y valores validados.

Pruebas del Studio, sin dispositivo:

```bash
python3 -m unittest discover -s studio/tests -t studio/tests
```

## Aplicación de escritorio y empaquetado Debian (`.deb`)

`studio/desktop.py` ejecuta QA Studio como aplicación nativa de escritorio en Linux mediante
`GTK 3` y `WebKit2GTK 4.1`, levantando el servidor HTTP en un puerto loopback efímero (`127.0.0.1:0`)
y deteniéndolo automáticamente al cerrar la ventana. Cuando el árbol de instalación es de solo
lectura (`/usr/lib/qa-studio`), el catálogo escribible se aloja en `$XDG_DATA_HOME/qa-studio/projects`
(`~/.local/share/qa-studio/projects`).

```bash
# Ejecutar la ventana nativa directamente desde el repositorio
python3 studio/desktop.py

# Construir el paquete instalable Debian (dist/qa-studio_<version>_all.deb)
python3 packaging/build_deb.py

# Instalar en Debian / Ubuntu
sudo dpkg -i dist/qa-studio_0.2.0_all.deb

# Modos disponibles tras instalar /usr/bin/qa-studio:
qa-studio                        # Ventana nativa de escritorio
qa-studio server --port 8765     # Servidor HTTP local sin ventana
qa-studio engine --help          # Acceso directo al CLI del motor
qa-studio update --check         # Consultar actualizaciones en Cloudflare
qa-studio update --apply         # Descargar, verificar SHA-256 e instalar .deb
```

## Distribución de actualizaciones (Cloudflare Workers + R2)

`updates-worker/` contiene el Cloudflare Worker (`qa-studio-updates`) vinculado al bucket R2
`qa-studio-updates` (`https://qa-studio-updates.crdsyntax.workers.dev`). `studio/updater.py` y
`packaging/publish_update.py` gestionan la publicación atómica y la verificación criptográfica
`SHA-256` previa a cualquier invocación de `dpkg`:

```bash
# Publicar nueva versión (incrementa versión, construye .deb y sube artefacto + latest.json a R2)
python3 packaging/publish_update.py --bump patch --notes "Descripción de la entrega"

# Verificar estado remoto desde CLI
python3 studio/desktop.py update --check
```

## Estado de fases

Fase 2 — completada: modelo declarativo, compilador a Maestro, validador y registro SQLite por ID.
La migración de los YAML existentes es opcional y se realiza caso por caso; el plan conserva sus
casos, tiers y cuarentena sin cambios.

Fase 3 — MVP completado: `studio/` ofrece las seis pantallas (proyectos, casos, alta por ID,
dispositivo, ejecución y resultados), la API JSON, la cola de un trabajo por dispositivo, el
historial normalizado y la evidencia enlazada, con pruebas `unittest` sobre el fixture. Queda fuera
de este MVP y se planifica para la versión 1.0:

- captura automática de eventos táctiles del sistema (la grabación disponible usa
  `device tap|input|back|swipe --record` y `device record stop`);
- constructor/editor visual de pasos sobre el modelo de la fase 2;
- multi-dispositivo con cola por serial y consolidación de resultados;
- autenticación local y CSRF si el Studio se publica fuera de loopback;
- persistencia y cancelación de trabajos, comparación entre corridas, gestión de cuarentena y de
  patrones de sanitización.
