---
name: qa-studio-app-scan
description: Escanear una app Android ya instalada por USB con QA Studio y crear casos de prueba a partir de la jerarquia real, sin codigo fuente ni build.
compatibility: Requiere Python 3.10+, adb y un dispositivo Android con depuracion USB. No requiere repositorio ni build de la app.
metadata:
  author: qa-studio
  version: "1.0"
---

# Escanear una app instalada y crear casos

Usar este procedimiento cuando se pida crear casos para una app Android que ya esta
instalada en un telefono o emulador, sin acceso al repositorio ni a un build propio.

## Reglas

- No compilar, no generar APK y no instalar la app. El escaneo es de solo lectura.
- No inventar selectores, textos, coordenadas ni resultados esperados.
- No tocar acciones destructivas durante la navegacion (pagar, enviar, borrar, cerrar sesion).
- No grabar credenciales ni datos personales: `record.json` y `env` conservan los valores de input.
- Un caso, una intencion verificable.
- El escaneo no reemplaza la validacion: todo caso se valida y compila antes de ejecutarse.

## 1. Proyecto

Definir el invocador segun la instalacion. Usar la ruta del proyecto que contenga `project.json`.

```bash
# Desde el repositorio:
ENGINE="python3 engine/cli.py"

# Desde el paquete instalado:
ENGINE="qa-studio engine"

P="$ENGINE --project <ruta>/project.json"
```

Si no existe el proyecto, crearlo con `appRoot` apuntando a una carpeta existente. Para una
app ajena al codigo, `--app-root .` es valido; solo se usa para `git diff --changed-since`.

```bash
$ENGINE init projects/<id> \
  --id <id> --name "<App>" --platform android \
  --package <paquete> --modules acceso,contenido \
  --app-root . --output-root ../../reviews/<id>
```

`<paquete>` se obtiene del dispositivo:

```bash
adb devices -l
adb -s <serial> shell pm list packages -3
adb -s <serial> shell dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'
```

Verificar el destino declarado y el serial:

```bash
$P device list --json
```

El telefono debe aparecer en estado `device`. Si aparece `unauthorized`, pedir al operador que
acepte el dialogo RSA en pantalla.

## 2. Escanear la pantalla actual

```bash
$P device scan --serial <serial> --package <paquete> --launch --label inicio --json
```

Artefactos por defecto en `<outputRoot>/scan/<fecha>-<label>/`:

- `scan.json`: inventario completo con `device`, `app`, `screen`, `elements` y `stats`.
- `hierarchy.xml`: XML crudo de `uiautomator`.
- `screen.png`: captura de la pantalla (puede faltar en pantallas seguras).
- `scan.md`: tabla de selectores y comandos de navegacion.

Leer `scan.json`, no `scan.md`, para decidir pasos. Campos relevantes por elemento:

- `recommended`: selector sugerido (`kind`: `testId`, `text` o `bounds`).
- `selectors`: alternativas con `confidence` (`high`, `medium`, `low`).
- `input`: `true` para campos de texto.
- `clickable`, `scrollable`, `bounds`, `center`.

Criterio de selectores:

1. `recommended.kind == "testId"`: usar ese valor. Si `confidence` es `medium` por id corto
   duplicado, el valor recomendado es el `resource-id` completo; usarlo tal cual.
2. `resource-id` ofuscado (`a`, `b`, `c1`, `view_12`) o cambiante: descartarlo y usar
   `content-desc` o texto estable.
3. Sin `testId`: usar `content-desc` o texto visible con justificacion:

   ```yaml
   - tap: {text: "Confirmar", allowText: true, reason: "app instalada sin testID"}
   ```

4. Solo `bounds`: no se puede modelar con el vocabulario actual. Reportarlo como limitacion y
   pedir un selector alternativo; no usar coordenadas en el modelo.

## 3. Recorrer las pantallas necesarias

Navegar con los comandos del motor. Resuelven el selector contra la jerarquia actual, sin
escribir coordenadas:

```bash
$P device tap --serial <serial> --id <testId>
$P device tap --serial <serial> --text "<texto visible>"
$P device input --serial <serial> --id <testId> --value "<texto>"
$P device back --serial <serial>
$P device swipe --serial <serial> --from "x1,y1" --to "x2,y2" --duration 400
```

