"""NEXUS Service: servicio de Windows con privilegios elevados.

Hace solo lo que el agente no puede hacer sin ser administrador (sensores de
CPU y placa, captura de FPS) y lo expone por una tubería local con una lista
cerrada de operaciones. No abre puertos de red ni ejecuta órdenes arbitrarias.
"""

__version__ = "0.5.4"
