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

## Incrementi verificati

| Tappa | Ingresso e prova | Esito |
| --- | --- | --- |
| 1. Ricerca del riferimento | Runs propone il primo risultato utilizzabile. `test_reference_search_skips_incompatible_case_identity` esegue tre suite con lo stesso nome di caso, scarta l'operazione intermedia incompatibile, poi conferma il riferimento e verifica quattro controlli confrontabili. | Due prove desktop mirate passate. Mypy strict, sintassi JavaScript e controllo diff passati. |
| 1. Ultima variazione | Recent projects mantiene l'esecuzione che ha rilevato il problema e la collega da tastiera. `test_recent_retains_failure_until_the_same_check_passes` registra A difforme, B su un'altra operazione e C conforme sul controllo di A. | Desktop e Chromium passati. |
| 1. Condivisione | Runs e lettore dalla home copiano un riepilogo dai metadati e scaricano HTML autonomo. La prova Chromium simula appunti indisponibili, controlla il testo e riapre il collegamento dal launcher Python dopo il riavvio, con la porta precedente occupata. | Chromium passato. Bundle macOS firmato ad hoc con registrazione dello schema URI. |
| 2. Identità e più difformità | Check, Runs, HTML autonomo e confronto CI. La prova CLI in `test_diff.py` produce tre finding, cambia ordine, ripara solo `/quantity`, applica un'eccezione isolata e confronta una baseline v1. Un secondo test verifica il limite con 40 errori e il codice 2 quando il confronto è incompleto. | Entrambe le prove CLI passate. Gate pytest 448 test passati e coverage 97,25%. |
| 3. HAR | Import / Export → Preview HAR → Save archive cases → Review offline suite. `test_har_preview_resolves_ambiguity_and_keeps_private_data_out` verifica file malformato, conferma, associazione, mancata risposta, dati sensibili e riapertura. | Prova di integrazione e Chromium passati. Esempio `examples/items.har`. |
| 3. Postman | Import / Export → Preview collection → Save collection cases → Review offline suite. `test_postman_import_uses_saved_examples_and_leaves_request_only_cases_incomplete` verifica esempi, richieste da completare, script e autenticazione esclusi, riapertura. | Prove di integrazione e Chromium passate. Esempio `examples/items.postman_collection.json`. |
| 3. OpenAPI 3.0 | Import OpenAPI file, Inspect e Check. `test_openapi_30_response_semantics_and_local_request_references` verifica schema di richiesta distinto, riferimenti locali, `nullable`, limite esclusivo, `writeOnly` e diagnostica per un costrutto 3.1. | Otto prove CLI mirate e Chromium passati. Esempio `examples/items.openapi30.json`. |
| 4. Misura reale | Resilience → Measure a real client → Start proxy → Measure client request → Assess client → Correlate. Chromium ha misurato il client sintetico, è tornato alla schermata, ha rifiutato un artefatto incompatibile e ha verificato il rilascio della porta dopo il completamento e dopo l'arresto manuale. Pytest ha ripetuto il percorso con esito HTTP 503 e annullamento della richiesta con rilascio della porta. | Chromium e prove pytest mirate passati. |
| 5. SARIF | Runs → Export evidence → SARIF e `endnext report --format sarif`. `test_schema_findings_keep_separate_identity_across_cli_html_and_exceptions` confronta identità, eccezione e verifica incompleta. | Prova CLI passata. `EndNext-synthetic-findings.sarif` con cinque risultati validato contro lo schema OASIS 2.1.0. |
