# Verifica del piano EndNext

## Ricognizione su `b612acc`

La base è `origin/main` dopo la PR #39. Le prove usano soltanto dati sintetici.
Le misure sono tecniche. Il lavoro con persone e team indipendenti rimane nella
issue #29.

| Tappa | Comportamento atteso e ingresso | Prova di partenza ed esito |
| --- | --- | --- |
| 1. Seconda visita e condivisione | Recent projects ricorda la variazione e apre la prova. Runs cerca il riferimento compatibile e copia un riepilogo autonomo. | `tests/browser/desktop.cjs` su Chromium ha provato esempio, lettura v1, copia, prima proposta, riavvio, rilancio singolo e HTML offline. La home mostra l'ultima esecuzione. La ricerca si ferma dopo il primo candidato respinto. Mancano stato della variazione e indirizzo locale stabile. |
| 2. Errori di schema | Check, Runs, HTML e CI mostrano tre difformità indipendenti nella stessa risposta, con identità stabili. | `Contract._check_body` sceglie un solo errore. `baseline._checks` rifiuta più asserzioni con lo stesso identificativo di controllo. La prova dei tre errori richiede una decisione sulla compatibilità della issue #24. |
| 3. Ingresso da file | Import con anteprima e conferma per HAR e Postman. OpenAPI 3.0 e 3.1 arrivano a un esito offline. | `endnext inspect examples/items.openapi.json` ha letto OpenAPI 3.1. Chromium ha completato il percorso offline esistente. `Contract.load` rifiuta 3.0. Desktop accetta contratto, osservazione EndNext e suite, senza lettori HAR o Postman. |
| 4. Resilienza reale | Da Resilience si avvia la misura autorizzata, si riprende la sessione, si correla e si libera la porta. | La prova misurata del browser ha verificato proxy, avvio di un caso da Operations, ritorno, misura, valutazione, correlazione, artefatto incompatibile e rilascio della porta. Il tragitto attraversa Operations e Runs. |
| 5. Strumenti di revisione | CLI e CI producono SARIF con identità, provenienza e lo stesso esito del desktop. | `endnext --help` offre report, diff e dashboard autonomi. La GitHub Action pubblica già evidenze JSON e sintesi. Manca SARIF. |
| 6. Distribuzione | I pacchetti macOS e Windows si aprono fuori dal checkout, a vuoto e su dati esistenti. | Lo script macOS esistente firma ad hoc e verifica la firma. I risultati storici sono in `DESKTOP.md`. Il servizio desktop importa `fcntl` e apre il browser con `/usr/bin/open`. CI Windows verifica la CLI offline. |
| 7. Estensioni | Ciascuna estensione ha un ingresso offline o opzionale, esempio e prova di integrazione. | Il catalogo CLI e gli ingressi desktop offrono la sintesi deterministica e il percorso HTTP. Nel codice applicativo mancano provider di spiegazione, interfaccia plugin, GraphQL, gRPC, import operativo e condivisione con accesso revocabile. |
| 8. Verifica e consegna | Gate, browser, artefatti, archivio preesistente e benchmark ripetuti in condizioni comparabili. | Il browser Chromium 159.0.8154.6 ha misurato 110,2 ms per importazione e apertura, 34,5 ms per il filtro e 32,6 ms per il dettaglio su 1.000 asserzioni. La prima esecuzione WebKit non è partita per un runtime mancante. |

Il gate iniziale pytest ha superato 437 test con coverage combinata del 98,09%.

## Matrice di consegna

