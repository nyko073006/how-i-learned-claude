"""Dauerhafter Zustand des Vault-Waechters: Ruhezeit, Schreibgenerationen und offene Arbeit.

Nur Standardbibliothek. Alle Zeitangaben sind Unix-Sekunden (time.time()); die monotone Uhr
gilt nur fuer Laufzeitbudgets innerhalb eines Laufs und wird hier nie gespeichert.
Alle Aenderungen am Zustand gehoeren dem Hauptthread.

Warteschlangen je Vault-relativem Pfad:
- Link-Arbeit (`faelligkeiten`): fremde Aenderung, faellig nach `ruhezeit` Sekunden Ruhe.
- Nachbarauftraege (`nachbarauftraege`): nach `erledigt` die Aenderungsnummer der verlinkten
  Fassung; `bestaetigen` entfernt nur genau diese Nummer.
- Schreibgenerationen (`schreibgenerationen`): SHA-256 und Zeit der eigenen Schreibung. Das erste
  folgende Ereignis desselben Pfads verbraucht sie; nur gleicher Hash innerhalb der Ruhezeit gilt
  als eigenes Ereignis.

Aenderungsnummern zaehlt ein gemeinsamer, nie zurueckgesetzter Zaehler (`naechste_nummer`), damit
eine Bestaetigung nach Loeschen und Neuanlage keinen neuen Auftrag trifft.
"""
import json
import math
import os
import tempfile
from pathlib import Path

VERSION = 1
EIGEN = "eigenes Ereignis"
EINGEREIHT = "eingereiht"


def _zahl(wert):
    if not isinstance(wert, (int, float)) or isinstance(wert, bool):
        return False
    try:
        return math.isfinite(float(wert))
    except OverflowError:
        return False


def _ganz(wert):
    return isinstance(wert, int) and not isinstance(wert, bool) and wert >= 1


def _konstante(name):
    raise ValueError("ungueltige Zahl %s" % name)


