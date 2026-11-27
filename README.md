# YouTube Subscription Tagger

Herramienta simple para gestionar y organizar las suscripciones de tu canal de YouTube mediante tags personalizados y colores.

## Descripción

Esta aplicación web se conecta a tu cuenta de YouTube usando la API de Datos de YouTube v3, recupera la lista de canales a los que estás suscrito y te permite asignarles etiquetas (tags) personalizadas. Los datos se guardan localmente en una base de datos SQLite. Puedes filtrar tus suscripciones por los tags asignados y asignar colores a cada tag para una mejor organización visual.

## Características

* Conexión segura a tu cuenta de YouTube mediante OAuth 2.0.
* Recupera y muestra todas tus suscripciones de YouTube.
* Permite asignar múltiples tags personalizados a cada canal (separados por comas).
* Almacenamiento persistente de canales y tags en una base de datos SQLite (`subscriptions.db`).
* Interfaz web para visualizar y filtrar canales por tags.
* Asignación de colores personalizados a cada tag único mediante una paleta de colores.
* Los títulos de los canales son clickables y abren el canal en una nueva pestaña.
* La barra lateral de filtros y tags permanece fija (sticky) al hacer scroll.
* Botón para refrescar la lista de suscripciones desde la API de YouTube.

## Tech Stack

* **Backend:** Python 3, Flask
* **Base de Datos:** SQLite 3
* **API:** YouTube Data API v3 (via `google-api-python-client`)
* **Autenticación:** OAuth 2.0 (via `google-auth-oauthlib`)
* **Frontend:** HTML, CSS, JavaScript (vanilla)

## Instalación y Configuración

Sigue estos pasos para configurar y ejecutar la aplicación localmente:

1.  **Prerrequisitos:**
    * Python 3 (incluyendo `pip` y `venv`). En sistemas Debian/Ubuntu, asegúrate de tener instalados `python3`, `python3-pip`, y `python3-venv`.
    * Git (opcional, si clonas desde un repositorio).

2.  **Obtener el Código:**
    * Si subiste el proyecto a GitHub, clónalo:
        ```bash
        git clone [https://github.com/TU_USUARIO/youtube-subscription-tagger.git](https://github.com/TU_USUARIO/youtube-subscription-tagger.git)
        cd youtube-subscription-tagger
        ```
    * O asegúrate de tener todos los archivos (`app.py`, `database.py`, etc.) en una carpeta local.

3.  **Crear Entorno Virtual:**
    Desde la carpeta raíz del proyecto:
    ```bash
    python3 -m venv venv
    ```

4.  **Activar Entorno Virtual:**
    ```bash
    source venv/bin/activate
    ```
    *(En Windows usa: `.\venv\Scripts\activate`)*

5.  **Instalar Dependencias:**
    ```bash
    pip install -r requirements.txt
    ```
    *(Asegúrate de tener un archivo `requirements.txt` con el contenido necesario - ver código anterior)*.

