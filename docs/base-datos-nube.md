---
titulo: Panel "Base de datos en la nube" de QA Studio
fecha: 2026-11-28
fuente: Implementación contra el contrato dbhub v1 (/tmp/opencode/cloud-contract.md)
alcance: studio/cloud.py, rutas /api/cloud/*, vista Ajustes, pruebas test_cloud.py
---

# Panel "Base de datos en la nube"

## Alcance

Centraliza los `registry.db` de cada proyecto contra el servidor HTTPS dbhub v1 ya existente.
La base local sigue siendo la fuente de trabajo; la nube es un espejo versionado.
Sin dependencias nuevas: solo biblioteca estándar de Python 3.10+.

## Archivos

| Archivo | Cambio |
|---|---|
| `studio/cloud.py` | Cliente HTTPS, configuración persistente, push/pull/status/test. |
| `studio/server.py` | Rutas `/api/cloud/status`, `/api/cloud/config`, `/api/cloud/test`, `/api/cloud/push`, `/api/cloud/pull`; vista `settings` en `_page()`. |
| `studio/web/index.html` | Pestaña Ajustes y sección `#view-settings`. |
| `studio/web/app.js` | `VIEWS`, carga/guardado de configuración, prueba de conexión, subida/descarga por proyecto. |
| `studio/tests/test_cloud.py` | Pruebas de configuración, nombres, TLS/HTTP local, push/pull, conflictos y token. |
| `studio/tests/test_pages.py` | La vista Ajustes se incluye en el renderizado de pantallas. |

## Configuración

Archivo `~/.config/qa-studio/cloud.json` (0600). Si no existe se crea con:

```json
{
  "mode": "local",
  "base_url": "https://201.32.132.155:8443",
  "token": "",
  "ca_pem": "",
  "auto_sync": false,
  "projects": {}
}
```

- `mode=local`: ninguna llamada de red.
- El token no se devuelve a la UI; solo `has_token`.
- Ruta alternativa para pruebas u operación: variable `QA_STUDIO_CLOUD_CONFIG`.

## Comportamiento

- Nombres remotos: `qa-studio-<slug>.db`, minúsculas, secuencias no alfanuméricas a `-`, longitud máxima 64.
- Timeouts: 10 s de conexión y 300 s de lectura.
- TLS: `ssl.create_default_context(cafile=ca_pem)`; no se desactiva la verificación ni el chequeo de host.
- Push: `PUT` con `X-Db-Base-Version`; HTTP 409 se informa como conflicto.
- Pull: `GET`; no-op si el SHA local ya coincide; respaldo `registry.db.pre-pull-<epoch>` antes de reemplazar; conflicto 409 si el archivo local cambió desde la última sincronización.
- Errores de red/HTTP se convierten en `CloudError` con mensaje operativo en español.

## Validación

```
python3 -m unittest discover -s studio/tests -t studio/tests
Ran 96 tests in 149.346s
OK

python3 -m py_compile studio/cloud.py studio/server.py
py_compile OK
```

Arranque real en `127.0.0.1:8977`:

```
GET /api/health  -> 200, {"ok": true, "version": "0.1.7", ...}
GET /api/cloud/status -> 200, mode=local, has_token=false, 4 proyectos
GET /settings -> 200
```

Prueba contra dbhub por túnel SSH (`curl --connect-to`, CA propia):

```
GET /v1/health -> 200 {"service":"dbhub","status":"ok","version":1}
GET /v1/databases -> 200 qa-studio-demo-mobile.db, qa-studio-demo-web.db
GET snapshot demo-mobile -> X-Db-Sha256 válido, quick_check=ok
token inválido -> 401 unauthorized
```

Prueba TLS local con CA temporal (servidor de prueba, borrado al final):

```
tls_connection=OK service=dbhub databases=0
tls_push=OK version=1
tls_pull=OK changed=False
tls_sin_ca=OK status=502 code=tls
```

## Desviaciones y límites

- La sincronización automática se guarda como preferencia (`auto_sync`), pero no se ejecuta un pull al arrancar ni un push con debounce; el contrato lo describe como opcional y el alcance pedido solo exige el toggle.
- El campo `ca_pem` se agregó al formulario porque sin la CA privada el servidor no se puede verificar; no estaba listado explícitamente en el alcance de UI.
- Push con `force` existe en el módulo (`push(..., force=True)`), pero no se expone en la ruta HTTP ni en la UI.
- No se modificaron bases del servidor: la descarga de prueba se hizo sobre una copia en `/tmp`.
