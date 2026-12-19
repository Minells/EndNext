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
| T5 | Cattura HTTPX e parità offline | Usare **Attach response** dall’operazione, esportare e reimportare la suite | httpx_adapter, suite | POST osservato senza invio; consenso e provenienza | Cattura sintetica POST con `capture_response`, consenso, export e reimport in pytest. |
| T6 | Editor, generazione e simulazione | Comporre scenario, scegliere seed, visualizzare sequenza e simulare | resilience_scenario, resilience | Seed ripetibile, single/retry, input incompatibile | Generazione con seed 42 in browser. Seed oltre 2⁵³ e replay deterministico in pytest. |
| T6 | Proxy e misura reale | Avviare proxy, associare misura/trace, arrestare | resilience_proxy, resilience_evidence, scan | Demo misurato, trace incompatibile e rilascio porta | Misura del demo e timeout del proxy collaudati. Trace incompatibile e arresto manuale con rilascio porta provati. |
| T6 | Correlazione | Collegare run live e assessment | correlation | Corrispondenza reale e identificativi incompatibili | Correlazione misurata da Chromium e WebKit e `test_resilience_editor_seed_measurement_assessment_correlation`. |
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

1. In **Connect an API** inserire nel campo **Local service URL** la radice del
   servizio, l'indirizzo Swagger o l'URL dello schema. Il servizio deve essere
   in loopback con porta esplicita. Dopo un errore, **Use explicit schema URL**
   conserva l'indirizzo e permette di correggerlo. Per lavorare da disco usare
   **Import OpenAPI file** con un contratto OpenAPI 3.0.x o 3.1.x. Il progetto
   mostra la versione riconosciuta e usa le regole del contratto scelto.
2. In **Operations**, il filtro aggiorna inventario e dettaglio mantenendo
   la selezione dei casi. Leggere lo stato sotto ogni operazione. Per il demo,
   **Set item ID** apre il caso sul campo da completare. Le risposte e le
   dichiarazioni di sicurezza si trovano in **Contract details**.
3. In **Project settings** si configurano ambito, budget e profili. L'elenco
   dei profili mostra se la credenziale è disponibile nella sessione.
   **Clear credential** rimuove il valore dalla sessione.
4. Leggere nella barra di **Operations** i casi selezionati, le richieste
   pianificate e il budget. Aprire **Review live run**, controllare
   destinazione e casi saltati, e autorizzare le richieste elencate.
   **Runs** mostra esecuzione, esiti e copertura.

### Seconda visita

**Recent projects** mostra l'ultima esecuzione e l'ultima variazione registrata.
**Open change evidence** riapre l'esecuzione che ha rilevato la variazione.
Una difformità resta **Not rechecked in the latest run** se una successiva
esecuzione riguarda altri controlli, un altro ambiente o un'altra revisione.
Se emerge una variazione più recente, **Other findings to recheck** conserva
i cinque problemi precedenti più recenti che attendono ancora una verifica.
Un controllo superato nella stessa revisione e nello stesso ambiente può
risolvere la difformità. La home legge la sintesi salvata con i risultati.
Al primo avvio, un archivio precedente aggiorna l'indice dalle prove salvate.

1. In **Runs**, aprire l'esecuzione di riferimento e scegliere **Use as
   baseline**. **Run history and baseline** permette di selezionare una
   baseline dallo storico. Dopo una modifica all'API, tornare a **Recent
   projects** e scegliere **Run again** per rivedere la selezione precedente.
2. Aprire il nuovo risultato. **Baseline comparison** mette in evidenza la
   prima nuova regressione con operazione, campo, atteso e osservato. Il
   confronto mostra separatamente i controlli confrontabili e quelli
   non verificati. Aprire gli altri finding o **Case evidence** per gli
   ulteriori controlli.
3. **Review single-case rerun** apre una nuova anteprima per il solo caso.
   Il risultato ne indica il perimetro. **Run details** conserva timestamp e
   trasporto. In **Export evidence** scegliere, per esempio, **Standalone
   HTML**, che si apre anche offline.

Per riprodurre le due visite con i dati sintetici del repository, avviare il
servizio demo:

```sh
demo_dir=$(mktemp -d)
printf '%s\n' "$demo_dir"
python3 examples/desktop_demo.py --regression-file "$demo_dir/regression"
```

Collegare `http://127.0.0.1:8000/docs`. Verificare `GET /items`, quindi
completare `GET /items/{id}` con `sample` e scegliere la nuova esecuzione come
baseline. In un altro terminale, creare il file `regression` nella directory
temporanea stampata dal comando. Il demo restituirà una
stringa nel campo `/quantity`. Riaprire l'app e ripetere la verifica.

### Suite offline, catture e resilienza

