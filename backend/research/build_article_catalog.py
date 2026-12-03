"""Build the publication catalogue served by the «Artículo y figuras» page.

Reads the final manuscript (.docx), extracts its numbered tables with titles and
notes, copies the original figures, writes previews, TIFF copies and CSV tables,
and records SHA-256 hashes in publication/catalogo_publicacion.json.

Run from the repository root:
python backend/research/build_article_catalog.py --docx articulo.docx \
    --figure 1=fig1.png --figure 2=fig2.png --figure 3=fig3.png
Add --include-manuscript --pdf articulo.pdf only once the article may be distributed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

import docx
from docx.oxml.ns import qn
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "publication"
MANUSCRIPT = "AgroVision_articulo"

FIGURE_TEXT = {
    1: {"interpretation": "La interfaz React envía las solicitudes a la API FastAPI, que aplica autenticación, roles y "
                          "auditoría y delega el entrenamiento, la evaluación y la explicación en el motor de "
                          "investigación. Los datos importados se validan y registran con su procedencia y huella "
                          "SHA-256; los modelos, protocolos y ensayos se conservan como artefactos persistidos.",
        "limitations": "Describe la arquitectura del software, no su desempeño predictivo. No equivale a una "
                       "certificación de seguridad ni a una validación del despliegue en producción."},
    2: {"interpretation": "Random Forest y XGBoost redujeron el RMSE en torno al 60 % frente a la media del "
                          "entrenamiento, pero la persistencia (rendimiento de la campaña anterior del mismo país) "
                          "obtuvo un RMSE menor (0,572 t ha⁻¹). Al excluir países del ajuste y la calibración, el RMSE "
                          "aumentó a 1,882 y 2,002 t ha⁻¹.",
        "limitations": "Los intervalos son de la métrica agregada, no intervalos de predicción. La exclusión geográfica "
                       "reutilizó hiperparámetros seleccionados con todos los países y no constituye una validación "
                       "espacial independiente; los errores no son comparables con estudios a escala de parcela."},
    3: {"interpretation": "Con el radio calibrado en 2005–2008, la cobertura fue de 78,4 % y 79,9 % y descendió hasta "
                          "69,1 % y 74,1 % en 2013. La recalibración con ventana expansiva o móvil de cuatro campañas "
                          "elevó la cobertura hasta 86,8 % y 84,8 %, con intervalos más amplios.",
        "limitations": "La subcobertura es compatible con un cambio de distribución entre calibración y prueba, pero no "
                       "identifica su causa. La recalibración supone que cada cosecha se conoce antes de la campaña "
                       "siguiente; los resultados son retrospectivos."},
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def blocks(document):
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield "p", docx.text.paragraph.Paragraph(child, document).text.strip()
        elif child.tag == qn("w:tbl"):
            yield "t", docx.table.Table(child, document)


def manuscript_parts(path: Path):
    document = docx.Document(str(path))
    items = list(blocks(document))
    title = next(text for kind, text in items if kind == "p" and text.startswith("AgroVisión:"))
    captions = {int(m.group(1)): m.group(2).strip()
                for kind, text in items if kind == "p" and (m := re.match(r"^Figura (\d+)\.\s*(.+)$", text))}
    tables = []
    for index, (kind, value) in enumerate(items):
        if kind != "t":
            continue
        previous = next((t for k, t in reversed(items[:index]) if k == "p" and t), "")
        match = re.match(r"^Tabla (\d+)\.\s*(.+)$", previous)
        if not match:
            continue  # abstract boxes and other non-numbered tables
        rows = [[cell.text.strip() for cell in row.cells] for row in value.rows]
        following = next((t for k, t in items[index + 1:] if k == "p" and t), "")
        tables.append({"id": int(match.group(1)), "title": match.group(2).strip(), "headers": rows[0],
                       "rows": rows[1:], "note": following if following.startswith("Nota.") else ""})
    return title, captions, tables


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--docx", required=True)
    parser.add_argument("--pdf")
    parser.add_argument("--include-manuscript", action="store_true",
                        help="Copy the .docx/.pdf for download; omit while the article is unpublished")
    parser.add_argument("--figure", action="append", required=True, help="N=path/to/figure.png")
    parser.add_argument("--dataset-sha256", default="dbc0964b57d995f25d321145f7f77704db31cc8edd0c44fa10dd0d7b6707fa66")
    args = parser.parse_args()
    title, captions, tables = manuscript_parts(Path(args.docx))
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    files: dict[str, dict] = {}

    def register(path: Path):
        files[path.name] = {"path": path.name, "sha256": sha256(path), "bytes": path.stat().st_size}

    manuscript = {}
    if args.include_manuscript:
        target = OUT / f"{MANUSCRIPT}.docx"
        shutil.copyfile(args.docx, target); register(target); manuscript["docx"] = target.name
    if args.include_manuscript and args.pdf:
        target = OUT / f"{MANUSCRIPT}.pdf"
        shutil.copyfile(args.pdf, target); register(target); manuscript["pdf"] = target.name
    figures = []
    for spec in args.figure:
        number, source = spec.split("=", 1)
        number = int(number)
        image = Image.open(source)
        dpi = image.info.get("dpi")
        dpi = round(dpi[0]) if dpi and dpi[0] >= 299 else None
        png = OUT / f"figura_{number:02d}.png"
        shutil.copyfile(source, png); register(png)
        tiff = OUT / f"figura_{number:02d}.tiff"
        image.convert("RGB").save(tiff, compression="tiff_lzw", dpi=(dpi or 300, dpi or 300)); register(tiff)
        preview = OUT / f"figura_{number:02d}_vista.png"
        view = image.convert("RGB")
        view.thumbnail((1400, 1400), Image.LANCZOS)
        view.save(preview, optimize=True); register(preview)
        caption = captions[number]
        figures.append({"id": number, "title": caption.split(". ")[0], "caption": caption,
                        **FIGURE_TEXT[number], "png": png.name, "tiff": tiff.name, "pdf": None,
                        "preview": preview.name, "dpi": dpi, "width_px": image.width, "height_px": image.height})
    for table in tables:
        path = OUT / f"tabla_{table['id']:02d}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(table["headers"]); writer.writerows(table["rows"])
        register(path)
    catalogue = {
        "title": title, "affiliation": "Universidad Nacional de Trujillo", "language": "es",
        "scientific_status": "Caso retrospectivo con datos nacionales de trigo (82 países, 1990–2013); "
                             "sin validación operativa ni en parcelas peruanas",
        "software_doi": "10.5281/zenodo.24352582", "dataset_sha256": args.dataset_sha256, "model_ids": {},
        "editorial_pending": [], "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "manuscript": manuscript, "figures": sorted(figures, key=lambda f: f["id"]),
        "tables": sorted(tables, key=lambda t: t["id"]), "files": files,
    }
    with (OUT / "catalogo_publicacion.json").open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(catalogue, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"figures": len(figures), "tables": [t["id"] for t in tables], "files": len(files)}))


if __name__ == "__main__":
    main()
