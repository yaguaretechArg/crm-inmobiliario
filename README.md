# CRM inmobiliario (Yaguaretech)

CRM de clientes, leads y catálogo para inmobiliarias. **Multi-tenant**: el producto es de
Yaguaretech y cada inmobiliaria es una organización. Solari Bienes Raíces es la primera.

| Carpeta | Qué hay |
|---|---|
| `web/` | Front en Next.js 15 (App Router, React 19, Tailwind 4, React Query). Hosting en AWS Amplify. |
| `api/` | API en FastAPI sobre AWS Lambda: sesión, clientes, leads, interacciones, catálogo y el módulo Aguavista, el asistente de carga con IA y la importación de leads desde una planilla (las 26 operaciones del contrato). Ver `api/README.md`. |
| `backup/` | Backup diario de los datos de la base a S3 (Lambda con `pg_dump`), con alertas y el script para restaurar. Ver `backup/README.md`. |
| `supabase/` | Esquema, migraciones, RLS y tests (ver `supabase/README.md`). |
| `docs/api/openapi-v1.yaml` | **Contrato** entre front y API. Fuente de verdad de rutas, datos y errores. |
| `docs/adr/` | Decisiones de arquitectura. |

## Cómo se trabaja sin backend
El front llama a `/api/v1` con un cliente tipado generado del contrato. Mientras la API no
existe, **MSW** responde en el navegador con mocks que aplican las mismas reglas
(organización desde el token, 404 entre organizaciones, módulos por organización, permisos
de asesor/admin). Cuando la API esté, se define `NEXT_PUBLIC_API_URL` y los mocks se apagan.

Los tests de `web/src/mocks/api.test.ts` son la **especificación ejecutable** de esas reglas:
la API en FastAPI tiene que pasar los mismos casos.

## Arranque
```bash
cd web
pnpm install
pnpm dev            # http://localhost:3000/ingresar?org=solari
pnpm test           # reglas del contrato y lógica de UI
pnpm lint && pnpm typecheck
pnpm api:types      # regenera los tipos si cambia docs/api/openapi-v1.yaml
```
CI (`.github/workflows/web.yml`) corre lint, typecheck, tests y verifica que los tipos estén al día
con el contrato en cada PR que toca `web/` o `docs/api/`.
En modo demo (sin Supabase) se ingresa eligiendo un usuario de prueba; con Supabase, por magic
link (ver `supabase/README.md` → Login). Organizaciones de
prueba: `solari` (con el módulo Aguavista) y `rioclaro` (inmobiliaria ficticia, sin módulos).

## Reglas multi-tenant (resumen, ver `docs/adr/001-multi-tenant.md`)
- Nada de un cliente en el código: marca, módulos, límites y datos semilla son datos.
- La organización sale del token del usuario, nunca del subdominio, path o body.
- Lo específico de un cliente va como **módulo** con flag en `organization_modules`
  (p. ej. `aguavista`, solo Solari).

## Datos y archivos de prueba
- `web/src/mocks/fixtures/solari.json`: catálogo relevado de la web de Solari, leads de la demo
  de octubre y los 56 lotes del master plan de Aguavista con sus polígonos.
- `web/public/mock-storage/<org_id>/`: imita el Storage de Supabase (prefijo por organización):
  logo de Solari, plano de Aguavista y fotos de las unidades. En producción salen de Storage.
- La marca de Solari (amarillo #FFD500 sobre negro, logo blanco, menú oscuro) y el master plan,
  el simulador de financiación y la descarga del plano vienen de la demo `solari-cmr/demo-ia`.

## Demo pública (GitHub Pages)

Cada push a `main` publica el front con la API simulada en
https://yaguaretecharg.github.io/crm-inmobiliario/?org=solari (también `?org=rioclaro`).
No hay backend: los datos viven en el navegador (localStorage) y se pueden reiniciar
borrando los datos del sitio. Build local equivalente:

```bash
STATIC_EXPORT=1 BASE_PATH=/crm-inmobiliario pnpm build   # genera web/out
```

Las fichas de registros creados en la demo no tienen página pre-generada: `app/not-found.tsx`
las redirige a la página `_` de su ruta y `useRouteId` recupera el id.
