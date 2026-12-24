# API (FastAPI en AWS Lambda)

Servicio en Python (FastAPI) sobre el contrato `../docs/api/openapi-v1.yaml`. Sirve la base
(JWT de Supabase, contexto de organización, transacción por pedido, errores) y las 26 operaciones
del contrato:

| Operación | Ruta |
|---|---|
| `getPublicBranding` | `GET /api/v1/public/organizations/{slug}/branding` |
| `getMe`, `updateMe` | `GET`, `PATCH /api/v1/me` (nombre y foto: `avatar_path`, la foto ya subida a Storage) |
| `listStages`, `listAgents` | `GET /api/v1/stages`, `GET /api/v1/agents` |
| `listClients`, `createClient` | `GET /api/v1/clients` (`q`, `phone`), `POST /api/v1/clients` |
| `getClient`, `updateClient` | `GET`, `PATCH /api/v1/clients/{client_id}` |
| `listLeads`, `createLead` | `GET /api/v1/leads` (filtros), `POST /api/v1/leads` |
| `getLead`, `updateLead` | `GET`, `PATCH /api/v1/leads/{lead_id}` |
| `listDevelopments`, `getDevelopment` | `GET /api/v1/developments` (`q`, `city`), `GET /api/v1/developments/{development_id}` |
| `listUnits`, `getUnit` | `GET /api/v1/units` (filtros), `GET /api/v1/units/{unit_id}` |
| `listInteractionTypes` | `GET /api/v1/interaction-types` |
| `listLeadInteractions`, `createInteraction` | `GET`, `POST /api/v1/leads/{lead_id}/interactions` |
| `listClientInteractions` | `GET /api/v1/clients/{client_id}/interactions` (todos sus leads, con `lead_label`) |
| `listAguavistaLots`, `updateAguavistaLot`, `getAguavistaPlan` | `GET /api/v1/modules/aguavista/lots`, `PATCH …/lots/{unit_id}`, `GET …/plan` (módulo `aguavista`: 404 si está apagado) |
| `createLeadProposal` | `POST /api/v1/ai/lead-proposals` (módulo `ai_assistant`: 404 si está apagado; ver Asistente de carga) |
| `importLeads` | `POST /api/v1/imports/leads` (solo admin; ver Importación de leads) |
| (deploy) | `GET /health`, fuera del contrato; no toca la base |
| (monitoreo) | `GET /health/db`, fuera del contrato: hace una consulta a la base (ver Monitoreo) |

Con `NEXT_PUBLIC_API_URL` el front usa esta API en vez de los mocks (ver Para conectar el front).

## Estructura

```text
src/crm_api/
  main.py            app, /api/v1, CORS, manejadores de errores
  settings.py        SUPABASE_URL, DATABASE_URL, CORS_ORIGIN_REGEX, JWT_ISSUER, EXPOSE_DOCS (entorno o api/.env)
  auth.py            valida el JWT con las claves públicas del proyecto (JWKS) y arma el Caller
  db.py              member_tx / anon_tx: una transacción por pedido con el rol del usuario
  errors.py          problem+json y la tabla de errores de Postgres (abajo)
  schemas.py         modelos de respuesta (los del contrato)
  routes/            una ruta por operación del contrato
  lambda_handler.py  entrada de AWS Lambda (Mangum)
healthcheck/         Lambda del ping cada 5 minutos (ver Monitoreo); solo biblioteca estándar y boto3
tests/               pytest contra un Postgres temporal con las migraciones de ../supabase
template.yaml        AWS SAM: Lambda + HTTP API, ping y alarmas
```

Para sumar una operación: la ruta en `routes/` con el `operation_id` del contrato, las consultas
dentro de `with db.member_tx(caller) as conn:` (la RLS limita todo a la organización y el commit
ocurre al cerrar el bloque, antes de responder) y tests que validen la respuesta con
`assert_schema(..., "<Schema>")`. `tests/test_contract.py` falla si la ruta no está en el contrato, y
`tests/test_tenant_isolation.py` si la operación no tiene su caso de aislamiento en `OPERATIONS` (ver Tests).

## Correr en local

