# Pacchetti desktop EndNext

## Il primo minuto

Su macOS, estrai lo ZIP e apri **EndNext.app** dal Finder. Su Windows, estrai
lo ZIP, esegui `install-windows.ps1` da PowerShell e apri **EndNext** dal menu
Start. L'app apre il browser predefinito. Scegli **Try an offline example** per
vedere subito un esito. Apri **Case evidence** per vedere il controllo e **Copy
summary** per copiarne la spiegazione. Per conservare una prova leggibile
anche su un altro computer, dal progetto scegli **Runs → Export evidence →
Standalone HTML**.

Aprendo EndNext una seconda volta si riutilizza il servizio corrente. Su macOS
usa **Quit EndNext** dal menu dell'app. Su Windows usa **Quit EndNext** dal menu
Start. L'archivio rimane in `~/Library/Application Support/EndNext` su macOS e
`%LOCALAPPDATA%\EndNext` su Windows. Su Windows l'installazione applicativa
predefinita è in `%LOCALAPPDATA%\Programs\EndNext`.

## Costruire e verificare macOS

Usa una revisione Git fissa, Python 3.12 della stessa patch release, la stessa
architettura e versione degli strumenti Xcode. Dal checkout, in un ambiente
pulito, installa le dipendenze vincolate prima del progetto.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: --require-hashes -r .github/requirements/action.txt
.venv/bin/python -m pip install -r desktop/requirements-build.txt
.venv/bin/python -m pip install --no-index --no-deps --no-build-isolation .
desktop/package-macos.sh
```

Lo script usa la data della revisione e imposta l'ordinamento ripetibile
dell'hash Python. Estrae lo ZIP prodotto e verifica la firma del bundle estratto.
Stampa lo SHA-256 dello ZIP per identificare la consegna. Firma, timestamp e
archiviazione sono legati agli strumenti di sistema della macchina di build.

Per la distribuzione esterna, configura un'identità **Developer ID Application**
e un profilo `notarytool` nel Portachiavi autorizzato per il team Apple.
Imposta il nome del certificato e del profilo senza salvare segreti nel checkout.

```sh
ENDNEXT_CODESIGN_IDENTITY='Developer ID Application: …' \
ENDNEXT_NOTARY_PROFILE='endnext-release' desktop/package-macos.sh
```

Con il profilo attivo, lo script firma con hardened runtime, invia lo ZIP al
servizio Apple, allega il ticket al bundle, ricrea lo ZIP e controlla ticket e
Gatekeeper sulla copia estratta. Apri poi la copia estratta su un Mac pulito.
Per collaudo locale, esegui lo script senza queste variabili per ottenere un
pacchetto firmato ad hoc. [Notarizzazione Apple](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)

## Costruire e verificare Windows

Su Windows x64, da PowerShell con Python 3.12 e il compilatore C# di .NET
Framework installati, esegui questi comandi.

```powershell
python -m pip install . -r desktop/requirements-build.txt
./desktop/build-windows.ps1
```

Il workflow **Windows desktop package** costruisce lo ZIP, lo estrae e installa
l'app fuori dal checkout. La prova Chromium copre apertura con archivio vuoto,
doppio avvio, import offline, riapertura dello stesso progetto dopo l'arresto,
esportazione e apertura dell'HTML senza rete. Lo ZIP è disponibile come
artefatto del workflow quando la prova termina con successo.

La verifica della distribuzione Windows riguarda il percorso offline. La
scoperta live HTTP, la misura con proxy e il comportamento durante arresti
forzati del proxy non rientrano nella prova sul runner. Su macOS le prove
Chromium coprono i GET autorizzati su loopback, la misura e l'arresto del proxy.
