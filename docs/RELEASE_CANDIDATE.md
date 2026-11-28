# Verifiche delle candidate di EndNext

## Candidata 0.1.0rc2

RC2 verifica il percorso risposta acquisita da un test, suite, baseline e regressione nella CI. Il corpus versionato include i contratti prodotti dai framework e le fixture sintetiche. Per usarlo offline serve solo EndNext. Per rigenerarlo occorrono i framework indicati sotto.

| Progetto | Prima verifica | Copertura e regressione intenzionale |
| --- | --- | --- |
| FastAPI 0.165.0 | 0,162 s | GET con risposta tipizzata e HTTP 422 documentato, DELETE con HTTP 204. La variante cambia il tipo di `/quantity`. |
| Litestar 2.25.0 | 0,694 s | Lettura utente con schema riusato e operazione di salute. La variante cambia il tipo di `/user_id`. |
| Django Ninja 1.8.0 | 0,144 s | Somma con parametri query e schema di risposta dichiarato. |

I tempi su macOS arm64 e Python 3.12.13 partono prima dell'import del framework e terminano al primo verdetto in memoria. L'installazione delle dipendenze è esclusa. I test usano client in-process e contratti generati dalle applicazioni di esempio.

### Rigenera le osservazioni

```sh
python -m pip install 'fastapi==0.165.0' 'litestar==2.25.0' 'django-ninja==1.8.0'
corpus_dir=$(mktemp -d)
python examples/capture_framework_corpus.py "$corpus_dir" fastapi litestar django-ninja
```

La cattura richiede metodo e path template della specifica. Il convertitore di Litestar compare nella route Python e viene omesso nel template esportato. Il test di Django Ninja restituisce un oggetto Django, quindi l'esempio passa a HTTPX solo status, Content-Type e contenuto. L'esempio FastAPI produce un avviso di deprecazione del test client Starlette con HTTPX, pur completando la prova.

### Verifica due test esistenti nei progetti upstream

