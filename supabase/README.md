# Supabase

Esquema multi-tenant de la base: tablas, reglas de acceso (RLS) por organización y rol, hook
del JWT y alta de organizaciones. Ver `../docs/adr/001-multi-tenant.md`.

## Migraciones (`migrations/`)

| Archivo | Qué crea |
|---|---|
| `…0100_tenancy.sql` | `organizations` (marca en `settings.branding`), `organization_modules`, `profiles`, `memberships`, `superadmins`, helpers `app.org_id()`, `app.org_role()`, `app.is_admin()`, `app.has_module()`, hook del JWT y `organization_branding(slug)` para el login. |
| `…0200_crm.sql` | `stages`, `interaction_types`, `clients`, `leads`, `interactions`, con triggers y RLS. |
| `…0300_catalog.sql` | `developments`, `units`. |
| `…0400_module_aguavista.sql` | `aguavista_lots` (tabla del módulo) y `aguavista_set_lot_status()`. |
| `…0500_storage_and_onboarding.sql` | Bucket `org-files` con carpeta por organización, `app.create_organization()` y `app.add_member()`. |
| `20261205000100_assign_active_members.sql` | Solo se asignan leads a miembros activos (`app.check_assignable()`). |
| `20261205000200_assignment_history.sql` | Tipo de interacción `reasignacion`: cada cambio de asesor queda en el historial (trigger). |
| `20261205000300_phone_e164.sql` | `organizations.phone_country` y teléfonos de clientes comparados en E.164 con ese país (`app.normalize_phone()`, `app.set_phone_country()`). |
| `20261205000400_catalog_api.sql` | Bucket público `org-public` (fotos del catálogo, carpeta por organización), `developments.source_ref` para importar sin duplicar, y políticas de escritura del catálogo separadas por comando. |
| `20261210000100_accent_insensitive_search.sql` | Extensión `unaccent` (schema `extensions`), `app.fold()` y `app.fold_pattern()`: la búsqueda libre de la API ignora mayúsculas y tildes («lucia» encuentra «Lucía»). |
| `20261213000100_lead_lost_reason.sql` | `leads.lost_reason` (motivo de pérdida, hasta 500 caracteres) y `app.lead_lost_reason()`: solo vive mientras el lead está en una etapa `lost`, y el `cambio_etapa` lo guarda en el historial. |
| `20261214000100_unit_status_changes.sql` | `unit_status_changes`: cada cambio de estado de una unidad (disponible, reservado, vendido) con quién y cuándo, escrito por un trigger. Solo lectura para los miembros. |
| `20261215000100_profile_avatar.sql` | Bucket privado `avatars` (JPG, PNG o WebP hasta 2 MB) con la foto de cada usuario en `<org_id>/<user_id>/avatar`, `profiles.avatar_path`, y la edición del propio nombre y foto. |

## Reglas que aplica la base

- `org_id` en todas las tablas de negocio, con default `app.org_id()`: la API no lo manda.
- `app.org_id()` toma el claim `org_id` del JWT **solo si** el usuario tiene membresía activa
  en esa organización. Un token viejo de alguien dado de baja no ve nada.
- Las claves foráneas incluyen `org_id`: un lead no puede apuntar a un cliente, unidad,
  etapa o asesor de otra organización.
- Todos los miembros leen clientes, leads e historial de su organización (supuesto a
  confirmar con Solari). Un asesor edita solo sus leads; reasignar es de admin; el asesor que
  crea un lead queda asignado. Catálogo: lee cualquiera, escribe el admin.
- Solo se asignan leads a miembros activos: a alguien dado de baja no le llegan leads nuevos,
  pero los que tenía conservan la asignación hasta que el admin los reasigne.
- Las columnas de sistema (`created_at`, `updated_at`, `created_by`, `last_interaction_at`,
  y `created_via` después del alta) las pone la base aunque el usuario mande otra cosa por la
  Data API de Supabase.
- Cambiar la etapa de un lead deja una interacción `cambio_etapa` en la misma transacción, y
  reasignarlo, una `reasignacion` con el asesor anterior y el nuevo (id y nombre). La
  reasignación no mueve `last_interaction_at`: no es contacto con el cliente.
