# Lambda image for the daily backup: Python (with boto3) plus the Postgres 17 client (pg_dump).
# The client's major version must be the server's or newer (Supabase: 17).
FROM public.ecr.aws/lambda/python:3.13

RUN dnf install -y postgresql17 && dnf clean all && pg_dump --version

COPY handler.py ${LAMBDA_TASK_ROOT}/
CMD ["handler.handler"]