Necesita [uv](https://docs.astral.sh/uv/) y el Supabase local (`supabase start`, ver `../supabase/README.md`).

```bash
cd api
cp .env.example .env            # URL del Supabase local y DB_URL de `supabase status`
uv sync
uv run uvicorn crm_api.main:create_app --factory --port 8000
# http://localhost:8000/api/v1/docs (con EXPOSE_DOCS=true, como en .env.example)
```

## Tests

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run pytest                   # levanta un Postgres temporal (initdb/pg_ctl; PG_BIN si no está en el PATH)
TEST_DATABASE_URL=postgres://…/vacia uv run pytest   # contra una base vacía (CI)
```

Los tokens de los tests son como los de Supabase (claims del hook real, firmados ES256) y los
valida el mismo `JwksVerifier` de producción contra un JWKS servido en un puerto local. Corren en
CI (`.github/workflows/api.yml`) con cada PR que toca `api/`, `supabase/` o el contrato, y en cada deploy
(`deploy.sh`, ver Deploy).

**Aislamiento entre organizaciones** (`tests/test_tenant_isolation.py`): dos organizaciones propias, Norte y
Sur, con todos los módulos prendidos y filas en cada tabla. Para cada operación del contrato (`OPERATIONS`),
el admin y el asesor de Sur intentan leer, editar y encontrar (también por teléfono) datos de Norte: un
recurso de otra organización es 404, la respuesta no nombra nada de Norte y nada de Norte cambia. Lo mismo
contra la base, con los claims de Sur, para cada tabla de `public` y Storage (`TABLES`: select, update,
delete e insert; update y delete van sin `where`, porque un `where` suma la política de select y
taparía una de escritura rota, y el insert tiene que ser rechazado por la RLS, `42501`, no por otra restricción),
y las funciones `SECURITY DEFINER` que la API puede llamar están revisadas una por una
(`DEFINER_FUNCTIONS`). Una operación, una tabla o una función nueva sin su entrada hace fallar la suite.
También cubre que un módulo apagado es 404 y un asesor sobre un lead ajeno, 403.
`uv run pytest -v tests/test_tenant_isolation.py` lista cada operación y tabla cubierta.

## Deploy (AWS SAM)

Necesita [SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)
(`uv tool install aws-sam-cli`) y Docker. `--use-container` arma el paquete en la imagen de build
de Lambda (Python 3.13 y dependencias compiladas para su Linux), sin depender del Python local.

```bash
cd api
uv export --no-dev --no-hashes --no-emit-project -o src/requirements.txt
sam build --use-container
```

### Probar la Lambda en local

Con el Supabase local corriendo, la Lambda se suma a su red de Docker (`127.0.0.1` dentro del
contenedor no es tu máquina). `sam local` no resuelve el secreto de Secrets Manager, así que la URL
de la base va en un archivo de variables (fuera del repo); `JwtIssuer` hace falta porque la API
llega a Auth por el nombre del contenedor, pero los tokens dicen que los emitió `127.0.0.1:54321`:

```bash
cat > /tmp/sam-env.json <<'JSON'
{"ApiFunction": {"DATABASE_URL": "postgresql://postgres:postgres@supabase_db_crm-inmobiliario:5432/postgres"}}
JSON
sam local start-api --port 3001 --docker-network supabase_network_crm-inmobiliario --env-vars /tmp/sam-env.json \
  --parameter-overrides "SupabaseUrl=http://supabase_kong_crm-inmobiliario:8000 JwtIssuer=http://127.0.0.1:54321/auth/v1"
# http://127.0.0.1:3001/health y /api/v1/me con un token del Supabase local
```

### Subir a AWS

La Lambda va en la misma región que el proyecto de Supabase (`sa-east-1`, São Paulo): cada pedido
hace varias consultas, y con la base en otra región cada una cruza el continente.

**Una vez:** guardar la URL de la base en Secrets Manager. Es la del **Transaction pooler** (panel de
Supabase → Connect → Transaction pooler; usuario `postgres.<ref>`, host `…pooler.supabase.com`,
puerto 6543), no la conexión directa, que en el plan gratuito es solo IPv6 y Lambda sale por IPv4.

1. Escribirla en un archivo que solo lee tu usuario, en un editor (ahí se ve lo que se pega).
   Reemplazar `[YOUR-PASSWORD]` **con los corchetes incluidos** por la contraseña de la base:
   ```bash
   umask 077 && nano ~/dburl.txt
   ```
2. Cargarla y borrar el archivo (`put-secret-value` en lugar de `create-secret` si ya existe):
   ```bash
   aws secretsmanager create-secret --name crm-inmobiliario/database-url --secret-string file://$HOME/dburl.txt \
     --profile yaguaretech --region sa-east-1 && shred -u ~/dburl.txt
   ```
3. Verificar, antes del deploy, que tenga la forma correcta (muestra usuario, host, puerto y el largo
   de la contraseña, no la contraseña):
   ```bash
   aws secretsmanager get-secret-value --secret-id crm-inmobiliario/database-url --profile yaguaretech --region sa-east-1 \
     --query SecretString --output text | python3 -c 'import sys; from urllib.parse import urlsplit; p = urlsplit(sys.stdin.read().strip()); print(p.username, p.hostname, p.port, len(p.password or ""), "caracteres de contraseña")'
   ```
   Tiene que mostrar `postgres.<ref> aws-N-sa-east-1.pooler.supabase.com 6543 N caracteres de contraseña`
   (el número del host depende del proyecto: producción está en `aws-0`, pruebas en `aws-1`; el panel lo muestra).

Un campo oculto (`read -s`, el prompt de `sam deploy --guided`) no sirve para esto: si el pegado no
entra, se guarda otra cosa (una tecla, la ruta de una captura) sin que se note.

**Cada deploy**, desde un checkout o un worktree en `origin/main` sin cambios:

```bash
./deploy.sh produccion
```

`deploy.sh` corre ruff, mypy y toda la suite de tests (aislamiento entre organizaciones incluido) sobre lo
que se va a desplegar, y solo si pasan hace `uv export`, `sam build --use-container` y `sam deploy`. Se niega
si hay cambios sin commitear en `api/`, `supabase/` o `docs/api/`, o si `HEAD` no es `origin/main`
(`origin/stage` para pruebas). Los argumentos que siguen al entorno van a `sam deploy`. La primera vez de un
stack nuevo es `sam deploy --guided` (stack crm-inmobiliario-api, región sa-east-1).

CloudFormation lee el secreto en cada deploy (`DATABASE_URL` en `template.yaml`); nada de la
contraseña queda en `samconfig.toml` ni en el repo. Pero el valor resuelto queda en la variable de entorno `DATABASE_URL` de la
Lambda, en texto plano: quien pueda leer su configuración en AWS (`lambda:GetFunctionConfiguration`)
ve la cadena con la contraseña. Hoy es aceptable porque solo una persona tiene acceso a la cuenta; si
se suma gente con permisos acotados, leer el secreto al arrancar con un permiso solo para ese secreto. Si cambiás el secreto (otra contraseña),
CloudFormation no lo nota solo: deployá con `--parameter-overrides DatabaseUrlVersion=<otro valor>`.

Una variable mal cargada (`DATABASE_URL` que no es una URL de Postgres, `SUPABASE_URL` sin
`https://`) hace fallar la Lambda al arrancar con `Invalid configuration: <VARIABLE>: …`, visible en
los logs de CloudWatch, sin mostrar el valor.

La salida `ApiUrl` + `/api/v1` es el `NEXT_PUBLIC_API_URL` del front. CORS acepta solo los hosts
exactos de `CorsOriginRegex` (uno por inmobiliaria; `yaguaretech.net` también tiene otros sitios): el
alta de una inmobiliaria suma el suyo ahí y en `samconfig.toml`, y vuelve a deployar.

### Entorno de pruebas

Un segundo stack, `crm-inmobiliario-api-pruebas`, con la misma plantilla contra el proyecto de Supabase de
pruebas (`supabase/README.md` → Entorno de pruebas). Los cambios de la API se pueden publicar ahí antes que en
producción. Sus parámetros están en el entorno `pruebas` de `samconfig.toml` (fuera del repo); la primera vez:

```bash
uv export --no-dev --no-hashes --no-emit-project -o src/requirements.txt
sam build --use-container
sam deploy --config-env pruebas --stack-name crm-inmobiliario-api-pruebas --region sa-east-1 --profile yaguaretech \
  --resolve-s3 --capabilities CAPABILITY_IAM --save-params \
  --parameter-overrides 'SupabaseUrl=https://qqqsexfknlwkdvrycfti.supabase.co DatabaseUrlSecret=crm-inmobiliario-pruebas/database-url CorsOriginRegex=^(http://localhost:3000|https://stage\.d1jw4az8rshdbi\.amplifyapp\.com)$'
```

Después alcanza con `./deploy.sh pruebas` (desde `origin/stage`). Si el
entorno tiene `no_execute_changeset = true`, el deploy solo arma el changeset: revisalo y ejecutalo con
`aws cloudformation execute-change-set --stack-name crm-inmobiliario-api-pruebas --change-set-name <el que imprimió>`.
URL: `https://9whha15omi.execute-api.sa-east-1.amazonaws.com` (+ `/api/v1` para el front). CORS acepta el
front de stage en Amplify y `http://localhost:3000`:
`CorsOriginRegex=^(http://localhost:3000|https://stage\.d1jw4az8rshdbi\.amplifyapp\.com)$` en `samconfig.toml`
(en TOML, cada `\` se escribe doble).

### Monitoreo

Cada stack trae sus alarmas y su tema de SNS (`template.yaml`, sección Monitoring). Qué significa cada
alerta y qué hacer está en [`docs/alertas.md`](../docs/alertas.md).

- **Ping cada 5 minutos** (`HealthCheckFunction`, `healthcheck/healthcheck.py`): llama a `GET /health/db`
  por API Gateway y publica la métrica `HealthCheckSucceeded`. La consulta también evita que Supabase Free
  pause el proyecto, cosa que pasa después de una semana sin actividad en la base.
- **`ApiDownAlarm`:** 15 minutos sin una respuesta sana, o sin datos del ping.
- **`ApiErrorsAlarm`:** algún 5xx de API Gateway en 5 minutos.
- **`SesBounceRateAlarm` y `SesComplaintRateAlarm`:** solo con `SesReputationAlarms=true`. Son de toda
  la cuenta, así que se prenden solo en producción.

Parámetros: `AlertEmail` y `AlertEmail2` (adónde van los mails; vacíos = no se manda nada) y
`SesReputationAlarms`. Un parámetro que no está en `parameter_overrides` conserva el valor del deploy
anterior (`sam deploy` lo manda como `UsePreviousValue`); solo al crear el stack, o la primera vez que el
parámetro aparece en la plantilla, toma el de por defecto. Por eso sacarlo de `samconfig.toml` no lo apaga:
para dejar de mandar mails hay que pasar `AlertEmail=""` (y `AlertEmail2=""`) explícitamente. Igual conviene
tenerlos en `samconfig.toml`, para que quede escrito qué tiene cada stack: en producción, sumar a la cadena
de `parameter_overrides` `AlertEmail=<dirección> SesReputationAlarms=true` (y `AlertEmail2=<otra>` si hace
falta); en pruebas, `AlertEmail = "<dirección>"` en `[pruebas.deploy.parameters.parameter_overrides]` si se
quieren los mails.
Después del deploy, cada dirección **confirma la suscripción** desde el mail que manda AWS.

## Qué tiene que cumplir
1. **Contrato:** `../docs/api/openapi-v1.yaml` (rutas, payloads, errores `problem+json`).
   El front ya consume exactamente eso.
2. **Reglas:** las de `../web/src/mocks/handlers.ts`, que es una implementación de referencia,
   y los casos de `../web/src/mocks/api.test.ts` (aislamiento, módulos, permisos, filtros).
   Los de sesión ya están portados a pytest (`tests/test_session.py`); cada tarea porta los suyos.
3. **Auth:** validar el JWT de Supabase; `org_id` y `org_role` desde los claims (`role` es de Supabase
   y vale `authenticated`). Nunca aceptar
   `org_id` del request. Sin token válido, 401; token válido sin `org_id` (sin membresía
   activa), 403 `no_membership` en cualquier ruta.
4. **Módulos:** dependencia `require_module("aguavista")` en el router del módulo → 404 si
   la organización no lo tiene activo.

## Conexión a la base y errores
El esquema está en `../supabase/migrations/` y aplica las reglas de organización y rol con RLS.
La API las aprovecha como segunda barrera: en cada request abre una transacción con el rol
del usuario en vez de usar el service role.

```sql
begin;
set local role authenticated;
select set_config('request.jwt.claims', '<claims del JWT ya validado>', true);
-- consultas del endpoint
commit;
```

El service role queda para el alta de organizaciones y tareas internas.

| Error de Postgres | Respuesta |
|---|---|
| `23505` en `clients_org_phone_key` | 409 `duplicate_phone` |
| `42501` (RLS o trigger: reasignar siendo asesor, interacción en lead ajeno) | 403 `forbidden` |
| Update/select sin filas por RLS | 404 si no existe para esa organización; 403 si el lead existe pero es de otro asesor |
| `23503` (referencia a otra organización, o asesor dado de baja) | 422 `invalid` o 404, según el campo |
| `23514` (validación de `details`, fecha futura, etc.) | 422 `invalid` |
| `P0002` en funciones de módulo | 404 `not_found` |
| Sin conexión a la base o al JWKS, o `57014`/`55P03`/`25P04` (consulta de más de 4 s, lock de más de 3 s o transacción de más de 6 s) | 503 `unavailable` (no 401: no es culpa del usuario) |
| Cualquier otro | 500 `internal`, el detalle solo en el log |

El título muestra el mensaje de la base solo cuando viene de un `RAISE` de nuestras funciones
(están escritos en español para eso); los de constraints y RLS nombran tablas, así que llevan
un título genérico (`errors.py`).

Cada transacción fija `statement_timeout`, `lock_timeout` y, en Postgres 17+, `transaction_timeout`
(`db.py`): los límites que Supabase pone a `authenticated` y `anon` solo se aplican cuando esos roles
hacen login, no con `SET ROLE`. El presupuesto de un pedido (14 s, debajo de los 29 s de la Lambda)
está como tabla en `db.py`, con un test por fila (`TestTimeBudget`). El asistente de carga, que además
espera a Claude, tiene su propia tabla en `routes/ai.py` (28 s).

## Para conectar el front
Definir `NEXT_PUBLIC_API_URL` (p. ej. `https://api.yaguaretech.net/api/v1`) en Amplify;
con eso el front deja de usar los mocks. CORS: los hosts exactos de `CorsOriginRegex` en `template.yaml`
(ver Subir a AWS).

## Interacciones
Contrato en el tag `interacciones` del OpenAPI; casos en `describe("interacciones")` de
`api.test.ts`. Tablas `interaction_types` e `interactions` en
`../supabase/migrations/20261202000200_crm.sql`.

Lo que ya hace la base:
- Registrar requiere el mismo permiso que editar el lead (admin o asesor asignado): RLS.
- `details` se valida contra `fields` del tipo y se guarda limpio; `occurred_at` no puede ser
  futuro y un `null` es ahora (trigger, `23514` → 422).
- `last_interaction_at` sube solo con cada interacción más reciente (menos la reasignación).
- `PATCH /leads/{id}` con cambio de etapa inserta un `cambio_etapa` con `{from_stage_id, to_stage_id}`,
  y con cambio de asesor una `reasignacion` con `{from_agent, to_agent}` (`{id, name}` o `null`),
  en la misma transacción (triggers).
- Los tipos por defecto se crean en el alta (`app.create_organization()`), como las etapas.

Lo que hace la API (`routes/interactions.py`):
- Un tipo `system` o de otra organización responde **422** «Tipo de interacción inválido»: se
  valida antes del insert, porque la política de RLS lo rechaza con `42501`, que en la tabla de
  arriba es 403.
- Un asesor en un lead que no tiene asignado: **403** con el mismo mensaje que el mock. Si el admin
  lo reasigna entre el chequeo y el insert, la RLS lo rechaza y también es 403.
- Entradas: `body` hasta 5000 caracteres; `details` un objeto de hasta 4 KB; `occurred_at` con
  zona horaria. NUL, un surrogate suelto (`\ud800`) o `NaN` son 422 antes de llegar a Postgres,
  que no los puede guardar.
- El autor sale del token. Si su usuario se dio de baja, `author` es `null`.
- `POST /leads` con `note` inserta la `nota` en la misma transacción que el lead.
- Diferencia con el mock: un body inválido sobre un lead ajeno es 422 en la API (FastAPI valida
  el body antes de la ruta) y 403 en el mock. La pantalla no lo dispara.

## Asistente de carga (módulo `ai_assistant`)
`POST /api/v1/ai/lead-proposals` lee una conversación pegada o un resumen dictado con Claude y propone
cliente, lead e interacción. **Nunca guarda**: la pantalla guarda con `POST /clients` y `POST /leads`
cuando el asesor confirma.

- **Modelo:** el parámetro `AnthropicModel` del deploy (`ANTHROPIC_MODEL`); por ahora `claude-haiku-5-5`.
  Cambiarlo es un deploy con otro valor, sin tocar código.
- **Clave:** el secreto `crm-inmobiliario/anthropic-api-key` en Secrets Manager (parámetro
  `AnthropicSecretName`). La API lo lee la primera vez que se usa el asistente, con un permiso solo
  sobre ese secreto; el valor no queda en la configuración del Lambda. En local: `ANTHROPIC_API_KEY`
  en `api/.env`.
- **Rotar la clave:** crear una nueva en la Console (mismo workspace), guardarla con
  `aws secretsmanager put-secret-value --secret-id crm-inmobiliario/anthropic-api-key --secret-string …`
  (con `read -s`, como al crearla) y revocar la vieja. Los Lambdas que ya leyeron la vieja la usan
  hasta que se reinician: para tomarla ya, volver a desplegar la API.
- **Tope:** 1000 cargas por mes por inmobiliaria por defecto; cada una puede tener el suyo en
  `organizations.settings -> 'ai' -> 'monthly_cap'`,
  contadas por mes calendario en UTC. Se toma el cupo antes de llamar a Claude
  (`app.reserve_ai_call`, con un lock por inmobiliaria); una carga que falla no lo consume. Pasado el
  tope: 429 `ai_limit_reached`.
- **Uso:** una fila por llamada en `ai_usage` (tokens y costo estimado en USD); la leen los admins.
- **Fallas:** timeout, corte, 429 o 5xx de Anthropic, clave rechazada (queda en el log como error),
  rechazo del modelo o una respuesta que no cumple el esquema: 503 `ai_unavailable`, y la pantalla
  ofrece el formulario.
- **La propuesta no se cree a ciegas:** un inmueble que no es de la inmobiliaria, un teléfono cuyos
  últimos dígitos no están en el texto o un email que no aparece quedan en `null` y en `missing`.
- **Tests:** nunca llaman a Claude (cuesta); usan un asistente falso.
- **Medir el asistente:** `evals/lead_proposals/cases.yaml` tiene conversaciones inventadas con lo que
  debería proponer cada una, y `evals/lead_proposals/run.py` las corrige campo por campo (acertó, faltó,
  inventó o erró) con la demora y el costo. Solo contra la inmobiliaria «Pruebas» del entorno de pruebas:
  - `AWS_PROFILE=yaguaretech uv run python evals/lead_proposals/run.py`: contra la API publicada, con un
    usuario descartable que se borra al final (necesita la CLI de Supabase con sesión iniciada);
  - `… run.py --local [--model claude-…]`: el prompt de este checkout sin desplegarlo; lee el catálogo
    en solo lectura y no escribe nada.

  Cada carga es una llamada real (unos USD 0,0004 con Haiku 5.5). Los reportes quedan en
  `evals/lead_proposals/results/`, que no se commitea.


## Importación de leads

`POST /api/v1/imports/leads` (solo admin) importa leads desde las filas de la planilla de importación:
el front lee el archivo (CSV o Excel) y manda hasta 1000 filas por pedido; cada fila es un lead.

- **Dos pasadas:** con `dry_run: true` no guarda nada y devuelve, fila por fila, qué pasaría
  (`created`, `client_existed`, `skipped` o `error`, con sus mensajes en español); con `dry_run: false`
  importa. Volver a importar la misma planilla saltea lo que ya entró.
- **Dónde se valida:** el formato de cada valor (largos, operación, canal, fechas `dd/mm/aaaa` o una
  celda de fecha de Excel, teléfono con 6 dígitos o más) en `crm_api/lead_import.py`; lo que vive en
  la base (etapa por nombre, asesor por email de un miembro activo, unidad por código, desarrollo por
  nombre, cliente por teléfono) en la función `app.import_leads` (migración `20261221000100`). Una fila
  con problemas se informa con todos ellos y no se escribe.
- **Cliente por teléfono:** mismo teléfono = mismo cliente, también uno que ya existía, sin cambiarle el
  nombre ni el email. Una consulta con el mismo cliente, inmueble y operación se saltea.
- **Fechas:** se cuentan en la zona del país de la organización (mediodía de ese día) y no pueden ser
  futuras; los leads quedan con esa fecha de creación. Por eso `app.import_leads` es `SECURITY DEFINER`:
  para los pedidos de usuarios, los triggers fijan `created_at = now()`. Corre como dueño, así que cada
  búsqueda y cada escritura se acota a la organización de quien importa, y solo un admin la puede llamar.
- **Una importación por vez por inmobiliaria:** `app.import_leads` toma un lock de la organización
  antes de leer, porque cada fila mira si el cliente y la consulta ya existen; dos pedidos a la vez (un
  doble clic en confirmar) quedan en fila y el segundo saltea lo que importó el primero. Si espera más
  de 3 s, responde 503 y reintentar saltea lo ya importado.
- **Una fila, una subtransacción:** un error deshace solo esa fila. 1000 filas entran en el límite de
  4 s por sentencia de cada transacción (`tests/test_import_leads.py` lo mide).
