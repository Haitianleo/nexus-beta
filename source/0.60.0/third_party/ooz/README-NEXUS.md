# ooz (descompresor Kraken / Mermaid / Selkie / Leviathan)

Código de https://github.com/powzix/ooz, commit 05038060aa68f9187ae9923b2388ca8db40e58d1
(kraken.cpp, bitknit.cpp, lzna.cpp, stdafx.*, targetver.h). Copyright (C) 2016 Powzix. Licencia: GNU GPL v3
(ver LICENSE).

`nexus_ooz.cpp` es un programa aparte, también bajo GPL v3, que solo descomprime bloques que recibe por la
entrada estándar. NEXUS lo ejecuta como proceso separado para LEER los archivos de configuración que los juegos
de Unreal llevan dentro de sus paquetes. No modifica ningún paquete.

Cambio de NEXUS del 2026-12-31 en `kraken.cpp`. La directiva `#line` evita que el ejecutable incluya la ruta del equipo de compilación en los mensajes de diagnóstico. Se mantienen las comprobaciones y la lógica de descompresión.
