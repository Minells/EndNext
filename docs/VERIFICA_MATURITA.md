# Verifica del piano di maturità

La base applicativa è `origin/main` a `e91829aee3f8d25eb3ca5fa14a35b1baecb1af08`.
Tutte le prove tecniche locali usano dati sintetici. Le osservazioni
dei partecipanti saranno raccolte con il protocollo della
[issue #29](https://github.com/Minells/EndNext/issues/29).

| Tappa | Revisione, ingresso e piattaforma | Esito |
| --- | --- | --- |
| M0 · Compatibilità | `e91829a`, CLI isolata, API desktop e Chromium 159.0.8154.6 su macOS 26.4.1 arm64 | Lettori v1/v2/v3, diff v1, codici 0/1/2, HTML offline e copia di archivio v1 verificati. WebKit 27.2 chiude il contesto alla prima pagina su questo host. |
| M1 · Primo percorso | `a1ad284`, Chromium 159.0.8154.6 e wheel macOS arm64 | Esempio, risposta propria e seconda visita da archivio nuovo. I due quickstart del README sono passati da wheel, in una directory senza checkout. |
| M2 · Reimportazione | `f3371c6`, pytest desktop e Chromium macOS arm64 | Due casi conservati su HAR e Postman. Regressione e risoluzione sullo stesso caso. |
| M3 · Contratti e osservazioni | `8c7e401`, CLI, API desktop e Chromium macOS arm64 | Route rimossa e status dichiarato senza osservazione. L'inventario si aggiunge al riepilogo Action e il diff conserva il proprio esito. |
| M4 · Evidenza nella PR | `fe24576`, driver Git, step Action e parser locali su macOS arm64 | Provenienza base, cinque esiti della ricetta, JUnit e SARIF 2.1.0 verificati. Il workflow ospitato richiede un'esecuzione autorizzata. |
| M5 · Storico e ripristino | Da verificare | |
| M6 · Candidata e pilota | Da verificare | |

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
