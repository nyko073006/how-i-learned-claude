---
name: akquise-vorlagen
description: >
  Fertige Bauplaene fuer B2B-Akquise und Kundenstart: Demo fuer genau diesen Betrieb als Aufhaenger
  des Erstkontakts (Mehrwert-Massstab statt Massenware, Nische nach Zahlungsbereitschaft, Glossar je Betrieb, Bauweg je Lead, Kanal nach UWG-Risiko: Anruf, Brief, Mail), Kaltmail (Aufbau Zeile fuer Zeile, drei
  Einstiege), LinkedIn-Post pruefen und bauen, taegliche Kommentar-Routine statt Posten,
  Verkaufsgespraech (Demo vorher, schweigen nach dem Preis), Onboarding in der ersten Stunde nach der
  Zusage und ein Quiz-Funnel nach Kaeufertypen aus dem CRM. Nutzen bei "Kaltakquise", "cold email",
  "schreib eine Akquise-Mail", "LinkedIn-Post", "LinkedIn Strategie", "wie kommentiere ich",
  "Kunde hat zugesagt, was jetzt", "Onboarding", "Verkaufsgespraech", "Funnel", "Quiz",
  "Erstkontakt", "Kaltanruf", "cold call", "Abmahnung", "nachfassen", "Nachfassanruf", "Neukunden gewinnen", "Demo vorab bauen", "Probescan", "Leads ansprechen".
version: 1.6.0
user-invocable: true
---

## Vault-Pfad

`<VAULT>` steht in diesem Skill für den Pfad deines Obsidian-Vaults. Er steht in `~/.config/claude-skills/einstellungen.json` unter `vault`. Lies ihn vor dem ersten Zugriff:

```bash
python3 -c 'import json,os;print(os.path.expanduser(json.load(open(os.path.expanduser("~/.config/claude-skills/einstellungen.json")))["vault"]))'
```

Fehlt die Datei oder der Schlüssel oder ist der Wert leer, frag nach dem Pfad. Fehlt die Datei, lege sie mit `{"vault": "<Pfad>"}` an. Sonst trag den Pfad unter `vault` in die bestehende Datei ein und lass alle anderen Schlüssel unverändert.

# akquise-vorlagen — Demo vorab, Kaltmail, LinkedIn, Gespraech, Onboarding

Gebuendelt aus 22 Reels (Demo vorab, Kaltmail-Vorlagen, LinkedIn-Ghostwriter, Agentur-Erfahrungen,
Onboarding, Stand 11/2026). Reels sind US-gepraegt; Ton und Recht passt der Skill auf DE an.

Immer zuerst lesen: `<VAULT>/00 Kontext/Schreibstil.md`. Fuer die eigene Firma zusaetzlich `ICP.md` und `Angebot.md`;
fuer andere Projekte Zielgruppe beim Nutzer erfragen.
Preise, Kanalwahl und Netzwerken: ein Finanz-/Steuer-Agent, falls eingerichtet, sonst der Nutzer. Dieser Skill liefert Texte und Ablaeufe, keine
Strategie. **Nichts wird gesendet oder gepostet**; Ergebnis ist ein Entwurf.

## Recht DE: Risiko je Kanal, gilt fuer Abschnitt 1 und 2

Der Skill verbietet keinen Kanal, er nennt das Risiko. Die Entscheidung im Einzelfall trifft der Nutzer.
Nach § 7 UWG, Stand 12/2026, keine Rechtsberatung. Belege:
`<VAULT>/04 Ressourcen/Research/2026-12-07 UWG 7 Kaltmail Risiko.md`.

