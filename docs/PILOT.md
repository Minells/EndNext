# Pilota EndNext per i maintainer

Il kit accompagna le due prove indipendenti previste dalla
[issue #29](https://github.com/Minells/EndNext/issues/29). Usare una
candidata identificata da revisione e checksum. La partecipazione e la
condivisione degli esiti si concordano con ciascun team. La raccolta usa
una scheda locale e non richiede telemetria.

## Preparare la sessione

Installare la wheel o il pacchetto desktop della candidata dalla cartella
consegnata. Annotare revisione, sistema, versione Python, framework e CI.
Predisporre un repository di prova con un test che abbia già letto una
risposta HTTPX. Esportare il contratto OpenAPI 3.1 del progetto e scegliere
due risposte senza dati personali né credenziali.

Il primo giro si può provare su
[`examples/items.openapi.json`](../examples/items.openapi.json),
[`examples/item-pass.json`](../examples/item-pass.json),
[`examples/item-fail.json`](../examples/item-fail.json) e
[`examples/items-suite.toml`](../examples/items-suite.toml).
Il kit locale contiene le stesse fixture. La prova del team parte dal
proprio test e usa queste fixture solo per familiarizzare.

## Prima modifica

1. Avviare il cronometro quando l'installazione finisce. Passare la risposta
   già letta a [`capture_response`](PYTHON_API.md#capture-an-existing-httpx-response).
   Verificare in memoria o salvare la fixture esplicitamente con un nome
   riutilizzabile. Annotare l'ora del primo verdetto utile.
2. Aggiungere i due casi al piano. Eseguire
   `endnext suite contract.json suite.toml --format json > baseline.json`
   nella revisione base. Conservare il report con SHA della revisione.
3. In una modifica temporanea, cambiare il tipo di un campo documentato
   nel primo caso. Aggiornare la fixture con lo stesso nome e rimuovere
   la seconda fixture. Eseguire la suite conservando l'output dell'exit 1.
4. Nella PR di prova eseguire il confronto con la
   [ricetta CI](CI_EVIDENCE.md) o fornire i due file alla Action.
   Chiedere al maintainer che legge la PR di individuare operazione,
   regola, campo, fixture mancante e origine della baseline. Misurare il
   tempo dall'apertura del riepilogo alla diagnosi. Registrare anche
   omissioni, dubbi e tentativi falliti.

Con le fixture del kit chiamare la risposta valida `primary.json` e
`secondary.json` per la baseline. Per il caso misto, copiare
`item-fail.json` in `primary.json` e togliere `secondary.json`.
Il riepilogo atteso identifica `/quantity` e la seconda fixture mancante.

## Seconda visita

Correggere il campo e rigenerare la risposta senza rinominare il caso.
Conservare il report della regressione come riferimento per verificare
la risoluzione. In desktop, riaprire il progetto recente e ritrovare
il risultato dalla cronologia o dal collegamento. Se si usa un HAR o
una collezione Postman, scegliere il caso esistente dall'anteprima.
Creare un backup privato, ripristinarlo in una directory nuova e
riaprire la stessa prova. Annotare i passaggi manuali anche su questo
percorso. Usare l'HTML autonomo per l'evidenza da condividere.

## Scheda da compilare per ogni team

| Campo | Esito osservato |
| --- | --- |
| Identificativo del team e referente autorizzato | |
| Data, revisione EndNext, piattaforma, Python, framework e CI | |
| Installazione completata e primo verdetto su una risposta propria | |
| Minuti dall'installazione al primo verdetto | |
| Revisione base e prima PR mista | |
| Operazione, regola, campo e fixture mancante indicati dal reviewer | |
| Minuti dall'apertura del riepilogo alla diagnosi | |
| Interventi manuali e soluzioni adottate | |
| Riutilizzo del caso alla seconda modifica, riapertura e ripristino | |
| Blocchi, tentativi falliti e prova condivisibile | |

Confrontare le due schede per la decisione successiva. Le soglie proposte
sono il completamento da parte di entrambi i team, un primo verdetto
entro 15 minuti su ambiente predisposto e una diagnosi entro 2 minuti.
Conservare i tempi osservati e i fallimenti. I log automatici servono
a ripetere il collaudo tecnico.
