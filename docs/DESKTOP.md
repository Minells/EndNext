# EndNext Desktop

## Matrice di accettazione

| Tappa | Capacità o opzione | Azione nella UI | Modulo | Prova di accettazione | Stato |
| --- | --- | --- | --- | --- | --- |
| T0 | Installazione e riapertura macOS | Aprire EndNext dal Finder | launcher desktop | Bundle spostato, dati vuoti, browser aperto, seconda apertura | Avvio e riapertura della copia estratta su macOS arm64. |
| T1 | Inventario, caso ed evidenza | Filtrare, aprire caso, raggiungere un campo e tornare | desktop, dashboard | Tastiera, focus, temi, zoom, 375/768/1440 px | Chromium e WebKit, axe, focus di ritorno, zoom e screenshot. |
| T2 | Discovery e inventario | Connettere URL di servizio, docs, schema; importare contratto | transport, contract | Standard, prefisso, diretto, irraggiungibile, 3.0, offline | Demo browser e `test_discovery_prefixed_docs_refresh_offline_import_and_v1`. |
| T3 | Piano, parametri e intento | Rivedere casi, provenienza, status e dati mancanti | planner | Un GET pronto mentre un altro attende ID; ambiguità di status | Prima visita browser e `test_live_preflight_budget_cancel_and_scoped_credentials`. |
| T3 | Scopo, selezione, budget, profili | Approvare perimetro, regolare budget, scegliere profilo e fornire credenziale | policy, scan, transport | Parità CLI, budget 0/1, profilo assente, nessuna credenziale negli artefatti | Approvazione vincolata al piano, budget 0, credenziale sintetica e un solo invio dopo doppio submit. |
| T3 | Lavori asincroni e parziali | Avviare, ricaricare pagina, annullare | desktop, scan | Doppio invio, risultato parziale, riavvio e recupero | Checkpoint di un caso conservato dopo annullamento. La seconda visita riapre lo stesso archivio. |
| T4 | Storico, v1/v2 e baseline | Scegliere baseline e aprire la differenza | reporting, baseline | /quantity dopo riavvio, caso mancante, zero confrontabili, v1 senza copertura | Seconda visita browser, import v1 e baseline a zero confrontabili in pytest. |
| T4 | Eccezioni e contratto | Aggiungere eccezione motivata e ricaricare lo schema | exceptions, baseline, contract | Eccezione attiva e scaduta; caso da rivedere dopo modifica | Refresh e impronta della revisione precedente. Eccezione attiva e scaduta in pytest. |
| T4 | Confronto, copertura e export | Rieseguire un caso; salvare report e HTML | reporting, baseline, dashboard | Atteso/osservato, scope singolo, HTML offline, formati CLI | Riesecuzione singola, campo e tipi, HTML aperto dal browser in modalità offline. |
| T5 | Fixture, check e suite | Comporre o importare osservazione e avviare suite | api_v1, suite, inputs | Corpus, body e media, accesso e cache, fixture mancante | Corpus Django Ninja, corpus FastAPI, caso mancante, check singolo e suite in pytest. |
| T5 | Cattura HTTPX e parità offline | Associare una risposta già osservata, esportare e reimportare | httpx_adapter, suite | POST osservato senza invio; consenso e provenienza | Cattura sintetica POST con `capture_response`, consenso, export e reimport in pytest. |
| T6 | Editor, generazione e simulazione | Comporre scenario, scegliere seed, visualizzare sequenza e simulare | resilience_scenario, resilience | Seed ripetibile, single/retry, input incompatibile | Generazione con seed 42 in browser. Seed oltre 2⁵³ e replay deterministico in pytest. |
| T6 | Proxy e misura reale | Avviare proxy, associare misura/trace, arrestare | resilience_proxy, resilience_evidence, scan | Demo misurato, trace incompatibile e rilascio porta | Misura del demo e timeout del proxy collaudati. Trace incompatibile e arresto manuale con rilascio porta provati. |
| T6 | Correlazione | Collegare run live e assessment | correlation | Corrispondenza reale e identificativi incompatibili | Correlazione misurata da Chromium e `test_resilience_editor_seed_measurement_assessment_correlation`. |
| T7 | Gate e prestazioni | Completare due visite e sessione offline | CI, launcher, desktop | Installazione pulita, ≥1.000 asserzioni, screenshot e gate invariati | Bundle estratto e firmato ad hoc, gate locali e misure su 1.000 asserzioni. |

## Registro di esecuzione