class Zustand:
    def __init__(self, ruhezeit):
        if not _zahl(ruhezeit) or ruhezeit < 0:
            raise ValueError("Ruhezeit muss eine endliche Zahl >= 0 sein")
        self.ruhezeit = float(ruhezeit)
        self.uhr = None
        self.bestand = {}
        self.letzter_index = None
        self._faellig = {}      # rel -> Faelligkeit
        self._letzte = {}       # rel -> {"zeit": float, "hash": str | None}
        self._nummer = {}       # rel -> aktuelle Aenderungsnummer
        self._schreib = {}      # rel -> {"hash": str, "zeit": float}
        self._nachbar = {}      # rel -> bereitgestellte Aenderungsnummer
        self._naechste = 1

    # --- Ereignisse ---------------------------------------------------------

    def _neue_nummer(self, rel):
        self._nummer[rel] = self._naechste
        self._naechste += 1
        return self._nummer[rel]

    def aenderung(self, rel, hash, jetzt):
        gen = self._schreib.pop(rel, None)
        self._letzte[rel] = {"zeit": jetzt, "hash": hash}
        # Fenster zeit <= jetzt < zeit + ruhezeit: dieselbe Grenze wie faellig() (faellig ab zeit + ruhezeit);
        # ein Ereignis vor der Schreibzeit (Uhr zurueckgestellt) gilt als fremd
        if (gen is not None and hash is not None and hash == gen["hash"]
                and gen["zeit"] <= jetzt < gen["zeit"] + self.ruhezeit):
            # P2: nur die Ruhe zuruecksetzen; Nachbarauftrag und Nummer bleiben
            if rel in self._faellig:
                self._faellig[rel] = jetzt + self.ruhezeit
            return EIGEN
        self._neue_nummer(rel)
        self._faellig[rel] = jetzt + self.ruhezeit
        self._nachbar.pop(rel, None)  # ueberholte Nachbaranforderung zuruecknehmen
        return EINGEREIHT

    def schreibgeneration_verwerfen(self, rel):
        """Offene Schreibgeneration von rel verwerfen (wie `aenderung`, ohne die Aenderung zu melden)."""
        self._schreib.pop(rel, None)

    def letzter_hash(self, rel):
        """Inhaltshash der zuletzt gemeldeten Aenderung von rel oder None (unbekannt oder ohne Hash)."""
        return self._letzte.get(rel, {}).get("hash")

    def eigen(self, rel, hash, jetzt):
        self._schreib[rel] = {"hash": hash, "zeit": jetzt}

    def faellig(self, jetzt):
        return [rel for f, rel in sorted((f, rel) for rel, f in self._faellig.items()) if f <= jetzt]

    def erledigt(self, rel):
        self._faellig.pop(rel, None)
        nummer = self._nummer.get(rel)
        if nummer is None:
            nummer = self._neue_nummer(rel)
        self._nachbar[rel] = nummer

    def neu_einreihen(self, rel, jetzt):
        if rel not in self._nummer:
            self._neue_nummer(rel)
        self._faellig[rel] = jetzt + self.ruhezeit

    def loeschen(self, rel):
        for tabelle in (self._faellig, self._letzte, self._nummer, self._schreib, self._nachbar):
            tabelle.pop(rel, None)

    def umbenennen(self, alt, neu, jetzt):
        if alt == neu:
            return
        self._schreib.pop(alt, None)
        self.loeschen(neu)
        for tabelle in (self._letzte, self._nummer, self._nachbar):
            if alt in tabelle:
                tabelle[neu] = tabelle.pop(alt)
        self._faellig.pop(alt, None)
        # Festlegung Fix-Runde 1: fuer das Ziel beginnt immer eine neue Ruhezeit
        if neu not in self._nummer:
            self._neue_nummer(neu)
        self._faellig[neu] = jetzt + self.ruhezeit
        self._letzte[neu] = {"zeit": jetzt, "hash": self._letzte.get(neu, {}).get("hash")}

    def stapel(self):
        return dict(self._nachbar)

    def bestaetigen(self, rel, generation):
        if self._nachbar.get(rel) == generation:
            del self._nachbar[rel]

    # --- Datei ----------------------------------------------------------------

    def _daten(self):
        return {
            "version": VERSION,
            "uhr": self.uhr,
            "bestand": self.bestand,
            "letzter_index": self.letzter_index,
            "naechste_nummer": self._naechste,
            "faelligkeiten": self._faellig,
            "letzte_aenderung": self._letzte,
            "aenderungsnummern": self._nummer,
            "schreibgenerationen": self._schreib,
            "nachbarauftraege": self._nachbar,
        }

    def speichern(self, pfad):
        """Schreibt den gesamten Zustand (Uhr samt Warteschlangen) in einem atomaren Austausch."""
        pfad = Path(pfad)
        text = json.dumps(self._daten(), ensure_ascii=False, allow_nan=False, sort_keys=True, indent=1)
        pfad.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=pfad.parent, prefix=".zustand-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, pfad)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        try:
            dfd = os.open(pfad.parent, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(dfd)
        except OSError:
            pass
        finally:
            os.close(dfd)

    @classmethod
    def laden(cls, pfad, ruhezeit):
        """Nur eine fehlende Datei bedeutet Erststart. Alles andere Unlesbare: ValueError, Datei bleibt."""
        pfad = Path(pfad)
        z = cls(ruhezeit)
        try:
            roh = pfad.read_bytes()
        except FileNotFoundError:
            return z
        except OSError as e:
            raise ValueError("Zustandsdatei %s nicht lesbar: %s" % (pfad, e.__class__.__name__)) from e
        try:
            daten = json.loads(roh.decode("utf-8"), parse_constant=_konstante)
        except (UnicodeDecodeError, ValueError) as e:
            raise ValueError("Zustandsdatei %s beschaedigt" % pfad) from e
        try:
            z._uebernehmen(daten)
        except ValueError as e:
            raise ValueError("Zustandsdatei %s ungueltig: %s" % (pfad, e)) from None
        return z

    def _uebernehmen(self, d):
        if not isinstance(d, dict):
            raise ValueError("kein Objekt")
        fehlend = sorted(set(self._daten()) - set(d))
        if fehlend:
            raise ValueError("fehlende Felder %s" % ", ".join(fehlend))
        version = d["version"]
        if not _ganz(version) or version != VERSION:
            raise ValueError("Version %r nicht unterstuetzt" % (version,))
        uhr = d["uhr"]
        if uhr is not None and not isinstance(uhr, str):
            raise ValueError("uhr")
        bestand = d["bestand"]
        if not isinstance(bestand, dict) or not all(isinstance(v, dict) for v in bestand.values()):
            raise ValueError("bestand")
        index = d["letzter_index"]
        if index is not None and not _zahl(index):
            raise ValueError("letzter_index")
        naechste = d["naechste_nummer"]
        if not _ganz(naechste):
            raise ValueError("naechste_nummer")

        def tabelle(name, pruefe):
            t = d[name]
            if not isinstance(t, dict) or not all(pruefe(v) for v in t.values()):
                raise ValueError(name)
            return t

        faellig = tabelle("faelligkeiten", _zahl)
        letzte = tabelle("letzte_aenderung", lambda v: isinstance(v, dict) and set(v) == {"zeit", "hash"}
                         and _zahl(v["zeit"]) and (v["hash"] is None or isinstance(v["hash"], str)))
        nummer = tabelle("aenderungsnummern", _ganz)
        schreib = tabelle("schreibgenerationen", lambda v: isinstance(v, dict) and set(v) == {"hash", "zeit"}
                          and isinstance(v["hash"], str) and _zahl(v["zeit"]))
        nachbar = tabelle("nachbarauftraege", _ganz)
        if not set(faellig) <= set(nummer):
            raise ValueError("Link-Arbeit ohne Aenderungsnummer")
        if any(nummer.get(rel) != n for rel, n in nachbar.items()):
            raise ValueError("Nachbarauftrag passt nicht zur Aenderungsnummer des Pfads")
        if any(n >= naechste for n in list(nummer.values()) + list(nachbar.values())):
            raise ValueError("naechste_nummer zu klein")
        self.uhr, self.bestand, self.letzter_index = uhr, bestand, index
        self._naechste = naechste
        self._faellig = {k: float(v) for k, v in faellig.items()}
        self._letzte, self._nummer, self._schreib, self._nachbar = letzte, nummer, schreib, nachbar
