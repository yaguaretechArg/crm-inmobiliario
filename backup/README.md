# Backup diario de la base

Supabase en el plan gratis no hace backups. Este Lambda (`handler.py`, imagen `Dockerfile` con
`pg_dump` 17) corre todos los días a las 3:00 de Paraguay (EventBridge) y sube los **datos** a un
bucket S3 privado de la cuenta de Yaguaretech:

- Qué guarda: todas las tablas de `public`, y `auth.users` con `auth.identities` (para volver a
  entrar con el mismo email). El esquema no: está en `supabase/migrations`. Las fotos de Storage
  tampoco: las del catálogo se vuelven a cargar con `supabase/import-catalog.sh`.
- Dónde: `s3://<bucket>/AAAA/MM/DD/crm-data-HHMMSSZ.sql.gz` (fecha en UTC). S3 borra cada copia a
  los 30 días (`RetentionDays`).
- Credenciales: la URL de la base se lee del secreto `crm-inmobiliario/database-url` al correr, con un
  permiso solo para ese secreto; no queda en la configuración del Lambda. Usa el pooler de Supabase en
  modo sesión (puerto 5432): `pg_dump` no anda en el modo transacción (6543) que usa la API.
- Alertas por email (SNS): si el Lambda falla, y si pasan 26 horas sin un backup exitoso (cubre
  también que el disparo diario deje de andar). Qué hacer con cada una: [`docs/alertas.md`](../docs/alertas.md).

Stack aparte de la API: `crm-inmobiliario-backup` (`template.yaml`).

## Publicar

```bash
cd backup
sam build
sam deploy --guided --profile yaguaretech   # la primera vez: stack crm-inmobiliario-backup, región sa-east-1,
                                            # AlertEmail (y opcional AlertEmail2) = adónde van las alertas;
                                            # "resolve image repos": sí
```

`sam deploy --guided` guarda las respuestas en `backup/samconfig.toml` (fuera del repo: tiene los
emails). Las siguientes veces alcanza con `sam build && sam deploy --profile yaguaretech`.

Después del primer deploy, **confirmar la suscripción** desde el email que manda AWS SNS a cada
dirección: la que no se confirma no recibe alertas.

## Probar en AWS

1. Correrlo a mano y ver el archivo con la fecha de hoy:
   ```bash
   FN=$(aws cloudformation describe-stacks --stack-name crm-inmobiliario-backup --profile yaguaretech \
     --region sa-east-1 --query "Stacks[0].Outputs[?OutputKey=='BackupFunctionName'].OutputValue" --output text | cat)
   aws lambda invoke --function-name "$FN" --profile yaguaretech --region sa-east-1 /dev/stdout | cat
   ```
2. Forzar una falla (un secreto que no existe), ver que llega la alerta y volver a dejarlo como estaba.
   `sam deploy` no deshace un cambio hecho a mano (la plantilla no cambió), por eso se guarda la
   configuración antes y se vuelve a poner después:
   ```bash
   aws lambda get-function-configuration --function-name "$FN" --profile yaguaretech --region sa-east-1 \
     --query Environment --output json > env-backup.json
   aws lambda update-function-configuration --function-name "$FN" --profile yaguaretech --region sa-east-1 \
     --environment '{"Variables": {"DATABASE_SECRET_ID": "no-existe", "BACKUP_BUCKET": "x"}}' | cat
   aws lambda wait function-updated --function-name "$FN" --profile yaguaretech --region sa-east-1
   aws lambda invoke --function-name "$FN" --profile yaguaretech --region sa-east-1 /dev/stdout | cat   # falla
   aws lambda update-function-configuration --function-name "$FN" --profile yaguaretech --region sa-east-1 \
     --environment file://env-backup.json | cat && rm env-backup.json
   ```

## Restaurar

En un proyecto vacío con el esquema ya aplicado (un proyecto nuevo de Supabase: `supabase link` y
`supabase db push`; o el stack local):

```bash
aws s3 cp s3://<bucket>/<AAAA/MM/DD/crm-data-...sql.gz> . --profile yaguaretech
backup/restore.sh '<URL de la base destino>' crm-data-...sql.gz
```

El destino tiene que ser un Supabase de verdad, con su esquema `auth` completo: el stub de los tests
(`supabase/tests/supabase_stub.sql`) no tiene todas las columnas de `auth.users` y la restauración falla.
Para probar en local alcanza con la base y Auth del stack local: `supabase start -x
studio,imgproxy,mailpit,realtime,storage-api,edge-runtime,logflare,vector,supavisor,postgres-meta,postgrest`,
`supabase db reset --local` si la base local ya tiene datos, y como destino
`postgresql://postgres:postgres@127.0.0.1:54322/postgres`. Al terminar, `supabase stop --no-backup` borra la
copia.

`restore.sh` carga todo en una transacción con los triggers apagados (`session_replication_role =
replica`, como indica Supabase): si no, reescribirían fechas y autores, y rechazarían leads de asesores
dados de baja. Se niega a restaurar sobre una base que ya tiene clientes o usuarios. Al final muestra
cuántos usuarios, organizaciones, clientes, leads, interacciones y unidades quedaron. `psql` tiene que
ser 17.6 o más nuevo (entiende las líneas `\restrict` del dump).

Después de restaurar en un proyecto nuevo: volver a cargar las fotos del catálogo
(`supabase/import-catalog.sh`), prender los módulos de cada inmobiliaria y sumar sus hosts a Auth y CORS
(`supabase/README.md` → Alta de una inmobiliaria).

## Tests

```bash
cd backup
uv sync
PG_BIN=/usr/lib/postgresql/17/bin uv run pytest -q   # o TEST_DATABASE_URL=postgresql://… (CI)
```

Hacen un dump real de una base migrada con datos y lo restauran en otra vacía con las migraciones:
mismos conteos en cada tabla, y los valores que los triggers reescribirían (fechas, autor, un lead de
un asesor dado de baja) quedan iguales.
