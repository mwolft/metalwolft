# Backend local en Codespaces

Desde la terminal del devcontainer, ejecutar `pipenv run start` en la raíz del repositorio.

En un Codespace creado antes de esta corrección, la primera ejecución requiere actualizar el contenedor para recibir `LOCAL_DEV_DATABASE_URL` desde Docker Compose. Si se ha verificado previamente que la conexión de Compose apunta a la base local `example` en `db:5432`, también puede pasarse esa referencia de forma temporal en la primera ejecución; el lanzador la guarda en `.env` local para los siguientes arranques. Sin referencia local explícita, Codespaces se detiene antes de abrir Flask.

El primer arranque solicita el usuario y la contraseña habituales de Flask-Admin si no están configurados. Se guardan únicamente en `.env` local, ignorado por Git y con permisos restringidos; no se muestran en logs. Los siguientes arranques los reutilizan.

El lanzador utiliza la conexión local explícita de Docker Compose, aunque un `.env` antiguo todavía indique `localhost`. Antes de iniciar Flask, comprueba el host efectivo, la base, el usuario y la revisión Alembic. Si la base `example` está totalmente vacía, aplica el bootstrap local del esquema actual. Si encuentra tablas parciales, datos o una revisión distinta, se detiene sin borrar ni reparar automáticamente nada. Tras una inicialización válida, el arranque habitual no ejecuta migraciones ni seeds.

El puerto 3001 debe permanecer privado. En desarrollo, `GET /` redirige con `302` a `/admin/`; en producción conserva la redirección pública. Si el navegador recuerda un `301` anterior, comprobar primero la respuesta HTTP local actual antes de diagnosticar Flask.

Los datos ficticios de catálogo son opcionales y se cargan por separado con `scripts/seed_dev_database.py` tras verificar el destino local. Nunca se importan datos de producción durante el arranque.
