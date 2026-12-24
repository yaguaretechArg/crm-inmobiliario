# Alertas: a quién le llegan y qué hacer

Todas las alertas son mails de AWS SNS (remitente `AWS Notifications`), en inglés, con el nombre de la
alarma en el asunto (`ALARM: "crm-inmobiliario-api-ApiDownAlarm-…"`). Las alarmas que vuelven a la normalidad
mandan otro mail con `OK` en el asunto cuando la plantilla lo indica (`OKActions`).

## A quién le llegan

Cada stack tiene su propio tema de SNS y sus direcciones, en los parámetros `AlertEmail` y `AlertEmail2`
(guardados en el `samconfig.toml` de cada carpeta, fuera del repo). Hoy le llegan a David.

| Stack | Alarmas | Direcciones |
|---|---|---|
| `crm-inmobiliario-api` (producción) | API caída, errores de la API, reputación de SES | `AlertEmail`/`AlertEmail2` de `api/samconfig.toml`, entorno `default` |
| `crm-inmobiliario-api-pruebas` | API caída, errores de la API | entorno `pruebas`; sin direcciones no manda mails (las alarmas cambian de estado igual y el ping sigue corriendo) |
| `crm-inmobiliario-backup` | backup fallido, backup faltante | `backup/samconfig.toml` |

Cada dirección nueva recibe un mail de AWS para **confirmar la suscripción**: hasta que se confirma no le
llega nada. Para ver quién está suscripto:

```bash
export AWS_PAGER=""
TOPIC=$(aws cloudformation describe-stacks --stack-name crm-inmobiliario-api --profile yaguaretech --region sa-east-1 \
  --query "Stacks[0].Outputs[?OutputKey=='AlertTopicArn'].OutputValue" --output text | cat)
aws sns list-subscriptions-by-topic --topic-arn "$TOPIC" --profile yaguaretech --region sa-east-1 \
  --query 'Subscriptions[].[Endpoint,SubscriptionArn]' --output text | cat   # PendingConfirmation = sin confirmar
```

Para que lleguen a Slack, se puede sumar como dirección el mail de un canal, si el plan de Slack tiene
esa opción (Integraciones del canal → Enviar mails a este canal).

## Qué hacer con cada una

### API caída (`ApiDownAlarm`)

**Qué significa:** durante 15 minutos la API no respondió bien a `GET /health/db`. Esa ruta pasa por API
Gateway, la Lambda y una consulta a la base, igual que un pedido de un usuario. Cada 5 minutos la llama
la función `HealthCheckFunction` del mismo stack. La alarma también salta si el ping deja de correr
(se considera caída la falta de datos), así que un mail puede querer decir que el que se rompió es el ping.
Cuando vuelve a responder llega un mail `OK`.

**Recién creada, salta sola:** cuando un deploy crea la alarma (el primero con el monitoreo, o un stack
nuevo), no tiene datos de los 15 minutos anteriores. Como la falta de datos cuenta como caída, pasa enseguida
a ALARM, y vuelve a OK con la primera corrida del ping, a los 5 minutos como mucho. En pruebas, el 24/12, pasó
a ALARM a los segundos de crearse y volvió a OK dos minutos después, con una corrida del ping a mano. En ese primer deploy no llega ningún mail,
porque la suscripción se crea en el mismo deploy y está sin confirmar. Si llega un `ALARM` justo después de un
deploy seguido de un `OK`, es esto. Para no esperar, se puede correr el ping a mano:
`aws lambda invoke --function-name <HealthCheckFunctionName> --profile yaguaretech --region sa-east-1 /dev/stdout | cat`.

**Qué hacer:**
1. Abrir `<ApiUrl>/health/db` en el navegador. `{"status": "ok"}` significa que ya volvió. Un 503 con
   `unavailable` significa que la API anda y la base no responde. Si no carga, el problema es la Lambda o
   API Gateway.
2. Base: mirar el proyecto en el panel de Supabase. Si está **pausado** (plan Free sin actividad), hay que
   restaurarlo desde el panel. El ping existe para que eso no pase, así que en ese caso revisar también el
   punto 4.
3. Lambda: logs de la función de la API en CloudWatch (`/aws/lambda/crm-inmobiliario-api-ApiFunction-…`).
   Un `Invalid configuration: …` al arrancar indica una variable mal cargada (`api/README.md` → Subir a AWS).