| Kanal | Rechtslage | Was droht realistisch |
|---|---|---|
| Brief | zulaessig, solange kein Widerspruch | nichts |
| Anruf auf die Firmennummer | zulaessig bei mutmasslicher Einwilligung, also konkretem, erkennbarem Bedarf des Betriebs; Branche allein reicht nicht. Ob ein Befund wie ein fehlerhaftes Impressum reicht, ist nicht entschieden | Abmahnung moeglich, aber selten, weil kein schriftlicher Beleg entsteht. Kein Bussgeld: § 20 UWG gilt nur fuer Anrufe bei Verbrauchern |
| Kalt-E-Mail, LinkedIn-/Xing-/Instagram-DM, Kontaktformular | braucht vorherige ausdrueckliche Einwilligung, auch bei Firmen. Vernetzung oder Like ist keine (AG Duesseldorf 23 C 120/25: IT-Sicherheitsanbieter, Kaltmail zu "Cyber-Sicherheit", verurteilt). Hinweis auf einen Fehler plus Angebot ist Werbung (BGH VI ZR 225/17), eine Bitte um Einwilligung per Mail auch | je Fall rund 450 bis 500 Euro gegnerische Anwaltskosten (Gegenstandswert 3.500 Euro, AG Duesseldorf 2025, AG Langenfeld 2025) plus Unterlassungserklaerung; erst ein Wiederholungsfall beim selben Empfaenger wird teuer (Vertragsstrafe) |
| Warmer Kontakt | keine unverlangte Werbung, wenn der Empfaenger angefragt, um etwas gebeten oder zugestimmt hat ("schicken Sie mir das gern"); Zustimmung festhalten | nichts |

Wer realistisch abmahnt: genervte Empfaenger mit Hausanwalt, Kanzleien als Empfaenger, Mitbewerber aus
derselben Branche (bei IT-Sicherheit naheliegend). Was das Risiko hebt: Masse, gekaufte Listen,
Handynummern, Wiederholung nach einem Nein. Eigener Haken: Wer Rechtssicherheit fuer Impressum und
IT-Sicherheit verkauft, verliert bei einer UWG-Abmahnung Glaubwuerdigkeit, nicht nur Geld.

Regeln, die immer gelten: Ein Nein oder Widerspruch sperrt den Betrieb fuer jeden Kanal (CSV
`Status: kein Kontakt`). Keine gekauften Listen, keine Handynummern, keine Serienmails. Kanal und Grund
je Lead in der CSV festhalten.

## 1. Demo als Aufhaenger des Erstkontakts

Nicht pitchen, sondern beim ersten Kontakt etwas Fertiges fuer genau diesen Betrieb zeigen. Sechs Reels
von fuenf Konten zeigen das unabhaengig voneinander; der Interessent sieht sein eigenes Ergebnis statt
eines Versprechens.

**Mehrwert-Massstab, vor jedem Lead:** Kontakt nur, wenn die Demo ein konkretes Problem genau dieses
Betriebs loest oder belegt. Eine austauschbare KI-Seite ohne Bezug zu einem Problem des Betriebs
ist kein Aufhaenger, sondern Massenware; dann den Lead streichen (CSV `Status: gestrichen, kein Mehrwert`)
statt die Demo schoenzureden. Pruefsatz:
"Was hat der Betrieb nach drei Monaten davon, das er ohne uns nicht haette?" Ohne Antwort kein Kontakt.

**Nische und Ort zuerst nach Zahlungsbereitschaft waehlen**, nicht nach Bequemlichkeit: Branchen, in
denen ein zusaetzlicher Auftrag viel wert ist (Handwerk mit hohen Auftragswerten, Praxen, Kanzleien)
und die Website messbar Anfragen bringt. Je Nische vorab festhalten: typischer Auftragswert, wie Kunden
heute anfragen, wer entscheidet. Reel-Empfehlung, Werte selbst belegen, nicht uebernehmen.

Was vorab gebaut wird, je nach Angebot:
- **Website-Entwurf** fuer einen Betrieb ohne oder mit schwacher Seite.
- **Demo-Chatbot**, dessen Wissen aus der Website des Betriebs stammt.
- **Probeanruf** bei einem Telefonassistenten mit der Website als Wissensbasis.
- **Kurzanalyse oder Probescan**: drei bis fuenf konkrete Befunde zu Website, Kanaelen oder Ablauf des
  Betriebs, jeder mit Fundstelle.

Kanal (siehe Recht DE): Vorgabe ist **Anruf auf die Firmennummer** mit dem Befund als Aufhaenger
(Schritt 7) oder **Brief** mit Kurzlink oder QR-Code, auf Wunsch beides. Im Anruf fragen: "Ich habe mir
erlaubt, [Demo] fuer Sie zu skizzieren. Darf ich Ihnen den Link schicken?" Nach dem Ja ist die Mail ein
warmer Kontakt. Kalt-E-Mail oder DM nur, wenn der Nutzer das Risiko aus der Tabelle bewusst waehlt; dann
je Lead in der CSV `Kanal: Mail (Risiko gewaehlt)` eintragen.

