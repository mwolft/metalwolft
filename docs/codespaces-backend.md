# Backend local en Codespaces

Desde la terminal del devcontainer, ejecutar `pipenv run start` en la raíz del repositorio.

Un Codespace existente no necesita reconstruirse. Docker Compose proporciona `LOCAL_DEV_DATABASE_URL` para el modo local; si falta esta referencia y no existe `DATABASE_URL` en `.env`, el arranque se detiene.

El primer arranque solicita el usuario y la contraseña habituales de Flask-Admin si no están configurados. Se guardan únicamente en `.env` local, ignorado por Git y con permisos restringidos; no se muestran en logs. Los siguientes arranques los reutilizan.

`DATABASE_URL` en el `.env` ignorado por Git selecciona la conexión de Flask. Si no está definida, el lanzador utiliza `LOCAL_DEV_DATABASE_URL` de Docker Compose. Esto funciona también en Codespaces existentes sin reconstruir el contenedor: el valor explícito del archivo tiene prioridad sobre cualquier `DATABASE_URL` local heredada del proceso. El arranque nunca sobrescribe `DATABASE_URL` en el archivo; solo guarda las credenciales administrativas cuando faltan.

Para PostgreSQL local, el lanzador comprueba host efectivo, base, usuario y revisión Alembic. Si la base `example` está totalmente vacía, aplica el bootstrap local del esquema actual. Si encuentra tablas parciales, datos o una revisión distinta, se detiene sin borrar ni reparar automáticamente nada.

Una URL Neon queda bloqueada antes de conectar mientras no exista `CODESPACES_VERIFIED_NEON_ENDPOINT_ID` en el entorno del Codespace, fuera de `.env`. Este identificador debe proceder de una comprobación independiente de la correspondencia entre rama y endpoint en Neon; no debe inferirse de la propia URL ni copiarse sin verificar. La comprobación rechaza el endpoint productivo conocido y marcadores de producción, exige TLS, contrasta base y usuario en una transacción de solo lectura y exige que el esquema coincida con el checkout. El modo remoto nunca ejecuta bootstrap, migraciones ni seeds. La discrepancia actual entre las referencias de endpoints debe resolverse antes de configurar esta variable; **no usar el `.env` antiguo ni el `.env.local` de Next.js como prueba de identidad**.

El puerto 3001 debe permanecer privado. En desarrollo, `GET /` redirige con `302` a `/admin/`; en producción conserva la redirección pública. Si el navegador recuerda un `301` anterior, comprobar primero la respuesta HTTP local actual antes de diagnosticar Flask.

Los datos ficticios de catálogo son opcionales y se cargan por separado con `scripts/seed_dev_database.py` tras verificar el destino local. Nunca se importan datos de producción durante el arranque.
