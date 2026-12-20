# Identità delle difformità di schema

Decisione per la [issue #24](https://github.com/Minells/EndNext/issues/24).

## Controllo e difformità

Un controllo rimane identificato da metodo, template, caso, origine, regola e
profilo. Una singola risposta può produrre più difformità di `response.body.schema`.
Per riconoscere ciascuna difformità si aggiungono la posizione JSON mostrabile
e un identificatore derivato dal percorso strutturale del vincolo nello schema.
Valori osservati, testo del validatore, credenziali e nomi di proprietà dinamiche
esclusi dalla posizione pubblica restano fuori dall'identità. Le ripetizioni
indistinguibili per questa rappresentazione producono una sola difformità.

L'ordine delle proprietà della risposta può cambiare senza alterare identità o
ordinamento. Si esaminano fino a 4.096 errori del validatore e si raccolgono fino
a 32 difformità per risposta. Ogni vincolo violato compare una volta prima che un
vincolo venga ripetuto in un'altra posizione. Il report segnala l'eventuale
troncamento. Un errore di un combinatore, per esempio `oneOf`,
descrive il vincolo complessivo. I singoli rami rimangono alternative.

## Lettura e confronto

I report v1 e v2 mantengono il significato attuale di controllo con una sola
asserzione. Il nuovo formato riserva una versione distinta ai report che
contengono difformità con identità individuale o indicano troncamento. Le forme
JSON legacy e i comandi CLI esistenti restano leggibili con i rispettivi
contratti. Migrazione e confronto sono verificati con report salvati di tutte
le versioni considerate.

Un PASS dello stesso controllo dimostra che le difformità precedenti sono
risolte. Lo stesso vale per una singola difformità assente in una nuova
enumerazione completa del controllo. Un risultato parziale, un errore del
controllo o un'altra difformità in un report legacy lascia non verificato un
finding che non compare. Una baseline legacy che falliva può riconoscere una
difformità attuale come persistente se la sua posizione ha una sola
corrispondenza. Le altre sono osservazioni senza prova precedente per quel
vincolo.

I fingerprint precedenti rimangono invariati nei confronti legacy. Un fingerprint
nuovo include l'identità del vincolo. Un'eccezione precedente può applicarsi
alla corrispondenza della sua posizione solo quando questa è univoca tra le
difformità osservate e l'enumerazione è completa. Un'eccezione nuova si applica
alla sola identità selezionata e mantiene motivazione e scadenza.

## Conteggi e presentazione

I conteggi degli esiti includono ogni difformità distinta. La copertura rimane
per operazione. I controlli confrontabili si contano una volta per controllo
eseguito in entrambi i report. Desktop, HTML e CI mostrano la principale e
quante altre difformità sono registrate. Copertura parziale e troncamento
restano visibili. Gli exit code esistenti mantengono le rispettive condizioni
di fallimento, verifica incompleta e successo.
