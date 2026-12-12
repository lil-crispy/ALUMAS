# n8n en ALUMAS

Esta carpeta contiene la infraestructura versionada de `n8n` dentro del proyecto `ALUMAS`.

## Estado actual

- `n8n` funciona mediante Docker.
- El contenedor esperado es `n8n`.
- El almacenamiento persistente se conserva en el volumen externo `n8n_n8n_data`.
- Los datos internos de `n8n` no pertenecen a Git y no deben versionarse.

## Qué sí se versiona aquí

- `docker-compose.yml`
- documentación
- plantillas de entorno
- scripts auxiliares
- workflows exportados cuando empecemos a versionarlos

## Qué no se debe subir a Git

- `.env` reales
- secretos
- credenciales
- claves privadas
- `database.sqlite` u otras bases internas
- contenido de `.n8n/`

## Workflows

La carpeta `workflows/` queda preparada para guardar exportaciones JSON de workflows en el futuro.

## Campaña diaria de clientes (9AM)

El workflow operativo es `workflows/alumas_clientes_diario_9am_evolution_template.json`.

- Se ejecuta de lunes a viernes a las `9:00 AM` en `America/Bogota`.
- Toma los clientes en vivo desde `status_generator_service` (endpoint `/clientes-telefonos`), que lee la misma MySQL del backend.
- Filtra por `enviar_mensaje_semanal = 1` y usa `mensaje_semanal` si existe (con el marcador `{nombre}`) o el mensaje por defecto.
- Reparte los contactos de forma equitativa entre los días (`indice % 5`).

También están versionados `workflows/alumas_padres_buenas_noches_2130_template.json` y los workflows de estados (8AM) y reportes (7PM).

## Generador interno de estados para WhatsApp

Ahora tambien queda preparada una ruta Linux-only para generar estados de WhatsApp desde la BD sin depender de escritorio:

- `../generar_estados_v3.py` sigue siendo la fuente de logica visual y de render
- `status_generator_service/app.py` expone esa logica en modo headless por HTTP interno
- `status_generator_service/Dockerfile` construye el servicio Python interno
- `workflows/alumas_estados_diario_8am_evolution_template.json` define la automatizacion diaria a las `8:00 AM`

Flujo previsto:

1. `n8n` dispara el workflow a las `8:00 AM` en `America/Bogota`
2. el workflow llama a `http://status_generator:8000/generate`
3. el servicio consulta MySQL, toma `15` productos con imagen y stock mayor a `0`
4. genera los PNG verticales `1080x1920` en `n8n/runtime/statuses/...`
5. devuelve URLs internas para cada imagen generada
6. `n8n` publica cada estado por Evolution con `sendStatus`

Notas operativas:

- el servicio usa la misma `.env` del repo para leer `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS` y `DB_NAME`
- la URL de imagen por defecto sigue siendo `https://ferredistribucionesalumas.com/img/productos/`
- la resolucion de imagen web se ajusta a la misma idea del catalogo: `basename + rawurlencode/quote`
- si `logo_alumas.png` no existe en el repo montado, el render usa un fallback textual `ALUMAS`

Limitacion importante:

- Evolution expone `sendStatus`, pero en versiones recientes existen reportes de inestabilidad con estados, sobre todo de imagen
- por eso esta automatizacion debe validarse con una prueba real controlada antes de confiarla como flujo definitivo de produccion

Estado actual de esta opcion:

- el workflow queda en modo borrador
- la capa de transporte Linux para enviar por WhatsApp aun no esta implementada
- el script ya permite hacer `dry-run` y validar la logica diaria sin depender de Windows
- los workflows operativos que usen numeros privados o tokens reales deben desplegarse con esos valores solo dentro de `n8n`, no en Git

## Fuente operativa de contactos

Los contactos ya no provienen de listas estáticas. `n8n` los obtiene en cada ejecución desde `status_generator_service` (`/clientes-telefonos`), que consulta la MySQL compartida (tabla `clientes` con `enviar_mensaje_semanal = 1`).

- el token operativo de Evolution para los workflows se guarda fuera de Git en `n8n/runtime/evolution_instance_token.txt`
- `contactos.json` se conserva únicamente como fuente de la promoción semanal que se agrega al mensaje

## Acceso actual

Por ahora el acceso es temporalmente por HTTP e IP:

- `http://72.62.166.253:5678`

La variable `N8N_SECURE_COOKIE=false` se mantiene solo para aprendizaje y acceso temporal sin HTTPS.

## Próximo paso recomendado

Antes de pasar a producción, debemos migrar el acceso a HTTPS y revisar la configuración de cookies seguras, dominio y webhook URL.
