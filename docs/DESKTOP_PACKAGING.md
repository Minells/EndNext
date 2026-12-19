# Pacchetti desktop EndNext

## Il primo minuto

Su macOS, estrai lo ZIP e apri **EndNext.app** dal Finder. Su Windows, estrai
lo ZIP con **Estrai tutto**, apri PowerShell nella cartella estratta, esegui il
comando seguente e apri **EndNext** dal menu Start.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-windows.ps1
```

Il comando serve perché Windows PowerShell blocca gli script scaricati con la
policy predefinita. Gli eseguibili non sono ancora firmati: al primo avvio
SmartScreen può chiedere conferma, e Smart App Control su Windows 11 può
bloccarli. L'app apre il browser predefinito. Scegli **Try an offline example** per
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

Il workflow **Windows desktop package** gira su ogni pull request che tocca il
pacchetto e su `main`. Costruisce lo ZIP, marca i file estratti come scaricati
da Internet e installa l'app fuori dal checkout con Windows PowerShell 5.1 e il
comando documentato sopra. Poi controlla i collegamenti del menu Start e la
registrazione del protocollo `endnext://`. La prova Chromium copre apertura con
archivio vuoto, doppio avvio, import offline, riapertura dello stesso progetto
dopo l'arresto, esportazione e apertura dell'HTML senza rete, e l'apertura di
un link `endnext://result/...` tramite il comando registrato. Il workflow
reinstalla anche sopra un'EndNext in esecuzione con la cartella dati
predefinita e installa in cartelle con nomi non ASCII senza `PYTHONUTF8`. Lo
ZIP e il suo SHA-256 sono disponibili come artefatto quando la prova termina
con successo.

Il runner non riproduce SmartScreen, Smart App Control né le scansioni di
Defender, che dipendono da come il file arriva sul computer e dalla firma.
Questi casi richiedono una prova manuale su una macchina Windows pulita.

La verifica della distribuzione Windows riguarda il percorso offline. La
scoperta live HTTP, la misura con proxy e il comportamento durante arresti
forzati del proxy non rientrano nella prova sul runner. Su macOS le prove
Chromium coprono i GET autorizzati su loopback, la misura e l'arresto del proxy.