| Tappa | Risultato, verifiche e punto di ripresa |
| --- | --- |
| T0 | Base `c1d7a50`, checkout pulito. 430 test, branch coverage 98,13%, Ruff, mypy strict e dashboard Chromium/WebKit. Check positivo, negativo, suite mista e diff riprodotti. Primo avvio fuori checkout. |
| T1 | Layout a colonne su desktop e impilato a 375 px, con token e font ufficiali. Screenshot in `dist/desktop/screenshots`. Focus di ritorno, reflow e audit axe verificati. |
| T2 | La GUI collega `/docs`, URL diretto e file locale. Test su guida sotto prefisso, porta chiusa, OpenAPI 3.0 e cambio versione. Il progetto riaperto mantiene inventario e casi. |
| T3 | Primo GET con caso in attesa di ID. Parametro approvato dalla UI, pianificazione, richiesta live, budget esaurito, credenziale assente e doppio avvio. Evidenza parziale salvata dopo annullamento. |
| T4 | Dopo riavvio, confronto sulla baseline esplicita e nuovo errore `/quantity` da integer a string. Rilancio ristretto, file HTML aperto senza rete, v1 e confronto incompatibile. |
| T5 | Sessione offline browser su Django Ninja. Fixture POST HTTPX, corpus FastAPI, check singolo, suite mista e round trip del bundle in pytest. |
| T6 | Editor, generazione con seed e simulazione via GUI. Demo misurato in Chromium con 3 tentativi, stato 200, valutazione, correlazione e porta liberata. Trace e misura incompatibili provati in pytest. |
| T7 | Build firmata ad hoc e prova da una copia estratta in una directory nuova. Entrambe le visite da Chromium e WebKit. Verificati wheel e sdist in ambienti separati e dashboard autonoma aperta offline. |

## Decisioni

Il servizio e la UI condividono l’origine su loopback. Il launcher macOS apre il browser di sistema e il bundle incorpora Python. La distribuzione di CLI e API Python mantiene gli ingressi esistenti.

## Avviare EndNext

Aprire `dist/desktop/EndNext.app` dal Finder. Per spostare l'app usare il bundle completo o estrarre `EndNext-macOS-arm64.zip` e aprire `EndNext.app`. Il browser di sistema è l'interfaccia. Dal Dock o dal menu EndNext, **Open EndNext** riapre la finestra corrente. **Quit EndNext** arresta il servizio locale.

L'artefatto di questa sessione è per macOS su Apple Silicon, con firma ad hoc per la consegna locale. Python e le dipendenze sono incorporati. L'archivio dei progetti si trova in `~/Library/Application Support/EndNext`.

### Prima visita

1. Avviare la propria API. In EndNext usare **Connect an API** con la radice del servizio, l'indirizzo della documentazione Swagger o l'URL diretto dello schema. Il servizio deve essere in loopback con porta esplicita. Per un contratto su disco scegliere **Use a schema URL or import a file**.
2. In **Operations**, controllare inventario e risposte dichiarate. Il caso iniziale è proposto per le operazioni GET. Esaminare i valori degli esempi e confermare solo quelli che corrispondono a risorse disponibili. Se il contratto dichiara più esiti positivi, impostare quello previsto per il caso.
3. Selezionare **Review live run**. Controllare destinazione, richieste, casi saltati e budget. Autorizzare il perimetro e avviare. **Runs** indica le verifiche eseguite, gli skip e le operazioni in attesa di evidenza.

### Seconda visita

1. In **Runs**, aprire una verifica di riferimento e scegliere **Use as baseline**. Dopo una modifica alla propria API, aprire il progetto da **Recent projects**. **Run again** riporta alla verifica della selezione precedente.
2. Aprire la nuova esecuzione. **Baseline comparison** rende disponibili i cambiamenti per caso e regola. Per un errore di tipo, il percorso del campo collega il tipo atteso e quello osservato.
3. **Review single-case rerun** esegue solo quel caso con una nuova autorizzazione. Il riepilogo mostra il perimetro e il numero di asserzioni confrontabili. Per condividere un risultato usare **Download export**. L'HTML si apre anche senza rete.

Per riprodurre le due visite con i dati sintetici del repository, avviare il servizio demo:

```sh
python3 examples/desktop_demo.py --regression-file /tmp/endnext-demo-regression
```

Collegare `http://127.0.0.1:8000/docs`. Verificare `GET /items`, quindi completare `GET /items/{id}` con `sample` e scegliere la nuova esecuzione come baseline. Creare il file indicato con `touch /tmp/endnext-demo-regression`. Il servizio restituisce una stringa nel campo `/quantity` dal momento in cui il file esiste. Riaprire l'app e ripetere. I comandi qui avviano e modificano il solo servizio sintetico, come farebbe il proprietario di un'API reale.

### Suite offline, catture e resilienza

