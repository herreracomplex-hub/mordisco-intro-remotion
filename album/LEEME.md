# Album Hadasa Sofia - pipeline

Script: `procesar_album.py` (Python 3 + Pillow + numpy; `pillow-heif` para fotos de iPhone; ffmpeg para el video).

1. Copiar originales (fotos + video) en `album/entrada/`.
2. `python3 album/procesar_album.py inventario` -> hojas de contacto numeradas y `trabajo/manifest.csv`.
3. Completar el manifest: `etapa` (Bebe, Escolar, Retrato, Patin, Flauta, Cumple, Cotidiano),
   `orden`, `descripcion`, `rotar`, `enderezar`, `recorte`, `incluir`.
4. `python3 album/procesar_album.py video --cuadros 3` -> cuadros clave mas nitidos del video.
5. `python3 album/procesar_album.py procesar` -> `salida/Album_Hadasa_Sofia/` por etapa,
   `00_Indice_Visual.jpg`, `RESUMEN.md` y `salida/Album_Hadasa_Sofia.zip`.

Nombres: `NN_Etapa_Descripcion.jpg` (ej. `04_Escolar_3ro_B_2022_Hadasa.jpg`), numeracion
continua en orden cronologico/tematico. Los originales nunca se modifican.
