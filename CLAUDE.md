# CRM inmobiliario — contexto para agentes

Producto multi-tenant de Yaguaretech; Solari Bienes Raíces es la primera organización.
Leé `README.md` y `docs/adr/001-multi-tenant.md` antes de tocar código.

## Reglas
- **Nada fijo de un cliente** en código, textos, prompts ni estilos. Marca en
  `organizations.settings` (`Branding`), lo específico como módulo en `organization_modules`.
- Los colores de marca solo entran por `--brand`, `--brand-ink`, `--brand-accent`
  (`web/src/lib/tenant/theme.ts`). Los componentes usan `bg-brand`, `text-brand`, etc.
- El contrato `docs/api/openapi-v1.yaml` manda: si cambia, `pnpm api:types`, actualizar
  `web/src/mocks/handlers.ts` y los tests de `web/src/mocks/api.test.ts`.
- Otra organización = 404. Módulo apagado = 404. Asesor sobre lead ajeno = 403.
- UI en español (vos), código y comentarios técnicos en inglés.
- Antes de cerrar: `pnpm lint && pnpm typecheck && pnpm test`.

## Ramas, commits y PR

- **Una rama por tarea de ClickUp**, que sale de `stage` y se llama `<tipo>/<id de la tarea>-<descripción corta>` (por ejemplo `feat/1dff4uhgfy1-asistente-de-carga`; tipos: `feat`, `fix`, `chore`). Nada de ramas con el nombre de una sesión o de un thread.
- **El PR va a `stage`**, con el link a la tarea de ClickUp. De `stage` salen las releases: se arma una release de `stage` a `main`. Nunca push directo a `stage` ni a `main`. Como la rama por defecto del repo puede seguir siendo `main`, elegí siempre la base a mano: `git fetch origin stage && git switch -c <rama> origin/stage` y `gh pr create --base stage`.
- **Commits y PR publicados desde la cuenta de GitHub de Yaguaretech**, en español, **sin nombrar a Claude** ni a ninguna herramienta (ni en el autor, ni en `Co-Authored-By`, ni en el texto del PR).

## Al cerrar algo decidido: actualizar el estado del proyecto

El equipo sigue este proyecto desde su proyecto de claude.ai, que se sincroniza desde el repo `yaguaretechArg/yaguaretech`. Cuando en una sesión quede **decidido o cerrado** algo durable (alcance, fecha, entrega, cambio de estado del cliente, decisión técnica o comercial), antes de terminar:

1. **Actualizá el archivo de estado:** `claude-projects-clientes/solari/knowledge/01-estado-y-contexto.md` en el repo `yaguaretech` (en esta Mac, `~/yaguaretech/claude-projects-clientes/solari/knowledge/`). Editá la sección que corresponda y la fecha de actualización. No crees otro archivo de estado.
2. Si cambió el estado general del proyecto, actualizá también su ficha del wiki (`wiki/entities/solari-cmr.md`) y sumá una línea fechada a `wiki/log.md`, según la skill `yaguaretech-second-brain`.
3. **Commit:** en el repo `yaguaretech`, en español y sin referencias a Claude, en una rama `estado/solari-<aaaa-mm-dd>`, con push y PR a `main`. Nunca push directo a `main`.
4. Si la sesión no llega al repo `yaguaretech` (por ejemplo, en la nube), cerrá la respuesta con un bloque **«Para el second brain»**: el archivo, el cambio en una o dos líneas y la fecha.

Avances menores y detalles de código no van: solo lo que cambia qué se hace, cuándo o por cuánto.
