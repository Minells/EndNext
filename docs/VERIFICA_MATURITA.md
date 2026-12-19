# Verifica del piano di maturità

La base applicativa è `origin/main` a `e91829aee3f8d25eb3ca5fa14a35b1baecb1af08`.
Tutte le prove tecniche locali usano dati sintetici. Le osservazioni
dei partecipanti saranno raccolte con il protocollo della
[issue #29](https://github.com/Minells/EndNext/issues/29).

| Tappa | Commit | Comando o flusso | Piattaforma | Risultato e limite |
| --- | --- | --- | --- | --- |
| M0 · Compatibilità | `e91829a`, `97cefb2` | `probe.py`, gate core e desktop, browser con copia v1 | macOS 26.4.1 arm64, Chromium 159 | Baseline registrata per report v1/v2/v3, diff v1, codici 0/1/2, HTML offline e archivio v1. WebKit 27.2 chiudeva il contesto su questo host. |
| M1 · Primo percorso | `a1ad284` | Home, esempio, file proprio, nuova visita. Quickstart del README su wheel. | macOS arm64, Chromium 159, Python 3.12.13 | Flussi verificati. La prova da 375 px controlla accesso da tastiera e focus. |
| M2 · Reimportazione | `f3371c6`, `18ae68f` | `tests/test_desktop.py`, anteprima HAR/Postman in browser e riapertura di un archivio creato da main | macOS arm64, Chromium 159 | Due casi conservati dopo riformattazione e riordino. Regressione e risoluzione sullo stesso caso. Verificati consenso, doppio invio, abbandono e rollback. |
| M3 · Contratti e risposte | `8c7e401` | `endnext contract-diff`, Runs e riepilogo Action | macOS arm64, Chromium 159 | `/health` rimossa, 404 senza osservazione, report associati tramite digest. Il diff osservato conserva l'esito. |
| M4 · Evidenza nella PR | `fe24576` | `examples/ci/compare-fixtures.sh`, step Action, `endnext report --format junit` e `endnext report --format sarif` | macOS arm64, Bash, junitparser 4.0.2 | Driver verificato su cinque esiti, XML letto, SARIF verificato sullo schema 2.1.0. Workflow GitHub ospitato pendente. |
| M5 · Storico e ripristino | `21d3819` | `tests/test_desktop_archive.py`, Runs, backup e ripristino nella Home | macOS arm64, Chromium 159 | Paginazione e isolamento verificati con 106 progetti e 252 run. Copia WAL verificata, v1 migrato, prova riaperta con finding e scadenza originali. |
| M6 · Candidata e pilota | `7424461`, `18ae68f` | Gate statici e di copertura, due percorsi browser, installazione pulita e kit | macOS arm64 e Ubuntu 24.04 arm64 | Candidata locale e kit verificati. Installazione Windows, esecuzione dei workflow ospitati, firma Developer ID, pubblicazione e adozione reale pendenti. |

## M0

L'ambiente dedicato usa Python 3.12.13, pytest 9.2.0, pytest-cov 7.1.0,
Coverage 7.17.5, Node 26.13.0 e Playwright 1.65.2. Da una directory vuota,
`python -I -c 'import endnext, endnext_desktop; print(endnext.__file__, endnext_desktop.__file__)'`
ha risolto entrambi i moduli dal checkout installato. Le prime misure usavano
una venv di audit che condivideva le dipendenze attraverso un file `.pth`.
I test eseguivano i worker, ma Coverage perdeva parte dei dati dei sottoprocessi.
L'ambiente installato separatamente è quello di riferimento.

Il corpus usa `examples/items*.json`, HAR, Postman e i test in
`tests/test_{reports,diff,exceptions,suite,desktop,framework_corpus}.py`.
La prova CLI ha salvato 24 esiti e due serie confrontabili nella directory
temporanea locale `/private/tmp/endnext-m0.hN0NJ9`. Il programma
`probe.py` accetta il checkout e una nuova directory di destinazione.
Per ripetere il confronto dei file JSON, usare la stessa versione del corpus
e scartare solo il `run_id` generato per ciascun check o suite.

- Per HAR e Postman, l'anteprima e il consenso importano 2 casi, poi 0 sullo
  stesso file e 2 sul file riserializzato. Il totale sale a 4.
- Rimuovere `GET /health` dal contratto e mantenere la stessa risposta su
  `/items/{id}` produce tre controlli confrontabili, zero variazioni
  osservate ed exit 0.
- Una quantità errata e una seconda fixture mancante attivano insieme
  `blocking_regressions` e `incomplete_verification` con exit 1. La
  fixture mancante da sola, il confronto senza controlli confrontabili
  e l'evidenza troncata producono exit 2. Le eccezioni attive e scadute
  mantengono lo stesso fingerprint con esito rispettivamente 0 e 1.
- `node tests/browser/desktop.cjs` con `ENDNEXT_ENGINE=chromium` e
  `ENDNEXT_LEGACY_DATA_DIR` su una copia sintetica v1 ha recuperato caso,
  baseline e deep link. `node tests/browser/dashboard.cjs` ha aperto i
  report da file con la rete disattivata in Chromium. Il tentativo WebKit
  si ferma a `browserContext.newPage`.
- Nella prova desktop senza accesso a loopback, il servizio sintetico fallisce
  al bind. Le prove HTTP e browser qui riportate sono state ripetute con
  accesso a loopback.

Il gate core usa `python -m pytest --cov --cov-report=term-missing --cov-report=xml`
con soglia 96%. La misura desktop ripete
`python -m pytest tests/test_desktop.py tests/test_extensions.py --cov=endnext_desktop --cov-fail-under=70 --cov-report=term-missing`
in un file Coverage separato. Su questa base, 52 test danno 70,35% combinato.
I moduli `workspace.py` e `traffic.py` sono rispettivamente a 83,94% e 81,43%.
`server.py` comprende il launcher e gli ingressi HTTP. L'ambiente filtrato
dei worker desktop lascia `worker.py` e `discovery.py` fuori dalla misura.
Le prove browser, gli ingressi HTTP e i casi di rollback completano
la verifica di quei percorsi.

Sul test sintetico da 250 run, l'ingresso `/api/history` restituisce
101 righe includendo il run più vecchio richiesto per ID. La mediana locale
è 0,285 ms dopo un riscaldamento e cinque ripetizioni. Il dato misura
la dispatch Python e l'accesso SQLite locale.

Il gate core ha registrato 489 test e 97,22% nell'ambiente dedicato.
La misura Chromium ha usato il checkout `a31c9d0` con albero identico a
`e91829a`. Dopo un riscaldamento e cinque esecuzioni del percorso
`tests/browser/desktop.cjs` sullo stesso Mac, le mediane su 1.000
asserzioni sono 107,9 ms per importazione e apertura, 1,7 ms per il
filtro e 32,7 ms per il dettaglio. Il filtro varia da 1,7 a 34,0 ms.
I singoli risultati sono in `perf-0.log`–`perf-5.log`.

## M1 e M2

Il percorso breve browser si ripete con
`ENDNEXT_ENGINE=chromium ENDNEXT_BROWSER_FLOW=first-run node tests/browser/desktop.cjs`.
A 375 px il test apre l'esempio e l'import con Invio e controlla il focus
sul file. Dopo l'import di contratto e risposta, riavvia l'app e riapre
lo stesso risultato dal progetto recente.

La prova mirata desktop con `pytest tests/test_desktop.py -k 'traffic or postman or har_preview or legacy_captures'`
copre riserializzazione, riordino, conferma sui byte esatti, doppio invio,
rollback di scelta invalida e archivio con nomi precedenti. Su HAR e Postman
la variazione di `/quantity` compare con lo stesso nome di caso e la
correzione la risolve. Il percorso browser completo verifica entrambi gli
aggiornamenti selezionando il caso nell'anteprima.
La prova `legacy-traffic-proof.py` ha preparato casi e baseline su
`a31c9d0`, poi ha riaperto lo stesso archivio sulla candidata e aggiornato
un caso per formato. Entrambi i confronti hanno mantenuto il nome precedente
e mostrato il nuovo finding su `/quantity`.

Al riesame M2, le prove confermavano il perimetro del primo incremento.
Le 60–94 ore residue del piano erano una stima per il lavoro tecnico umano
M3–M6. Il tempo dei collaudi automatici e l'attesa di runner e partecipanti
non sono misure di quell'impegno.

## M3

`pytest tests/test_contract_comparison.py tests/test_action.py` verifica
il percorso CLI e l'ingresso desktop su JSON 3.0/3.1 e YAML. Una route
`/health` senza osservazione risulta rimossa e una 404 dichiarata
risulta senza osservazione. L'output distingue anche casi non selezionati,
casi incompleti, fallback, wildcard, risposte senza body e revisioni
discordanti. Chromium legge lo stesso inventario da Runs.

## M4

`pytest tests/test_ci_exports.py tests/test_action.py` verifica il driver Git
su revisioni sintetiche PASS, FAIL, incompleta, mista e baseline assente,
e la retrocompatibilità degli input della Action. La prova locale dello
step composito ha scritto l'inventario con `/health` rimossa e mantenuto
exit 0 per il diff della risposta. Il workflow completo richiede GitHub
Actions nel repository che adotta la ricetta.

`junitparser` 4.0.2 ha letto l'XML del caso misto, con il fallimento e la
fixture mancante. L'export SARIF con posizione è valido con lo schema
OASIS 2.1.0. I test verificano il metodo su JSON e YAML, il digest
discordante, il file spostato e un report v1 senza digest.

## M5

`pytest tests/test_desktop_archive.py` verifica 106 progetti e 252 run,
inserimenti durante la paginazione, isolamento fra progetti,
ricerca per data e operazione e baseline oltre il limite storico.
Una scrittura WAL in corso rimane fuori dalla snapshot finché è
senza commit. Copia e ripristino conservano finding e scadenza,
migrano l'archivio v1 e lasciano utilizzabili sorgente e ultimo
backup in caso di interruzione, corruzione o schema futuro.

Chromium apre il risultato nella copia ripristinata dal percorso
Home, backup, ripristino e avvio su una directory indipendente.
La ricerca delle operazioni usa i metadati dei run che la registrano.

## M6

### Codice e compatibilità

Ruff, controllo formattazione e mypy strict passano da Python 3.12.13.
`python -m pytest --cov --cov-report=term-missing --cov-report=xml` ha
eseguito **505 test**, con **96,96%** di copertura core su soglia **96%**.
Il comando desktop separato di `.github/workflows/main-ci.yml` ha
eseguito **60 test** e raggiunto **73,12%** su soglia **70%**.
Le prove finali mirate hanno aggiunto il rollback al limite di import
e l'abbandono dell'anteprima senza scritture. Le prove dell'archivio
esercitano errori di validazione e interruzioni durante la copia.
I report di copertura indicano i rami ancora scoperti.

`actionlint` 1.7.12 ha verificato Main CI, il workflow Windows e
l'esempio per la PR. `pip-audit` 2.10.1 in modalità strict ha
controllato 51 dipendenze senza segnalare vulnerabilità note.
La suite M0 rieseguita su candidata ha mantenuto invariati 33 artefatti,
compresa la tabella dei 24 esiti CLI. La sola differenza funzionale nel
corpus è attesa. HAR e Postman importano 2 casi, poi 0 sullo stesso file
e 0 sul file riserializzato. Lo storico di 250 run ha mantenuto
l'apertura del risultato più vecchio per ID e la stessa risposta API
da 101 righe.

### Browser e tempi

Su macOS, Chromium 159 ha verificato `node tests/browser/desktop.cjs`
e `node tests/browser/dashboard.cjs`. Il percorso completo ha superato
la prova di resilienza su loopback, la riapertura v1 e la matrice a
375, 768 e 1440 px, zoom 200% e temi chiaro e scuro. Il percorso
`ENDNEXT_BROWSER_FLOW=first-run` ha riaperto il risultato dopo una
seconda visita e su una copia ripristinata. Test da tastiera e
controlli di accessibilità fanno parte dei percorsi.

WebKit 27.2 ha superato il percorso critico desktop con ripristino
e il dashboard offline su Ubuntu 24.04 arm64. La prova ha usato
`mcr.microsoft.com/playwright:v1.65.2-noble`, digest
`sha256:d25b33f3d4d72b7cdc149823ebe8ced8df5d9cd2ceb543cfc92e1bfac071d2e5`,
Node 26.14.0 e Python 3.12.3. Main CI fissa Node 26.13.0,
Python 3.12.13 e Playwright 1.65.2 e prevede un job per motore
su Ubuntu 24.04. L'esecuzione ospitata è ancora da osservare.

| Mediana dopo un riscaldamento e cinque ripetizioni | Main | Candidata |
| --- | ---: | ---: |
| Importazione e apertura, 1.000 asserzioni | 107,9 ms | 108,1 ms |
| Aggiornamento del filtro nel smoke | 1,7 ms | 19,8 ms |
| Apertura del dettaglio | 32,7 ms | 33,3 ms |
| API dello storico, 250 run con apertura per ID | 0,285 ms | 0,330 ms |

Il filtro ha superato la soglia d'indagine del 20%. Nello stesso processo
Chromium, 15 campioni per revisione in alternanza hanno dato 1,4 ms
per la gestione sincrona dell'input su entrambe le versioni. Aspettando
due frame, le mediane erano 33,3 e 33,4 ms. L'aumento del smoke
iniziale non si è riprodotto nella prova controllata.

### Distribuzione e adozione

La revisione dei pacchetti è `7424461336ec92592d79965a71c1082271b07e0c`.
`18ae68f` aggiorna solo il workflow e i collaudi. Wheel e sdist
sono stati installati separatamente in directory vuote. Entrambi
hanno eseguito i quickstart del README, rilevato `/quantity`
con exit 1 e prodotto un HTML autonomo.
Il bundle macOS arm64 estratto ha superato `codesign --verify --deep --strict`
e le prove browser con archivio vuoto, ripristinato e v1. La firma è **ad hoc**.

Gli artefatti locali sono in `output/maturity-2026-12-05` accanto
ai worktree. `REVISION` identifica il sorgente e
`shasum -a 256 -c SHA256SUMS` ha verificato tutti e quattro gli archivi.
La cartella `evidence` contiene log, coperture, report di confronto
e campioni dei tempi. Il [kit per i due team](PILOT.md) include fixture,
due schede vuote e la prova sintetica della regressione con fixture
mancante, verificata sulla wheel della candidata.

- **Windows e GitHub Actions.** Il workflow **Windows desktop package** è
  verde sui runner ospitati dal 4 dicembre 2026 (windows-2025). Dal 19
  dicembre prova anche Windows PowerShell 5.1, file marcati come scaricati,
  protocollo `endnext://`, aggiornamento sopra un'app in esecuzione e
  percorsi non ASCII. Restano da provare su una macchina reale SmartScreen,
  Smart App Control e Defender con eseguibili non firmati. Il risultato
  Windows sul commit storico resta nella [matrice di supporto](SUPPORT.md).
- **Distribuzione pubblica.** Restano la decisione del maintainer e,
  per macOS, identità Developer ID autorizzata, notarizzazione e
  verifica Gatekeeper.
- **Adozione.** Nessun esito dei partecipanti è stato raccolto.
  L'issue #29 richiede due prove reali, con tempi per il primo verdetto
  e la diagnosi in PR.
