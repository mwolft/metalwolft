# Repository Instructions

Before modifying any code or documentation related to products, sales, orders, payments, manufacturing, delivery notes, invoices, invoice PDFs, accounting, VeriFactu or document email flows, read:

- `docs/architecture/BUSINESS_DOMAIN_ARCHITECTURE.md`
- `docs/architecture/INVOICE_DOMAIN_SPECIFICATION.md` when the task touches invoices, fiscal snapshots, invoice numbering, invoice PDFs, accounting, VeriFactu or invoice email

When reading the business domain document, check both the Architectural Decision Log and the pending decisions section before implementing behavior.

These documents are normative. If the implementation contradicts them, do not treat the current code as automatically correct. Document the contradiction and resolve the architecture decision explicitly before changing business behavior.

## Protocolo permanente de desarrollo

- Inspeccionar solo los archivos relacionados con la tarea. Implementar y ejecutar pruebas focalizadas; validar localmente las migraciones cuando correspondan.
- Hacer commit y push a `develop`. Con autorizacion, publicar selectivamente en `main`, reconciliar `develop` y verificar los commits remotos.
- No acceder a Render, Neon o Vercel sin autorizacion especifica. No esperar ni monitorizar despliegues automaticos.
- No preparar demostraciones en Codespaces ni hacer comprobaciones visuales en produccion; Sergio realizara esa revision.
- No repetir pruebas superadas sin justificacion, realizar auditorias generales, ampliar el alcance ni crear mecanismos temporales de despliegue en cada publicacion.
- Si una migracion requiere infraestructura sin mecanismo automatico seguro, comunicarlo antes de publicar.
- Priorizar simplicidad, autonomia, eficiencia y ahorro de tiempo y tokens.
