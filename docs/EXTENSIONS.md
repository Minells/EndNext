# Estensioni offline e locali

Le estensioni si avviano dalla CLI installata. I report di GraphQL, gRPC e
delle regole si possono leggere anche con **Open a saved result** nella home.
I comandi seguenti usano i dati sintetici della cartella `examples`.

## Spiegazione facoltativa

Crea un esito e leggine la sintesi deterministica.

```sh
endnext check examples/items.openapi.json examples/item-fail.json --format json > result.json
endnext explain result.json
```

Il primo comando esce con codice `1` e conserva il report. `explain` parte dal
problema principale. `--case` permette di scegliere un altro caso. Con
`--provider` e `--model`, il comando mostra `request` e `destination`. Sono i
dati che verrebbero inviati. Aggiungi `--send` per autorizzare l'invio a un
provider Ollama su loopback. `examples/explanation_provider.py` espone una
risposta sintetica ripetibile sulla porta 11435.

```sh
python examples/explanation_provider.py
endnext explain result.json --provider http://127.0.0.1:11435 --model synthetic
endnext explain result.json --provider http://127.0.0.1:11435 --model synthetic --send
```

Il provider riceve soltanto il riepilogo sanificato. Il corpo grezzo e le
credenziali restano nel loro contesto originale. Il motore mantiene verdetti,
copertura e confronto. La risposta del modello appare in `explanation`. Con
provider disattivato, irraggiungibile o in errore, il comando restituisce la
stessa evidenza deterministica e lo stato del provider. Il connettore usa
soltanto origini loopback. [Ollama Chat API](https://docs.ollama.com/api/chat)

## Regole installabili

L'interfaccia `endnext.rule/v1` accetta un manifesto JSON con `interface`,
`id`, `version`, `kind` e `status`. Il primo tipo di regola, `http_status`,
confronta lo status registrato con il valore dichiarato. Il manifesto contiene
dati dichiarativi. La regola riporta il suo identificativo e la versione nella
provenienza. Lo status assente produce un esito incompleto.

```sh
endnext check examples/items.openapi.json examples/item-pass.json --format json > result.json
endnext plugin --store ./rules install examples/status-rule.endnext.json
endnext plugin --store ./rules apply example.item-status result.json > annotated.json
endnext report annotated.json
endnext plugin --store ./rules disable example.item-status
```

La regola d'esempio aspetta HTTP 201 e rileva l'HTTP 200 registrato. `apply`
scrive una nuova evidenza e mantiene il report originale. Un manifesto di
versione incompatibile o danneggiato genera un errore circoscritto. La regola
disabilitata viene omessa dal risultato derivato. L'elaborazione avviene offline.

## GraphQL e gRPC

```sh
endnext graphql examples/items.graphql-introspection.json examples/items.graphql-response.json --operation item > graphql-result.json
endnext grpc examples/items.grpc-descriptor.json examples/items.grpc-response.json --operation items.v1.Items.GetItem > grpc-result.json
```

GraphQL usa la risposta JSON di introspezione e il nome di un campo radice
`Query`. Controlla l'envelope `data`/`errors` e i tipi osservati per il campo
scelto. Le selezioni parziali sono ammesse. Un tipo custom, un alias ambiguo o
un tipo concreto mancante per un'interfaccia rende il controllo incompleto.
Per provare una difformità, cambia `quantity` in testo. Per una verifica
incompleta, usa `{"data":{}}`. [Specificazione GraphQL](https://spec.graphql.org/September2025/#sec-Response)

gRPC usa un `FileDescriptorSet` in ProtoJSON e un'osservazione unary con
`grpcStatus` e `message`. Verifica lo status gRPC e i campi del messaggio
usando il descrittore. Lo streaming, il wire format e gli encoding speciali
richiedono un'altra fonte di evidenza. Scrivi un testo in `quantity` per
provare una difformità. Ometti `grpcStatus` per una verifica incompleta.
[ProtoJSON](https://protobuf.dev/programming-guides/json/)
[Status gRPC](https://grpc.io/docs/guides/status-codes/)