| Sorgente | Prima verifica | Regressione introdotta nella fixture |
| --- | --- | --- |
| [FastAPI, `test_read_items`](https://github.com/fastapi/fastapi/blob/05e6df7e906c3decba377c37548019973f40bf15/tests/test_tutorial/test_response_model/test_tutorial001_tutorial001_01.py) | 0,229 s | `GET /items/`, tipo del campo `/0/price` |
| [Litestar, `test_path_parameters_1`](https://github.com/litestar-org/litestar/blob/ac33702eea7aa3c99d62711bce2d55bdada6b944/tests/examples/test_parameters/test_path_parameters.py) | 0,205 s | `GET /user/{user_id}`, tipo del campo `/id` |

Lo script intercetta la risposta restituita al test esistente e lascia passare
le asserzioni upstream. Esporta il contratto, salva la fixture, esegue la suite
per la baseline e ripete la verifica con una copia modificata. Il tempo parte
prima dell'import del test e termina al primo verdetto EndNext. FastAPI
richiede `inline-snapshot` per importare il modulo di test. Il nome del template
Litestar proviene dal contratto esportato.

```sh
python -m pip install 'fastapi==0.165.0' 'litestar==2.25.0' 'inline-snapshot==0.37.0' pytest
upstream_dir=$(mktemp -d)
git clone --depth 1 --branch 0.165.0 https://github.com/fastapi/fastapi.git "$upstream_dir/fastapi"
git clone --depth 1 --branch v2.25.0 https://github.com/litestar-org/litestar.git "$upstream_dir/litestar"
test "$(git -C "$upstream_dir/fastapi" rev-parse HEAD)" = 05e6df7e906c3decba377c37548019973f40bf15
test "$(git -C "$upstream_dir/litestar" rev-parse HEAD)" = ac33702eea7aa3c99d62711bce2d55bdada6b944
python examples/verify_upstream_tests.py fastapi "$upstream_dir/fastapi" "$upstream_dir/fastapi-proof"
python examples/verify_upstream_tests.py litestar "$upstream_dir/litestar" "$upstream_dir/litestar-proof"
```

Ogni directory di prova contiene baseline, report corrente, diff e riepilogo.
La CI usa le fixture versionate dei due test upstream e pubblica i risultati
della Action in una pull request EndNext. La prova tecnica è stata svolta con
applicazioni e test open source. L'adozione da parte di team che usano EndNext
è tracciata nell'[issue #29](https://github.com/Minells/EndNext/issues/29).

### Riproduci l'evidenza da una directory vuota

Imposta `checkout` al percorso assoluto del repository e `artifact` al percorso assoluto della wheel o della sdist. Esegui una volta per ogni artefatto.

```sh
quickstart_dir=$(mktemp -d)
cd "$quickstart_dir"
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install "$artifact"
endnext --version
cp -R "$checkout/examples/framework_corpus/." .
endnext suite fastapi-upstream/openapi.json fastapi-upstream/suite.toml --format json > baseline.json
cp fastapi-upstream/response-regression.json fastapi-upstream/response.json
exit_code=0
endnext suite fastapi-upstream/openapi.json fastapi-upstream/suite.toml --format json > current.json || exit_code=$?
test "$exit_code" -eq 1
endnext report current.json
exit_code=0
endnext diff baseline.json current.json --summary-file summary.md || exit_code=$?
test "$exit_code" -eq 1
```

Per ripetere la prova con Litestar, usa la sottodirectory `litestar-upstream`. Nel workflow [Main CI](../.github/workflows/main-ci.yml) la Action mostra entrambe le regressioni nel riepilogo del job Ubuntu e conserva gli artefatti JSON.

## Verifiche storiche M6

Le verifiche iniziali sono state eseguite sulla candidata `0.1.0rc1`. All’epoca l’integrazione in `main` ha mantenuto la versione di sviluppo `0.1.0.dev0`.

## Prove esterne

Le tre prove usano adattamenti minimi degli esempi ufficiali di progetti indipendenti. I test client in-process hanno prodotto l'osservazione HTTP. EndNext ha poi letto il contratto generato e la fixture salvata su disco. I tempi misurano l'export del contratto, `inspect`, la cattura della risposta nella fixture e il primo report.

| Progetto | OpenAPI | Operazione verificata | Osservazione | Risultato | Tempo |
| --- | --- | --- | --- | --- | --- |
| FastAPI 0.165.0 | 3.1.0 | `GET /items/{item_id}` | 422 per un parametro intero invalido, con schema di errore documentato | 4 PASS | 0,84 s |
| Litestar 2.25.0 | 3.1.0 | `GET /user/{user_id}` | 200 con risposta tipizzata e schema riusato nei componenti | 4 PASS | 0,77 s |
| Django Ninja 1.8.0 | 3.1.0 | `GET /api/add` | 200 con parametri query e schema di risposta dichiarato | 4 PASS | 0,72 s |

Ogni contratto conteneva un'operazione. Il piano ha riportato un caso eseguibile e zero skip per prova. Le prove coprono tre esempi pubblici circoscritti e usano contratti OpenAPI 3.1 generati dai framework. [FastAPI, parametri di path](https://fastapi.tiangolo.com/tutorial/path-params/) · [Litestar, parametri](https://docs.litestar.dev/2/usage/routing/parameters.html) · [Django Ninja, quick example e schemi](https://django-ninja.dev/guide/schemas/)

## Distribuzione

La candidata iniziale ha superato la suite e l’installazione da wheel e sdist su macOS e Linux. [Esecuzione iniziale su GitHub Actions](https://github.com/Minells/EndNext/actions/runs/45673906879)

Il workflow **Main CI** ripete queste verifiche per le pull request verso `main`. Per riprodurle, segui il [quickstart](../README.md#quick-start), esegui `python -m build` con il pacchetto `build` installato e installa ogni artefatto in un ambiente pulito usando `python -m pip install <artefatto>`.

Il 25 novembre 2026 l'API PyPI ha restituito HTTP 404 per il progetto `endnext`. Il risultato registra lo stato osservato al momento della prova. [Progetto PyPI](https://pypi.org/project/endnext/)

### Licenze runtime osservate

La tabella riporta versioni e licenze nell'ambiente Python 3.12 usato per la prova. Wheel e sdist di EndNext dichiarano queste dipendenze e includono la licenza MIT del progetto.

| Licenza | Distribuzioni verificate |
| --- | --- |
| MIT | annotated-types 0.8.0, anyio 4.16.0, attrs 26.1.0, h11 0.16.0, jsonschema 4.26.0, jsonschema-specifications 2025.9.1, more-itertools 11.2.1, pydantic 2.14.4, pydantic-core 2.50.5, pydantic-settings 2.16.3, PyYAML 6.0.4, referencing 0.37.0, rfc3339-validator 0.1.4, rpds-py 2026.9.1, six 1.17.0, typing-inspection 0.4.5 |
| BSD-3-Clause | httpcore 1.0.9, HTTPX 0.28.1, idna 3.20, isodate 0.7.2, MarkupSafe 3.0.4, openapi-core 0.23.1, openapi-schema-validator 0.8.1, python-dotenv 1.2.4, Werkzeug 3.1.9 |
| BSD-2-Clause | lazy-object-proxy 1.13.0 |
| Apache-2.0 | jsonschema-path 0.4.6, openapi-spec-validator 0.8.5, pathable 0.5.0 |
| MPL-2.0 | certifi 2026.11.20 |
| PSF-2.0 | typing-extensions 4.16.0 |

## Riesame della milestone

Il 26 novembre 2026 il proprietario ha approvato l’integrazione di M6 sulla base delle prove documentate. La prova del quickstart da parte di un maintainer indipendente è stata omessa su sua indicazione. [Piano di implementazione M6](IMPLEMENTATION_PLAN_V0.1.md#milestone-e-verifiche-di-uscita)