| Tappa e funzione disponibile | Ingresso | Prova ed esito | Commit | Artefatto |
| --- | --- | --- | --- | --- |
| 1. Storico, riferimento e condivisione | Recent projects, Runs, Copy summary | **Verificato.** A rileva un problema, B esegue un altro controllo, C risolve A. Una difformità successiva su B lascia A visibile fino a C. La ricerca scarta il riferimento incompatibile. Chromium copia i dati consentiti, riapre la prova dopo il riavvio su una porta diversa e gestisce un progetto indisponibile. | `4af99e7`, `4f3e07f`, `1a65091`, `a30aa14` | `macos-package.log`, `EndNext-synthetic-findings.html` |
| 2. Più difformità di schema | Check, Runs, HTML autonomo, confronto CLI e GitHub Action | **Verificato.** Tre difformità conservano le identità dopo il riordino. La correzione risolve un solo finding. L'eccezione resta singola. Le baseline v1 e v2 sono leggibili. Le prove coprono limite, troncamento e omessa esposizione dei nomi dinamici. | `bf41db1`, `72a4d0e`, `a445df6` | [Decisione tecnica](SCHEMA_FINDING_IDENTITIES.md), `EndNext-synthetic-findings.html` |
| 3. Import offline e OpenAPI 3.0 | Import OpenAPI file, Import / Export, Review offline suite | **Verificato.** Chromium importa HAR e Postman fino al risultato. Pytest copre abbinamento ambiguo, file malformato, richiesta senza risposta, dati sensibili e riapertura. La CLI verifica riferimenti locali, `nullable`, `writeOnly`, limite esclusivo e diagnostica 3.0. | `0d92e0f`, `5d7b715`, `6cfd97d` | `examples/items.har`, `examples/items.postman_collection.json`, `examples/items.openapi30.json` |
| 4. Resilienza reale | Resilience → Measure a real client | **Verificato.** Scenario, proxy, GET autorizzato, misura, valutazione e correlazione nella stessa schermata. Chromium verifica ritorno alla misura e rilascio della porta. Pytest copre annullamento, HTTP 503 e artefatti incompatibili. | `659c9b1` | `macos-package.log`, `macos-package/chromium-measured.png` |
| 5. SARIF | Runs → Export evidence → SARIF, `endnext report --format sarif` | **Verificato.** CLI, desktop e HTML riportano le stesse difformità. Il file con cinque risultati, un'eccezione e un controllo incompleto è valido secondo lo schema OASIS 2.1.0. La guida documenta la generazione in GitHub Actions. | `51a7e78`, `a445df6` | `EndNext-synthetic-findings.sarif` |
| 6. Pacchetti desktop | EndNext.app, launcher e installer Windows | **macOS ad hoc verificato.** `codesign` sulla copia estratta, Chromium fuori dal checkout, archivio vuoto e riapertura di un archivio v1. **Firma Developer ID e notarizzazione bloccate.** Servono certificato e profilo Apple autorizzato. **Windows implementato, da verificare sul runner.** Il push richiesto per attivarlo è stato respinto dalla revisione automatica e richiede autorizzazione esplicita. | `0104b93` | `EndNext-macOS-arm64.zip`, [guida ai pacchetti](DESKTOP_PACKAGING.md), `.github/workflows/desktop-windows.yml` |
| 7. Estensioni locali | `explain`, `plugin`, `graphql`, `grpc`, `telemetry`, `share` | **Verificato.** Preview AI e fallback, regola installata e disabilitata, casi conformi/difformi/incompleti GraphQL e gRPC, correlazione OTLP con e senza risorse, lettura autorizzata, revoca e isolamento tra progetti. | `7e5b52d`, `77efd64`, `f064f33` | [Esempi ripetibili](EXTENSIONS.md), `tests/test_extensions.py` |
| 8. Integrazione e consegna | CLI e desktop dal pacchetto estratto | **Verificato in Chromium.** 488 test pytest, coverage 97,25%, Ruff e mypy strict. Tastiera, focus, axe, temi e layout a 375, 768 e 1440 px. Wheel e sdist installati in ambienti separati fuori dal checkout. **WebKit da verificare.** Il processo 27.2 chiude il contesto all'apertura della pagina in questo ambiente. | Revisione applicativa `a445df6` | `pytest.log`, `coverage.xml`, `macos-package/matrix/`, `python-install.log`, `SHA256SUMS` |

I pacchetti, i log, gli screenshot e gli altri file generati sono nella cartella
`output/verification` accanto ai checkout. I risultati riguardano verifiche
automatiche con dati sintetici. Le prove con persone e team indipendenti
rimangono nella issue #29.

## Benchmark su 1.000 asserzioni

Misure del 3 e 4 dicembre 2026 con Chromium 159.0.8154.6 sullo stesso Mac arm64,
con lo stesso insieme sintetico di 250 casi. Le prime due righe usano
l'ingresso da sorgente. La terza documenta il bundle estratto.

| Revisione e modalità | Importazione e apertura | Filtro | Dettaglio |
| --- | ---: | ---: | ---: |
| `b612acc`, sorgente | 122,9 ms | 2,1 ms | 33,2 ms |
| `a445df6`, sorgente | 107,6 ms | 2,2 ms | 33,5 ms |
| `a445df6`, bundle macOS estratto | 108,3 ms | 21,3 ms | 33,4 ms |

Nella prova da sorgente, l'importazione e l'apertura hanno impiegato 15,3 ms
in meno. Il filtro e l'apertura del dettaglio sono rimasti entro 0,3 ms dai
valori di partenza. I risultati sono singole misure per modalità. I log sono
`browser-baseline.log`, `browser-final.log` e `macos-package.log`.