6.  **Credenciales de API (¡MUY IMPORTANTE!)**
    * Ve a la [Google Cloud Console](https://console.cloud.google.com/).
    * Crea un proyecto nuevo o selecciona uno existente.
    * Habilita la **"YouTube Data API v3"**.
    * Ve a "APIs y servicios" > "Credenciales".
    * Crea credenciales de tipo **"ID de cliente de OAuth"**.
    * Selecciona el tipo de aplicación **"Aplicación de escritorio"** (o "Aplicación web" si prefieres configurar URIs de redirección como `http://127.0.0.1:5000/oauth2callback`). Para este proyecto, "Aplicación de escritorio" funciona bien con el flujo `InstalledAppFlow` usado.
    * Configura la **"Pantalla de consentimiento de OAuth"**:
        * Tipo de usuario: "Externo".
        * Añade los Scopes requeridos: Busca "YouTube Data API v3" y selecciona `.../auth/youtube` (administrar tu cuenta de YouTube). Hace falta para poder desuscribirte desde la app; si preferís solo lectura, `.../auth/youtube.readonly` alcanza para todo lo demás.
        * **Añade tu dirección de correo de Google como "Usuario de prueba"** si dejas la app en modo "Pruebas".
    * Descarga el archivo JSON con tus credenciales.
    * **Renombra el archivo descargado a `client_secrets.json` y colócalo en la carpeta raíz del proyecto (`youtube-tagger/`).**
    * **¡NUNCA compartas este archivo ni lo subas a repositorios públicos!** Añádelo a tu `.gitignore`.

## Ejecutar la Aplicación

1.  Asegúrate de estar en la carpeta raíz del proyecto y de tener el entorno virtual activado (`source venv/bin/activate`).
2.  Ejecuta el servidor Flask:
    ```bash
    flask run
    ```
3.  Abre tu navegador web y ve a la dirección indicada (normalmente `http://127.0.0.1:5000`).
4.  **Primera Vez:** Se te redirigirá (o se te pedirá en la consola copiar una URL) para autorizar la aplicación con tu cuenta de Google. Sigue los pasos y concede los permisos. Se creará un archivo `token.pickle` para futuras sesiones.
5.  ¡Listo! La aplicación cargará tus suscripciones.

## Uso

* **Ver Canales:** La página principal muestra tus suscripciones.
* **Añadir/Editar Tags:** En cada canal, escribe tags separados por comas en el campo de texto y presiona "Save Tags".
* **Filtrar:** Haz clic en los botones de tag en la barra lateral izquierda para mostrar solo los canales con ese tag. Haz clic en "Show All" para ver todos.
* **Cambiar Color de Tag:** En la lista "All Unique Tags" de la barra lateral, haz clic sobre un tag para mostrar una paleta. Selecciona un color para asignarlo a ese tag en toda la aplicación.
* **Visitar Canal:** Haz clic en el título de un canal para abrir su página de YouTube en una nueva pestaña.
* **Actualizar:** El botón "Actualizar desde YouTube" vuelve a cargar la lista de suscripciones. Los canales de los que te desuscribiste se archivan con sus tags y estrellas.
* **Más detalles:** la app tiene una página de ayuda completa (botón **?**).

## Tests

```bash
python -m unittest discover tests
```

Los tests usan una base de datos temporal y simulan la API de YouTube: no tocan tus datos ni gastan cuota.

## Notas Adicionales

* El servidor `flask run` es para desarrollo. Para un despliegue en producción, considera usar un servidor WSGI como Gunicorn o uWSGI.
* Los datos (tags, colores) se guardan localmente en `subscriptions.db`. Haz una copia de seguridad si lo consideras necesario.

## Migración desde una instalación existente

Si ya tienes una instancia funcionando y quieres pasar todo a una instalación nueva ("virgen"), sigue este proceso para conservar datos y evitar volver a autorizar desde cero.

### Archivos que debes copiar del sistema viejo al nuevo

1. **`subscriptions.db`** (obligatorio para conservar información)
   * Contiene los canales, tags y colores guardados.
2. **`token.pickle`** (recomendado)
   * Conserva la sesión OAuth para no tener que autorizar de nuevo al iniciar la app.
3. **`client_secrets.json`** (solo si usas las mismas credenciales OAuth)
   * Mantiene la misma configuración de Google Cloud en el sistema nuevo.

> Consejo: copia estos archivos de forma segura y nunca los subas a repos públicos.

### Respaldos automáticos

Cada vez que arranca, la app copia `subscriptions.db` a la carpeta `respaldos/` y conserva las 3 copias más recientes (si la base no cambió, no hace otra copia). Para volver a una copia: detené la app y reemplazá `subscriptions.db` por el respaldo elegido.

### Proceso recomendado de migración

1. Instala el proyecto nuevo siguiendo la sección **Instalación y Configuración**.
2. En el sistema viejo, detén la aplicación para evitar escrituras mientras haces la copia.
3. Haz backup de los archivos clave:
   ```bash
   cp subscriptions.db subscriptions.db.bak
   cp token.pickle token.pickle.bak
   cp client_secrets.json client_secrets.json.bak
   ```
4. Copia `subscriptions.db`, `token.pickle` y `client_secrets.json` a la carpeta raíz del sistema nuevo.
5. Inicia la aplicación nueva:
   ```bash
   flask run
   ```
6. Verifica que:
   * Se muestran tus suscripciones anteriores.
   * Se mantienen tags y colores.
   * No se solicita autorización OAuth nuevamente (si migraste `token.pickle`).

### ¿Qué pasa si no copio alguno?

* Si no copias **`subscriptions.db`**, perderás tags y colores previos en la instalación nueva.
* Si no copias **`token.pickle`**, solo tendrás que volver a autorizar la cuenta de Google.
* Si no copias **`client_secrets.json`**, la app no podrá iniciar el flujo OAuth hasta que agregues uno válido.
