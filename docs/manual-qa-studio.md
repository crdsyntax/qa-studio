---
titulo: Manual de usuario de QA Studio
fecha: 2026-12-10
fuente: Repositorio qa-studio (studio/, engine/, packaging/), versión 0.2.0
alcance: Uso funcional, comercial y técnico; alta de casos, operación de las siete secciones, CLI y API local
audiencia: QA, automatización, liderazgo de calidad y TI
version: 0.2.0
---

# Manual de usuario — QA Studio

QA Studio es una aplicación local para diseñar, mantener y ejecutar pruebas funcionales
automatizadas sobre aplicaciones Android y web. Integra un motor declarativo sobre Maestro, un
registro de casos en SQLite, una interfaz de escritorio y un paquete Debian instalable.

Este documento es el manual de referencia. Explica el valor funcional de la herramienta, cómo
operar cada sección de la aplicación, cómo crear casos de prueba desde cero y qué contrato técnico
debe respetar un proyecto para ejecutarse.

Documentación complementaria del repositorio:

- `README.md`: visión general, empaquetado y distribución de actualizaciones.
- `engine/README.md`: contrato técnico del motor, vocabulario y compilador.
- `studio/README.md`: API, seguridad y límites de la interfaz.

## Contenido

1. [Resumen funcional y comercial](#1-resumen-funcional-y-comercial)
2. [Conceptos y modelo mental](#2-conceptos-y-modelo-mental)
3. [Instalación y primer arranque](#3-instalación-y-primer-arranque)
4. [Recorrido por la aplicación](#4-recorrido-por-la-aplicación)
5. [Creación de casos de prueba](#5-creación-de-casos-de-prueba)
6. [Ejecución y lectura de resultados](#6-ejecución-y-lectura-de-resultados)
7. [Referencia técnica](#7-referencia-técnica)
8. [Diagnóstico y soporte](#8-diagnóstico-y-soporte)
9. [Anexos](#9-anexos)

### Cómo usar este manual

| Perfil | Lectura recomendada |
| --- | --- |
| Dirección, calidad o preventa | Secciones 1, 3 y 6; anexo C para adopción |
| Analista QA | Secciones 2, 4 y 5 |
| Automatización | Secciones 5, 7 y 8 |
| TI / soporte | Secciones 3, 7.4 a 7.7 y 8 |

---

## 1. Resumen funcional y comercial

### 1.1 Qué es

QA Studio es una estación de trabajo de calidad que vive en el equipo del analista o del
automatizador. No es una plataforma SaaS: el motor, los casos, los resultados y las evidencias
permanecen en el disco local y solo se abre un puerto loopback (`127.0.0.1`). Un servidor central de
base de datos es opcional y solo actúa como espejo del registro.

Componentes:

| Componente | Función |
| --- | --- |
| Motor declarativo (`engine/`) | Interpreta el proyecto, selecciona casos, compila modelos, ejecuta Maestro y genera reportes |
| Registro SQLite (`registry.db`) | Inventario por caso con estado, origen, último resultado y duración |
| QA Studio (`studio/`) | Interfaz local, API JSON y cola de un trabajo por destino |
| Empaquetado Debian | Aplicación GTK con `/usr/bin/qa-studio`, servidor HTTP y CLI |
| Actualizaciones | Verificación HTTPS y SHA-256 antes de instalar una versión nueva |

### 1.2 Problema que resuelve

| Situación habitual | Respuesta de QA Studio |
| --- | --- |
| Suites de Maestro dispersas y sin inventario | Un registro único por proyecto, con estado, módulo y último resultado |
| Casos duplicados o divergentes entre Jira y el código | ID único, validación de colisión y compilación determinista |
| Ejecuciones que dependen de la memoria del analista | Selección por tier, módulo o caso, con simulación previa (`dry-run`) |
| Resultados sin trazabilidad | `results.json`, `metrics.json`, `resumen.csv`, `report.md` y evidencia por caso |
| Difícil demostrar avance de automatización | Estados `implemented`, `manual`, `not_implemented` y `deprecated` por caso |
| Equipos con Android y web | Un mismo plan y un mismo modelo, con destinos declarados por plataforma |

### 1.3 Propuesta de valor

- **Gobierno del inventario:** cada caso tiene ID, módulo, prioridad, origen y estado verificable.
- **Automatización incremental:** el alta crea el esqueleto y el equipo completa los pasos; no se
  inventan flujos ni se reescribe lo que ya funciona.
- **Operación sin nube obligatoria:** requisito habitual en banca, salud o clientes con datos
  sensibles; la sincronización central es opcional.
- **Evidencia defendible:** reporte formal, tiempos por caso, intentos, capturas de fallo y
  jerarquías de vistas, con enmascaramiento de datos sensibles.
- **Bajo costo de adopción:** Python estándar y Maestro; sin `npm`, sin contenedores y sin CDN.
- **Portabilidad:** el paquete `.deb` instala aplicación, servidor y CLI; el mismo motor se puede
  invocar desde CI.

### 1.4 Para quién

| Rol | Uso principal |
| --- | --- |
| QA manual | Alta de casos, revisión de pendientes y ejecución de verificaciones rápidas |
| Automatización | Modelos declarativos, selectores, compilación y depuración de fallos |
| Líder de calidad | Estado de automatización, tendencia de tiempos y reportes de entrega |
| Desarrollo | Reproducción de defectos con evidencia y validación de correcciones |
| TI | Instalación, dispositivos, actualizaciones y respaldo del registro |

### 1.5 Modalidad de entrega

- Aplicación de escritorio Linux (GTK 3 + WebKit2GTK) o servidor HTTP local.
- Catálogo de proyectos en `projects/`; en instalación de sistema, catálogo escribible en
  `~/.local/share/qa-studio/projects`.
- Actualizaciones publicadas por HTTPS con verificación criptográfica.
- Sin autenticación: el modelo de confianza es el usuario local. No debe exponerse fuera de
  loopback.

Las condiciones comerciales (licenciamiento, soporte, SLA y alcance contractual) no están definidas
en el repositorio y se acuerdan con el proveedor; este manual no las establece.

### 1.6 Alcance de la versión 0.2.0

Incluido:

- Siete secciones: Proyectos, Casos, Nuevos casos, Dispositivo, Ejecución, Resultados y Ajustes.
- Alta individual, alta declarativa con pasos, importación por IDs y CSV.
- Validación, compilación, registro SQLite y búsqueda de casos.
- Ejecución Android y web, en lote o caso por caso, con cola de una corrida activa.
- Información completa del dispositivo, depuración Wi-Fi, capturas de pantalla y snapshots.
- Escaneo de una app instalada por USB: jerarquía real, captura e inventario de selectores para
  crear casos sin código fuente ni build (`device scan`).
- Historial de corridas con métricas y evidencia enlazada.
- Sincronización opcional del registro con un servidor dbhub v1.

Fuera de alcance (documentado):

- Editor visual de pasos; los pasos se escriben en YAML.
- Captura automática de eventos táctiles del sistema; la grabación disponible usa
  `device tap|input|back|swipe --record` y `device record stop`.
- Ejecución paralela o consolidada entre Android y web.
- Cancelación de una corrida en curso desde la interfaz.
- Gestión de cuarentena, tiers o plan desde la interfaz.
- Comparación funcional entre corridas (qué casos cambiaron de estado) y galería de evidencias.
- Destino iOS (se declara, se valida y se bloquea la ejecución).

---

## 2. Conceptos y modelo mental

### 2.1 Flujo de trabajo

```
project.json
   │
   ├── plan.json ──────────────► selección (tier / módulo / caso / cuarentena)
   │        ▲                              │
   │        │                              ▼
   └── functional/models/<m>/<ID>.yaml ─► compilar ─► functional/cases/<m>/<ID>.yaml
            (modelo declarativo)                        (flujo Maestro generado)
                                                             │
                                                             ▼
                                                   ejecución Maestro
                                                             │
                                                             ▼
                                          results.json + metrics.json + report.md
                                                             │
                                                             ▼
                                                    registry.db (estado)
```

Regla práctica: **el modelo es la fuente editable; el flujo compilado es un artefacto generado.**
No se edita a mano un YAML con cabecera `GENERATED`, porque la siguiente compilación lo sobrescribe.

### 2.2 Glosario

| Término | Significado |
| --- | --- |
| Proyecto | Aplicación bajo prueba, definida por `project.json` y sus recursos |
| Destino (`target`) | Plataforma ejecutable del proyecto: Android o web. Se elige en la cabecera como **Entorno** |
| Módulo | Área funcional del producto: `acceso`, `contenido`, `pedidos`, etc. |
| Caso | Escenario con ID único, título, módulo y prioridad |
| Modelo | YAML declarativo con los pasos del caso (`functional/models/...`) |
| Flujo | YAML de Maestro. Puede ser generado desde un modelo o histórico (fuente directa) |
| Plan | `plan.json`: índice de casos con automatización, flujo, modelo, variables y metadatos |
| Tier | Nivel de ejecución: `smoke` (humo), `module` (por módulo) o `full` (todo) |
| Cuarentena | Casos excluidos temporalmente por inestabilidad conocida |
| Registro | `registry.db`: inventario por caso y último resultado |
| Corrida | Ejecución concreta, con fecha, destino, selección y artefactos |
| Evidencia | Capturas, logs, XML y jerarquías dentro del directorio de la corrida |
| Job | Corrida gestionada por el Studio con estado, cola y log en vivo |

### 2.3 Estados que verá en pantalla

Estados de caso:

| Valor | Etiqueta en la interfaz | Significado |
| --- | --- | --- |
| `implemented` | Automatizado | Tiene pasos y puede compilarse y ejecutarse |
| `manual` | Manual | Se ejecuta fuera de la herramienta; no se compila |
| `not_implemented` | Pendiente | Existe en el plan, pero no tiene pasos |
| `deprecated` | Obsoleto | Se conserva como referencia; no se compila |

Estados de resultado:

| Valor | Etiqueta | Significado |
| --- | --- | --- |
| `pass` | Aprobado | El caso cumplió sus aserciones |
| `pass_flaky` | Inestable | Aprobó después de reintentos |
| `fail` | Fallido | Una aserción o paso del producto falló |
| `error_infra` | Error entorno | Falló el dispositivo, Maestro o la infraestructura |
| `blocked` | Bloqueado | No pudo ejecutarse por una condición previa |
| `quarantined` | Cuarentena | Excluido de la selección por decisión del equipo |
| `manual` | Manual | Informativo, no ejecutado |
| `not_implemented` | Pendiente | Informativo, no ejecutado |

Estados de job del Studio: `queued` (en cola), `running` (en curso), `done` (completado, salida 0)
y `failed` (salida distinta de 0 o error de entorno).

### 2.4 Estructura de un proyecto

```text
projects/<id>/
├── project.json                 Contrato del proyecto
├── sanitize.json                Patrones de enmascaramiento (opcional)
├── device-info.json             Snapshot del dispositivo (generado, no versionado)
├── registry.db                  Registro SQLite (generado, no versionado)
└── functional/
    ├── data/
    │   ├── plan.json            Índice de casos
    │   ├── tiers.json           Niveles smoke/module/full
    │   ├── quarantine.json      Casos excluidos
    │   ├── module_map.json      Mapeo de cambios a módulos
    │   └── flow_defects.json    Defectos de flujo para el reporte (opcional)
    ├── models/<módulo>/<ID>.yaml   Modelos editables (fuente)
    ├── cases/<módulo>/<ID>.yaml    Flujos ejecutables (generados o históricos)
    └── flows/                   Subflujos compartidos: inicio, sesión, entorno, etc.
```

---

## 3. Instalación y primer arranque

### 3.1 Requisitos

| Requisito | Detalle |
| --- | --- |
| Sistema | Linux con Python 3.10 o superior |
| Escritorio | GTK 3 y WebKit2GTK 4.1 (o 4.0) para la ventana nativa |
| Android | `adb` en el `PATH` o ruta declarada; JDK compatible con Maestro (la instalación de referencia usa JDK 17) |
| Web | Maestro con soporte de Chromium; navegador Chromium |
| Almacenamiento | Espacio para corridas, capturas y jerarquías |

El paquete Debian declara `python3`, `python3-gi`, `gir1.2-gtk-3.0`,
`gir1.2-webkit2-4.1 | gir1.2-webkit2-4.0` y recomienda `adb` y `default-jre-headless`.

### 3.2 Formas de ejecución

Desde el repositorio:

```bash
cd qa-studio

# Ventana nativa de escritorio
python3 studio/desktop.py

# Servidor HTTP local sin ventana
python3 studio/server.py                 # http://127.0.0.1:8765
python3 studio/server.py --port 8800

# CLI del motor
python3 engine/cli.py --project projects/<id> list
```

Con el paquete instalado:

```bash
qa-studio                        # Ventana nativa
qa-studio server --port 8765     # Solo servidor HTTP
qa-studio engine --help          # CLI del motor
qa-studio update --check         # Consultar actualizaciones
qa-studio update --apply         # Descargar, verificar e instalar
```

Construcción e instalación del `.deb`:

```bash
python3 packaging/build_deb.py
sudo dpkg -i dist/qa-studio_0.2.0_all.deb
```

### 3.3 Rutas de datos

| Ruta | Uso |
| --- | --- |
| `projects/` | Catálogo central de proyectos |
| `projects/external.json` | Registro de suites externas vinculadas (local, no versionado) |
| `reviews/<proyecto>/` | Resultados y reportes por proyecto |
| `reviews/<proyecto>/screenshots/` | Capturas manuales tomadas desde la interfaz |
| `~/.config/qa-studio/cloud.json` | Configuración de sincronización (permisos 0600) |
| `~/.local/share/qa-studio/projects` | Catálogo escribible cuando la instalación es de solo lectura |
| `~/.cache/qa-studio/updates` | Paquetes descargados para actualización |

El catálogo se puede redirigir con la variable `QA_STUDIO_PROJECTS`.

### 3.4 Verificación inicial

1. Abra la aplicación o el servidor.
2. Confirme que la cabecera muestra **Proyecto** y **Entorno** con valores seleccionables.
3. En **Proyectos**, pulse **Comprobar** sobre un proyecto. La salida de `list` debe listar los casos
   sin errores de contrato.
4. Ejecute una simulación sin dispositivo:

```bash
python3 engine/cli.py --project projects/<proyecto> plan --tier smoke
```

`plan` y `list` no invocan `adb` ni Maestro, por lo que son seguros para validar la instalación.

5. El proyecto `projects/_fixture` existe solo para pruebas internas del motor. **No debe ejecutarse
   contra un teléfono real**: su paquete y sus seriales son ficticios.

### 3.5 Actualizaciones

La cabecera incluye el botón **Actualizaciones**. El diálogo permite **Comprobar ahora**, **Solo
descargar paquete** e **Instalar actualización**.

- La consulta usa HTTPS contra el manifiesto publicado en Cloudflare.
- La instalación descarga el `.deb`, valida metadatos Debian y verifica `SHA-256` antes de invocar
  `dpkg`.
- La elevación gráfica usa `pkexec`; si no está disponible, el paquete se descarga y se indica el
  comando manual.
- El canal se puede sustituir con `QA_STUDIO_UPDATE_URL` (solo HTTPS).

---

## 4. Recorrido por la aplicación

Mapa de secciones:

| Sección | Propósito principal | Cuándo usarla |
| --- | --- | --- |
| Proyectos | Elegir la aplicación, validar contrato y ver su estado | Al iniciar la jornada o dar de alta una suite |
| Casos | Inventario, detalle, validación y compilación por caso | Revisar cobertura y corregir modelos |
| Nuevos casos | Alta individual, declarativa o masiva | Incorporar escenarios al plan |
| Dispositivo | Conexión, Wi-Fi, snapshot y captura | Antes de ejecutar o al diagnosticar el equipo |
| Ejecución | Alcance, cola, log y progreso | Lanzar y seguir corridas |
| Resultados | Historial, métricas y evidencia | Analizar fallos y entregar reportes |
| Ajustes | Espejo del registro en la nube | Respaldo y trabajo entre equipos |

### 4.0 Cabecera global

Elementos permanentes:

- **Proyecto:** selecciona el proyecto activo. La selección afecta a todas las secciones.
- **Entorno:** selecciona el destino (`targets[]`) del proyecto. En proyectos con Android y web, el
  mismo plan se ejecuta contra la plataforma elegida.
- **Badge de contexto:** muestra el número de módulos del proyecto activo.
- **Versión:** muestra la versión instalada.
- **Actualizaciones:** abre el diálogo de actualización.
- **Navegación:** Proyectos, Casos, Nuevos casos, Dispositivo, Ejecución, Resultados y Ajustes.

Cada sección tiene una URL local equivalente (`/#/projects`, `/#/cases`, `/#/intake`,
`/#/device`, `/#/run`, `/#/results`, `/#/settings`), útil para marcadores.

### 4.1 Proyectos

**Para qué sirve.** Seleccionar la aplicación bajo prueba, revisar su configuración operativa,
validar el contrato y llegar a su historial.

**Qué muestra cada tarjeta.**

- Nombre, ID, número de módulos y badges de plataforma; `En uso` si es el proyecto activo y
  `Vinculado` si es una suite externa.
- **Cobertura:** total de casos, casos automatizados, casos rápidos (humo) y barra de avance.
- **Entorno:** etiqueta del primer dispositivo con su paquete o serial; en web, etiqueta del destino
  y URL sin esquema.
- **Última corrida:** aprobados sobre automatizados y fecha; `Sin historial` si no hay corridas.
- **Código fuente:** indica si la ruta declarada existe y muestra el nombre de la carpeta.

**Acciones por proyecto.**

| Acción | Efecto |
| --- | --- |
| **Seleccionar** | Activa el proyecto y su entorno en toda la aplicación |
| **Ejecutar / Ejecutar pruebas** | Activa el proyecto y abre la sección Ejecución |
| **Casos** | Abre el inventario del proyecto |
| **Resultados** | Abre el historial; solo aparece si hay corridas |
| **Comprobar** | Ejecuta `list` y muestra la salida literal del motor |
| **Desvincular** | Solo para suites externas: quita la ruta de `external.json`; no borra archivos |

**Crear un proyecto.**

1. Pulse **Nuevo proyecto**.
2. Complete:
   - **Identificador corto** (por ejemplo `Portal-Web`). Define el directorio y el patrón de IDs.
   - **Nombre de la aplicación**.
   - **Plataforma:** web (Chromium) o Android.
   - **Áreas o módulos:** separados por coma (`acceso,contenido,pedidos`).
3. Según la plataforma:
   - Web: dirección de prueba (`https://...` o `http://localhost:3000`) y resolución de ventana.
   - Android: paquete (`com.empresa.app`) y serial opcional.
4. Indique la **carpeta del código fuente** (`appRoot`) y, si desea, una **ubicación personalizada**
   para la suite.
5. Pulse **Crear proyecto**.

Resultado: se crea el árbol `functional/` con `plan.json`, `tiers.json`, `quarantine.json`,
`module_map.json`, `sanitize.json`, los directorios de módulos y un caso esqueleto inicial
(`<PREFIJO>-01`) en estado **Pendiente**. El `outputRoot` por defecto es `../../reviews/<id>` en el
catálogo central y `./reviews` en una ubicación externa.

**Vincular una carpeta existente.**

1. Pulse **Vincular carpeta existente**.
2. Indique la ruta de la carpeta que contiene `project.json`.
3. Pulse **Vincular carpeta**.

La suite se registra en `projects/external.json`. No se copian ni se mueven archivos. Es la vía para
trabajar con repositorios de prueba que ya viven en el árbol de la aplicación.

**Lectura del resultado.** El panel **Resultado de comprobación** muestra la salida de `list`. Si el
contrato es inválido, el mensaje nombra la clave y la ruta; corríjalo antes de continuar.

**Errores comunes.**

| Mensaje | Causa | Acción |
| --- | --- | --- |
| `no existe project.json` | Ruta incorrecta al vincular | Verifique la carpeta |
| `El identificador ... no es válido` | ID con caracteres no permitidos | Use letras, números, `.`, `-` o `_` |
| `El paquete Android no es válido` | Falta el dominio inverso | Use `com.empresa.app` |
| `Debe declarar al menos un módulo` | Lista vacía | Declare al menos un área |
| `Ya existe un archivo project.json` | Proyecto duplicado | Elija otro directorio o vincúlelo |

### 4.2 Casos

**Para qué sirve.** Explorar el inventario, filtrar, inspeccionar el detalle, validar y compilar
casos, y lanzar la ejecución de un caso concreto.

**Filtros.**

- **Módulo:** todos o uno declarado.
- **Estado:** automatizados, manuales, pendientes u obsoletos.
- **Definición:** flujo directo (`yaml`) o modelo declarativo (`model`).
- **Buscar:** código, título, módulo o incidencia.
- **Limpiar** restablece los filtros.

**Columnas y acciones.**

| Columna | Contenido |
| --- | --- |
| Caso de prueba | Título, ID, origen y clave Jira si difiere del ID |
| Módulo | Área funcional |
| Automatización | Estado derivado del caso |
| Último resultado | Estado de la última corrida o **Sin ejecutar** |
| Duración | Segundos de la última ejecución |
| Acciones | Ejecutar, Detalle, Validar, Compilar, Convertir en automatizado |

Detalle de acciones:

- **Ejecutar** (solo automatizados): abre **Ejecución** con el caso preseleccionado.
- **Detalle:** abre un modal con ID, módulo, título, estado, origen, Jira, prioridad, rutas del
  modelo y del YAML, último estado, duración, última corrida y el motivo completo cuando el caso no
  es compilable. Permite **Validar**, **Compilar**, **Convertir en automatizado** y copiar las rutas
  del YAML o del modelo. Se cierra con `Escape`, con el botón o con un clic en el fondo.
- **Validar:** ejecuta `cases validate --strict` y muestra incidencias del caso.
- **Compilar:** ejecuta `cases compile --case <ID>` y regenera el flujo.
- **Convertir en automatizado:** disponible para casos manuales o pendientes sin modelo ni YAML.
  Abre el formulario de alta con ID, módulo y título precargados.

**Acciones de la barra superior.**

| Botón | Comando equivalente |
| --- | --- |
| **Nuevo caso declarativo** | Abre el formulario con pasos y compilación |
| **Comprobar integridad** | `cases validate --strict` |
| **Sincronizar flujos** | `cases compile --check` |

**Paginación.** La tabla permite 10, 25, 50 o 100 filas; la paginación no altera los filtros.

**Cómo interpretar los avisos.** Los casos `manual`, `not_implemented` y `deprecated` muestran su
`reason` y no permiten compilar. El Studio los presenta como aviso, no como error; el motor los
devuelve como `skipped`.

**Errores comunes.**

| Situación | Causa | Acción |
| --- | --- | --- |
| Compilar deshabilitado | Caso manual, pendiente u obsoleto | Use **Convertir en automatizado** si aplica |
| `id-collision` | El ID existe como modelo y como YAML | Conserve una sola definición |
| `stale` en `--check` | El flujo no coincide con el modelo | Pulse **Compilar** |
| Sin resultados | La corrida nunca incluyó el caso | Ejecute el caso o el tier que lo contiene |

### 4.3 Nuevos casos

**Para qué sirve.** Dar de alta casos individuales, crear un caso declarativo con pasos o importar
varios códigos desde una lista o un archivo CSV.

> El alta **no inventa pasos** ni modifica Jira. Crea el esqueleto y la entrada del plan; los pasos se
> escriben en el modelo o en el formulario declarativo.

**Registro individual.**

1. Complete **Código del caso**, **Módulo**, **Título descriptivo**, **Prioridad** e **Incidencia
   asociada** (opcional).
2. Opcionalmente, escriba **Pasos declarativos (YAML)**. Si los escribe, la herramienta guarda el
   modelo, compila el flujo e indexa el caso como automatizado.
3. Marque **Previsualizar sin guardar cambios** si solo desea validar la operación.
4. Pulse **Registrar caso**.

**Caso declarativo desde Casos.**

1. En **Casos**, pulse **Nuevo caso declarativo**.
2. Complete ID, módulo, título, prioridad y padre Jira.
3. Añada precondiciones, una por línea.
4. Escriba los pasos como lista YAML. El formulario trae un ejemplo:

   ```yaml
   - tap: { testId: boton-accion }
   - assert: { testId: vista-resultado, state: visible }
   ```

5. Deje marcado **Compilar a flujo ejecutable y almacenar en SQLite**.
6. Pulse **Guardar y registrar en SQLite**.

Nota de vocabulario: el texto de ayuda del formulario menciona `fill`. El vocabulario válido del
motor es **`type`** (que equivale a `tapOn` + `inputText`). Un paso con `fill` se rechaza con
`step-action`.

**Importación en lote.**

1. Introduzca códigos separados por coma o salto de línea, **o** seleccione un CSV.
2. Elija el **módulo predeterminado** (obligatorio para IDs), la **prioridad** y el **padre Jira**.
3. Marque la simulación si desea previsualizar.
4. Pulse **Importar lote**.

Columnas del CSV: `id,title,module,parent,status,priority`. Son obligatorias `id`, `title` y
`module`; `status` admite `not_implemented`, `manual` o `deprecated`. `ids` y `csv` son
excluyentes.

**Resultado de la operación.** La tabla muestra, por código, el estado (`created`, `dry-run` o
`error`) y la ruta o el mensaje del motor. **Comprobar plan** ejecuta la validación del proyecto.

**Errores comunes.**

| Mensaje | Causa | Acción |
| --- | --- | --- |
| `ya existe en el proyecto` | ID duplicado en plan, modelo o YAML | Use otro ID o convierta el caso existente |
| `el id ... no cumple el patron` | Formato distinto al `caseIdPattern` | Respete el prefijo, por ejemplo `TC-101` |
| `el modulo ... no esta declarado` | Módulo fuera de `project.json` | Declare el módulo o elija uno válido |
| `use 'ids' o 'csv', no ambos` | Carga mixta | Envíe una sola fuente |
| `el CSV no declara las columnas` | Encabezado incompleto | Incluya `id,title,module` |

### 4.4 Dispositivo

**Para qué sirve.** Comprobar el estado del teléfono o del navegador, preparar la conexión, guardar
un snapshot de diagnóstico y capturar la pantalla.

**Botones.**

| Botón | Efecto |
| --- | --- |
| **Actualizar estado** | Fuerza una lectura completa (`refresh=1`) |
| **Guardar perfil** | Escribe `device-info.json` con la lectura actual |
| **Copiar diagnóstico** | Copia el JSON completo al portapapeles |
| **Capturar pantalla** | Abre el diálogo de captura en vivo |

**Conexión Android.** El panel **Equipos ADB detectados** lista dispositivos USB y Wi-Fi con su
estado (`Conectado`, `Autorizar en pantalla`, `Sin respuesta`), transporte y serial. Acciones:

- **Usar este equipo:** activa el serial para la sesión actual del Studio.
- **Pasar a Wi-Fi:** ejecuta `adb tcpip` y conecta al endpoint resultante.
- **Fijar en proyecto:** escribe el serial como `primary` en `project.json` (persistente).
- **Desconectar:** cierra la sesión Wi-Fi.
- **Explorar red:** refresca la detección, incluidos anuncios mDNS.

**Depuración Wi-Fi.**

- **Conectar por Wi-Fi:** introduzca `IP:puerto` (Android 11+) o solo la IP (modo TCP/IP clásico,
  puerto 5555).
- **Vincular con código:** despliegue el formulario, indique el endpoint de vinculación y el código
  de 6 dígitos que muestra el teléfono. El Studio intenta conectar automáticamente al endpoint de
  conexión; si no lo detecta, indíquelo en el campo opcional.

**Tarjetas de información.** En Android se muestran ocho bloques: conexión, identidad, pantalla,
batería, almacenamiento, aplicación, entorno y herramientas. Los valores no disponibles aparecen
vacíos (`null`), nunca inventados; los comandos fallidos se listan en **Avisos detectados**.

En web no hay tarjetas de teléfono: se muestran **Destino** (URL, navegador, headless, viewport y
disponibilidad de Maestro) y **Herramientas**. **Guardar perfil** responde `409` porque el snapshot
no aplica.

**Captura de pantalla.**

1. Pulse **Capturar pantalla**.
2. Opcionalmente escriba una etiqueta (por ejemplo `TC-050-demo`).
3. Pulse **Capturar ahora**.
4. Descargue el PNG o reutilice las capturas recientes del proyecto.

Las capturas se guardan en `<outputRoot>/screenshots/` con nombre
`AAAAMMDD-HHMMSS[-etiqueta].png`; la galería muestra las últimas 30.

**Escanear una app instalada.** Para apps ajenas al código fuente no se requiere build ni
repositorio: el motor lee la pantalla visible por USB y publica sus selectores.

```bash
P="python3 engine/cli.py --project projects/<id>"
$P device scan --serial <serial> --package <paquete> --launch --label inicio --json
```

El resultado queda en `<outputRoot>/scan/<fecha>-<label>/` con `scan.json` (elementos,
`resource-id`, texto, `content-desc`, bounds y selector recomendado), `hierarchy.xml`,
`screen.png` y `scan.md` (tabla y comandos `adb`). Repita el escaneo con otra etiqueta después
de navegar.

**Navegar y grabar.** Los comandos `device tap`, `device input`, `device back` y `device swipe`
resuelven el selector contra la jerarquía actual. Si se ejecutan con `--record <sesión>`, la
acción queda anotada y `device record stop` genera el modelo:

```bash
SESSION=$($P device record start --label carrito --id TC-901 --module pedidos --priority alta \
  --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["session"])')
$P device tap --id demo-button --record "$SESSION"
$P device input --id demo-search --value "001" --record "$SESSION"
$P device record stop --session "$SESSION"
```

El modelo generado incluye `open`, los selectores y `{{VALUE_n}}` en `env`; las acciones por
coordenadas se omiten y se documentan en `note`. Los asserts y las precondiciones se completan
manualmente. Si el ID no existe en `plan.json`, regístrelo con `cases compile --register`. El
procedimiento para un agente está en `.agents/skills/qa-studio-app-scan/SKILL.md`.

**Snapshot y caché.** El banner indica si el serial está conectado o si se muestran datos del último
snapshot y su antigüedad. El TTL por defecto es de 300 segundos. El JSON completo está en el panel
inferior.

**Errores comunes.**

| Situación | Causa | Acción |
| --- | --- | --- |
| `Autorizar en pantalla` | Depuración USB no autorizada | Acepte el diálogo RSA en el teléfono |
| `no hay un dispositivo` | Sin USB ni Wi-Fi activo | Conecte o use `dry-run` |
| `adb no esta disponible` | Binario no encontrado | Instale `adb` o declare `adb.binary` |
| Snapshot `409` | Destino web o sin conexión | Use un destino Android conectado |
| Captura vacía | `screencap` falló | Actualice el estado y reintente |

### 4.5 Ejecución

**Para qué sirve.** Definir el alcance, lanzar la corrida y seguir el progreso caso por caso.

**Selección de alcance.** Cuatro tarjetas:

| Alcance | Comportamiento |
| --- | --- |
| **Casos específicos** | Ejecuta los casos automatizados marcados en la lista |
| **Por módulos** | Ejecuta todos los automatizados de los módulos elegidos |
| **Verificación rápida** | Ejecuta el tier `smoke` declarado en `tiers.json` |
| **Suite completa** | Ejecuta todos los automatizados (sin cuarentena salvo que la incluya) |

La lista de casos permite buscar por código, título o módulo, filtrar por módulo y limpiar la
selección. Debajo se muestran los casos seleccionados como chips.

**Opciones avanzadas.**

| Opción | Valores | Efecto |
| --- | --- | --- |
| Capturas de pantalla | Solo en fallo / En cada paso / Desactivadas | Controla `--screenshots` |
| Estrategia | Agrupada por módulo / Aislada por caso | `batch` o `single` |
| Incluir cuarentena | Sí/No | `--include-quarantine` |
| Modo simulación | Sí/No | `--dry-run`; verifica selección sin abrir la app |

**Botones.**

- **Simular selección:** valida la selección y muestra qué se ejecutaría, sin dispositivo.
- **Iniciar pruebas:** lanza la corrida real. Se deshabilita si el destino no está disponible o si no
  hay selección válida.

**Qué ocurre al lanzar.**

1. El Studio ejecuta `plan` con la misma selección para sembrar la tabla.
2. Encola el trabajo. Solo hay una corrida activa; el resto queda con su posición.
3. El log se actualiza cada 1,5 segundos con líneas numeradas.
4. Al terminar, la corrida se publica en Resultados y la tabla de la sesión ofrece el enlace.

**Banner de destino.** Indica si el serial declarado está conectado o si Maestro puede lanzar
Chromium. Si no, explica que la corrida real está bloqueada y que `dry-run` sigue disponible.

**Sesión de trabajo.** La tabla **Ejecuciones de esta sesión** muestra identificador, estado, inicio,
carpeta y acciones. Los trabajos viven en memoria: al reiniciar el servidor se pierden la cola y el
log, pero el historial en disco permanece.

**Errores comunes.**

| Situación | Causa | Acción |
| --- | --- | --- |
| Botón **Iniciar pruebas** deshabilitado | Destino no disponible o sin selección | Conecte el equipo o marque `dry-run` |
| `409 device` | Serial no conectado / Maestro ausente | Reconecte o instale Maestro |
| `422 selection` | Tier, módulo o ID inválido | Revise la selección y el plan |
| `smoke no declara casos` | `tiers.json` vacío | Declare el subconjunto de humo |
| Corrida sin evidencia | Capturas desactivadas | Seleccione "Solo en fallo" o "En cada paso" |

### 4.6 Resultados

**Para qué sirve.** Consultar el historial, las métricas y la evidencia de cada corrida.

**Tabla de historial.** Columnas: ejecución, fecha, alcance y entorno, aprobación, desglose, tiempos
(media / p95) y acciones.

El desglose resume fallidos, inestables, errores de entorno, manuales y cuarentena cuando existen. La
aprobación se colorea según el resultado.

**Detalle.**

- Tarjetas de resumen (total, aprobados, inestables, fallos, errores, cuarentena, pendientes,
  manuales).
- `run_id`, fechas, destino (dispositivo Android o URL web), duración total, fuente de las
  duraciones, código de salida y enlace a `report.md`.
- Tabla por caso con resultado, duración, intentos y enlaces a evidencia.
- Motivo del fallo y mensaje cuando aplica.

**Cómo leer las duraciones.** Si existe `metrics.json`, sus valores tienen prioridad. Si no, la
interfaz calcula media, mediana y p95 sobre los casos automatizados ejecutados. Una corrida antigua
sin métricas puede mostrar valores calculados distintos de las corridas nuevas.

**Evidencia.** La interfaz sirve solo archivos dentro del directorio de la corrida, con extensiones
permitidas (`.md .json .xml .txt .csv .log .yaml .yml .png .jpg .jpeg`) y un límite de 5 MB. No se
sirven archivos del proyecto ni del sistema.

**Errores comunes.**

| Situación | Causa | Acción |
| --- | --- | --- |
| Historial vacío | `outputRoot` sin corridas | Ejecute una corrida o revise `outputRoot` |
| "No se pudo abrir la evidencia" | Archivo fuera de la corrida o extensión no permitida | Use la evidencia enlazada |
| Tiempos distintos a la corrida anterior | Falta `metrics.json` | Regenerar la corrida o aceptar el cálculo |
| Corrida no aparece | `dry-run` no publica historial | Ejecute sin simulación |

### 4.7 Ajustes

**Para qué sirve.** Configurar el espejo del registro local en un servidor central y subir o bajar la
última versión de cada proyecto.

**Configuración.**

- **Modo de sincronización:** `Local (sin conexión)` o `Nube (espejo remoto)`.
- **Dirección del servidor:** URL HTTPS.
- **Token de la aplicación:** no se devuelve a la interfaz; solo se informa si existe.
- **Certificado de la CA (PEM):** ruta local al certificado cuando el servidor usa CA privada.
- **Sincronización automática:** preferencia guardada. En esta versión no se ejecuta un pull al
  arrancar ni un push diferido; el envío y la descarga se hacen desde la tabla por proyecto.

**Acciones.**

| Acción | Efecto |
| --- | --- |
| **Guardar configuración** | Persiste en `~/.config/qa-studio/cloud.json` (0600) |
| **Probar conexión** | Consulta el servicio y reporta versión y bases visibles |
| **Subir** | `PUT` con `X-Db-Base-Version`; un `409` indica conflicto |
| **Bajar** | `GET`; si el SHA local coincide no hace nada; antes de reemplazar guarda `registry.db.pre-pull-<epoch>` |

**Comportamiento.** Los nombres remotos son `qa-studio-<slug>.db`. La verificación TLS y de host no
se desactiva. Los errores de red o HTTP se muestran como mensaje operativo.

**Buenas prácticas.**

- La base local es la fuente de trabajo; la nube es un espejo versionado.
- Suba después de un `registry sync` estable y antes de cambiar de equipo.
- No comparta el token; no aparece en la interfaz ni en los reportes.
- Si hay conflicto, resuelva primero qué versión es la vigente; el pull conserva respaldo local.

**Errores comunes.**

| Mensaje | Causa | Acción |
| --- | --- | --- |
| Error TLS | CA no declarada o host distinto | Indique el PEM correcto |
| `401 unauthorized` | Token inválido o ausente | Revise el token |
| `409` conflicto | La versión remota cambió | Sincronice y reintente |
| Sin bases | Modo local o servidor sin registros | Cambie a modo nube y suba |

---

## 5. Creación de casos de prueba

Esta sección es el núcleo operativo. Un caso bien creado se ejecuta sin retoques manuales y produce
evidencia útil cuando falla.

### 5.0 Recorrido mínimo: de cero a ejecución

1. Seleccione el **Proyecto** y el **Entorno** en la cabecera.
2. Abra **Casos** y pulse **Nuevo caso declarativo**.
3. Complete **Código del caso** (`TC-101`), módulo, título y prioridad.
4. Escriba dos o tres pasos:

   ```yaml
   - open: {}
   - assert: { testId: pantalla-inicial, state: visible }
   ```

5. Deje marcado **Compilar a flujo ejecutable y almacenar en SQLite** y guarde.
6. Confirme que la fila aparece como **Automatizado** y que **Compilar** ya no está deshabilitado.
7. Abra **Ejecución**, elija **Casos específicos**, marque `TC-101` y pulse **Simular selección**.
8. Si el dispositivo está disponible, pulse **Iniciar pruebas**. Al terminar, abra **Resultados** y
   **Ver reporte**.

Sustituya `pantalla-inicial` por un `testId` real de la aplicación. Si el paso 6 no ocurre, revise el
mensaje del modal: el modelo no se compiló y el caso sigue como **Pendiente**.

### 5.1 Regla de oro

Un caso debe tener:

1. **ID único** que cumpla el `caseIdPattern` del proyecto.
2. **Módulo declarado** en `project.json`.
3. **Prioridad** (`critico`, `alta`, `media`, `baja`).
4. **Pasos deterministas**, con selectores estables.
5. **Una sola intención verificable**: un resultado esperado claro.
6. **Datos controlados** por variables de entorno, no escritos en varios lugares.

### 5.2 Elija la ruta de alta

| Ruta | Cuándo usarla | Dónde |
| --- | --- | --- |
| A. Esqueleto por ID | El caso ya existe en Jira/plan y se implementará después | **Nuevos casos → Registro individual** |
| B. Caso declarativo con pasos | Se conocen los pasos y se quiere ejecutar ya | **Casos → Nuevo caso declarativo** |
| C. Importación masiva | Alta de muchos IDs o migración desde CSV | **Nuevos casos → Importación en lote** |
| D. Flujo YAML directo | Ya existe un YAML de Maestro y no se migrará al modelo | `functional/cases/<módulo>/<ID>.yaml` + `plan.json` |
| E. App instalada sin código | La app ya está instalada y no hay repositorio ni build | `device scan` + `device record`, guiado por `.agents/skills/qa-studio-app-scan/SKILL.md` |

### 5.3 Ruta A: esqueleto y edición del modelo

1. En **Nuevos casos → Registro individual**, complete ID, módulo, título, prioridad y padre Jira.
2. Deje los pasos vacíos y pulse **Registrar caso**.
3. El sistema crea:
   - `functional/models/<módulo>/<ID>.yaml` (esqueleto),
   - la entrada en `plan.json` con `automation: not_implemented` y `source: model`.
4. Abra el modelo en el editor y complete `env`, `preconditions`, `steps` y `teardown`.
5. Vuelva a **Casos** y pulse **Validar** y luego **Compilar**.
6. Verifique que el caso pasa a **Automatizado** y que existe
   `functional/cases/<módulo>/<ID>.yaml`.

También puede hacerse por CLI:

```bash
P="python3 engine/cli.py --project projects/<id>"
$P cases new TC-101 --module contenido --title "Consultar un elemento" \
  --jira-parent TC-9 --priority alta
```

El comando imprime la ruta del modelo creado y la actualización de `plan.json`.

### 5.4 Ruta B: caso declarativo con pasos desde la interfaz

1. En **Casos**, pulse **Nuevo caso declarativo**.
2. Complete ID, módulo, título, prioridad y padre.
3. Escriba las precondiciones, una por línea (`session`, `online`, `clean-state`, etc.). Deben existir
   en `caseModel.preconditions` del proyecto para traducirse a flujos.
4. Escriba la lista de pasos:

   ```yaml
   - runFlow: inicio
   - tap: { testId: demo-search-input }
   - type: { testId: demo-search-input, value: "{{ITEM_CODE}}" }
   - waitFor: { testId: demo-item-01, state: visible, timeout: 10000 }
   - tap: { testId: demo-item-01 }
   - assert: { testId: demo-detail-panel, state: visible }
   ```

5. Deje marcado **Compilar a flujo ejecutable y almacenar en SQLite**.
6. Pulse **Guardar y registrar en SQLite**.

El resultado esperado es: modelo escrito, flujo compilado y caso indexado como **Automatizado**.

Si la compilación falla, el modal muestra el mensaje del validador y no publica el caso.

### 5.5 Ruta C: importación masiva

Por IDs:

```text
TC-101
TC-102
TC-103
```

o por CSV:

```csv
id,title,module,parent,status,priority
TC-201,Consultar contenido,contenido,TC-9,not_implemented,alta
TC-202,Agregar un elemento,pedidos,TC-9,not_implemented,media
TC-203,Validar total,pedidos,TC-9,not_implemented,media
```

La importación crea esqueletos sin pasos. No compila. Después se completa cada modelo y se compila
en lote:

```bash
P="python3 engine/cli.py --project projects/<id>"
$P cases validate --strict
$P cases compile
```

### 5.6 Ruta D: flujo YAML directo (histórico)

Un proyecto puede seguir usando YAML de Maestro sin modelo declarativo. Para ello, el plan debe
declarar el caso como `automation: auto` y un `flow` existente:

```json
{
  "id": "TC-301",
  "title": "Verificar portada",
  "module": "acceso",
  "automation": "auto",
  "flow": "cases/acceso/TC-301.yaml"
}
```

El YAML debe ser un flujo Maestro válido. El motor lo copia al árbol temporal, ajusta la cabecera
según el destino y ejecuta. En este modo no hay validación de esquema ni compilación: el control de
calidad depende del YAML y de la revisión del equipo.

Cuándo migrar al modelo: cuando se necesiten validaciones, reutilización de variables, edición
estructurada o paridad entre Android y web.

### 5.7 Anatomía de un modelo

```yaml
id: TC-101
title: Consultar un elemento de demostración
module: contenido
jira:
  key: TC-101
  parent: TC-9
priority: alta
status: not_implemented          # opcional: manual | deprecated
preconditions: [session]
env:
  ITEM_CODE: "001"
url: /contenido                   # solo web: ruta relativa a baseUrl
steps:
  - open: { testId: demo-nav-contenido }
  - type: { testId: demo-search-input, value: "{{ITEM_CODE}}" }
  - tap: { testId: demo-item-01 }
  - assert: { testId: demo-result-row, state: visible }
teardown: [clear-state]
tags: [contenido, demo]
note: Verifica la información del elemento base.
```

| Campo | Obligatorio | Regla |
| --- | --- | --- |
| `id` | Sí | Debe cumplir `caseIdPattern` y coincidir con el nombre del archivo |
| `title` | Sí | No vacío |
| `module` | Sí | Declarado en `project.json` |
| `priority` | Sí | `critico`, `alta`, `media` o `baja` |
| `jira.key` | No | Si difiere del ID, genera advertencia |
| `jira.parent` | No | Referencia de lectura; no se escribe en Jira |
| `preconditions` | No | Nombres declarados en `caseModel.preconditions` |
| `env` | No | Variables en MAYÚSCULAS_CON_GUION_BAJO |
| `url` | No | Solo web; `/ruta` o URL `http(s)` completa |
| `steps` | Sí | Lista de acciones; vacía solo si el estado es `not_implemented` |
| `teardown` | No | Nombres de flujos existentes |
| `status` | No | `not_implemented`, `manual` o `deprecated` |
| `tags`, `note` | No | Metadatos libres |

El estado se deriva: `manual` o `deprecated` si se declaran; `implemented` si hay pasos; en caso
contrario, `not_implemented`.

### 5.8 Vocabulario de acciones

Cada paso es un mapa con una sola acción.

| Acción | Cuerpo | Resultado en Maestro |
| --- | --- | --- |
| `open` | `{testId}` o vacío | `tapOn` por ID o `launchApp` |
| `tap` | `{testId}` o `{text, allowText, reason}` | `tapOn` |
| `type` | `{testId, value}` | `tapOn` + `inputText` |
| `assert` | `{testId, state}` | `assertVisible`, `assertNotVisible` o visibilidad con `enabled` |
| `waitFor` | `{testId, state, timeout?}` | `extendedWaitUntil` |
| `scroll` | `{testId, direction?, timeout?}` | `scrollUntilVisible` |
| `swipe` | `{direction}` o `{start, end, duration?}` | `swipe` |
| `back` | — | `back` |
| `screenshot` | `nombre` o `{name}` | `takeScreenshot` (se elimina en capturas `on-fail`/`never`) |
| `runFlow` | `nombre/ruta` o `{flow, env?}` | `runFlow` relativo al flujo compilado |
| `setOffline` / `setOnline` | — | Flujo declarado en `caseModel.flows` |

Estados válidos: `visible`, `notVisible`, `enabled`, `disabled`. `waitFor` solo admite los dos
primeros; `enabled` y `disabled` exigen `testId`.

Direcciones: `UP`, `DOWN`, `LEFT`, `RIGHT`.

### 5.9 Selectores, texto y variables

**Selectores.**

- `testId` es el selector preferido. En Android corresponde a `resource-id`; en React Native, al
  `testID`.
- `text` solo se acepta con `allowText: true` y un `reason` no vacío. Sin justificación es error
  (`selector-text-justification`); con justificación es advertencia (`selector-text`).
- No se permite `testId` y `text` en el mismo paso (`selector-ambiguous`).

**Variables.**

- `{{VAR}}` se resuelve desde `env`. Una variable no definida es error (`variable-undefined`); un
  ciclo es error (`variable-cycle`).
- El motor inyecta variables de pantalla cuando hay dispositivo o snapshot vigente:
  `DEVICE_SCREEN_WIDTH`, `DEVICE_SCREEN_HEIGHT`, `DEVICE_DENSITY_DPI`, `DEVICE_DP_WIDTH`,
  `DEVICE_DP_HEIGHT`, `DEVICE_ORIENTATION`.
- La inyección no sobrescribe variables declaradas por el caso.

**Subflujos.**

- `runFlow` y `teardown` se resuelven contra `functional/flows` y el directorio del proyecto.
- Un flujo inexistente es error (`flow-missing`, `teardown-missing-flow`).

### 5.10 Precondiciones, sesión y teardown

- `preconditions` no son pasos improvisados: deben existir en el proyecto.
- Un proyecto con `session.mode: preauthenticated` exige `session.flow` y una sesión ya iniciada.
  La suite no restablece autenticaciones interactivas (por ejemplo MSAL).
- `teardown` se ejecuta al final del caso y sirve para limpiar estado (selección, borradores).
- Para Android, el motor aplica `deviceSetup` antes de la corrida (animaciones, `stay_on`,
  heads-up) y restaura los valores al terminar.

### 5.11 Ejemplo Android completo

```yaml
id: TC-110
title: Agregar un elemento y validar el total
module: pedidos
jira:
  key: TC-110
  parent: TC-9
priority: critico
preconditions: [session, online, clean-state]
env:
  ITEM_CODE: "001"
steps:
  - runFlow: inicio
  - tap: { testId: demo-nav-contenido }
  - type: { testId: demo-search-input, value: "{{ITEM_CODE}}" }
  - waitFor: { testId: demo-item-01, state: visible, timeout: 15000 }
  - tap: { testId: demo-item-01 }
  - assert: { testId: demo-detail-panel, state: visible }
  - tap: { testId: demo-add-item }
  - tap: { testId: demo-nav-pedidos }
  - assert: { testId: demo-line-01, state: visible }
  - assert: { testId: demo-total, state: visible }
teardown: [clear-state]
note: Verifica disponibilidad y total con el elemento base.
```

Checklist antes de compilar:

- El ID coincide con el nombre del archivo y con el patrón.
- Cada `runFlow` existe.
- Las precondiciones están declaradas.
- Las variables usadas están en `env` o son `DEVICE_*`.
- Los `testId` existen en la app; si no, se documenta con `text` justificado.

### 5.12 Ejemplo Web completo

```yaml
id: WEB-101
title: Consultar contenido y abrir detalle
module: contenido
priority: media
url: /contenido
env:
  ITEM_CODE: "001"
steps:
  - open: {}
  - type: { testId: demo-search-input, value: "{{ITEM_CODE}}" }
  - waitFor: { testId: demo-item-01, state: visible, timeout: 15000 }
  - tap: { testId: demo-item-01 }
  - assert: { testId: demo-detail-panel, state: visible }
teardown: []
note: Flujo web con URL relativa a baseUrl.
```

Consideraciones web:

- `url` es relativa a `baseUrl` o una URL absoluta.
- Maestro recibe `--platform web`, `--headless` y `--screen-size`; no se invoca `adb`.
- Limitación conocida de Maestro 2.12 en web: `inputText` puede no confirmar el valor en inputs
  controlados por React. El tecleo en esos campos debe validarse manualmente; la navegación por
  query y las aserciones siguen siendo automatizables.
- Para proyectos con Android y web, el mismo modelo sirve si los `testId` son equivalentes; la
  cabecera se reescribe según el destino.

### 5.13 Compilar, validar y registrar

Ciclo recomendado:

```bash
P="python3 engine/cli.py --project projects/<id>"

$P cases validate            # Esquema, selectores, variables y colisiones
$P cases validate --strict   # Además falla con advertencias
$P cases compile             # Modelo -> flujo Maestro
$P cases compile --check     # Verifica sin escribir (CI)
$P registry sync             # Reconstruye registry.db
$P cases show TC-101         # Detalle del registro
```

Salidas que debe conocer:

- `cases validate`: líneas `archivo:línea: severidad regla: mensaje` y resumen
  `errores=N advertencias=N omitidos=N`.
- `cases compile`: por caso `ok`, `missing`, `stale`, `skipped` o `invalid`.
- `cases compile --check`: no escribe; devuelve `1` si falta o diverge un flujo automatizado.
- `registry sync`: inventario idempotente; un modelo fuera del plan queda con `in_plan=0`.

Códigos de salida:

| Código | Significado |
| --- | --- |
| `0` | Correcto, o caso omitido sin error |
| `1` | Hallazgos, fallos de caso o divergencia |
| `2` | Configuración o petición inválida |
| `130` | Interrupción del operador |

### 5.14 Buenas prácticas

- Un caso, una intención. Evite flujos de veinte pasos con varias verificaciones.
- Use datos por `env`; no duplique valores entre pasos.
- Prefiera `waitFor` a esperas fijas; el runner no adivina tiempos.
- Un `assert` debe poder fallar por el producto, no por el entorno.
- Documente con `note` el dato base y la precondición.
- Mantenga los IDs alineados con Jira como referencia; no dependa de Jira para ejecutar.
- Marque en cuarentena solo lo inestable comprobado, con motivo y fecha.
- Compile en CI y falle el job con `missing` o `stale`.

### 5.15 Errores de validación frecuentes

| Regla o estado | Mensaje típico | Corrección |
| --- | --- | --- |
| `yaml-syntax` | Error de sintaxis | Revise indentación y comillas |
| `schema-required` | Falta `title` / `priority` | Complete el campo |
| `case-id-pattern` | El ID no cumple el patrón | Ajuste el prefijo, por ejemplo `TC-101` |
| `module-unknown` | Módulo no declarado | Declárelo en `project.json` |
| `priority-value` | Prioridad desconocida | Use `critico`, `alta`, `media` o `baja` |
| `step-action` | Acción desconocida | Use el vocabulario (por ejemplo `type`, no `fill`) |
| `step-schema` | Cada paso debe ser un mapa con una acción | Corrija la forma del paso |
| `selector-required` | Falta `testId` | Añada el selector |
| `selector-ambiguous` | Use `testId` o `text`, no ambos | Deje uno |
| `selector-text-justification` | Texto sin justificación | Añada `allowText` y `reason` |
| `variable-undefined` | Variable no definida | Declárela en `env` |
| `variable-cycle` | Ciclo de variables | Rompa la referencia circular |
| `flow-missing` | Subflujo inexistente | Cree el flujo o corrija la ruta |
| `teardown-missing-flow` | Teardown inexistente | Igual que el anterior |
| `id-collision` | ID duplicado | Conserve modelo o YAML, no ambos |
| `stale` | Flujo desactualizado | Recompile |

### 5.16 Integración continua

```bash
python3 engine/cli.py --project projects/<id> cases validate --strict
python3 engine/cli.py --project projects/<id> cases compile --check
python3 engine/cli.py --project projects/<id> registry sync --dry-run
```

El job debe fallar con cualquier `missing`, `stale` o error de validación. `skipped` no cuenta como
fallo: corresponde a casos manuales, pendientes u obsoletos.

---

## 6. Ejecución y lectura de resultados

### 6.1 Estrategia de ejecución

| Necesidad | Configuración |
| --- | --- |
| Verificación antes de entregar | Tier `smoke` |
| Validar un área | Tier `module` + módulos |
| Regresión completa | Tier `full` + `batch` |
| Aislar un fallo | Caso específico + `single` |
| Demostrar una corrección | Caso + capturas `always` |
| Revisar selección sin equipo | `dry-run` |

Parámetros relevantes:

- **Intentos:** por defecto 3 por caso automatizado.
- **Timeout por caso:** 180 s por defecto, configurable con `timeouts.caseSeconds`.
- **Timeout de paso:** `timeouts.stepMillis` o `--step-timeout` para esperas sin timeout explícito.
- **Capturas:** `on-fail` (por defecto), `always` o `never`.
- **Cuarentena:** excluida salvo que se incluya explícitamente.

### 6.2 Artefactos de una corrida

```text
<outputRoot>/<runPrefix>-<AAAAMMDD-HHMM>[-etiqueta]/     (CLI)
<outputRoot>/<runPrefix>-<AAAAMMDD-HHMMSS>-studio-<job>/ (Studio)
├── results.json     Dispositivo, selección, resumen y detalle por caso
├── metrics.json     Duraciones por caso y módulo; media, mediana, p95
├── resumen.csv      Una fila por caso: estado, intentos, evidencia, motivo
├── report.md        Reporte formal
└── raw/             maestro.log, junit.xml, capturas de fallo y jerarquías
```

### 6.3 Cómo leer el reporte

`report.md` contiene:

- Encabezado con corrida, fecha, dispositivo o URL, paquete/versión, Maestro, sesión, tier, modo y
  capturas.
- Recuento de casos.
- Rendimiento: duración total, suma por caso, setup, overhead, media, mediana y p95, con comparación
  contra la corrida anterior comparable.
- Cuarentena.
- Método y limitaciones declaradas por el proyecto.
- Resultados por caso.
- Estabilidad, fallos, errores de infraestructura y casos manuales.
- Defectos de flujo, si el proyecto los declara.

`metrics.json` es la fuente de las duraciones. `resumen.csv` es útil para pegar en una hoja de
cálculo o adjuntar a un ticket.

### 6.4 Evidencia y sanitización

- En modo `on-fail`, Maestro conserva capturas de los pasos fallidos.
- En `always`, se conservan las capturas solicitadas por los pasos `screenshot`.
- El runner elimina `takeScreenshot` del árbol temporal cuando no corresponde, para no llenar el
  disco.
- Los patrones de `sanitize.json` enmascaran correos, teléfonos, JWT, `Bearer`, claves secretas y
  nombres declarados antes de escribir artefactos.
- La interfaz limita la evidencia a 5 MB y a las extensiones permitidas.

### 6.5 Fallo del producto frente a fallo del entorno

| Señal | Interpretación |
| --- | --- |
| `fail` con captura del paso y mensaje de aserción | Defecto funcional o dato base distinto |
| `error_infra` | Dispositivo desconectado, Maestro caído, XML no atribuible |
| `blocked` | Precondición no disponible (sesión, red) |
| `pass_flaky` | Inestabilidad: revisar esperas, datos y orden |
| Salida `124` o timeout del Studio | El proceso excedió el tiempo; revisar el caso más lento |

No convierta un `error_infra` en defecto del producto. Adjunte el `report.md` y el log antes de abrir
un ticket.

---

## 7. Referencia técnica

### 7.1 Arquitectura

| Módulo | Responsabilidad |
| --- | --- |
| `engine/project.py` | Carga y validación de `project.json`; resolución de rutas y destinos |
| `engine/plan.py` | Plan, tiers, cuarentena, mapeo de cambios y selección |
| `engine/casemodel.py` | Esquema, validación y variables del modelo |
| `engine/compiler.py` | Modelo a YAML de Maestro, hash y `--check` |
| `engine/registry.py` | Inventario y registro SQLite |
| `engine/runner.py` | Orquestación, preflight, artefactos y códigos de salida |
| `engine/device.py` | `adb`, preparación, sesión y flags de Maestro |
| `engine/deviceinfo.py` | Lectura de identidad, pantalla, batería, almacenamiento, app y entorno |
| `engine/batch.py` | Ejecución por lote o caso, JUnit y reintentos |
| `engine/report.py` | Métricas, CSV, reporte Markdown y comparación |
| `engine/sanitize.py` | Enmascaramiento de datos sensibles |
| `engine/yamllite.py` | Parser y emisor del subconjunto YAML |
| `studio/server.py` | HTTP local, API, estáticos y CSP |
| `studio/commands.py` | Lista blanca de verbos y flags |
| `studio/jobs.py` | Cola de trabajos y log incremental |
| `studio/catalog.py` | Descubrimiento de proyectos, historial y registro |
| `studio/cloud.py` | Cliente dbhub v1 y configuración |
| `studio/devices.py` | Snapshot, ADB Wi-Fi y capturas |
| `studio/updater.py` | Verificación e instalación de actualizaciones |

### 7.2 Contrato `project.json`

Obligatorio:

| Clave | Tipo | Validación |
| --- | --- | --- |
| `id` | texto | No vacío |
| `name` | texto | No vacío |
| `appRoot` | ruta | Debe existir |
| `outputRoot` | ruta | Directorio de resultados |
| `modules` | lista | Al menos uno; cada uno con directorio de casos |
| `paths.plan` | ruta | JSON existente |
| `paths.tiers` | ruta | JSON existente |
| `paths.quarantine` | ruta | JSON existente |
| `paths.moduleMap` | ruta | JSON existente |
| `paths.cases` | ruta | Directorio existente |
| `paths.flows` | ruta | Directorio existente |

Sin `targets`, el contrato clásico exige `platform`, `package` (Android/iOS) y `devices`.

Destinos (`targets[]`):

| Clave | Plataforma | Regla |
| --- | --- | --- |
| `id` | Todas | Único; minúsculas, dígitos, `.`, `-`, `_` |
| `label` | Todas | Texto para la interfaz |
| `platform` | Todas | `android`, `ios` o `web`; iOS bloquea la ejecución |
| `package` | Android/iOS | Obligatorio |
| `devices` | Android/iOS | Al menos uno; serial único |
| `adb.binary` | Android | `ADB_BIN` o `adb` del `PATH` |
| `deviceSetup` | Android | Lista `[namespace, clave, valor]` |
| `session.mode` | Todas | `none` o `preauthenticated` |
| `session.flow` | Todas | Flujo existente si es `preauthenticated` |
| `baseUrl` | Web | `http(s)` sin credenciales |
| `browser` | Web | `chromium` |
| `headless` | Web | Booleano, `true` por defecto |
| `viewport` | Web | `<ancho>x<alto>` |

Claves opcionales relevantes:

| Clave | Efecto |
| --- | --- |
| `maestro.binary`, `maestro.javaHome` | Binario y `JAVA_HOME` |
| `adb.binary` | Ruta de `adb` |
| `caseIdPattern` | Regex con un grupo de captura |
| `paths.defects` | Defectos de flujo para el reporte |
| `paths.sanitize` | Patrones de enmascaramiento |
| `timeouts.caseSeconds`, `timeouts.stepMillis` | Timeouts por defecto |
| `deviceInfo.snapshot`, `deviceInfo.cache_ttl_s` | Nombre del snapshot y vigencia de la caché |
| `report.runPrefix` | Prefijo de corrida y reportes |
| `report.title`, `report.method`, `report.limitations` | Textos del reporte |
| `caseModel.models` | Directorio de modelos |
| `caseModel.flows` | Flujos para `setOffline`/`setOnline` |
| `caseModel.preconditions` | Precondiciones nombradas y sus flujos |

### 7.3 Plan, tiers, cuarentena y mapeo

`plan.json`:

```json
{
  "cases": [
    {
      "id": "TC-101",
      "title": "Consultar un elemento",
      "module": "contenido",
      "automation": "auto",
      "flow": "cases/contenido/TC-101.yaml",
      "env": { "ITEM_CODE": "001" },
      "note": "Producto base",
      "jira": { "key": "TC-101", "parent": "TC-9" }
    }
  ]
}
```

- `automation`: `auto`, `manual` o `not_implemented`.
- `flow` se resuelve contra el directorio padre de `paths.cases`.
- Los casos `manual` y `not_implemented` se informan, pero no se ejecutan.
- Un `reason` en el plan se muestra en la interfaz y en el reporte.

`tiers.json`:

```json
{ "tiers": { "smoke": { "cases": [{ "id": "TC-101" }] } } }
```

Si `smoke` está vacío, el tier falla con un mensaje explícito.

`quarantine.json`:

```json
{ "cases": [{ "id": "TC-140", "reason": "Inestable por red del cliente" }] }
```

`module_map.json`:

```json
{ "mappings": [{ "prefix": "src/modules/contenido", "modules": ["contenido"] }] }
```

### 7.4 CLI

```bash
P="python3 engine/cli.py --project projects/<id>"
```

| Verbo | Efecto |
| --- | --- |
| `run` | Ejecuta (por defecto) |
| `list` | Lista la selección sin tocar el destino |
| `plan` | Equivale a `--dry-run` |
| `lint` | Inventaría esperas sin timeout |

Flags principales:

| Flag | Uso |
| --- | --- |
| `--target` | Destino de `targets[]`; por defecto el primero |
| `--tier` | `smoke`, `module` o `full` |
| `--module` | Módulos separados por coma |
| `--case` | IDs separados por coma |
| `--include-quarantine` | Incluye cuarentena |
| `--batch` / `--no-batch` | Agrupado por módulo o aislado por caso |
| `--screenshots` | `on-fail`, `always` o `never` |
| `--attempts` | Intentos por caso (mínimo 1) |
| `--case-timeout`, `--module-timeout`, `--step-timeout` | Tiempos |
| `--changed-since` | Módulos afectados por `git diff` más smoke |
| `--no-device-setup` | No modifica ajustes del teléfono |
| `--out` | Directorio de salida absoluto o relativo a `outputRoot` |
| `--label` | Etiqueta del nombre de corrida |
| `--serial` | Serial del dispositivo |
| `--maestro` | Binario de Maestro |
| `--dry-run` | Simula la selección |

Subcomandos:

```bash
$P cases list --module contenido --state implemented --search demo
$P cases show TC-101
$P cases new TC-150 --module contenido --title "Nuevo caso" --jira-parent TC-9
$P cases import --ids TC-151,TC-152 --module contenido
$P cases import --csv alta.csv
$P cases validate [--strict]
$P cases compile [--check] [--case TC-150] [--register] [--no-plan] [--dry-run]
$P registry sync [--dry-run]
$P registry search --text demo --module contenido
$P device info --json --save
$P device info --cached --json
```

### 7.5 API HTTP

Todas las respuestas son JSON UTF-8, salvo estáticos y evidencia. Errores:
`{"error": {"code": "...", "message": "...", "field": "..."}}`.

| Método | Ruta | Resultado |
| --- | --- | --- |
| GET | `/api/health` | Versión y disponibilidad |
| GET | `/api/update` | Estado de actualización |
| POST | `/api/update/download` | Descarga y verifica SHA-256 |
| POST | `/api/update/apply` | Instala con `pkexec` |
| GET | `/api/projects` | Resumen de proyectos |
| POST | `/api/projects` | Crea proyecto |
| POST | `/api/projects/register` | Vincula suite externa |
| POST | `/api/projects/{id}/unregister` | Desvincula |
| POST | `/api/projects/{id}/validate` | Ejecuta `list` |
| GET | `/api/projects/{id}/cases` | Registro filtrado |
| GET | `/api/projects/{id}/cases/{case}` | Detalle y `cases show` |
| POST | `/api/projects/{id}/cases/validate` | Validación |
| POST | `/api/projects/{id}/cases/compile` | Compilación |
| POST | `/api/projects/{id}/cases/new` | Alta individual/declarativa |
| POST | `/api/projects/{id}/cases/import` | Alta masiva |
| POST | `/api/projects/{id}/registry/sync` | Sincroniza registro |
| GET | `/api/projects/{id}/device` | Sonda del destino |
| GET | `/api/projects/{id}/device/adb` | Equipos ADB y mDNS |
| GET | `/api/projects/{id}/device/info` | Información completa |
| POST | `/api/projects/{id}/device/snapshot` | Guarda snapshot |
| POST | `/api/projects/{id}/device/pair` | Vincula Wi-Fi |
| POST | `/api/projects/{id}/device/connect` | Conecta Wi-Fi |
| POST | `/api/projects/{id}/device/disconnect` | Desconecta Wi-Fi |
| POST | `/api/projects/{id}/device/tcpip` | Activa TCP/IP |
| POST | `/api/projects/{id}/device/select` | Serial activo de sesión |
| POST | `/api/projects/{id}/device/default` | Fija serial en `project.json` |
| GET | `/api/projects/{id}/device/screenshots` | Galería |
| GET | `/api/projects/{id}/device/screenshots/{file}` | PNG |
| POST | `/api/projects/{id}/device/screenshot` | Captura en vivo |
| POST | `/api/projects/{id}/runs` | Encola corrida (`202`) |
| GET | `/api/projects/{id}/runs` | Historial |
| GET | `/api/projects/{id}/runs/{run}` | Detalle |
| GET | `/api/projects/{id}/runs/{run}/file?path=` | Evidencia |
| GET | `/api/projects/{id}/jobs` | Trabajos de la sesión |
| GET | `/api/jobs/{job}` | Estado y líneas nuevas |
| GET | `/api/cloud/status` | Estado de sincronización |
| POST | `/api/cloud/config` | Guarda configuración |
| POST | `/api/cloud/test` | Prueba conexión |
| POST | `/api/cloud/push` | Sube registro |
| POST | `/api/cloud/pull` | Baja registro |

Cuerpo de corrida:

```json
{
  "target": "web",
  "tier": "smoke",
  "modules": ["contenido"],
  "cases": ["TC-101"],
  "screenshots": "on-fail",
  "mode": "batch",
  "include_quarantine": false,
  "dry_run": true
}
```

Validación: `tier` en `smoke|module|full`; `module` exige módulos; hasta 200 IDs; `screenshots` en
`on-fail|always|never`; `mode` en `batch|single`; campos desconocidos se rechazan con `400`.

### 7.6 Persistencia

| Archivo | Naturaleza |
| --- | --- |
| `registry.db` | Generado; reconstruible con `registry sync` |
| `device-info.json` | Snapshot del dispositivo |
| `projects/external.json` | Registro local de suites externas |
| `~/.config/qa-studio/cloud.json` | Configuración de nube (0600) |
| `<outputRoot>/<run>/` | Historial y evidencia |
| `~/.cache/qa-studio/updates/` | Paquetes descargados |

El `.gitignore` del repositorio excluye los artefactos de operación: `reviews/`, `dist/`,
`registry.db`, `device-info.json` y `external.json`.

### 7.7 Seguridad

- Escucha solo en loopback; un `--host` distinto se rechaza.
- Sin autenticación: el usuario local es el límite de confianza.
- Cabeceras CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`,
  `Cross-Origin-Opener-Policy` y `Permissions-Policy`.
- Rechazo de JSON inválido (`400`), cuerpos mayores de 1 MB (`413`), contenido distinto de
  `application/json` (`415`) y métodos no previstos (`405`).
- La evidencia se sirve solo desde el directorio de la corrida, con lista de extensiones y límite de
  tamaño.
- Las actualizaciones exigen HTTPS y verificación SHA-256 antes de `dpkg`.
- El token de nube nunca se devuelve al navegador.

### 7.8 Pruebas del propio producto

```bash
python3 -m unittest discover -s engine/tests -t engine/tests
python3 -m unittest discover -s studio/tests -t studio/tests
```

Las pruebas no requieren dispositivo real: usan `adb` y `maestro` falsos y copian los fixtures a
directorios temporales.

### 7.9 Límites conocidos

- Un único trabajo activo; no hay paralelismo entre destinos.
- Una corrida usa un solo destino; no hay consolidación Android + web.
- Los trabajos viven en memoria: al reiniciar el servidor se pierden la cola y el log, pero el
  historial en disco permanece.
- No hay cancelación desde la interfaz.
- No se editan pasos, cuarentena, tiers ni plan desde la interfaz.
- La sincronización automática es una preferencia, no un demonio de sincronización.
- `inputText` en inputs React controlados puede requerir validación manual.
- iOS está declarado y bloqueado.

---

## 8. Diagnóstico y soporte

### 8.1 Tabla de diagnóstico

| Síntoma | Causa probable | Acción |
| --- | --- | --- |
| La aplicación no abre la ventana | Falta GTK/WebKit2GTK | Instale dependencias o use `server` |
| `puerto en uso` | Otro proceso en 8765 | Use `--port 8800` |
| Proyecto no aparece | `project.json` inválido o ruta externa caída | Pulse **Actualizar** y valide |
| `list` falla con clave faltante | Contrato incompleto | Complete `project.json` |
| No hay dispositivos | USB/Wi-Fi sin autorizar | Autorice el acceso RSA o vincule por Wi-Fi |
| Maestro no encontrado | Binario o `JAVA_HOME` | Declare `maestro.binary` o exporte `MAESTRO_BIN` |
| Fallo de sesión | `preauthenticated` sin sesión | Inicie sesión en la app antes de correr |
| `smoke` vacío | `tiers.json` sin casos | Declare el subconjunto |
| Caso siempre `skipped` | Manual, pendiente u obsoleto | Complete el modelo o cambie el estado |
| `stale` | Flujo desactualizado | Recompile |
| Colisión de ID | Modelo y YAML con el mismo ID | Deje una sola fuente |
| Captura de pantalla falla | `screencap` o conexión | Reconecte y reintente |
| Error TLS en Ajustes | CA privada no declarada | Indique el PEM |
| Actualización no instala | `pkexec` ausente | Descargue e instale con `dpkg` |

### 8.2 Procedimiento de soporte

1. Reproduzca con `plan` o `dry-run`.
2. Adjunte la salida de `list` o `cases validate --strict`.
3. Adjunte `report.md`, `results.json` y `raw/maestro.log` de la corrida.
4. Indique proyecto, destino, versión de QA Studio, versión de Maestro y modelo del dispositivo.
5. No adjunte tokens ni credenciales; los artefactos ya se enmascaran, pero revise el contenido.

### 8.3 Preguntas frecuentes

**¿Necesito internet?** No para operar. Solo para actualizaciones o si activa la nube.

**¿Puedo usar el mismo caso en Android y web?** Sí, si los selectores son equivalentes y el proyecto
declara ambos destinos. La cabecera se reescribe por destino.

**¿Dónde edito los pasos?** En el modelo (`functional/models/...`) con un editor. La interfaz crea y
compila, pero no edita pasos existentes.

**¿El alta crea pasos automáticamente?** No. Crea el esqueleto para que el equipo los escriba.

**¿Puedo ejecutar un caso manual?** No. El motor lo informa como `skipped` y el Studio lo muestra
como aviso.

**¿Cómo demuestro que un caso pasó?** Abra **Resultados → Ver reporte** y use el detalle del caso con
su evidencia.

**¿Se puede trabajar sin dispositivo?** Sí para `list`, `plan`, `validate`, `compile`, `registry` y
`dry-run`. La ejecución real requiere dispositivo o Chromium con Maestro.

**¿Dónde está el historial?** En `<outputRoot>/<runPrefix>-*`. El Studio lo reconstruye desde
`results.json`.

**¿Qué pasa si borro `registry.db`?** Se reconstruye con `registry sync` desde el plan, los modelos y
los flujos.

---

## 9. Anexos

### Anexo A. Plantilla de modelo

```yaml
id: TC-000
title: Descripción verificable del escenario
module: modulo
jira:
  key: TC-000
  parent: TC-0
priority: media
preconditions: []
env: {}
steps:
  - runFlow: inicio
  - assert: { testId: elemento-esperado, state: visible }
teardown: []
tags: []
note: Dato base y alcance de la verificación.
```

### Anexo B. Plantilla CSV

```csv
id,title,module,parent,status,priority
TC-001,Verificar inicio de sesión,acceso,TC-9,not_implemented,alta
TC-002,Consultar contenido,contenido,TC-9,not_implemented,media
TC-003,Agregar un elemento,pedidos,TC-9,not_implemented,alta
```

### Anexo C. Checklist de adopción

**Semana 1 — Inventario**

- [ ] Instalar y validar con `list`.
- [ ] Crear o vincular el proyecto.
- [ ] Declarar módulos, IDs y prioridades.
- [ ] Importar los casos existentes por CSV.
- [ ] Ejecutar `cases validate --strict`.

**Semana 2 — Primer vertical**

- [ ] Implementar 5 a 10 casos de humo.
- [ ] Compilar y registrar.
- [ ] Ejecutar en un dispositivo real.
- [ ] Revisar `report.md` con el equipo.
- [ ] Definir el tier `smoke`.

**Semana 3 — Operación**

- [ ] Integrar `cases compile --check` en CI.
- [ ] Definir cuarentena y responsables.
- [ ] Configurar respaldo o espejo del registro.
- [ ] Acordar la cadencia de regresión.

### Anexo D. Demostración comercial sin dispositivo

```bash
cd qa-studio

# 1. Inventario y contrato
python3 engine/cli.py --project projects/<proyecto> list

# 2. Selección de humo
python3 engine/cli.py --project projects/<proyecto> plan --tier smoke

# 3. Validación del proyecto (sobre un estado limpio)
python3 engine/cli.py --project projects/<proyecto> cases validate

# 4. Estado del registro
python3 engine/cli.py --project projects/<proyecto> registry search --text contenido

# 5. Interfaz
python3 studio/server.py
```

La interfaz permite mostrar el inventario, el detalle de un caso, la simulación de una corrida y un
reporte histórico sin conectar un teléfono.

### Anexo E. Glosario de archivos generados

| Archivo | Se puede editar | Se puede borrar |
| --- | --- | --- |
| `project.json` | Sí, es contrato | No sin recrear el proyecto |
| `plan.json` | Sí, con cuidado | No |
| `functional/models/*.yaml` | Sí | Sí, si el caso se retira |
| `functional/cases/*.yaml` generados | No | Sí; se regeneran |
| `functional/cases/*.yaml` históricos | Sí | Solo si se migra o retira |
| `registry.db` | No | Sí; se reconstruye |
| `device-info.json` | No | Sí |
| `<outputRoot>/*` | No | Sí, según política de retención |