- Per associare una risposta già osservata, aprire l'operazione e scegliere
  **Attach response**. **Response source** permette di usare un file JSON o
  inserire status, tipo media e body. **Response details** apre lo stato del
  body, le aspettative di accesso e le direttive cache. Confermare il
  salvataggio della risposta nel progetto. Il file deve corrispondere al
  metodo e al path selezionati. [Esempio del corpus](../examples/capture_framework_corpus.py) · [API Python](PYTHON_API.md)
- In **Import / Export**, **Import offline suite** accetta il bundle GUI o
  una suite TOML e le relative fixture. Si possono esportare il bundle
  offline e una policy salvata. Per registrare un'eccezione su un singolo
  finding usare **Record an exception** in **Runs**.
- In **Import / Export**, scegliere **Import HTTP archive**, aprire un HAR
  e usare **Preview HAR**. L'anteprima elenca le risposte trovate, gli scambi
  senza risposta e le operazioni candidate. Scegliere un'operazione per
  ogni scambio ambiguo da salvare o saltarlo. **Save archive cases** salva i
  casi nel progetto. Tornare in **Operations** e scegliere **Review offline suite**.
  Il file `examples/items.har` si abbina a `examples/items.openapi.json`.
  Il lettore elabora file fino a 1 MiB e 256 scambi. Usa metodo, percorso e
  metadati della risposta. Credenziali, header, query e valori dei parametri
  concreti restano fuori dai casi salvati. Se un corpo JSON contiene campi o
  valori riconosciuti come sensibili, il corpo viene omesso e la verifica
  rimane incompleta.