- `details` de cada interacción se valida contra `fields` del tipo y se guarda limpio.
- El motivo de pérdida (`leads.lost_reason`) solo queda mientras el lead está en una etapa de tipo
  `lost`: salir de ella lo borra. El `cambio_etapa` que lleva a Perdido guarda el motivo en sus
  `details`, así el historial conserva cada pérdida aunque el lead se reabra.
- La búsqueda libre compara `app.fold(columna) like app.fold_pattern(texto)`: minúsculas y sin
  tildes (`ñ` es `n`, `ü` es `u`), con los comodines escapados después de plegar (`unaccent`
  convierte `％` en `%`). El mock (`includes` en `web/src/mocks/handlers.ts`) pliega igual.
- Las filas de un módulo (`aguavista_lots`) no se ven si la organización no lo tiene activo.
- Cada cambio de estado de una unidad queda en `unit_status_changes` (estado anterior y nuevo,
  quién y cuándo), por cualquier camino: la función de Aguavista, la Data API o una importación
  (esta última, sin autor). Nadie lo escribe ni lo borra a mano.
- Módulos, membresías y organizaciones se escriben solo con el service role (alta).
- Foto de perfil: cada usuario sube, reemplaza y borra solo la suya (`avatars`, ruta fija
  `<org_id>/<user_id>/avatar`) y la ven los miembros de su inmobiliaria. Storage aplica el tope de
  2 MB y los tipos permitidos, pero el tipo lo declara quien sube (no mira el contenido). Cada
  usuario edita solo su nombre y su foto (`profiles.avatar_path`, y solo su propia ruta); el email no.
  La API devuelve la ruta y el front firma las URLs con la sesión (`web/src/lib/avatars.ts`).

## Hook del JWT

`public.custom_access_token_hook` agrega `org_id` y `org_role` (`admin` | `agent`). En el
proyecto: Authentication → Hooks → Custom Access Token → `public.custom_access_token_hook`.
Con la CLI, en `config.toml`:

```toml
[auth.hook.custom_access_token]
enabled = true
uri = "pg-functions://postgres/public/custom_access_token_hook"
```

## Ingreso (enlace y contraseña)

- **Alta:** el admin de Yaguaretech invita al usuario (Auth) y lo suma a su inmobiliaria
  (`app.add_member`). El mail de invitación vence en una hora; un invitado que no lo abrió y pide un
  enlace nuevo recibe «no tiene acceso» hasta aceptarla.
- **Primera entrada:** siempre por el enlace del mail (invitación o «Enviarme el link»).
- **Contraseña (opcional):** desde su sesión el usuario guarda una contraseña y después puede entrar con
  email + contraseña. Reglas (`[auth]` de `config.toml`): 10 caracteres como mínimo, con letras y números;
  sin símbolos obligatorios. Auth rechaza las débiles con `weak_password`. Guardar o cambiar la contraseña
  con una sesión de más de 24 horas pide verificar de nuevo (`secure_password_change`): Auth responde
  `reauthentication_needed` y el front pide un código por mail (`templates/reauthentication.html`, «Tu
  código de verificación») con `supabase.auth.reauthenticate()` y lo
  manda como `nonce` en `updateUser`. Así una sesión robada no alcanza para ponerle contraseña a la cuenta.
- **Olvidé mi contraseña:** el front pide el restablecimiento con `redirectTo` a `/restablecer-contrasena`;
  llega el mail «Restablecé tu contraseña» (`templates/recovery.html`) y el enlace vuelve ahí con la sesión
  de recuperación, donde el front guarda la nueva contraseña. La respuesta es la misma exista o no el email.
- El token es el mismo por las dos vías: el hook agrega `org_id` y `org_role`, así que la API no distingue
  cómo se entró.
- Las URLs de vuelta (`/auth/callback` y `/restablecer-contrasena`) están permitidas en local, pruebas y
  producción; una inmobiliaria nueva suma las dos de su host.

### Enlace (magic link)