Bauweg je Lead, damit es fuer viele Betriebe geht:
1. **Liste als CSV:** Firma, Domain, Ansprechpartner, Quelle, Kanal, Bedarf, Status. Firmen von Hand oder aus
   Quellen mit erlaubter Nutzung sammeln; Google Maps nicht automatisiert abgreifen
   (Nutzungsbedingungen). Personendaten nur, soweit fuer die Ansprache noetig (DSGVO).
2. **Glossar des Betriebs vor dem Erstkontakt**, eine Datei je Lead: Leistungen und Fachbegriffe des
   Betriebs in seinen eigenen Worten, jeweils mit Fundstelle (Seite der Website, Google-Profil,
   Bewertungen), dazu **hoechstens drei vermutete Probleme**, jedes mit Beleg ("Bewertungen nennen
   dreimal schlechte Erreichbarkeit"). Vermutung bleibt Vermutung, im Gespraech als Frage stellen. Das
   staerkste belegte Problem kommt in die CSV-Spalte `Bedarf` (siehe Schritt 7). Ohne belegtes Problem
   gilt der Mehrwert-Massstab oben: Lead streichen.
3. **Ein fester Prompt je Domain**, als eigene Datei im Projekt: Website des Betriebs lesen, daraus
   Leistungen, Ort, Ton, Farben und haeufige Kundenfragen ziehen, daraus die Demo bauen (eine HTML-Datei
   oder ein Agent-Prompt). Die Prompt-Vorlage bleibt fuer alle Leads gleich; je Lead wechseln nur
   die Eingaben Domain und Glossar aus Schritt 2, damit die Demo das belegte Problem adressiert.
4. **Jede Demo vor dem Versand selbst ansehen.** Ein falscher Ort oder eine falsche Leistung verbrennt
   den Lead. Fehler fliessen in den Prompt zurueck, nicht in Handkorrekturen.
   **Optional ein Bildschirmvideo von hoechstens zwei Minuten** dazu: Demo durchklicken, dabei das
   belegte Problem und die Loesung zeigen, ohne Pitch. Hypothese aus den Reels, unbelegt: Mit Video antworten
   mehr Betriebe. Messgroesse ist die eigene Antwortquote in der CSV, mit und ohne Video. Gleiche Regeln wie die Demo:
   nicht oeffentlich, nach Absage loeschen.
5. **Kennzeichnen und privat halten:** Sichtbar "Unverbindlicher Entwurf fuer [Firma]". Nur per nicht
   erratbarem Link, `noindex`, nicht oeffentlich verlinkt; Logo und Texte des Betriebs nicht als
   Referenz nutzen. Nach Absage oder 30 Tagen ohne Antwort loeschen.
6. **Nachricht oder Brief:** Zeile 1 ueber den Betrieb, Zeile 2 die Demo mit einem Satz, was sie zeigt,
   Zeile 3 Interesse erfragen ("Waere das fuer Sie interessant?"). Link statt Anhang. Eine reine
   Ja/Nein-Erstfrage ohne Demo ("Kann ich Ihnen das Video schicken?") folgt demselben Risiko je Kanal
   wie jede Ansprache (Tabelle Recht DE). Per Mail oder DM ist auch diese Frage Werbung: dort nur bei
   bewusst gewaehltem Risiko.
7. **Anruf**, direkt als Erstkontakt oder fuenf bis zehn Werktage nach dem Brief. Rechtlich traegt
   ihn die mutmassliche Einwilligung, und die haengt am konkreten Bedarf des Betriebs. Genau den belegen
   die Befunde der Demo:
   - **Bedarf vorher festhalten:** In der CSV die Spalte `Bedarf` mit dem konkreten Befund und seiner
     Fundstelle fuellen, etwa "keine mobile Ansicht, Startseite". Leer heisst: Anruf ohne Rueckhalt,
     erst einen Befund suchen.
   - **Nur die Firmennummer** aus Impressum oder Website waehlen. Nie Handynummern aus gekauften Listen,
     daran haengen die meisten Abmahnungen.
   - **Ablauf:** Eine Zeile Bezug (nach dem Brief: "Ich hatte Ihnen letzte Woche einen Entwurf fuer
     [Firma] geschickt"; kalt: "Mir ist auf Ihrer Website [Befund] aufgefallen"), dann der Befund als Frage ("Ist [Befund] bei Ihnen gerade ein Thema?"). Ziel ist ein Termin vor
     Ort oder per Video, kein Abschluss am Telefon. Dabei zuhoeren und nicht pitchen.
   - **Nein ist endgueltig:** In der CSV `Status: kein Kontakt` setzen und den Entwurf loeschen. Kein
     zweiter Anruf, keine Mail hinterher.
   - **Zaehlen:** Gefuehrte Gespraeche und vereinbarte Termine, nicht Anrufversuche.

Aufwand vorher rechnen: Leads je Abschluss mal Minuten je Demo (Bauen plus Ansehen). Einziger Richtwert
aus den Reels, US-Kaltanruf und Eigenangabe: ueber 100 Anrufe, 3 Termine, 1 Abschluss. Mit eigenen Werten
nach den ersten 20 Leads ersetzen und in der CSV mitzaehlen.

**Aufhaenger KI-Sichtbarkeit:** Die typische Kundenfrage in ChatGPT stellen ("Maler in [Ort] diese Woche,
wen anrufen?") und das Ergebnis ins persoenliche Gespraech mitnehmen: Wer wird genannt, wer fehlt.
Antworten schwanken, deshalb mehrmals fragen und Datum notieren. Kostenlose Checks gibt es schon (Gelbe
Seiten), das Angebot ist also die Behebung, nicht die Rangliste. Lead-Koeder generell mit sofortigem
Ergebnis statt PDF.

## 2. Kaltmail

Ohne Risiko nach warmem Kontakt (etwa nach dem Ja im Anruf) oder als Brief mit demselben Aufbau. Kalt
nur, wenn der Nutzer das Risiko aus Recht DE bewusst waehlt: einzeln, persoenlich, nie Serie, nie an
Betriebe mit Nein.

Aufbau, jede Zeile eine Aufgabe:
1. **Betreff** 2–3 Woerter, klein, mit Vornamen: "frage, tobias".
2. **Erste Zeile ueber den Empfaenger**, nicht ueber dich: neue Rolle, Stellenanzeige, Zitat, Event.
3. **Ein Problem**, das daraus folgt.
4. **Eine Zeile Beleg:** aehnliche Firma, was sich messbar aenderte ("von 3 auf 5,9 Mio. in einem Jahr,
   ohne zusaetzliche Vollzeitstelle").
5. **Interesse erfragen statt Termin:** "Waere es abwegig, wenn ich Ihnen zeige, wie?" Ein CTA, keiner mehr.

Drei Einstiege, je nach Stand:
- **Fallbeispiel:** Ergebnis bei aehnlicher Firma, kostenlose Aufschluesselung anbieten. Einstieg
  "Passt vielleicht gerade nicht, aber ...".
- **Event:** Messe oder Konferenz, die die Zielgruppe in 3–6 Monaten besucht, als Anlass in Zeile 1.
  Aussteller- und Rednerlisten nicht automatisiert abgreifen.
- **Freie Ressource:** fuer den Anfang ohne Fallbeispiele (Checkliste, Kurzanalyse).
- **Direkt an Entscheider** statt Portal oder Info-Adresse; Inhalt eine eigene kurze Analyse ihres
  letzten Projekts. Versandzeitpunkt (Reel: Sonntagnachmittag) testen, nicht glauben.

## 3. LinkedIn-Post

**Pruefung vor jedem Post**, mindestens eins muss drinstecken, sonst nicht posten: eigene Erfahrung,
eigene Zahlen, eigener Ablauf, eigene Meinung. Das ist zugleich der Filter fuer KI-Entwuerfe.

Themenart, eine von fuenf: Geschichte mit Lehre, unbequeme Meinung der Zielgruppe, Branchenkommentar mit
Haltung, Ablauf zum Nachmachen, Ergebnis. Aufbau fuer kalte Leser: Hook (Neugierluecke, Zahl, kuehne
Aussage), Kontext (wer, worum), Kern, Lehre oder CTA. Ein enges Thema besetzen; Reel-Richtwert 4 Posts
pro Woche, 80 % Anleitung, 20 % Geschichten. Profil vorab: Headline in einer Zeile "wen ich wie
unterstuetze", ergaenzt um Suchbegriffe (Branche | Leistung | Werkzeug); Info-Abschnitt in der
ersten Person (was ich tue, zwei bis drei Belege, wohin); Bereich "Im Fokus" mit Fallbeispiel;
die ersten drei Kenntnisse genau das, wofuer man gefunden werden will.

Hook-Schablonen zum Fuellen mit eigenen Zahlen (nie erfundenen):
- "Ich habe [Handlung] [X] Tage lang jeden Tag gemacht. Das ist passiert."
- "Wenn Sie als [Rolle] mit [Problem] kaempfen: Das ist fuer Sie."
- "Wollen Sie wirklich [verbreiteter Wunsch], oder eigentlich [wahrer Wunsch]?"

## 4. Kommentar-Routine (wirkt frueher als Posten)

- Tabelle mit drei Listen zu je 25 Konten: Konten, mit denen die Zielgruppe interagiert; Gleichrangige;
  Branchengroessen. Daraus einen eigenen Feed, sortiert nach "Neueste", als Lesezeichen.
- Zweimal taeglich 3–5 Kommentare, rund 30 Minuten. Jeder Kommentar ein Mini-Post (Beispiel, Anekdote,
  Gegenposition), nie "Toller Beitrag".
- Vorlage: Tabelle als Markdown im Projektordner, Spalten Liste | Konto | Link | zuletzt kommentiert.

## 5. Verkaufsgespraech

- **Vorher eine Demo fuer genau diesen Interessenten bauen** und zeigen (Bauweg in Abschnitt 1);
  Agentur-Erfahrung: macht den Abschluss deutlich leichter.
- Vorstellung als Mini-Geschichte aus drei bis vier Stationen ("wie ich dazu kam"), nicht Name, Alter,
  Hobby.
- Gespraech am Laufen halten: die letzten drei Woerter des Gegenuebers als Frage wiederholen
  ("... am meisten Zeit?"); fragen "Wie sind Sie dazu gekommen?".
- **Vor dem Zeigen des Entwurfs zwei Zahlen erfragen:** Wie viele Auftraege mehr im Monat waeren gut, was
  ist einer wert? Daraus den Jahreswert rechnen, bevor ein Preis faellt. Dann den Entwurf Abschnitt fuer
  Abschnitt mit seinem Zweck zeigen (Vertrauen, Anfrage). Nie offen "Was denken Sie?" fragen, sonst geht
  es um Farben. Werkzeug- und KI-Namen weglassen.
- Erst das Problem vollstaendig verstehen, dann anbieten; der Kunde redet den Grossteil.
- **Nach der Preisnennung schweigen.** Nachlass nur gegen Gegenleistung (kleinerer Umfang, Referenz).
- **Wer interessiert ist, bekommt im Gespraech einen festen naechsten Termin** (ein Nein bleibt ein Nein). Ein Angebot statt mehrerer, mit Frist. Mit der Person
  reden, die zahlt, nicht nur mit dem Fuersprecher. Ein schnelles Nein ist besser als ein Vielleicht.
  Termine zaehlen, nicht Anrufe.
- Formulierungen (aus einem deutschen Karussell): Bedarf mit "Was bremst Sie gerade am meisten
  aus?" statt "Was ist Ihr groesstes Problem?"; Termin als Wahl ("Donnerstag oder Freitag?");
  Abschluss als Startfrage ("Wann wollen wir starten?"); bei Verspaetung "Danke fuer Ihre Geduld."
- Der erste Einwand ist selten der echte; nachfragen.
- Lieber 50 warme Kontakte als 1000 kalte. Ergebnis und Betreuung verkaufen, nicht ein einzelnes
  KI-Werkzeug (das kann der Anbieter morgen selbst).

- **Preisform:** Fuer erste Kunden Festpreis mit klarem Ende, Betreuung als eigenes kleines Paket mit
  Grenze. Viele Reels werben fuer hohe Monatsgebuehren; ein Anbieter haelt dagegen, dass Dauerkunden viel
  unbezahlte Arbeit machen (Meinung, keine Messung).
- **Angebotsblatt:** eine Nische, ein Kernangebot, ein Folgeabo, Frist, Liste "nicht enthalten", Garantie
  nur auf das, was man selbst steuert (Liefertermin, Nachpruefung), nie auf Umsatz oder Rangplatz.

## 6. Onboarding: erste Stunde nach der Zusage

Innerhalb einer Stunde vier Dinge senden:
1. Vertrag,
2. Rechnung mit Ueberweisung **und** Zahlungslink (Stripe o. ae.),
3. Willkommensdokument: Projektueberblick, naechste Schritte, Link zum Kundenportal, wie und wann
   kommuniziert wird,
4. Buchungslink fuer den Kickoff (Kreativrichtung, Zeitplan, Logistik; Meet oder Zoom).
Siehe [[2026-08-15 Client-Onboarding nach der Zusage]].

## 7. Quiz-Funnel nach Kaeufertypen

1. Aus dem CRM alle Kontakte samt Verlauf und Ausgang (gewonnen/verloren) ziehen und in Kaeufertypen
   clustern lassen. Jeden Typ mit **Originalwortlaut** der Kunden beschreiben (z. B. "Mach es einfach
   fertig", "Gib mir die Vorlagen", "Beweis es erst").
2. Quiz, dessen Antworten einen Typ bestimmen; ein Freitextfeld ("Was frisst gerade am meisten Zeit?")
   wird klassifiziert, mit Wahrscheinlichkeit je Typ und Entscheidung automatisch/pruefen.
3. Je Typ eigene Folgefragen und eigene Landingpage. Jede Antwort mit den Typ-Wahrscheinlichkeiten
   speichern, um zu sehen, welche Fragen wirklich trennen.
Kundendaten aus dem CRM nur mit Claude, nie an Fremdmodelle; DSGVO-Grundlage vorher klaeren.

## Ausgabe

Entwurf als Markdown im Projektordner oder im Chat, mit Platzhaltern in `[eckigen Klammern]` fuer alles,
was nur der Nutzer weiss (Zahlen, Namen, Fallbeispiele). Nie Zahlen oder Kundennamen erfinden.

## Quellen

KI-Sichtbarkeit, zwei Zahlen, Gespraechsregeln, Preisform, Angebotsblatt: Sammelnotiz
[[2026-12-22 Gespeicherte Beitraege 174 Posts]] (Erfahrungswerte einzelner Anbieter, unbelegt).

Reel-Notiz [[2026-10-30 Reel-Sammlung 134 Reels zu Skills]]; Vorgaenger
[[2026-08-15 Akquise-Lehren aus einem Jahr KI-Agentur]]; Themenseite [[Vertrieb und Positionierung]].
Abschnitt 1 und die Gespraechskniffe: Reel-Sammlung vom 18.11.2026 (sechs Reels zur Demo vorab,
zwei zum Gespraech); Recht DE: Codex-Recherche vom 07.12.2026 (Vault-Notiz oben, nachgeprueft: AG Duesseldorf 23 C 120/25 im Volltext). Anruf (Abschnitt 1, Schritt 7):
Praxisberichte im Thread r/selbststaendig "Wie soll man in Deutschland eigentlich aktiv neue
B2B-Kunden gewinnen?" vom 22.08.2026 (Brief plus Anruf, Firmennummer statt Handy, Termin vor Ort).
Mehrwert-Massstab, Nische nach Zahlungsbereitschaft, Glossar je Lead, Bildschirmvideo, Ja/Nein-Erstfrage:
Reel-Notiz [[2026-12-06 Gespeicherte Beitraege 592 Posts Business-Ideen und Skills]] (Reels `DgY5qIlB27t`,
`DgTGYeagpF8`, `DgiG9xXtVQy`, `DgX5D0KNDZM`); Mehrwert-Massstab: Entscheidung des Nutzers vom 14.12.2026.
