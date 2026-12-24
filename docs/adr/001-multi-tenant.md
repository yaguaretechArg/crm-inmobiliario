# ADR-001: Multi-tenant desde el día 1

- **Fecha:** 2026-11-25
- **Estado:** aceptada

## Contexto
El CRM nace para Solari, pero la propiedad intelectual es de Yaguaretech y el objetivo es
venderlo a otras inmobiliarias. Si se construye a medida de Solari, ese trabajo no se reutiliza.

## Decisión
- Una base única (Supabase/Postgres) con `org_id` NOT NULL en todas las tablas de negocio y
  RLS con `app.org_id()`, que lee el claim `org_id` del JWT y solo lo acepta si el usuario
  tiene una membresía activa en esa organización. La API (FastAPI) además filtra por
  organización en cada consulta (defensa en profundidad).
- Membresías (`memberships`) con rol `admin` o `agent`; `superadmin` para Yaguaretech.
  Un Custom Access Token Hook de Supabase agrega `org_id` y `org_role` al JWT (no `role`, que
  Supabase usa para el rol de Postgres). Una membresía activa por usuario.
- La organización **siempre** sale del token. El subdominio (`solari.yaguaretech.net`) solo
  elige la marca de la pantalla de login.
- Marca y límites en `organizations.settings`. Etapas y tipos de interacción como datos.
- Módulos opcionales en `organization_modules (org_id, module_key, enabled, config jsonb)`.
  La API los monta con `require_module(key)` y responde 404 si no están activos; el front
  arma menú y rutas con los módulos de `/me`. Apagar un módulo no borra datos.
  **Aguavista** es un módulo exclusivo de Solari, no un mapa genérico.
- Unicidades por organización (p. ej. teléfono de cliente).
- Storage con prefijo `org_id/`.
- Sumar una inmobiliaria = script de alta (organización, marca, etapas por defecto, primer
  admin, módulos apagados), sin deploy.

## Consecuencias
- Tests automáticos de aislamiento antes de cada deploy (`api/tests/test_tenant_isolation.py`, que
  `api/deploy.sh` corre antes de desplegar).
- Un recurso de otra organización responde 404 (no 403) para no revelar que existe.
