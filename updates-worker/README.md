# QA Studio Updates Worker (Cloudflare Workers + R2)

Backend en Cloudflare Workers + R2 (`qa-studio-updates`) para la distribución verificada por SHA-256 de paquetes `.deb` y del manifiesto `latest.json` de **QA Studio**.

## Endpoint productivo

* **Worker:** https://qa-studio-updates.crdsyntax.workers.dev
* **Manifiesto:** https://qa-studio-updates.crdsyntax.workers.dev/latest.json
* **Bucket R2:** `qa-studio-updates` (binding `QA_STUDIO_UPDATES`)

## Operaciones de administración del Worker

```bash
cd /home/crdsyntax/Documents/GitHub/qa-studio/updates-worker

# Instalar dependencias locales
bun install

# Desplegar cambios en worker.ts
bun run deploy

# Rotar el secreto de publicación ADMIN_TOKEN
bunx wrangler secret put ADMIN_TOKEN
```

## Publicar una nueva versión desde `qa-studio`

Desde la raíz del repositorio principal (`/home/crdsyntax/Documents/GitHub/qa-studio`):

```bash
# Incrementar versión patch, construir .deb, calcular SHA-256 y publicar en Cloudflare R2
python3 packaging/publish_update.py --bump patch --notes "Descripción técnica de cambios"

# Publicar la versión actual sin incrementar
python3 packaging/publish_update.py --notes "Publicación inicial"
```
