# Backend local en Codespaces

Desde la terminal del devcontainer, ejecutar `pipenv run start` en la raíz del repositorio.

Un Codespace existente no necesita reconstruirse. Docker Compose proporciona `LOCAL_DEV_DATABASE_URL` para el modo local; si falta esta referencia y no existe `DATABASE_URL` en `.env`, el arranque se detiene.

El primer arranque solicita el usuario y la contraseña habituales de Flask-Admin si no están configurados. Se guardan únicamente en `.env` local, ignorado por Git y con permisos restringidos; no se muestran en logs. Los siguientes arranques los reutilizan.

`DATABASE_URL` en el `.env` ignorado por Git selecciona la conexión de Flask. Si no está definida, el lanzador utiliza `LOCAL_DEV_DATABASE_URL` de Docker Compose. Esto funciona también en Codespaces existentes sin reconstruir el contenedor: el valor explícito del archivo tiene prioridad sobre cualquier `DATABASE_URL` local heredada del proceso. El arranque nunca sobrescribe `DATABASE_URL` en el archivo; solo guarda las credenciales administrativas cuando faltan.

Para PostgreSQL local, el lanzador comprueba host efectivo, base, usuario y revisión Alembic. Si la base `example` está totalmente vacía, aplica el bootstrap local del esquema actual. Si encuentra tablas parciales, datos o una revisión distinta, se detiene sin borrar ni reparar automáticamente nada.

El endpoint productivo de Neon previamente identificado puede seleccionarse explícitamente mediante `DATABASE_URL` en el `.env` de la raíz. En Codespaces, Flask conserva `APP_ENV=development` y la conexión productiva se fuerza a transacciones de solo lectura, con tiempos de espera breves. No permite modificar datos desde el administrador; cualquier trabajo que requiera escritura productiva necesita otra autorización y un procedimiento específico. Nunca se ejecutan bootstrap, migraciones ni seeds en Neon durante el arranque.

Las demás URL Neon siguen bloqueadas hasta disponer de `CODESPACES_VERIFIED_NEON_ENDPOINT_ID` en el entorno del Codespace, fuera de `.env`. El identificador debe proceder de una comprobación independiente de la correspondencia entre rama y endpoint en Neon. En todos los casos se exige TLS y se contrastan base, usuario y revisión Alembic antes de iniciar Flask. La discrepancia actual entre las referencias de desarrollo sigue pendiente; **no usar el `.env.local` de Next.js como prueba de identidad**.

El puerto 3001 debe permanecer privado. En desarrollo, `GET /` redirige con `302` a `/admin/`; en producción conserva la redirección pública. Si el navegador recuerda un `301` anterior, comprobar primero la respuesta HTTP local actual antes de diagnosticar Flask.

Los datos ficticios de catálogo son opcionales y se cargan por separado con `scripts/seed_dev_database.py` tras verificar el destino local. Nunca se importan datos de producción durante el arranque.
