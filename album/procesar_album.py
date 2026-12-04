#!/usr/bin/env python3
"""
Album Hadasa Sofia - pipeline de clasificacion, mejora y renombrado.

Flujo en 3 pasos (cada paso es revisable antes de seguir):

  1) inventario  -> lee album/entrada/, genera hojas de contacto numeradas
                    y un manifest.csv para completar (etapa, descripcion,
                    rotacion, enderezado, recorte).
  2) video       -> extrae de cada video los N cuadros mas nitidos y
                    separados en el tiempo; los agrega al manifest.
  3) procesar    -> aplica el manifest: endereza, recorta, mejora suave,
                    renombra por orden cronologico/tematico, arma carpetas
                    por etapa, el .zip final y RESUMEN.md.

Uso:
  python3 album/procesar_album.py inventario
  python3 album/procesar_album.py video --cuadros 3
  python3 album/procesar_album.py procesar
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import re
import subprocess
import unicodedata
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageStat

try:  # fotos de iPhone
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # pragma: no cover
    pass

BASE = Path(__file__).resolve().parent
ENTRADA = BASE / "entrada"
TRABAJO = BASE / "trabajo"
SALIDA = BASE / "salida"
MANIFEST = TRABAJO / "manifest.csv"

IMG_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".bmp", ".tif", ".tiff"}
VID_EXT = {".mp4", ".mov", ".m4v", ".avi", ".3gp", ".mkv", ".webm"}

# Orden del album: el prefijo numerico del archivo sigue este orden de etapas,
# y dentro de cada etapa el campo "orden" (o la fecha EXIF si esta vacio).
ETAPAS = [
    ("Bebe", "01_Infancia_Temprana"),
    ("Escolar", "02_Etapa_Escolar"),
    ("Retrato", "03_Retratos_y_Optica"),
    ("Patin", "04_Pasiones_Patin"),
    ("Flauta", "05_Pasiones_Flauta"),
    ("Cumple", "06_Cumpleanos_y_Festejos"),
    ("Cotidiano", "07_Momentos_Cotidianos"),
]
ETAPA_CARPETA = dict(ETAPAS)
ETAPA_RANGO = {k: i for i, (k, _) in enumerate(ETAPAS)}

CAMPOS = [
    "id", "archivo", "tipo", "fecha_exif", "ancho", "alto",
    "incluir",          # si / no (duplicados, borrosas)
    "etapa",            # una de ETAPAS
    "orden",            # numero para ordenar dentro de la etapa (opcional)
    "descripcion",      # ej: 1er_Grado_Panda, 3ro_B_2022
    "rotar",            # giro PARA CORREGIR: 0 / 90 / 180 / 270, sentido horario
                        # (foto acostada con la cabeza a la izquierda -> 90)
    "enderezar",        # giro fino PARA CORREGIR, + = horario. Horizonte que baja
                        # hacia la derecha -> negativo (ej: -2.5)
    "recorte",          # vacio=auto bordes | x0,y0,x1,y1 en % (0-100) | no
    "mejora",           # suave (default) / ninguna / fuerte
    "notas",
]


# ---------------------------------------------------------------- utilidades
def slug(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    t = re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_")
    return t or "Foto"


def fecha_exif(img: Image.Image) -> str:
    try:
        exif = img.getexif()
        sub = exif.get_ifd(0x8769)
        raw = sub.get(36867) or exif.get(306)
        if raw:
            return dt.datetime.strptime(str(raw)[:19], "%Y:%m:%d %H:%M:%S").strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    return ""


def abrir(path: Path) -> Image.Image:
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)  # corrige la orientacion que guardo el celular
    return img.convert("RGB")


def leer_manifest() -> list[dict]:
    with MANIFEST.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def escribir_manifest(filas: list[dict]) -> None:
    TRABAJO.mkdir(parents=True, exist_ok=True)
    with MANIFEST.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS)
        w.writeheader()
        for r in filas:
            w.writerow({k: r.get(k, "") for k in CAMPOS})


def hoja_contacto(items: list[tuple[str, Image.Image]], destino: Path, cols=5, celda=360) -> None:
    filas = (len(items) + cols - 1) // cols
    hoja = Image.new("RGB", (cols * celda, filas * (celda + 34)), "white")
    d = ImageDraw.Draw(hoja)
    for i, (etq, im) in enumerate(items):
        t = im.copy()
        t.thumbnail((celda - 12, celda - 12))
        x, y = (i % cols) * celda, (i // cols) * (celda + 34)
        hoja.paste(t, (x + (celda - t.width) // 2, y + 6))
        d.text((x + 8, y + celda + 6), etq, fill="black")
    hoja.save(destino, quality=85)


# ------------------------------------------------------------- 1) inventario
def cmd_inventario(_args) -> None:
    archivos = sorted(p for p in ENTRADA.rglob("*") if p.is_file())
    if not archivos:
        raise SystemExit(f"No hay archivos en {ENTRADA}")
    previas = {r["archivo"]: r for r in leer_manifest()} if MANIFEST.exists() else {}
    filas, thumbs = [], []
    for n, p in enumerate(archivos, 1):
        rel = str(p.relative_to(ENTRADA))
        ext = p.suffix.lower()
        if ext in VID_EXT:
            filas.append(previas.get(rel) or {"id": f"V{n:03d}", "archivo": rel, "tipo": "video", "incluir": "no",
                                             "notas": "usar comando video"})
            continue
        if ext not in IMG_EXT:
            continue
        img = Image.open(p)
        fe = fecha_exif(img)
        img = ImageOps.exif_transpose(img).convert("RGB")
        fid = f"F{n:03d}"
        base = {"id": fid, "archivo": rel, "tipo": "foto", "fecha_exif": fe, "ancho": img.width,
                "alto": img.height, "incluir": "si", "rotar": "0", "enderezar": "0", "mejora": "suave"}
        fila = previas.get(rel, base)
        filas.append(fila)
        thumbs.append((f"{fila['id']}  {fe[:10]}", img))
    escribir_manifest(filas)
    TRABAJO.mkdir(exist_ok=True)
    for k in range(0, len(thumbs), 20):
        hoja_contacto(thumbs[k:k + 20], TRABAJO / f"contacto_{k // 20 + 1:02d}.jpg")
    print(f"{len(thumbs)} fotos, {sum(f['tipo'] == 'video' for f in filas)} videos -> {MANIFEST}")


# ----------------------------------------------------------------- 2) video
def nitidez(img: Image.Image) -> float:
    g = np.asarray(img.convert("L"), dtype=np.float32)
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def cmd_video(args) -> None:
    filas = leer_manifest()
    nuevas = []
    for f in filas:
        if f["tipo"] != "video":
            continue
        src = ENTRADA / f["archivo"]
        dur = float(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)]).strip())
        tmp = TRABAJO / "cuadros" / slug(Path(f["archivo"]).stem)
        tmp.mkdir(parents=True, exist_ok=True)
        # ~2 cuadros por segundo; ffmpeg aplica la rotacion del celular automaticamente
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", "fps=2",
                        "-q:v", "2", str(tmp / "c_%05d.jpg")], check=True)
        cands = sorted(tmp.glob("c_*.jpg"))
        puntajes = [(nitidez(Image.open(c)), i, c) for i, c in enumerate(cands)]
        # elegir los mas nitidos con separacion minima de dur/(N+1)
        sep = max(1, int(len(cands) / (args.cuadros + 1)))
        elegidos: list[tuple[float, int, Path]] = []
        for s in sorted(puntajes, reverse=True):
            if all(abs(s[1] - e[1]) >= sep for e in elegidos):
                elegidos.append(s)
            if len(elegidos) == args.cuadros:
                break
        for k, (s, i, c) in enumerate(sorted(elegidos, key=lambda e: e[1]), 1):
            seg = i / 2
            destino = tmp / f"clave_{k}_{int(seg // 60):02d}m{int(seg % 60):02d}s.jpg"
            c.replace(destino)
            im = Image.open(destino)
            nuevas.append({"id": f"{f['id']}_{k}", "archivo": str(destino.relative_to(BASE)), "tipo": "cuadro",
                           "ancho": im.width, "alto": im.height, "incluir": "si", "rotar": "0",
                           "enderezar": "0", "mejora": "suave", "etapa": f.get("etapa", ""),
                           "descripcion": f.get("descripcion", ""), "notas": f"cuadro {seg:.1f}s de {dur:.0f}s"})
        for c in tmp.glob("c_*.jpg"):
            c.unlink()
    existentes = {r["id"] for r in filas}
    escribir_manifest(filas + [n for n in nuevas if n["id"] not in existentes])
    print(f"{len(nuevas)} cuadros clave agregados al manifest")


# -------------------------------------------------------------- 3) procesar
def auto_bordes(img: Image.Image, tol=18, max_frac=0.12) -> Image.Image:
    """Quita marcos uniformes (bordes de escaneo, franjas negras/blancas)."""
    a = np.asarray(img.convert("L"), dtype=np.int16)
    h, w = a.shape

    def corte(linea_fn, n, lim):
        k = 0
        while k < int(n * max_frac):
            l = linea_fn(k)
            if l.std() > tol or abs(l.mean() - ref) > tol * 2:
                break
            k += 1
        return k

    ref = np.median(np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]))
    top = corte(lambda k: a[k], h, h)
    bot = corte(lambda k: a[h - 1 - k], h, h)
    izq = corte(lambda k: a[:, k], w, w)
    der = corte(lambda k: a[:, w - 1 - k], w, w)
    if top + bot + izq + der == 0:
        return img
    m = 2  # margen extra para no dejar un hilo de borde
    return img.crop((izq + m if izq else 0, top + m if top else 0,
                     w - der - m if der else w, h - bot - m if bot else h))


def enderezar_fino(img: Image.Image, grados: float) -> Image.Image:
    """Rota y recorta al mayor rectangulo interior (sin esquinas vacias)."""
    if abs(grados) < 0.05:
        return img
    w, h = img.size
    r = img.rotate(-grados, resample=Image.BICUBIC, expand=True)
    a = np.radians(abs(grados))
    # rectangulo maximo de mismo aspecto inscripto en la imagen rotada
    if w <= 0 or h <= 0:
        return img
    lado_largo, lado_corto = (w, h) if w >= h else (h, w)
    sin_a, cos_a = np.sin(a), np.cos(a)
    if lado_corto <= 2 * sin_a * cos_a * lado_largo or abs(sin_a - cos_a) < 1e-10:
        x = 0.5 * lado_corto
        wr, hr = (x / sin_a, x / cos_a) if w >= h else (x / cos_a, x / sin_a)
    else:
        cos_2a = cos_a * cos_a - sin_a * sin_a
        wr, hr = (w * cos_a - h * sin_a) / cos_2a, (h * cos_a - w * sin_a) / cos_2a
    cx, cy = r.width / 2, r.height / 2
    return r.crop((int(cx - wr / 2), int(cy - hr / 2), int(cx + wr / 2), int(cy + hr / 2)))


def mejorar(img: Image.Image, nivel: str) -> Image.Image:
    """Mejora adaptativa: corrige solo lo que la foto necesita, con topes bajos."""
    if nivel == "ninguna":
        return img
    k = 1.6 if nivel == "fuerte" else 1.0
    st = ImageStat.Stat(img.convert("L"))
    media, desvio = st.mean[0], st.stddev[0]

    # 1) niveles: estira el histograma ignorando el 0.5% extremo (saca velo gris)
    #    Topes: el blanco nunca se lleva desde menos de 235 ni el negro desde
    #    mas de 35 -> ganancia maxima ~8-15%. Misma curva en R,G,B (no vira color).
    lum0 = np.asarray(img.convert("L"))
    lo = min(float(np.percentile(lum0, 0.5)), 35.0)
    hi = max(float(np.percentile(lum0, 99.5)), 235.0)
    lut = [int(np.clip((i - lo) * 255 / (hi - lo), 0, 255)) for i in range(256)]
    img = img.point(lut * 3)
    # 2) brillo por curva gamma (no lineal): levanta/baja medios tonos sin
    #    quemar luces (caras) ni empastar sombras. Solo si hace falta.
    #    Un fondo oscuro con sujeto bien expuesto (acto escolar, velas de
    #    cumple) NO se aclara: se mira tambien el percentil 95/5.
    lum = np.asarray(img.convert("L"))
    p5, p95 = np.percentile(lum, 5), np.percentile(lum, 95)
    subexpuesta = media < 100 and p95 < 190
    sobreexpuesta = media > 160 and p5 > 70
    if subexpuesta or sobreexpuesta:
        objetivo = np.log(118 / 255) / np.log(max(min(media, 254), 1) / 255)
        gamma = float(np.clip(objetivo, 0.80, 1.20)) ** k
        lut = [int(round(255 * (i / 255) ** gamma)) for i in range(256)]
        img = img.point(lut * 3)
    # 3) contraste: solo si es plana
    if desvio < 55:
        img = ImageEnhance.Contrast(img).enhance(1 + 0.05 * k)
    # 4) saturacion: leve, evitando piel naranja
    hsv = np.asarray(img.convert("HSV"))
    sat = hsv[..., 1].mean()
    if sat < 90:
        img = ImageEnhance.Color(img).enhance(1 + 0.06 * k)
    # 5) nitidez: unsharp mask moderado (radio segun resolucion)
    radio = 1.2 if max(img.size) < 1800 else 1.8
    img = img.filter(ImageFilter.UnsharpMask(radius=radio, percent=int(60 * k), threshold=3))
    return img


def cmd_procesar(args) -> None:
    filas = [f for f in leer_manifest() if f["tipo"] in ("foto", "cuadro") and f["incluir"].strip().lower() == "si"]
    faltan = [f["id"] for f in filas if f["etapa"] not in ETAPA_CARPETA]
    if faltan:
        raise SystemExit(f"Etapa vacia o invalida en: {', '.join(faltan)}. Validas: {list(ETAPA_CARPETA)}")

    def clave(f):
        orden = float(f["orden"]) if f["orden"].strip() else 9999
        return (ETAPA_RANGO[f["etapa"]], orden, f["fecha_exif"] or "9999", f["id"])

    filas.sort(key=clave)
    if SALIDA.exists():
        for p in sorted(SALIDA.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
    SALIDA.mkdir(parents=True, exist_ok=True)

    log, usados, previas = [], set(), []
    for n, f in enumerate(filas, 1):
        src = (ENTRADA / f["archivo"]) if f["tipo"] == "foto" else (BASE / f["archivo"])
        img = abrir(src)
        pasos = []
        rot = int(f["rotar"] or 0) % 360
        if rot:
            img = img.rotate(-rot, expand=True)
            pasos.append(f"rotada {rot}°")
        ang = float(f["enderezar"] or 0)
        if ang:
            img = enderezar_fino(img, ang)
            pasos.append(f"enderezada {ang:+.1f}°")
        rec = (f["recorte"] or "").strip().lower()
        if rec == "no":
            pass
        elif rec:
            x0, y0, x1, y1 = (float(v) / 100 for v in rec.split(","))
            img = img.crop((int(x0 * img.width), int(y0 * img.height), int(x1 * img.width), int(y1 * img.height)))
            pasos.append("recorte manual")
        else:
            antes = img.size
            img = auto_bordes(img)
            if img.size != antes:
                pasos.append("bordes recortados")
        nivel = (f["mejora"] or "suave").strip().lower()
        img = mejorar(img, nivel)
        pasos.append(f"mejora {nivel}" if nivel != "ninguna" else "sin mejora")
        if max(img.size) > args.max_lado:
            img.thumbnail((args.max_lado, args.max_lado), Image.LANCZOS)

        desc = slug(f["descripcion"] or Path(f["archivo"]).stem)
        nombre = f"{n:02d}_{f['etapa']}_{desc}"
        if f["tipo"] == "cuadro":
            nombre += "_Video"
        base_n, k = nombre, 2
        while nombre in usados:
            nombre, k = f"{base_n}_{k}", k + 1
        usados.add(nombre)
        carpeta = SALIDA / "Album_Hadasa_Sofia" / ETAPA_CARPETA[f["etapa"]]
        carpeta.mkdir(parents=True, exist_ok=True)
        destino = carpeta / f"{nombre}.jpg"
        img.save(destino, "JPEG", quality=92, optimize=True, progressive=True, subsampling=0)
        previas.append((nombre[:28], img))
        log.append((nombre + ".jpg", ETAPA_CARPETA[f["etapa"]], f["archivo"], ", ".join(pasos)))

    # hoja de contacto final + resumen + zip
    raiz = SALIDA / "Album_Hadasa_Sofia"
    hoja_contacto(previas, raiz / "00_Indice_Visual.jpg", cols=6, celda=300)
    md = ["# Album Hadasa Sofia - Evolucion y Graduaciones", "",
          f"Generado: {dt.date.today():%d/%m/%Y} · {len(log)} imagenes", "", "## Por etapa", ""]
    for _, carp in ETAPAS:
        cant = sum(1 for l in log if l[1] == carp)
        if cant:
            md.append(f"- **{carp.split('_', 1)[1].replace('_', ' ')}**: {cant}")
    md += ["", "## Detalle", "", "| Archivo | Origen | Ajustes |", "|---|---|---|"]
    md += [f"| {a} | {o} | {p} |" for a, _, o, p in log]
    (raiz / "RESUMEN.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    zip_path = SALIDA / "Album_Hadasa_Sofia.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as z:  # jpg ya comprimido
        for p in sorted(raiz.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(SALIDA))
    print(f"{len(log)} imagenes -> {raiz}\nZIP: {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("inventario").set_defaults(fn=cmd_inventario)
    v = sub.add_parser("video")
    v.add_argument("--cuadros", type=int, default=3)
    v.set_defaults(fn=cmd_video)
    p = sub.add_parser("procesar")
    p.add_argument("--max-lado", type=int, default=3200)
    p.set_defaults(fn=cmd_procesar)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