4. Ping: logs de `/aws/lambda/<HealthCheckFunctionName>` (salida del stack). Cada corrida escribe
   `health check <url>: ok in N ms` o `… FAILED: <motivo>`. Si no hay corridas recientes, la regla de
   EventBridge del stack está apagada.

### Errores de la API (`ApiErrorsAlarm`)

**Qué significa:** en los últimos 5 minutos API Gateway respondió al menos un 5xx. Puede ser un error
inesperado de la app (500), la base o Claude que no respondieron (503), o la Lambda que se cayó o pasó
su tiempo (502/504). Un usuario vio un error. No manda un mail `OK`: se vuelve a avisar solo si deja de
haber errores y después vuelven.

**Qué hacer:**
1. Logs de la función de la API en CloudWatch, en el horario de la alarma. Un 500 deja su traza
   (`unhandled error on <método> <ruta>` o `unmapped database error on …`). Un 503 de la base deja
   `database unavailable on …`, `no database connection available on …` o `statement, lock or transaction
   timeout …`; uno del asistente, `the assistant call failed: …`.
2. Si coincide con `ApiDownAlarm`, seguir ese caso: es la misma caída.
3. Si es un 500 que se repite, es un bug: abrir una tarea en ClickUp con la traza.

### Reputación de SES (`SesBounceRateAlarm`, `SesComplaintRateAlarm`)

Solo en producción (`SesReputationAlarms=true`). Las tasas son de toda la cuenta de AWS: incluyen los
mails de cualquier aplicación que use el mismo SES en `sa-east-1`.

**Qué significa:** la tasa de rebotes llegó al 2 % o la de quejas al 0,05 %. AWS pone la cuenta en
revisión cerca del 5 % y del 0,1 %, y puede frenar los envíos: dejarían de salir las invitaciones, los
enlaces de ingreso y los de «Olvidé mi contraseña».

**Qué hacer:**
1. Ver en la consola de SES (sa-east-1) → Reputation metrics qué tasa subió, y en la lista de supresión
   qué direcciones rebotaron.
2. Rebotes: casi siempre son invitaciones a emails mal escritos. Corregir el email del usuario. La lista
   de supresión ya frena el reenvío a esa dirección.
3. Quejas: alguien marcó un mail como spam. Revisar qué se le mandó y a quién.

### Backup fallido o faltante (`BackupFailedAlarm`, `BackupMissingAlarm`)

Ver `backup/README.md`. **Fallido:** la corrida diaria terminó con error (los logs de la función de backup
en CloudWatch dicen por qué: el secreto, la conexión o `pg_dump`). **Faltante:** pasaron 26 horas sin un
backup exitoso, sea porque falló o porque el disparo diario dejó de correr. Correrlo a mano
(`backup/README.md` → Probar en AWS) y ver que llegue el mail `OK`.

## Probar las alarmas

Las pruebas de punta a punta van en pruebas, que manda mails solo si su entorno tiene `AlertEmail`.

- **Que el mail llegue** (cualquier alarma): `aws cloudwatch set-alarm-state --alarm-name <alarma>
  --state-value ALARM --state-reason prueba --profile yaguaretech --region sa-east-1 | cat`. No rompe nada:
  en la siguiente evaluación la alarma vuelve a su estado real.
- **API caída, de punta a punta:** en pruebas, cambiar a mano `HEALTH_URL` de la función del ping por una
  ruta que no existe (`…/health/nada`, que da 404), esperar 15 minutos a que llegue la alerta y volver a
  dejarla como estaba. Mismo procedimiento que `backup/README.md` → Probar en AWS: guardar la configuración
  antes y volver a ponerla después. Al volver llega el mail `OK`.
- **Errores de la API, de punta a punta:** en pruebas, cambiar a mano la `DATABASE_URL` de la función de
  la API por una base que no existe (`postgresql://x@127.0.0.1:9/x`), guardando antes su configuración como
  en el caso anterior. El ping recibe 503 y salta la alarma de errores enseguida (y la de API caída a los
  15 minutos). Después volver a poner la configuración guardada. Mientras dura, pruebas no anda: avisar a
  Dani antes.
- **Backup:** `backup/README.md` → Probar en AWS.
