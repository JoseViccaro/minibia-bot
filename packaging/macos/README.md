# VitaShield como app de Mac

Sin Terminal: doble clic en **Instalar Minibia Assist.command**
(si macOS lo bloquea, clic derecho > Abrir). El instalador:

1. Respalda `.env` y perfiles en
   `~/Library/Application Support/Minibia Assist/backups/`.
2. Actualiza `~/Documents/minibia-bot` a la rama de la app
   (si hay cambios sin guardar, no toca nada y avisa) y
   sincroniza el código a
   `~/Library/Application Support/Minibia Assist/runtime/`
   con su propio entorno Python. La app corre desde ahí, no
   desde Documentos: macOS no deja que una app abierta desde
   Finder lea `~/Documents` sin permiso expreso, y por eso no
   hace falta conceder Acceso total al disco. Tu `.env`,
   perfiles y rutas se copian la primera vez y luego manda la
   copia del runtime; el repo de Documentos no se borra.
3. Crea en `~/Applications`:
   - **Minibia Assist.app** — es VitaShield; la app conserva su
     nombre original para no perder los permisos de macOS ya
     concedidos. Abre el panel ya dentro (sin copiar
     token), en segundo plano, con watchdog que lo reinicia si
     cae. Abrirla otra vez solo reabre el panel.
   - **Parar Minibia Assist.app** — lo apaga del todo.
4. Pregunta si arrancar al iniciar sesión (LaunchAgent).
   Por defecto **no**.

También se puede apagar desde el panel con el botón
«⏻ Apagar VitaShield».

## Desinstalar

Doble clic en **Desinstalar Minibia Assist.command**: para la
app si está corriendo, quita el arranque al iniciar sesión y
elimina las dos apps de `~/Applications`. Pregunta por los
datos de `~/Library/Application Support/Minibia Assist/`:
por defecto conserva configuración, perfiles, rutas, respaldos
y registros (borra solo el código y el entorno del runtime);
«Borrar todo» elimina la carpeta entera. Nunca toca
`~/Documents/minibia-bot`.

## Primera vez: permisos

La app lleva un pequeño **ejecutable nativo** (compilado en tu
Mac durante la instalación, con el clang de las Command Line
Tools) que al abrirse **solicita a macOS** los permisos de
**Accesibilidad** y **Grabación de pantalla** si aún no están
concedidos. Esto es necesario porque en macOS nuevo no hay botón
«+» en Privacidad y seguridad: solo aparecen las apps que han
pedido el permiso, y un ejecutable script no cuenta como app
para macOS. Tras la solicitud, «Minibia Assist» aparece en
Ajustes del Sistema > Privacidad y seguridad > Accesibilidad y
> Grabación de pantalla: activa su interruptor en ambas listas y
reabre la app. El panel muestra un aviso arriba con qué falta;
sin esos permisos no cura, y lo dice.

Reinstalar no borra esos permisos: el ejecutable nativo se
reutiliza tal cual y la app no se reconstruye si no ha cambiado.

Si tu Mac no tiene clang (Command Line Tools), el instalador lo
dice y crea la app igualmente con el lanzador script, pero
macOS puede no mostrarla en las listas de permisos. Alternativas
que funcionan: instalar las Command Line Tools con
`xcode-select --install` en Terminal y reinstalar, o conceder
Accesibilidad y Grabación de pantalla a **Terminal** (o Python)
en Privacidad y seguridad, como cuando el bot corría desde
Terminal.

## Si algo falla

- El aviso del panel dice por qué no curaría y qué hacer.
- Registro legible y rotado:
  `~/Library/Application Support/Minibia Assist/minibia-assist.log`
  (y `runtime/logs/bot.log`).
- Si el panel se cierra, el watchdog lo reinicia solo; si se
  cierra 5 veces en 10 minutos, deja de reintentarlo y avisa.
- Copias de configuración en la carpeta `backups/` de arriba.

## Límites honestos

Esto no hace la percepción infalible: si el juego cambia de
layout, otra ventana tapa las barras o macOS revoca un permiso,
no curará — pero lo dirá en el aviso en vez de fallar en
silencio, y nunca curará sobre una lectura dudosa.