- Importare un contratto fuori rete o aprire un progetto esistente. In **Operations**, **Add offline case** accetta una risposta da file o da editor. Si possono indicare stato e tipo del body, aspettative di accesso e cache. Una fixture mancante resta un caso del piano.
- In **Project settings**, **Attach captured response** associa una fixture al metodo e al path dichiarati. Richiede il consenso perché il progetto conserva il body. L'adattatore Python esistente può produrre la fixture da un oggetto `httpx.Response` già ottenuto. [Esempio del corpus](../examples/capture_framework_corpus.py) · [API Python](PYTHON_API.md)
- **Import offline suite** accetta il bundle GUI oppure una suite TOML esistente e i suoi file. **Export offline bundle** include configurazione e fixture. Gli export in **Runs** contengono le evidenze elaborate dal motore.
- In **Resilience**, preparare uno scenario o scegliere un template e un seed. **Simulate scenario** prova il client sintetico. Per una misura reale, avviare il proxy con un upstream locale autorizzato e configurare il client esterno con l'indirizzo mostrato. In **Operations**, associare al proxy un singolo caso live. Tornare a **Resilience** per collegare la misura selezionata, valutarla e correlare il report dello scan con quello del proxy. È possibile allegare trace e misura già esistenti.

## Costruzione e collaudo locale

Da un ambiente di sviluppo che contiene EndNext, installare il build tool `pyinstaller==6.22.3` e usare `desktop/build-macos.sh` con Xcode Command Line Tools. `ENDNEXT_BUILD_PYTHON` permette di scegliere un interprete con EndNext installato. Il bundle viene firmato ad hoc e il comando verifica la firma.

```sh
.venv/bin/python -m ruff check src tests desktop examples/desktop_demo.py
.venv/bin/python -m ruff format --check src tests desktop examples/desktop_demo.py
.venv/bin/python -m mypy
.venv/bin/python -m pytest --cov --cov-report=term-missing --cov-report=xml
```

I test desktop con server sintetici richiedono accesso locale a loopback. Per i collaudi di interfaccia, usare Playwright e axe come descritto in [CONTRIBUTING.md](../CONTRIBUTING.md), poi eseguire `node tests/browser/desktop.cjs`. Per il bundle, impostare `ENDNEXT_DESKTOP` al percorso interno `Contents/MacOS/EndNext` del bundle copiato fuori dal checkout. `ENDNEXT_SCREENSHOTS` sceglie dove conservare le schermate.

## Decisioni e limiti

- L'interfaccia è in inglese come la dashboard. I font distribuiti sono Instrument Sans e IBM Plex Mono in WOFF2, con licenze SIL OFL e fallback di sistema. Il simbolo del bundle deriva dall'SVG ufficiale. Nei dettagli, le colonne atteso e osservato passano a una sequenza verticale sulle finestre strette.
- SQLite conserva revisioni del contratto, progetti, configurazione, casi, storico e baseline. I worker sono processi terminabili. Lo scan registra un checkpoint dopo ciascun caso concluso per riprendere le evidenze dopo un'interruzione. La finestra può riagganciarsi a un lavoro in corso.
- Le richieste alla UI richiedono Host, origine e sessione locali. I casi live richiedono approvazione del piano corrente. I profili bearer sono legati al progetto e all'origine. I valori rimangono in memoria e sono consegnati soltanto al worker autorizzato. Il trasporto mantiene TLS, limiti, budget e policy GET del motore.
- Il trasporto è limitato a loopback e la discovery riconosce configurazioni Swagger statiche. Per documentazione con discovery dinamica usare un URL di schema o un file. I non-GET usano osservazioni offline. La configurazione del client dipendente resta a carico del proprietario del servizio.
- Fonti e comandi CLI, dashboard autonoma e compatibilità Python mantengono i rispettivi ingressi. L'accesso GUI della consegna è stato provato su macOS Apple Silicon. I runner GitHub ospitati, macOS Intel, il launcher Windows e una sessione con persone non sono stati verificati in questa sessione.

## Esiti di consegna

| Verifica | Esito locale |
| --- | --- |
| Gate del motore | 435 test passati. Branch coverage di `endnext` 98,03% con soglia invariata del 96%. Ruff, format e mypy strict passano anche per il codice desktop. |
| Parità | Sul GET del demo, il report GUI coincide con la CLI a parità di selezione e revisione, salvo il distinto ID di esecuzione. L'HTML delle stesse evidenze è identico. |
| Packaging | Wheel e sdist installati in ambienti separati. Smoke test CLI di inspect, check, report, diff e dashboard. ZIP estratto in directory nuova e firma verificata. Avvio e riapertura via LaunchServices. |
| Browser | Chromium 159.0.8154.6 e WebKit 27.2 sullo ZIP estratto. Due visite, sessione offline, export autonomo, layout 375/768/1440, zoom 200%, focus e axe. Catena misurata di resilienza anche dalla GUI in Chromium. |
| Prestazioni | 1.000 asserzioni, 250 casi. Chromium ha impiegato 106,7 ms per importazione e apertura, 22,7 ms per filtro e 32,8 ms per il dettaglio. WebKit ha impiegato rispettivamente 117,1, 15,0 e 33,0 ms. Mac arm64 con macOS 26.4.1. |
| ZIP | `EndNext-macOS-arm64.zip`, SHA-256 `00f33a19acee43e6839177ccd1e3ed3ea93e38efcbb76ee889a866d946f91c76`. |
