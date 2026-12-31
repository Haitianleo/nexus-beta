/*
=== nexus-ooz: descompresor de bloques por entrada/salida estándar ===
Basado en ooz, Copyright (C) 2016 Powzix. Este programa es software libre bajo la
GNU General Public License v3 o posterior. Se distribuye SIN NINGUNA GARANTÍA.

Protocolo (binario, little-endian), repetido hasta fin de entrada:
  entrada: uint32 tamaño comprimido, uint32 tamaño descomprimido, bytes comprimidos
  salida : int32 resultado (tamaño descomprimido o -1), y si no es -1, los bytes
*/
#include <sys/types.h>
#include <sys/stat.h>
#define main ooz_cli_main
#include "kraken.cpp"
#undef main
#include <io.h>
#include <fcntl.h>

static bool read_all(void *buf, size_t n) { return fread(buf, 1, n, stdin) == n; }

int main() {
  _setmode(_fileno(stdin), _O_BINARY);
  _setmode(_fileno(stdout), _O_BINARY);
  const uint32 LIMIT = 64u << 20;   // ningún bloque de configuración pasa de 64 MB
  for (;;) {
    uint32 head[2];
    if (!read_all(head, 8)) return 0;
    if (head[0] > LIMIT || head[1] > LIMIT) return 2;
    byte *src = (byte *)malloc((size_t)head[0] + 16);
    byte *dst = (byte *)malloc((size_t)head[1] + SAFE_SPACE);
    if (!src || !dst || !read_all(src, head[0])) return 3;
    int32 result = Kraken_Decompress(src, head[0], dst, head[1]);
    if (result != (int32)head[1]) result = -1;
    fwrite(&result, 4, 1, stdout);
    if (result >= 0) fwrite(dst, 1, (size_t)result, stdout);
    fflush(stdout);
    free(src);
    free(dst);
  }
}
