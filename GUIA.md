# NEXUS 0.60.0 beta para Windows

[English](GUIDE.md) · **Español** · [Novedades](https://github.com/Haitianleo/nexus-beta/releases/tag/v0.60.0-beta)

## 1. Instalar o actualizar

Si hay una actualización disponible, pulsa **Actualizar ahora**. En la 0.60.0, si estás jugando, también puedes elegir **Al cerrar el juego**. Se conservan tus perfiles y copias de seguridad.

1. Para instalar a mano, descarga [NEXUS-Setup-0.60.0.exe](https://github.com/Haitianleo/nexus-beta/releases/download/v0.60.0-beta/NEXUS-Setup-0.60.0.exe) (47,6 MB) y el [archivo SHA-256](https://github.com/Haitianleo/nexus-beta/releases/download/v0.60.0-beta/NEXUS-Setup-0.60.0.exe.sha256) de la misma publicación.
2. El instalador se distribuye sin firma digital. Windows puede mostrar un aviso de editor desconocido. Para comprobar la descarga, abre PowerShell en la carpeta de descargas y ejecuta `Get-FileHash .\NEXUS-Setup-0.60.0.exe -Algorithm SHA256`. Si el resultado difiere de la huella publicada, detén la instalación.
3. Abre el instalador. Windows pide permiso de administrador para instalar o actualizar el servicio local de sensores.
4. En una instalación nueva, compartir estadísticas de instalación y uso es opcional y viene desactivado. Puedes cambiarlo en **Ajustes → Privacidad**. Si actualizas, se conserva tu elección anterior.

Al abrir la actualización, consulta **Novedades**. Si estás jugando, el aviso espera. Para volver a verlo, pulsa **Novedades** en la barra lateral. En **Comunidad** encontrarás el chat general, las fichas de juegos y las opciones de transparencia.

El chat y la encuesta de novedades son opcionales e independientes de las estadísticas de uso. Los demás participantes pueden ver los mensajes hasta siete días. La encuesta usa un identificador aleatorio independiente. Los votos caducan a los 90 días. **Ahora no** cierra el aviso sin enviar un voto. Evita publicar datos personales o archivos de diagnóstico. [Detalles de privacidad](source/0.60.0/PRIVACY.md).

## 2. Idioma

NEXUS está disponible en español e inglés. La primera vez usa el idioma de Windows si está disponible. Puedes cambiarlo con el selector de idioma.

## 3. Primer uso

1. Entra en **Juegos**. Si falta algún título, pulsa **Añadir juego** y elige su ejecutable.
2. Pulsa **Configurar** junto a **Jugar**. Elige **Más FPS**, **Equilibrado**, **Mayor calidad** o **Automático**. Puedes fijar un objetivo de FPS para cada juego.
3. En **Fluidez y automatización**, pulsa **Medir primero** para registrar una partida de referencia u **Optimizar ahora** si hay una propuesta disponible.
4. Repite una escena o un recorrido similar en cada partida. Pulsa **Ver mediciones** para consultar los resultados.

| Modo | Qué hace NEXUS |
|---|---|
| Solo recomendar | Al salir, NEXUS propone cambios. Tú decides cuáles aplicar. |
| Al cerrar | NEXUS puede probar un ajuste compatible cuando cierres el juego. |
| En tiempo real | NEXUS puede aplicar cambios verificados y reversibles durante la partida. Otros ajustes compatibles pueden esperar al cierre. |

La compatibilidad depende del juego y del equipo. Algunos cambios se aplican al volver a iniciar el juego. Los cambios de sombras y texturas en plena partida aún requieren validación en juegos comerciales.

![Ejemplo en inglés del perfil gráfico, objetivo de FPS y automatización de la beta 0.59.0](images/profile-059.png)

## 4. Guía de ajustes

Mide lo que cuesta cada ajuste en tu PC, uno a uno, y te deja elegir.

1. En la ficha del juego, busca **Guía de ajustes** y pulsa **Empezar la guía**.
2. Juega una partida normal y cierra el juego. Esa es la referencia.
3. NEXUS baja un ajuste un nivel. Juega otra partida y cierra el juego: NEXUS lo mide, devuelve el ajuste a como estaba y pasa al siguiente. Cada resultado sale en la tabla de la guía.
4. Después de los ajustes del propio juego prueba también algunas opciones del controlador de la gráfica y de Windows (por ejemplo, las optimizaciones de Windows para juegos en ventana). No tocan los archivos del juego, así que la guía puede probarlas también en juegos con antitrampas.
5. Al terminar, marca los ajustes que te compensen y pulsa **Aplicar los marcados**. **Restaurar ajustes** lo deshace.

Consejos: juega en zonas parecidas en cada partida y no cambies los gráficos en el menú del juego mientras dure la guía. AUTO AI espera a que termine. **Detener guía** la para cuando quieras; lo que estaba en prueba vuelve a como estaba.

## 5. Deshacer

En la ficha del juego, **Restaurar ajustes** devuelve los ajustes del juego, del controlador de la gráfica y de Windows a como estaban, y detiene AUTO AI en ese juego.

## 6. Juegos con antitrampas

En juegos donde NEXUS sabe que hay un antitrampas (Easy Anti-Cheat, BattlEye, Riot Vanguard, NCGuard y otros), **solo** cambia el controlador de la gráfica y Windows y no toca los archivos del juego.

Al revisar una propuesta para uno de estos juegos, busca en el panel de permisos la opción **Ampliar permisos (opcional, bajo tu responsabilidad)** con dos casillas, las dos sin marcar:

1. **El archivo de ajustes del juego**: el mismo que escribe el menú de gráficos del juego.
2. **Engine.ini**: puede cambiar cosas que el menú no deja, como la niebla. En un juego online eso puede verse como trampa. Si la marcas, NEXUS enseña un aviso y vuelve a preguntar (**Entiendo el riesgo**).

**En esta beta, deja las dos sin marcar en juegos online.** Si las activas, el riesgo para tu cuenta es solo tuyo. **Quitar permisos**, en la ficha del juego, los retira y devuelve a como estaba lo que se cambió con ellos.

Si NEXUS se entera de que un juego usa antitrampas cuando ya le había cambiado algo, no deshace nada sola: te avisa y no cambia nada más en los archivos del juego sin tu permiso.

## 7. Tarjetas gráficas

- **NVIDIA** se ha probado en una RTX 3080.
- **Intel:** temperatura, ventilador y ajustes del controlador, nuevo y sin probar todavía en gráficas Intel reales.
- **AMD:** temperatura, ventilador y consumo; los ajustes del controlador llegan en una próxima versión.

Con cualquier tarjeta NEXUS puede cambiar los ajustes del propio juego y las opciones gráficas de Windows para ese juego, y mide tus FPS igual.

**¿Tienes una gráfica AMD o Intel?** Si falta una lectura, indica el modelo, el juego y el síntoma. Conserva el diagnóstico en privado.

## 8. Qué esperar

Compara los FPS medios, el 1 % de fotogramas más lentos y cuántos fotogramas por minuto superan los 50 ms. Puede subir la media y haber más tirones. Si faltan tiempos de fotograma comparables, el resultado queda pendiente. Entre mediciones, mantén iguales todos los ajustes salvo el que estás probando.

## 9. Desinstalar

Entra en **Configuración de Windows → Aplicaciones → Aplicaciones instaladas → NEXUS → Desinstalar**. Deja marcada la opción **Devolver mis juegos a como estaban** si quieres que NEXUS restaure los ajustes gestionados antes de desinstalarse.

## 10. Si algo falla

| Qué pasa | Qué probar |
|---|---|
| No aparece un juego | Pulsa **Juegos → Añadir juego** y elige el `.exe` del juego. Si sigue sin aparecer, indica el título y el lanzador en [Issues](https://github.com/Haitianleo/nexus-beta/issues). |
| AUTO AI dice que no puede cambiar nada | Ese juego guarda sus ajustes de una forma que NEXUS no puede escribir. Te indica qué cambiar en el menú del juego. |
| No llega la notificación | Mira si Windows tiene «No molestar» activado (la campana junto al reloj) y si ese tipo de aviso está encendido en **Ajustes → Avisos de Windows**. |
| El juego va peor | **Restaurar ajustes** y cuéntamelo en el [formulario de opinión](https://forms.gle/orRMRurHcRCdbiBRA) (sin cuenta) o en Issues. |
| Algo va raro con una gráfica AMD o Intel | Usa **Restaurar ajustes**. Describe el problema sin adjuntar archivos privados. |
