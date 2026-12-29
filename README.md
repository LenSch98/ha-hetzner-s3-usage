<img src="custom_components/hetzner_s3_usage/brand/icon.png" alt="" width="96">

# Hetzner S3 Usage

Home-Assistant-Integration für die Belegung und Kosten von Hetzner Object Storage.

> Inoffizielles Projekt. Es steht in keiner Verbindung zur Hetzner Online GmbH und wird von ihr nicht unterstützt. „Hetzner“ ist eine Marke der Hetzner Online GmbH.

Hetzner bietet dafür keine API, auch nicht mit einem API-Token der Hetzner Console. Die Integration listet deshalb alle 6 Stunden den Inhalt der Buckets über S3 auf, summiert die Größen und berechnet daraus die Kosten. Sie liest keine Dateiinhalte und ändert nichts.

## Sensoren

| Gerät | Sensor | Bedeutung |
|---|---|---|
| Je Bucket | Belegung | Aktuelle Objekte, alte Versionen und Uploadreste |
| Je Bucket | Alte Versionen und Uploadreste | Nur der Teil, der in der Dateiliste nicht sichtbar ist |
| Je Bucket | Objekte | Anzahl der aktuellen Objekte |
| Konto | Belegung | Summe aller Buckets |
| Konto | Kosten diesen Monat | Bisher aufgelaufen, brutto |
| Konto | Kostenprognose Monatsende | Brutto, wenn die Belegung so bleibt |

## Schlüssel mit minimalen Rechten

Ein S3-Schlüssel darf normalerweise alle Buckets seines Projekts lesen und löschen. Lege den Schlüssel für Home Assistant deshalb in einem eigenen, leeren Projekt an und erlaube ihm in den Backup-Buckets nur das Auflisten.

1. Neues Projekt in der Hetzner Console anlegen, zum Beispiel `homeassistant`, und dort S3-Zugangsdaten erzeugen. Die Projekt-ID steht in der URL der Console.
2. Für jeden Bucket eine Kopie von [`docs/bucket-policy.json`](docs/bucket-policy.json) anlegen und ersetzen:
   - `<project_id>`: ID des **neuen** Projekts (das `p` davor bleibt stehen)
   - `<access_key>`: Access Key für Home Assistant
   - `<bucket_name>`: Name des Buckets
3. Mit dem **bisherigen** Schlüssel des Buckets prüfen, ob schon eine Policy existiert:

   ```sh
   mc anonymous get-json <alias>/<bucket_name>
   ```

   Das Setzen ersetzt eine vorhandene Policy vollständig. Gibt es schon eine, ergänze die beiden Statements darin.
4. Policy setzen:

   ```sh
   mc anonymous set-json bucket-policy.json <alias>/<bucket_name>
   ```

Die Policy enthält nur Erlaubnisse. Vorhandene Schlüssel behalten ihre Rechte. Probiere sie trotzdem zuerst an einem leeren Test-Bucket aus.

## Installation

**Marketplace:** Repository als benutzerdefiniertes Repository vom Typ Integration hinzufügen, herunterladen und Home Assistant neu starten.

**Manuell:** `custom_components/hetzner_s3_usage` nach `/config/custom_components/` kopieren und Home Assistant neu starten.

Danach unter **Einstellungen > Geräte & Dienste > Integration hinzufügen** nach „Hetzner S3 Usage“ suchen. Mit dem eingeschränkten Schlüssel erscheinen die Buckets nicht in der Auswahl. Gib sie als `Standort/Name` ein, zum Beispiel `fsn1/mein-bucket`. Standorte sind `fsn1`, `nbg1` und `hel1`.

Schlüssel und Buckets lassen sich über **Neu konfigurieren** ändern, Preise und Mehrwertsteuer über **Konfigurieren**.

## Kostenberechnung

Standardpreise netto, Stand 28.12.2026, von [hetzner.com](https://www.hetzner.com/storage/object-storage/pricing/):

- Grundpreis 0,0104 € pro Stunde, höchstens 6,49 € pro Monat
- 1 TB Speicher inklusive, darüber 0,0087 € pro TB-Stunde
- Objekte unter 64 kB zählen als 64 kB

Preisänderungen musst du selbst eintragen.

## Grenzen

- **Traffic fehlt.** Mehr als 1 TB ausgehender Traffic im Monat kostet extra und ist nicht abrufbar.
- **Installationsmonat geschätzt.** Die Zeit vor der ersten Messung wird aus dem Alter der vorhandenen Objekte berechnet. Schon gelöschte Objekte und leere Buckets fehlen darin. Das Attribut „Erfasst seit“ zeigt den Beginn.
- **Näherung zwischen zwei Messungen.** Gerechnet wird mit dem Mittelwert beider Größen. Maßgeblich ist die Rechnung.
- **Alle Buckets eintragen.** Grundpreis und Freimenge gelten für das ganze Konto.
- **Große Buckets brauchen Zeit.** Pro 1.000 Objekte ist mindestens eine Anfrage nötig. Bis zur ersten Messung sind die Sensoren nicht verfügbar.
- Der Secret Key liegt wie bei anderen Integrationen unverschlüsselt in der HA-Konfiguration und damit auch in HA-Backups.

## Tests

```sh
pip install -r requirements_test.txt
pytest
```