Si hay varias coincidencias, `device tap` falla con las referencias y exige `--index <n>`.
Usar `--at "x,y"` solo cuando no exista ningun selector; esa accion no se puede modelar.

Despues de cada navegacion, capturar una pantalla nueva con otra etiqueta:

```bash
$P device scan --serial <serial> --package <paquete> --label <pantalla> --json
```

Mantener un mapa `pantalla -> scan.json` y reutilizar selectores solo de la pantalla donde
fueron observados. No asumir que un `testId` de una pantalla existe en otra.

## 4. Grabar una sesion y emitir el modelo

Para capturar la secuencia completa sin redactar los pasos a mano:

```bash
SESSION=$($P device record start --serial <serial> --label <pantalla> \
  --id <ID> --module <modulo> --title "<titulo>" --priority alta --json \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["session"])')

$P device tap --id <testId> --record "$SESSION"
$P device input --id <testId> --value "001" --record "$SESSION"
$P device back --record "$SESSION"
$P device swipe --from "x1,y1" --to "x2,y2" --duration 400 --record "$SESSION"

$P device record stop --session "$SESSION" --json
```

`record stop` escribe `functional/models/<modulo>/<ID>.yaml` y deja una copia en la sesion.
El modelo generado:

- empieza con `open: {}`;
- usa `testId` o `text` con `allowText` y `reason`;
- reemplaza cada `input` por `{{VALUE_n}}` y lo declara en `env`;
- convierte `back` y `swipe` en pasos;
- omite acciones por coordenadas y lo informa en `note`.

Despues de grabar, agregar los `assert` que el recorder no puede inferir y revisar los datos
de `env`. Si el ID no existe en `plan.json`, registrarlo con `cases compile --register`. No
ejecutar el modelo sin validarlo y compilarlo.

## 5. Redactar el caso manualmente

Alta del esqueleto:

```bash
$P cases new <ID> --module <modulo> --title "<titulo>" --priority alta
```

Editar `functional/models/<modulo>/<ID>.yaml`. Ejemplo con selectores verificados:

```yaml
id: TC-101
title: Consultar un elemento
module: contenido
priority: alta
env:
  ITEM_CODE: "001"
steps:
  - open: {}
  - tap: {testId: search}
  - type: {testId: search, value: "{{ITEM_CODE}}"}
  - waitFor: {testId: result_row, state: visible, timeout: 10000}
  - tap: {testId: com.example.app:id/result_row}
  - assert: {testId: detail_panel, state: visible}
teardown: []
```

Reglas del modelo:

- Cada paso es un mapa con una sola accion: `open`, `tap`, `type`, `assert`, `waitFor`,
  `scroll`, `swipe`, `back`, `screenshot`, `runFlow`.
- `type` requiere `value`; usar variables `env` para datos.
- `assert` verifica un resultado del producto, no del entorno.
- `text` exige `allowText: true` y `reason` no vacio.
- `enabled` y `disabled` en `assert` exigen `testId`.
- No agregar `preconditions` que el proyecto no declare.

## 6. Validar, compilar y ejecutar

```bash
$P cases validate --strict
$P cases compile --register    # omitir --register si el ID ya existe en plan.json
$P cases show <ID>
$P run --case <ID> --dry-run
$P run --case <ID>
```

Criterios de cierre:

- `cases validate --strict` termina en `0`.
- `cases compile` deja el caso en `ok`.
- `cases show <ID>` lo reporta como `implemented`.
- La corrida real solo se lanza si el dispositivo esta conectado y el operador lo autoriza.

## 7. Entregable

Informar:

- Paquete, serial, version de la app y actividad observada.
- Directorios de escaneo usados (`<outputRoot>/scan/<...>`).
- Sesiones de grabacion usadas (`<outputRoot>/record/<...>`) y modelo emitido.
- Casos creados con su ID, modulo y ruta del modelo.
- Selectores que quedaron como `text` y su justificacion.
- Elementos sin selector utilizable y la limitacion concreta.
- Resultado de `cases validate --strict` y `cases compile`.