Solo entran usuarios invitados: el registro está cerrado y el front pide el link con
`shouldCreateUser: false`, así que un email que no es usuario recibe «no tiene acceso» y no
se crea una cuenta suelta. Los usuarios los crea el alta (invitación + `app.add_member`).
Un usuario sin membresía activa (dado de baja, o superadmin de Yaguaretech) entra pero la API
le responde 403 `no_membership` y el front le muestra «no tiene una inmobiliaria asignada».

El link vuelve a `/auth/callback` con la sesión en el fragmento de la URL (flujo implícito):
funciona aunque el asesor abra el mail en otro dispositivo que el que lo pidió.

### En local

Necesita Docker y la [CLI de Supabase](https://supabase.com/docs/guides/local-development/cli/getting-started).
`config.toml` ya trae el hook, el registro cerrado y las URLs de vuelta.

```bash
supabase start            # aplica las migraciones; muestra API URL y anon key
supabase status           # para verlos de nuevo
```

1. Organización y usuario de prueba: en Studio (http://localhost:54323), Authentication →
   Add user con un email de la demo (p. ej. `carlos@solari.demo`), y en el SQL Editor:
   ```sql
   select app.create_organization('solari', 'Solari Bienes Raíces', '{"display_name": "Solari", "primary": "#FFD500", "primary_ink": "#000000"}', '595');
   select app.add_member((select id from organizations where slug = 'solari'),
                         (select id from auth.users where email = 'carlos@solari.demo'),
                         'agent', 'Carlos Ríos', 'carlos@solari.demo');
   ```
2. En `web/.env.local`: `NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:54321` y
   `NEXT_PUBLIC_SUPABASE_ANON_KEY=<anon key>`, y `pnpm dev`.
3. En http://localhost:3000/ingresar?org=solari pedir el link; llega a Mailpit
   (http://localhost:54324). Al abrirlo entra a la app.

Mientras la API no exista, los datos siguen saliendo de los mocks: con un JWT de Supabase el
mock toma el usuario de prueba con el mismo email (por eso conviene usar los emails de la demo)
y responde 403 `no_membership` si el token no trae `org_id`.

### Proyecto en la nube

`crm-inmobiliario` (ref `jwijjmlnwleqawuiqasm`), plan Free, São Paulo (`sa-east-1`), Postgres 17. La
API en AWS Lambda está en la misma región (ver `../api/README.md`).

La CLI usa el login de Supabase (`supabase login`) y el proyecto enlazado (`supabase link
--project-ref jwijjmlnwleqawuiqasm`); no pide la contraseña de la base. Para el proyecto en la nube
los comandos llevan `--remote`; sin eso apuntan al Supabase local.

**Migraciones:**

```bash
supabase db push --remote --dry-run     # qué va a aplicar
supabase db push --remote
supabase migration list --remote        # aplicadas en la nube y en el repo
```

**Auth** (registro cerrado, hook, URLs de vuelta, SMTP, plantillas en español) sale de
`config.toml`: la configuración base es la del stack local y `[remotes.production]` la pisa para la
nube. La Data API (PostgREST) está apagada en la nube: los datos van por la API en FastAPI.
`config push` solo manda lo que el archivo declara. **Siempre con el script**, que carga las
credenciales SMTP desde Secrets Manager, se niega a seguir si faltan y muestra el diff antes:

```bash
supabase/push-config.sh          # diff y pregunta antes de subir
```

Un `supabase config push` directo, sin `SUPABASE_SMTP_USER`, sube el texto `env(SUPABASE_SMTP_USER)`
como usuario SMTP y los mails de acceso dejan de salir.

**Mails de Auth (Amazon SES, `sa-east-1`):** remitente «Gestión inmobiliaria
<noreply@yaguaretech.net>»; el dominio ya tiene DKIM, MAIL FROM (`mail.yaguaretech.net`) y DMARC.
Las credenciales son de un usuario IAM propio (`crm-inmobiliario-ses-smtp`) que solo puede mandar
como `noreply@yaguaretech.net`; su contraseña SMTP está en el secreto `crm-inmobiliario/ses-smtp`.
Mientras la cuenta de SES esté en modo de prueba (sandbox), solo llegan mails a direcciones
verificadas en SES **y** permitidas en la política de ese usuario (el sandbox autoriza también al
destinatario). Las plantillas están en `templates/`.

**Invitaciones:** un usuario invitado tiene que abrir primero el mail de invitación. Hasta entonces
no está confirmado, y con el registro cerrado el magic link le responde `signup_disabled` (el front
muestra «no tiene acceso»).

**Front (Amplify, y `web/.env.local` para probar):** `NEXT_PUBLIC_SUPABASE_URL` y
`NEXT_PUBLIC_SUPABASE_ANON_KEY` (la clave *publishable*). La clave secreta nunca va al front.

## Alta de una inmobiliaria (sin deploy)

En este orden:

1. **Su subdominio en las dos listas de hosts exactos** (no hay comodín: `yaguaretech.net` tiene otros
   sitios), en un PR:
   - `config.toml` → `[remotes.<entorno>.auth]` `additional_redirect_urls`:
     `https://<slug>.yaguaretech.net/auth/callback` y `https://<slug>.yaguaretech.net/restablecer-contrasena`;
     después del merge, `supabase/push-config.sh`. Va antes de invitar al admin: si su URL no está en la
     lista, Auth manda el link de la invitación a la URL del sitio.
   - `../api/samconfig.toml` → `CorsOriginRegex` del entorno: sumar `<slug>` a la lista de hosts entre
     paréntesis; después del merge, el deploy de la API.
2. **La inmobiliaria, con un comando** (`onboard-org.sh`, que corre `api/src/crm_api/onboarding.py`):

   ```bash
   supabase/onboard-org.sh --slug ejemplo --name "Inmobiliaria Ejemplo" --display-name Ejemplo \
     --primary "#2F6F5E" --primary-ink "#FFFFFF" --nav dark --country 595 \
     --logo-on-dark logo-blanco.png --module ai_assistant \
     --admin-email admin@example.com --admin-name "Nombre Apellido" --dry-run
   ```

   - Primero con `--dry-run` (muestra qué haría, sin escribir); después lo mismo sin esa opción.
   - Crea la inmobiliaria con sus semillas (etapas, tipos de interacción y todos los módulos apagados),
     la marca, el logo (`--logo` para fondo claro, `--logo-on-dark` para oscuro: PNG, JPG o WebP de
     hasta 2 MB, al bucket `org-public`), prende los módulos pedidos (`--module aguavista`,
     `--module ai_assistant`; `--ai-cap` cambia el tope de 1000 cargas por mes) e invita al primer admin
     por mail (el link vence en una hora).
   - `--country`: el prefijo sin "+" (`595` Paraguay); los teléfonos de los clientes se comparan en
     E.164 con ese país. A una inmobiliaria que ya tiene clientes, el país se le carga con
     `select * from app.set_phone_country('<org_id>', '595');`, que lista los que quedarían duplicados.
   - Se puede volver a correr con las mismas opciones: si falló a mitad de camino (por ejemplo al
     invitar), termina lo que falta sin duplicar nada. `--reinvite` reenvía la invitación a un admin que
     no la aceptó.
   - Valida todo antes de escribir y se niega a seguir si la base y el proyecto no son el mismo
     (`PROJECT_REF` y `DB_SECRET_ID`, como `import-catalog.sh`; sin ellos, producción).
   - Un usuario pertenece a una sola inmobiliaria: un admin que ya es miembro de otra frena el alta antes
     de crear nada.
3. **Su subdominio en Amplify** (lo hace Dani).

## Catálogo (importar lo relevado)

Los desarrollos y unidades entran desde un JSON (`{"developments": [...], "units": [...]}`, como
`web/src/mocks/fixtures/solari.json`), no desde el código. Las fotos van al bucket público
`org-public/<org_id>/…`: son las mismas que la inmobiliaria publica en su web; nada privado va ahí.
Se puede correr de nuevo: actualiza lo que describe el archivo (desarrollos por su id de origen,
unidades por `code`) y no toca el estado de las unidades que ya existen (reservas y ventas son del CRM).
Escribe todo en una transacción: si algo falla, la base queda como estaba.

En local (con `supabase start` y la organización creada):

```bash
eval "$(supabase status -o env | grep -E '^(API_URL|DB_URL|SECRET_KEY)=')"
cd api && DATABASE_URL="$DB_URL" SUPABASE_URL="$API_URL" SUPABASE_SECRET_KEY="$SECRET_KEY" \
  uv run python -m crm_api.catalog_import --org solari --catalog ../web/src/mocks/fixtures/solari.json --photos ../web/public
```

En la nube, con el script que carga las credenciales sin mostrarlas (la URL de la base de Secrets
Manager y la clave secreta del proyecto del CLI) y se niega a seguir si falta alguna:

```bash
supabase/import-catalog.sh solari web/src/mocks/fixtures/solari.json web/public
```

Al terminar dice cuántos desarrollos, unidades, fotos y lotes cargó (Solari: 28 desarrollos,
120 unidades, 120 fotos con la del plano y 32 lotes de Aguavista).

**Aguavista:** si el archivo trae `aguavista_lots` y `aguavista_plan`, carga también los lotes
(polígono sobre el plano, manzana, sector) y la configuración del plano en `organization_modules`,
con la imagen en `org-public`. Los lotes marcados `"sample": true` son inventados para la demo: ni
ellos ni sus unidades se importan. La importación **no prende el módulo**; eso es un paso del alta:

```sql
update organization_modules set enabled = true
where org_id = (select id from organizations where slug = 'solari') and module_key = 'aguavista';
```

## Entorno de pruebas

Un segundo proyecto en la nube, `crm-inmobiliario-pruebas` (`qqqsexfknlwkdvrycfti`, São Paulo), con datos
de prueba y nunca los de Solari: para probar el front contra una API real y para aplicar migraciones y
deploys antes que en producción. Misma configuración que producción (`[remotes.pruebas]` en
`config.toml`), salvo las URLs de vuelta: el front de stage en Amplify
(`https://stage.d1jw4az8rshdbi.amplifyapp.com`, el `site_url`) y `http://localhost:3000`.

- Base: la URL está en Secrets Manager, `crm-inmobiliario-pruebas/database-url` (pooler `aws-1-sa-east-1`).
- El CLI sigue vinculado a producción: todo lo de pruebas lleva `--remote=qqqsexfknlwkdvrycfti` (o el nombre
  del entorno en los scripts).
- Datos: la inmobiliaria «Pruebas» (`pruebas`, país `595`, Aguavista prendido) con el catálogo relevado
  (28 desarrollos, 120 unidades, 32 lotes y el plano) y dos admins invitados.
- Supabase pausa los proyectos gratis después de 7 días sin actividad en la base. El ping cada 5 minutos del
  stack de la API (`api/README.md` → Monitoreo) hace una consulta y lo evita. Si igual se pausa (el ping no
  corrió), se reactiva desde el panel, sin perder nada.

```bash
# migraciones (la contraseña sale del secreto; nunca en pantalla)
PW="$(aws secretsmanager get-secret-value --secret-id crm-inmobiliario-pruebas/database-url --profile yaguaretech \
  --region sa-east-1 --query SecretString --output text | python3 -c 'import sys; from urllib.parse import urlsplit, unquote; print(unquote(urlsplit(sys.stdin.read().strip()).password or ""))')"
supabase db push --remote=qqqsexfknlwkdvrycfti --password "$PW"; unset PW

# configuración de Auth
supabase/push-config.sh pruebas

# catálogo
PROJECT_REF=qqqsexfknlwkdvrycfti DB_SECRET_ID=crm-inmobiliario-pruebas/database-url \
  supabase/import-catalog.sh pruebas web/src/mocks/fixtures/solari.json web/public
```

Front contra pruebas (en `web/.env.local`; la clave es la publicable, no es secreta):

```bash
NEXT_PUBLIC_SUPABASE_URL=https://qqqsexfknlwkdvrycfti.supabase.co
NEXT_PUBLIC_SUPABASE_ANON_KEY=sb_publishable_Y7AnnRAShWd-yKZJRkxY8w_wr80YJEY
NEXT_PUBLIC_API_URL=https://9whha15omi.execute-api.sa-east-1.amazonaws.com/api/v1
NEXT_PUBLIC_DEFAULT_ORG=pruebas
```

Un usuario invitado tiene que abrir primero el mail de invitación (no pedir un enlace nuevo): hasta que la
acepta, el login por enlace le responde que no puede registrarse.

## Organización demo (Río Claro)

Una inmobiliaria ficticia, «Inmobiliaria Río Claro» (`rioclaro`, país `54`, marca verde propia, **sin ningún
módulo prendido**: no tiene Aguavista), para mostrar el producto a otras inmobiliarias y para el QA. Es también la
segunda organización de los tests de aislamiento y de módulos. No tiene ningún dato de un cliente real: nombres,
teléfonos y precios son inventados (3 desarrollos, 13 unidades, 12 clientes, 13 leads en todas las etapas con su
historial de notas, llamadas, visitas, presupuestos, financiaciones y ofertas, fechado hacia atrás desde hoy).

- **Se carga con un solo archivo**, como dueño de las tablas (la URL de la base, o el editor SQL del panel):
  `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f supabase/demo/seed-rioclaro.sql`. Crea la organización con
  `app.create_organization` (la misma función que usa el alta, con sus etapas y tipos de interacción) y carga los
  datos. Si la organización ya tiene clientes, no carga nada más: se puede correr de nuevo sin duplicar.
- **Los usuarios** se dan de alta con el script de alta, que reutiliza la organización:
  `supabase/onboard-org.sh --slug rioclaro --name "Inmobiliaria Río Claro" --display-name "Río Claro" --primary "#2F6F5E" --primary-ink "#FFFFFF" --country 54 --admin-email <mail> --admin-name "<nombre>"`
  (con `PROJECT_REF` y `DB_SECRET_ID` si es en pruebas). Un usuario pertenece a una sola inmobiliaria: el admin
  demo necesita **un mail que no sea miembro de otra** (no el de Daniel ni el de David, que ya administran
  «Pruebas»). El script invita solo al admin; el asesor demo es otra cuenta (otro mail) que se invita desde el panel
  de Auth y se suma con
  `insert into memberships (org_id, user_id, role) select id, '<id del usuario>', 'agent' from organizations where slug = 'rioclaro';`
  (y su perfil en `profiles`).
- **Los leads se reparten** al correr otra vez el mismo archivo **cuando ya existen el admin y el asesor** (con solo
  el admin no reparte nada, así el asesor no se queda sin leads): los de los clientes con el último dígito impar al
  admin, los otros al asesor. Solo toca leads sin asesor y no deja «Cambio de asesor» en el historial.
- **Para verla**: en el entorno de pruebas, `https://stage.d1jw4az8rshdbi.amplifyapp.com/ingresar?org=rioclaro`
  muestra su marca en el ingreso; ya adentro, la organización sale de la membresía de cada usuario.
- Cargada en el Supabase de pruebas el 2026-12-23 (sin usuarios todavía). En producción no se carga.
- `supabase/tests/demo_seed_test.sql` (lo corre `run.sh`) comprueba que carga una sola vez, que no tiene módulos
  prendidos ni lotes de Aguavista y que cada lead termina en la etapa que dice su historial.

## Tests

```bash
supabase/tests/run.sh                          # levanta un Postgres temporal (initdb/pg_ctl)
DATABASE_URL=postgres://…/vacia supabase/tests/run.sh
```

Aplica `tests/supabase_stub.sql` (lo mínimo de `auth` y `storage` que trae Supabase), las
migraciones y `tests/rls_test.sql`: aislamiento entre organizaciones, módulos, permisos de
asesor y admin, historial, Storage y token vencido. Corre en CI con cada PR que toca
`supabase/`. **Nunca** contra un proyecto real.

## Pendiente

- Los clientes y leads de la demo no se cargan en la nube (son de prueba); el catálogo se importa con `import-catalog.sh` (sección Catálogo).
- Backup diario a S3 (tarea aparte).