- **Import Postman collection** accetta collection JSON v2.0 e v2.1, anche
  con cartelle. **Preview collection** mostra le richieste e gli esempi di
  risposta salvati. **Save collection cases** conserva le richieste senza
  risposta come casi da completare con **Attach response**. EndNext legge
  il file offline, senza eseguire script, applicare autenticazione o inviare
  richieste. Puoi provare `examples/items.postman_collection.json` nel
  progetto Items. [Formato Postman v2.1](https://schema.postman.com/collection/json/v2.1.0/draft-07/docs/index.html)
- In **Resilience** scegliere **Simulate a scenario** o **Measure a real
  client**. Si può riutilizzare uno scenario, crearne uno o visualizzare
  l'anteprima di un file da **Import scenario**. I template con alternative
  richiedono un seed. **Edit a copy** carica nel modulo i valori mostrati
  nell'anteprima e salva la sequenza materializzata con un nuovo nome.
- Per la simulazione, scegliere il comportamento del client e lanciare
  **Simulate scenario**. Leggere esiti e tentativi nella GUI e scegliere
  il formato in **Export resilience evidence**.
- Per la misura reale, autorizzare l'upstream e usare **Start proxy**. La
  porta viene assegnata automaticamente. **Advanced** consente di sceglierla.
  Usare l'indirizzo mostrato come URL della dipendenza del client. Nella stessa
  schermata scegliere **Client request**, usare **Review client request** e
  confermare il GET prima di **Measure client request**. La destinazione
  autorizzata del proxy resta visibile durante la misura. Si può cambiare
  scheda e tornare. Collegare la misura proposta da **Measurement from a run**, quindi usare
  **Assess client** e **Correlate**. Per caricare artefatti esterni aprire
  **Import existing evidence**. **Cancel measurement** annulla la richiesta
  in corso e arresta il proxy. **Stop proxy** rilascia direttamente la porta.
  L'indirizzo del proxy resta visibile al ritorno finché il proxy è attivo.

## Costruzione e collaudo locale

Da un ambiente di sviluppo che contiene EndNext, installare il build tool `pyinstaller==6.22.3` e usare `desktop/build-macos.sh` con Xcode Command Line Tools. `ENDNEXT_BUILD_PYTHON` permette di scegliere un interprete con EndNext installato. Il bundle viene firmato ad hoc e il comando verifica la firma.

Per installazione, primo avvio, firma Developer ID, notarizzazione e launcher
Windows consultare la [guida ai pacchetti desktop](DESKTOP_PACKAGING.md).

```sh
.venv/bin/python -m ruff check src tests desktop examples/desktop_demo.py
.venv/bin/python -m ruff format --check src tests desktop examples/desktop_demo.py
.venv/bin/python -m mypy
.venv/bin/python -m pytest --cov --cov-report=term-missing --cov-report=xml
```

I test desktop con server sintetici richiedono accesso locale a loopback. Per i collaudi di interfaccia, usare Playwright e axe come descritto in [CONTRIBUTING.md](../CONTRIBUTING.md), poi eseguire `node tests/browser/desktop.cjs`. Per il bundle, impostare `ENDNEXT_DESKTOP` al percorso interno `Contents/MacOS/EndNext` del bundle copiato fuori dal checkout. `ENDNEXT_SCREENSHOTS` sceglie dove conservare le schermate.
Con `ENDNEXT_VISUAL_MATRIX=1` il test salva Operations, Runs e Resilience a
375, 768 e 1440 px in entrambi i temi, e a zoom 200% sul viewport desktop.
`ENDNEXT_LEGACY_DATA_DIR` punta a un archivio di prova del commit precedente
per verificare la riapertura su una copia del database.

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

## Verifica guidata e lettura dei risultati

Al primo avvio, **Try an offline example** apre un esempio isolato dai progetti personali. I tre esiti confrontano risposte sintetiche verificate dal motore. **Open a saved result** legge un report JSON EndNext v1, v2 o v3 senza richiedere un contratto o creare un progetto. Il file rimane in memoria per la visita. Per conservarlo nello storico di un progetto usare **Import evidence** in Runs.

Quando una risposta viola più vincoli di schema, **Verification summary** mostra
il problema principale e il numero degli altri problemi in quella risposta.
**Case evidence** espone le singole difformità. Nella verifica con riferimento,
un'eccezione si registra sul finding selezionato. Il troncamento è visibile
anche nel report HTML.

Collegando un servizio, Operations indica quali casi selezionati sono pronti. Quando alcuni attendono dati, **Review ready cases** apre l’anteprima del solo gruppo pronto e indica quanti casi restano fuori. **Review live run** mantiene la selezione completa. In entrambi i percorsi l’invio live richiede l’approvazione del piano.

La sintesi di Runs indica il problema osservato, la provenienza e la copertura. Una verifica parziale conserva sia le difformità sia i dati mancanti. **Copy summary** include campo o operazione, atteso, osservato e perimetro disponibili. Il testo distingue l'acquisizione della risposta dall'importazione del report e indica se la data di acquisizione manca. La selezione manuale è disponibile quando gli appunti non rispondono. Il testo usa metadati controllati e omette il corpo della risposta e i dettagli liberi del report.

Il collegamento `endnext://result/…` riapre una prova salvata nello stesso archivio da EndNext.app, anche se la porta locale è cambiata. Da un'installazione Python usare `endnext-desktop --open-result 'endnext://result/…'`. Per un collega usare **Standalone HTML**, leggibile offline. I report aperti dalla home sono temporanei e offrono **Download standalone HTML**. Se il progetto o la prova non sono più disponibili, EndNext indica come tornare ai progetti o aprire una copia esportata.

Lo storico cerca dalla più recente delle esecuzioni precedenti del progetto con la stessa selezione e lo stesso ambiente. Se i controlli eseguiti hanno identità incompatibili o il motore non trova controlli confrontabili, prosegue con l'esecuzione precedente. La scelta resta esplicita. I progetti recenti mostrano il risultato dell’ultima esecuzione. Il report HTML autonomo apre con la stessa sintesi delle evidenze salvate.

### Prova con persone

Per misurare la comprensione, consegnare un report con una regressione e una verifica incompleta. Cronometrare dalla sua apertura finché la persona identifica il campo, la difformità e il perimetro. Obiettivo pilota: quattro persone su cinque entro 30 secondi senza assistenza. Per la prima verifica reale, partire dal servizio demo già avviato e misurare separatamente il tempo dall’apertura dell’app al risultato. Obiettivo pilota: quattro persone su cinque entro tre minuti. Registrare separatamente le richieste di aiuto, gli errori di interpretazione e il tempo di installazione.

## Find and recover local evidence

**Recent projects** shows the newest projects and findings first. Use
**Find projects** to search by title, UTC update date, or declared operation.
Open **Run history and baseline** in **Runs** to browse earlier pages or
search by UTC start date and operation. Operation search uses saved metadata.
Runs recorded before operation metadata was available can still be found by
date, browse order, or their original link. Opening a run permits setting it
as the baseline even when it predates the first page.

In **Back up or restore an archive**, enter a new absolute folder outside
the open workspace and choose **Create private backup**. The SQLite copy
includes contracts, fixture bodies, revisions, persisted project settings,
run evidence, baseline references and exception expiry dates. Session
credentials, grants in separate stores and temporary worker files are outside
the copy. Use standalone HTML when sharing an evidence result.

To restore, select the backup folder and a different new destination.
EndNext verifies the archive, migrates supported older versions, and marks
runs that were active at backup time as interrupted. The original workspace
and backup remain available. On a clean installation, start a separate
session against the restored destination.

```sh
ENDNEXT_DATA_DIR="/absolute/path/to/restored" endnext-desktop
```

With a macOS application bundle, invoke its executable from a terminal with
the same environment variable. On Windows, set
`$env:ENDNEXT_DATA_DIR = 'C:\Users\you\EndNext restored'` in PowerShell before
launching the installed executable. Open the saved run or local evidence
link in the recovered session to verify the result.
