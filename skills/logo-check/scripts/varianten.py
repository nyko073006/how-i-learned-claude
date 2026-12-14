#!/usr/bin/env python3
"""varianten.py - Varianten eines Logos oder Namens fuer den logo-check.

Wer ein Logo entworfen hat, sieht darin, was er gemeint hat. Dieses Skript
zeigt es so, wie es im Alltag auftaucht: als blosse Form, gedreht, gespiegelt,
winzig, unscharf, halb verdeckt. Was dann zu sehen oder zu lesen ist, beurteilt
ein Mensch oder ein Modell; das Skript urteilt nicht.

Aufrufe:
  varianten.py bild <datei> [--aus ORDNER]
      Zwei Kontaktboegen: formen.png (Silhouette, Negativraum, Umriss,
      Blinzeltest, gedreht, gespiegelt, 16/32 px) und verdecken.png
      (Tuer von links/rechts, Pfosten, offene Jacke, Kante, Zaun,
      Profilbild, App-Icon). Braucht Pillow.
  varianten.py text "<Name>" [--json]
      Alle Reste und Lesarten eines Namens: von links/rechts verdeckt,
      Mitte verdeckt, einzelne Woerter, zusammengeschrieben (Domain,
      Handle), Initialen, rueckwaerts, enge Laufweite, bekannte Codes.
      Mehrzeilige Schriftzuege mit | trennen: "Manus|Haustechnik".
      Nur Standardbibliothek.

Exit-Codes: 0 fertig, 2 Aufruf- oder Eingabefehler (Klartext auf stderr).
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------- Text ----

MINDESTLAENGE = 2  # kuerzere Reste (ein Buchstabe) tragen keine Lesart
MITTE_MAX = 2  # so viele Zeichen verdeckt ein Pfosten oder eine Person

# Enge Laufweite: Buchstabenpaare, die zusammenruecken und dann wie ein
# anderer Buchstabe aussehen. Das gibt es nur in Kleinbuchstaben, deshalb wird
# der Name dafuer klein gelesen; ein Logo in Versalien braucht diesen Abschnitt
# nicht. Bewusst kurz: jede Zeile hier ist ein bekannter Fall.
LAUFWEITE = (("rn", "m"), ("cl", "d"), ("vv", "w"))

# Bekannte rechtsextreme Codes (Verfassungsschutz, bpb). Geprueft wird nur ein
# ganzes Wort, eine ganze Zahl, die Initialen oder ein ganzer Rest, nie ein
# Teil davon: "1988" ist kein Treffer, "88" schon.
CODES_ZAHLEN = {"14", "18", "28", "88", "1488"}
CODES_KUERZEL = {"SS", "SA", "NS", "KZ", "HJ", "HH"}

ABSCHNITTE = {
    "von_links": "Von links verdeckt (Tuer, Pfosten, Person davor, Zeilenumbruch)",
    "von_rechts": "Von rechts verdeckt",
    "mitte": f"Mitte verdeckt (1 bis {MITTE_MAX} Zeichen fehlen, Rest zusammengelesen)",
    "woerter": "Einzelne Woerter oder Zeilen allein (Fluegeltuer, Falz, Umbruch)",
    "zusammen": "Zusammengeschrieben (Domain, Handle, Hashtag): andere Wortgrenzen suchen",
    "initialen": "Initialen und Kuerzel",
    "rueckwaerts": "Rueckwaerts (gespiegelt im Schaufenster, von innen gelesen)",
    "laufweite": "Enge Laufweite (rn wird m, cl wird d, vv wird w)",
}


def _zaehlt(rest: str) -> bool:
    return len(re.sub(r"\s", "", rest)) >= MINDESTLAENGE


def _einzigartig(werte):
    gesehen, aus = set(), []
    for w in werte:
        w = w.strip()
        if w and _zaehlt(w) and w not in gesehen:
            gesehen.add(w)
            aus.append(w)
    return aus


def _einheiten(name: str) -> tuple[str, list[str], list[str]]:
    """Ganzer Schriftzug, Zeilen, Woerter."""
    zeilen = [z.strip() for z in name.split("|") if z.strip()]
    ganz = " ".join(zeilen)
    woerter = [w for w in re.split(r"[\s\-/]+", ganz) if w]
    return ganz, zeilen, woerter


def reste(name: str) -> dict[str, list[str]]:
    """Alle Lesarten, die beim Verdecken, Umbrechen und Zusammenschreiben
    eines Namens entstehen koennen. Schluessel wie in ABSCHNITTE."""
    ganz, zeilen, woerter = _einheiten(name)
    if not _zaehlt(ganz):
        raise ValueError("Name ist leer oder kuerzer als zwei Zeichen")

    einheiten = _einzigartig([ganz] + zeilen + woerter)

    von_links, von_rechts = [], []
    for e in einheiten:
        for i in range(1, len(e)):
            von_links.append(e[i:])
            von_rechts.append(e[:i])

    mitte = []
    for e in _einzigartig([ganz] + zeilen):
        n = len(e)
        for i in range(1, n - 1):
            for laenge in range(1, MITTE_MAX + 1):
                j = i + laenge
                if j <= n - 1:
                    mitte.append(e[:i] + e[j:])

    mehrteilig = len(woerter) > 1 or len(zeilen) > 1
    einzeln = (zeilen + woerter) if mehrteilig else []

    zusammen = [re.sub(r"[\s\-_./'’]+", "", ganz).lower()]

    initialen = []
    if len(woerter) > 1:
        initialen.append("".join(w[0] for w in woerter).upper())
    if len(zeilen) > 1:
        initialen.append("".join(z[0] for z in zeilen).upper())

    rueckwaerts = [ganz[::-1]] + ([w[::-1] for w in woerter] if len(woerter) > 1 else [])

    klein = ganz.lower()
    laufweite = []
    for alt, neu in LAUFWEITE:
        for treffer in re.finditer(re.escape(alt), klein):
            a, b = treffer.span()
            laufweite.append(klein[:a] + neu + klein[b:])
        if klein.count(alt) > 1:
            laufweite.append(klein.replace(alt, neu))

    return {
        "von_links": _einzigartig(von_links),
        "von_rechts": _einzigartig(von_rechts),
        "mitte": _einzigartig(mitte),
        "woerter": _einzigartig(einzeln),
        "zusammen": _einzigartig(zusammen),
        "initialen": _einzigartig(initialen),
        "rueckwaerts": _einzigartig(rueckwaerts),
        "laufweite": _einzigartig(laufweite),
    }


def codes(name: str, gefunden: dict[str, list[str]]) -> list[str]:
    """Hinweise auf bekannte Codes: ganze Woerter, ganze Zahlen, Initialen
    und ganze Reste. Ein Hinweis ist kein Urteil, nur ein Grund hinzusehen."""
    ganz, _, woerter = _einheiten(name)
    kandidaten: dict[str, set[str]] = {}

    def merke(token: str, wo: str):
        t = re.sub(r"\s", "", token).upper()
        if t in CODES_KUERZEL or t in CODES_ZAHLEN or "1488" in t:
            kandidaten.setdefault(t, set()).add(wo)

    for w in woerter:
        merke(w, "Wort im Namen")
    for zahl in re.findall(r"\d+", ganz):
        merke(zahl, "Zahl im Namen")
    for abschnitt, werte in gefunden.items():
        for wert in werte:
            merke(wert, ABSCHNITTE[abschnitt].split(" (")[0])
    return [f"{t}: {', '.join(sorted(wo))}" for t, wo in sorted(kandidaten.items())]


def text_bericht(name: str) -> str:
    gefunden = reste(name)
    zeilen = [
        f"Reste fuer: {_einheiten(name)[0]}",
        "Jeder Rest ist eine Lesart, die im Alltag allein stehen bleiben kann.",
        "Alle lesen: deutsch, englisch und in jeder Sprache der Zielmaerkte.",
    ]
    for schluessel, titel in ABSCHNITTE.items():
        werte = gefunden[schluessel]
        if not werte:
            continue
        zeilen += ["", f"== {titel} ==", *werte]
    hinweise = codes(name, gefunden)
    zeilen += ["", "== Bekannte Codes =="]
    zeilen += hinweise or ["keine gefunden (ersetzt nicht das Lesen der Reste)"]
    return "\n".join(zeilen)


# ---------------------------------------------------------------- Bild ----

ARBEITSGROESSE = 600  # laengste Kante, auf die jedes Logo gebracht wird
KACHEL = 300
BESCHRIFTUNG = 30
RAND = 12
SPALTEN = 4
ABDECKUNG = (150, 150, 150)  # neutrales Grau, als Abdeckung erkennbar
SCHWELLE = 40  # Farbabstand zum Hintergrund, ab dem ein Pixel Logo ist


def _pillow():
    try:
        from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps
    except ImportError:
        raise SystemExit(_fehler(
            "Pillow fehlt. Einmal einrichten: python3 -m venv venv && venv/bin/pip install Pillow, "
            "dann mit venv/bin/python aufrufen"))
    return Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps


def _fehler(text: str) -> int:
    print(f"FEHLER {text}", file=sys.stderr)
    return 2


def lade(pfad: Path):
    Image, _, _, _, _, ImageOps = _pillow()
    try:
        bild = Image.open(pfad)
        bild.load()
    except Exception as e:  # Pillow wirft je nach Format verschiedene Fehler
        raise ValueError(f"Bild nicht lesbar: {pfad} ({e.__class__.__name__})")
    bild = ImageOps.exif_transpose(bild).convert("RGBA")
    # Auf den Inhalt zuschneiden, damit "links 20 % verdeckt" 20 % des Logos
    # meint und nicht 20 % eines leeren Randes.
    kasten = maske(bild).getbbox()
    if kasten:
        x0, y0, x1, y1 = kasten
        luft = round(max(x1 - x0, y1 - y0) * 0.04)
        bild = bild.crop((max(0, x0 - luft), max(0, y0 - luft),
                          min(bild.width, x1 + luft), min(bild.height, y1 + luft)))
    bild.thumbnail((ARBEITSGROESSE, ARBEITSGROESSE))
    return bild


def flach(rgba):
    """Auf Weiss gelegt, wie gedruckt."""
    Image = _pillow()[0]
    grund = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(grund, rgba).convert("RGB")


def _randfarbe(rgb):
    b, h = rgb.size
    px = rgb.load()
    rand = [px[x, 0] for x in range(b)] + [px[x, h - 1] for x in range(b)]
    rand += [px[0, y] for y in range(h)] + [px[b - 1, y] for y in range(h)]
    return tuple(int(statistics.median(k[i] for k in rand)) for i in range(3))


def maske(rgba):
    """Vordergrund als L-Bild (255 = Logo). Mit echter Transparenz zaehlt der
    Alphakanal, sonst der Abstand zur Randfarbe. So klappt dunkel auf hell
    ebenso wie hell auf dunkel."""
    Image, ImageChops = _pillow()[:2]
    alpha = rgba.getchannel("A")
    if alpha.getextrema()[0] < 250:
        return alpha.point(lambda v: 255 if v > 127 else 0)
    rgb = rgba.convert("RGB")
    grund = Image.new("RGB", rgb.size, _randfarbe(rgb))
    abstand = ImageChops.difference(rgb, grund).convert("L")
    return abstand.point(lambda v: 255 if v > SCHWELLE else 0)


def vordergrund_anteil(m) -> float:
    hist = m.histogram()
    return hist[255] / max(1, sum(hist))


def silhouette(m):
    """Schwarzes Logo auf Weiss: nur die Form, ohne Farbe."""
    ImageOps = _pillow()[5]
    return ImageOps.invert(m).convert("RGB")


def verdecke(rgb, links=0.0, rechts=0.0, oben=0.0, unten=0.0, mitte=0.0, rahmen=0.0):
    """Graue Abdeckung ueber Teile des Bildes. Werte sind Anteile der Breite
    bzw. Hoehe. mitte: senkrechter Streifen in der Mitte. rahmen: links und
    rechts je dieser Anteil, die Mitte bleibt frei (offene Jacke)."""
    ImageDraw = _pillow()[2]
    bild = rgb.copy()
    b, h = bild.size
    zeichne = ImageDraw.Draw(bild)
    flaechen = []
    if links:
        flaechen.append((0, 0, round(b * links), h))
    if rechts:
        flaechen.append((b - round(b * rechts), 0, b, h))
    if oben:
        flaechen.append((0, 0, b, round(h * oben)))
    if unten:
        flaechen.append((0, h - round(h * unten), b, h))
    if mitte:
        breite = round(b * mitte)
        x = (b - breite) // 2
        flaechen.append((x, 0, x + breite, h))
    if rahmen:
        flaechen += [(0, 0, round(b * rahmen), h), (b - round(b * rahmen), 0, b, h)]
    for x0, y0, x1, y1 in flaechen:
        if x1 > x0 and y1 > y0:
            zeichne.rectangle((x0, y0, x1 - 1, y1 - 1), fill=ABDECKUNG)
    return bild


def zaun(rgb, latten=6, anteil=0.45):
    """Senkrechte Latten in gleichem Abstand, wie ein Zaun vor einem Schild."""
    ImageDraw = _pillow()[2]
    bild = rgb.copy()
    b, h = bild.size
    feld = b / latten
    zeichne = ImageDraw.Draw(bild)
    for i in range(latten):
        x0 = round(i * feld + feld * (1 - anteil) / 2)
        zeichne.rectangle((x0, 0, x0 + round(feld * anteil) - 1, h - 1), fill=ABDECKUNG)
    return bild


def zuschnitt(rgb, form="kreis"):
    """Fuellend auf ein Quadrat zugeschnitten (wie Profilbild oder App-Icon),
    dann rund bzw. mit abgerundeten Ecken maskiert. Breite Schriftzuege
    verlieren dabei die Seiten."""
    Image, _, ImageDraw, _, _, ImageOps = _pillow()
    seite = min(rgb.size)
    quadrat = ImageOps.fit(rgb, (seite, seite))
    m = Image.new("L", (seite, seite), 0)
    zeichne = ImageDraw.Draw(m)
    if form == "kreis":
        zeichne.ellipse((0, 0, seite - 1, seite - 1), fill=255)
    else:
        zeichne.rounded_rectangle((0, 0, seite - 1, seite - 1), radius=round(seite * 0.22), fill=255)
    aus = Image.new("RGB", (seite, seite), ABDECKUNG)
    aus.paste(quadrat, (0, 0), m)
    return aus


def winzig(rgb, kante):
    """Auf kante Pixel verkleinert und grob wieder vergroessert: so viel
    Information bleibt als Favicon oder in einer Liste."""
    Image = _pillow()[0]
    klein = rgb.copy()
    klein.thumbnail((kante, kante), Image.LANCZOS)
    faktor = max(1, (KACHEL - 2 * RAND) // max(klein.size))
    return klein.resize((klein.width * faktor, klein.height * faktor), Image.NEAREST)


def varianten_formen(rgba):
    Image, _, _, ImageFilter, _, ImageOps = _pillow()
    rgb = flach(rgba)
    m = maske(rgba)
    sil = silhouette(m)
    unscharf = sil.filter(ImageFilter.GaussianBlur(radius=max(2, max(sil.size) * 0.025)))
    umriss = ImageOps.invert(m.filter(ImageFilter.FIND_EDGES)).convert("RGB")
    return [
        ("Original", rgb),
        ("Silhouette (nur Form)", sil),
        ("Negativraum (Luecken)", ImageOps.invert(sil)),
        ("Umriss", umriss),
        ("Blinzeltest (unscharf)", unscharf),
        ("90 Grad gedreht", sil.rotate(-90, expand=True, fillcolor="white")),
        ("180 Grad (kopfueber)", sil.rotate(180, expand=True, fillcolor="white")),
        ("270 Grad gedreht", sil.rotate(90, expand=True, fillcolor="white")),
        ("waagerecht gespiegelt", ImageOps.mirror(sil)),
        ("senkrecht gespiegelt", ImageOps.flip(sil)),
        ("16 px (Favicon)", winzig(rgb, 16)),
        ("32 px (Liste, Tab)", winzig(rgb, 32)),
    ]


def varianten_verdecken(rgba):
    rgb = flach(rgba)
    return [
        ("Original", rgb),
        ("links 10 % verdeckt", verdecke(rgb, links=0.10)),
        ("links 20 % verdeckt", verdecke(rgb, links=0.20)),
        ("links 1/3 verdeckt", verdecke(rgb, links=1 / 3)),
        ("links 1/2 (Tuer offen)", verdecke(rgb, links=0.5)),
        ("rechts 10 % verdeckt", verdecke(rgb, rechts=0.10)),
        ("rechts 20 % verdeckt", verdecke(rgb, rechts=0.20)),
        ("rechts 1/3 verdeckt", verdecke(rgb, rechts=1 / 3)),
        ("rechts 1/2 (Tuer offen)", verdecke(rgb, rechts=0.5)),
        ("Mitte verdeckt (Pfosten)", verdecke(rgb, mitte=0.2)),
        ("nur Mitte (offene Jacke)", verdecke(rgb, rahmen=0.25)),
        ("hinter Zaun (Latten)", zaun(rgb)),
        ("obere Haelfte verdeckt", verdecke(rgb, oben=0.5)),
        ("untere Haelfte verdeckt", verdecke(rgb, unten=0.5)),
        ("Profilbild (Kreis)", zuschnitt(rgb, "kreis")),
        ("App-Icon (runde Ecken)", zuschnitt(rgb, "ecken")),
    ]


def _schrift(groesse):
    ImageFont = _pillow()[4]
    try:
        return ImageFont.load_default(size=groesse)
    except TypeError:  # Pillow vor 10.1 kennt keine Groesse
        return ImageFont.load_default()


def kontaktbogen(kacheln, titel, praefix=""):
    """Kacheln im Raster mit Beschriftung darunter, nummeriert als praefix + Zahl
    (F1 bis F12, V1 bis V16), damit ein Bericht jede Kachel eindeutig nennt."""
    Image, _, ImageDraw = _pillow()[:3]
    zeilen = -(-len(kacheln) // SPALTEN)
    kopf = 44
    breite = SPALTEN * KACHEL + (SPALTEN + 1) * RAND
    hoehe = kopf + zeilen * (KACHEL + BESCHRIFTUNG + RAND) + RAND
    bogen = Image.new("RGB", (breite, hoehe), "white")
    zeichne = ImageDraw.Draw(bogen)
    zeichne.text((RAND, 12), titel, fill=(29, 29, 27), font=_schrift(20))
    schrift = _schrift(16)
    for i, (beschriftung, bild) in enumerate(kacheln):
        sp, ze = i % SPALTEN, i // SPALTEN
        x = RAND + sp * (KACHEL + RAND)
        y = kopf + ze * (KACHEL + BESCHRIFTUNG + RAND)
        inhalt = bild.copy()
        if max(inhalt.size) > KACHEL - 2 * RAND:
            inhalt.thumbnail((KACHEL - 2 * RAND, KACHEL - 2 * RAND))
        bogen.paste(inhalt, (x + (KACHEL - inhalt.width) // 2, y + (KACHEL - inhalt.height) // 2))
        zeichne.rectangle((x, y, x + KACHEL - 1, y + KACHEL - 1), outline=(200, 200, 200))
        zeichne.text((x + 4, y + KACHEL + 6), f"{praefix}{i + 1}  {beschriftung}", fill=(29, 29, 27), font=schrift)
    return bogen


def bild_bericht(pfad: Path, aus: Path | None) -> str:
    rgba = lade(pfad)
    if aus is None:
        # Ordner und Titel ohne Dateinamen: der Name verraet die Absicht, und der
        # frische Blick (Sub-Agent ohne Vorwissen) waere keiner mehr.
        aus = Path(tempfile.mkdtemp(prefix="logo-check-"))
    aus.mkdir(parents=True, exist_ok=True)
    formen = aus / "formen.png"
    verdecken = aus / "verdecken.png"
    kontaktbogen(varianten_formen(rgba), "logo-check Formen", "F").save(formen)
    kontaktbogen(varianten_verdecken(rgba), "logo-check Verdecken", "V").save(verdecken)

    anteil = vordergrund_anteil(maske(rgba))
    zeilen = [f"formen.png: {formen}", f"verdecken.png: {verdecken}",
              f"Vordergrund: {anteil:.0%} der Flaeche"]
    if anteil < 0.005 or anteil > 0.95:
        zeilen.append("WARNUNG Freistellung unsicher: Silhouette (Kachel F2) gegen das Original pruefen, "
                      "notfalls das Logo freigestellt als PNG mit Transparenz liefern")
    return "\n".join(zeilen)


# ----------------------------------------------------------------- CLI ----

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Varianten eines Logos oder Namens fuer den logo-check")
    unter = parser.add_subparsers(dest="befehl", required=True)
    p_bild = unter.add_parser("bild", help="Kontaktboegen aus einer Bilddatei")
    p_bild.add_argument("datei", type=Path)
    p_bild.add_argument("--aus", type=Path, default=None, help="Zielordner (sonst ein neuer Ordner im Temp)")
    p_text = unter.add_parser("text", help="Reste und Lesarten eines Namens")
    p_text.add_argument("name")
    p_text.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.befehl == "text":
        try:
            gefunden = reste(args.name)
        except ValueError as e:
            return _fehler(str(e))
        if args.json:
            print(json.dumps({"reste": gefunden, "codes": codes(args.name, gefunden)},
                             ensure_ascii=False, indent=2))
        else:
            print(text_bericht(args.name))
        return 0

    if not args.datei.is_file():
        return _fehler(f"Datei fehlt: {args.datei}")
    if args.datei.suffix.lower() == ".svg":
        return _fehler("SVG wird nicht gelesen. Vorher als PNG exportieren (Designprogramm, "
                       "oder: rsvg-convert -w 1200 logo.svg -o logo.png)")
    try:
        print(bild_bericht(args.datei, args.aus))
    except ValueError as e:
        return _fehler(str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
