"""Creates the invented test PDFs: uv run --with reportlab --with pillow --with pypdf python bench/make_pdfs.py"""
import io, subprocess, pathlib
from PIL import Image, ImageFilter
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

OUT = pathlib.Path(__file__).parent / "pdf"
LINES = ["Spett.le Falegnameria Zanotti S.r.l.", "P.IVA 04872150968", "",
         "Oggetto: contratto di fornitura", "Il sottoscritto Marco Zanotti, codice fiscale ZNTMRC71R08L219Z,",
         "residente in via dei Glicini 14, 20146 Milano, telefono 347 555 0182,",
         "email marco.zanotti@esempio-legno.test, chiede il rimborso di 84,50 euro",
         "sul conto IBAN IT35K0538702400000047120936.", "", "Il pagamento avviene entro trenta giorni dalla firma."]

def draw(c, lines, x=60, y=770, size=12):
    c.setFont("Helvetica", size)
    for l in lines:
        c.drawString(x, y, l); y -= size * 1.6

def pdf(fn):
    b = io.BytesIO(); c = canvas.Canvas(b, pagesize=A4, invariant=1); fn(c); c.save(); return b.getvalue()

def raster(data, dpi=200):
    return Image.open(io.BytesIO(subprocess.run(["pdftoppm", "-r", str(dpi), "-png", "-f", "1", "-l", "1", "-"], input=data, capture_output=True, check=True).stdout)).convert("L")

def image_page(im, header=()):
    b = io.BytesIO(); im.save(b, "JPEG", quality=70); b.seek(0)
    return pdf(lambda c: (c.drawImage(ImageReader(b), 0, 0, *A4), draw(c, header, y=820, size=8)))

text = pdf(lambda c: draw(c, LINES)); im = raster(text)
def table(c):
    draw(c, ["Elenco clienti"])
    for i, row in enumerate([("Nome", "Telefono", "Email"), ("Elena Bertolazzi", "347 555 0182", "elena.b@postaprova.test"), ("Tommaso Quaglierini", "351 555 0147", "t.quaglierini@postaprova.test")]):
        for x, v in zip((60, 220, 340), row): c.drawString(x, 700 - 20 * i, v)
def columns(c):
    draw(c, ["Verbale della riunione", "Presente Elena Bertolazzi", "che abita a Milano"], size=10); draw(c, ["Seconda colonna", "Presente Tommaso Quaglierini", "che abita a Lucca"], x=320, size=10)
def form(c):
    draw(c, ["Modulo di iscrizione", "Nome e cognome:"]); c.acroForm.textfield(name="nome", x=200, y=735, width=250, height=22, value="Elena Bertolazzi")
def locked():
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(text))); w.encrypt("chiave"); b = io.BytesIO(); w.write(b); return b.getvalue()
rot = im.rotate(180, expand=True)
files = {"text": text, "scan": image_page(im.rotate(0.6, fillcolor=255).filter(ImageFilter.GaussianBlur(0.6))), "scan_upside_down": image_page(rot),
         "mixed": image_page(im, ["Protocollo 2026/118 - copia conforme"]), "table": pdf(table), "columns": pdf(columns), "form": pdf(form),
         "locked": locked(), "broken": text[:600], "long": pdf(lambda c: [(draw(c, [f"Pagina {n}"] + LINES), c.showPage()) for n in range(1, 13)])}
for n, d in files.items(): (OUT / f"{n}.pdf").write_bytes(d)
im.crop((0, 0, im.width, im.height // 2)).save(OUT / "photo.png")
