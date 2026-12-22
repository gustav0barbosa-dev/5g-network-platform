# Monitoramento de modelos (Etapa 7)

Qual modelo está rodando, de onde ele veio, como trocá-lo, quanto ele acerta (7.2) e se os dados novos ainda se
parecem com os do treino (7.3). Métricas, painéis e saúde dos processos (7.4) estão em
[`OPERATIONS.md`](../runbooks/OPERATIONS.md).

## Versionamento e registro (7.1)

Uma versão de modelo é um artefato operacional (`train-classifier`), identificado pelo SHA-256 do `metadata.json`
dele. Como esse arquivo guarda o SHA-256 de todos os outros, o hash identifica o artefato inteiro.

O backend guarda só o registro da versão, nunca o arquivo. Abrir um artefato executa código (`detector/model.joblib`),
e quem o abre é o detector, a partir das pastas dele.

### Estados

```
             register                   promote
 (análise) ──► candidate ──────────────────────────► active
                  │                                  │  ▲
                  │ retire                   promote │  │ promote
                  ▼                          de outra│  │ (volta)
               retired ◄─────────────────────────────┘  │
                  └─────────────────────────────────────┘
```

| Estado | Significado |
|---|---|
| `candidate` | Registrada, ou só vista em uma análise. Pode ser usada em análises em lote |
| `active` | A versão que o detector contínuo usa nas simulações novas. **No máximo uma**, garantida por índice único parcial no banco |
| `retired` | Substituída por outra promoção, ou candidata descartada. Pode voltar a ser ativa (rollback) |

Regras:

- **Só uma versão registrada pode ser promovida.** Registrar vincula a versão ao SHA-256 do dataset de treino, à
  simulação que o gerou, às métricas de validação e à versão da política de risco. Uma versão criada por uma análise
  (`POST /analyses`) nasce candidata e sem esses dados, até alguém rodar `register` com o artefato dela.
- **A ativa só sai quando outra entra.** Promover aposenta a anterior na mesma transação. Aposentar a ativa
  diretamente é recusado: uma vez escolhido um modelo, sempre há um ativo.
- **Promoções simultâneas são enfileiradas** (`pg_advisory_xact_lock`), e a última vence, com o histórico em ordem.
- **Histórico:** cada registro, promoção e aposentadoria grava quem, quando (hora real do servidor), o motivo (`note`)
  e qual versão substituiu qual (`details.replaced`, `details.replaced_by`).

### O que é registrado

| Campo | Origem no artefato |
|---|---|
| `artifact_sha256` | SHA-256 do `metadata.json` operacional |
| `details` | Detector e classificador escolhidos, SHA-256 do detector, cortes do classificador |
| `training_dataset_sha256` | SHA-256 da lista `hash  arquivo` dos arquivos do dataset de treino, ordenada pelo nome, no formato do `sha256sum` |
| `training_simulation_run_id` | A simulação que gerou o dataset de treino |
| `validation` | Períodos de treino e de validação; precision, recall, F1, precisão média, recall por evento, atraso mediano e alertas falsos por célula e dia do detector escolhido; F1 macro do classificador em confirmation e final |
| `risk_policy_version` | A política de risco do treino. `register` recusa um artefato cuja política não é a que o código aplica |

Tudo vem do `metadata.json` gravado no treino: registrar não relê o dataset nem refaz a validação. A conferência do
dataset é feita assim, na pasta dele:

```bash
# igual a training_dataset_sha256. --text: no Git Bash do Windows, sem ele, a lista sai como "hash *arquivo"
sha256sum --text metrics-*.parquet | sort -k2 | sha256sum
```

Conferido no `development` usado no artefato da demonstração: os dois lados dão `2d8fa255…ba9c`.

### Como usar

```powershell
# registra como candidata (repetir não duplica) e, com --promote, torna ativa
python -m network_analytics register --artifact artifacts/operational --api-url http://127.0.0.1:8001/api/v1
python -m network_analytics register --artifact artifacts/operational-v2 --api-url http://127.0.0.1:8001/api/v1 --promote --note "melhor F1 na validação"
```

| Rota | Papel | Faz |
|---|---|---|
| `POST /model-versions` | operador | Registra como candidata. 201 se nova; 200 se igual; 409 se o mesmo artefato tem outra origem ou validação |
| `GET /model-versions?status=` | leitura | Lista, mais recentes primeiro |
| `GET /model-versions/active` | leitura | A versão ativa, com o histórico; 404 se nenhuma foi promovida |
| `GET /model-versions/history` | leitura | Registros e promoções de todas as versões, mais recentes primeiro |
| `GET /model-versions/{id}` | leitura | Uma versão, com o histórico |
| `POST /model-versions/{id}/promote` | operador | Promove a ativa; corpo opcional `{"note": "..."}` |
| `POST /model-versions/{id}/retire` | operador | Aposenta uma candidata |

### Troca sem reiniciar o detector

O detector contínuo consulta `GET /model-versions/active` a cada `--model-check-seconds` (padrão: 30; 0 desliga) e
procura o artefato pelo SHA-256 em `--artifact` e nas pastas de `--artifacts` (cada pasta e as subpastas dela). Uma
pasta copiada com o processo rodando é encontrada na consulta seguinte. No Compose, `/artifacts` é
`analytics/artifacts` (ou `DETECTOR_ARTIFACTS`), e `--artifact` (`DETECTOR_ARTIFACT`) vale enquanto nenhuma versão
estiver ativa.

**A troca vale para as simulações que começarem depois dela.** A que está em andamento termina com o artefato com que
começou. Assim cada análise usa um único modelo, do início ao fim, e a equivalência com a análise em lote continua
valendo (o id da análise contínua depende do artefato). O estado salvo guarda o artefato de cada simulação: depois de
um reinício, cada uma volta com o dela.

| Situação | O detector |
|---|---|
| Nenhuma versão ativa | Segue com `--artifact` |
| API fora do ar | Segue com o artefato em uso e avisa no log |
| Versão ativa fora das pastas, ou que não abre | Avisa uma vez (`ERROR`) e segue com o artefato em uso |
| Estado com uma simulação cujo artefato sumiu das pastas | Descarta o estado e relê o tópico, como antes |

Coberto por testes unitários (`analytics/tests/test_model_registry.py`, `backend/tests/test_model_versions.py`), de
concorrência com conexões reais (`backend/tests/test_model_version_concurrency.py`) e de integração com Kafka e
PostgreSQL reais (`integration/tests/test_model_swap.py`): a primeira simulação é analisada com a v1, a v2 é promovida,
e a simulação seguinte usa a v2 com o mesmo processo do detector.

### Limitações

- **O arquivo do artefato não é distribuído pela plataforma.** Promover uma versão que não está nas pastas do
  detector não tem efeito até alguém copiá-la para lá; o log diz isso.
- **Simulações antigas relidas ganham análises novas.** Sem estado salvo, o detector relê o tópico e analisa as
  simulações ainda na retenção com a versão ativa do momento, que pode ser outra. As análises antigas continuam no
  banco, com a versão que as gerou.
- **A versão ativa vale só para o detector contínuo.** `analyze` e `publish`, em lote, usam o artefato informado, e a
  análise fica vinculada à versão dele.

## Avaliação contínua (7.2)

O processo `monitor` (`network_analytics monitor`, serviço `monitor` do Compose) lê pela API as análises concluídas,
em lote ou contínuas, e compara os alertas de cada uma com o gabarito da simulação dela
(`GET /simulations/{id}/events`). Só fala com a API: o backend não conhece treino nem gabarito, e guarda o
resultado. Uma análise é processada uma vez; reiniciar o monitor não refaz o que já está gravado.

### O que é contado

A unidade é **o alerta e o evento**, não a medição: é o que o operador vê. Os números não são comparáveis ao F1 por
medição da Etapa 3 (0,751 no `development`).

| Contagem | Definição |
|---|---|
| `events`, `events_detected` | Eventos do gabarito no período, sem os de outage, e quantos tiveram um alerta sobreposto |
| `alerts` | Alertas da análise no período, sem os da regra de outage (que não é modelo) |
| `outage_only_alerts` | Alertas que só cruzam um outage. Não contam como certos nem como falsos |
| `false_alerts` | Alertas sem nenhum evento sobreposto |
| `cell_days` | Células × dias do período |
| `median_delay_minutes` | Mediana do tempo entre o início do evento e o primeiro alerta dele |

Na leitura (`GET /model-evaluations`, `GET /model-versions/{id}/performance`) saem as razões: precision = alertas
certos / (alertas − só outage), recall = eventos detectados / eventos, F1 e alertas falsos por célula e dia. Sem base,
a razão é `null` (sem alertas, sem precision).

### Vistos e não vistos

Cada análise é dividida em dois escopos. Na simulação do treino (`training_simulation_run_id` da versão), o trecho até
o fim do período de validação é **`seen`**: o modelo o viu, direta ou indiretamente (o corte do detector sai da
validação). Todo o resto é **`unseen`**: o teste do próprio dataset e qualquer outra simulação. O resumo por versão
soma os escopos separadamente, para o número otimista não se misturar ao honesto.

### Latência de inferência por versão

O detector contínuo mede cada passo de avaliação (features, pontuação, alertas, classe, risco e explicação das medições
novas) e envia a cada minuto uma janela por artefato a `POST /inference-stats`: passos, medições, tempo total, máximo
e p95. O id da janela vem do detector, e reenviar não duplica. Um passo avalia o que chegou desde o anterior: com o
detector em dia, dezenas de medições; atrasado, milhares. Por isso o número comparável entre versões é o tempo médio
por medição (`mean_ms_per_measurement` no resumo).

| Rota | Papel | Faz |
|---|---|---|
| `PUT /model-evaluations` | operador | Substitui a avaliação de uma análise (um item por escopo) |
| `GET /model-evaluations` | leitura | Por versão ou análise, com as razões |
| `POST /inference-stats` | operador | Uma janela de latência. 201 nova, 200 igual, 409 mesmo id com outro conteúdo |
| `GET /model-versions/{id}/performance` | leitura | Por escopo: contagens e razões somadas; latência; drift da análise mais recente |

## Drift (7.3)

O drift compara a distribuição de cada variável no período de uma análise com a do **período de treino** do modelo
dela. Duas famílias de variáveis, nove indicadores cada:

- `indicator`: o valor medido, sem as medições em outage;
- `feature`: o desvio sazonal suavizado, que é a entrada do detector. Ele já desconta a hora do dia e o dia da
  semana: um aumento de tráfego aparece aqui mesmo que o valor bruto ainda caiba na faixa do treino.

Duas métricas por variável:

| Métrica | Como | Alerta |
|---|---|---|
| PSI | Nos decis do treino: Σ (atual − treino) × ln(atual / treino), com fração mínima de 10⁻⁴ por faixa | ≥ 0,2 |
| Kolmogorov-Smirnov | Maior distância entre as acumuladas, contra 2000 medições do treino guardadas (até 50 000 do período atual) | ≥ 0,15 |

O valor-p do KS é gravado, mas não decide: com dezenas de milhares de medições, qualquer diferença é "significativa".

A referência (decis, frações, amostra e os limiares) é calculada **no treino** e gravada ao lado do artefato, em
`drift-reference.json`: só JSON, abrir não executa nada. Um artefato treinado antes desta versão ganha o arquivo com:

```powershell
# confere que o dataset é o do treino (training_dataset_sha256) antes de gravar
python -m network_analytics drift-reference --artifact artifacts/operational --dataset ../simulator/output/development
```

Sem o arquivo, o monitor grava a avaliação e adia o drift, com um aviso no log, até o artefato aparecer em
`--artifacts`.

### Calibração dos limiares

Perfil do treino do `development` contra outros períodos:

| Período | PSI máximo | KS máximo |
|---|---|---|
| Teste do próprio `development` (não visto, sem mudança) | 0,049 | 0,066 |
| `drift-control` (mesma rede e ruído, outra data) | ~0 | ~0,03 |
| `drift`, features de tráfego (tráfego +50% em 14 dias) | 0,4 a 1,8 | 0,26 a 0,55 |
| `drift`, indicador `prb_utilization` | 0,24 | 0,18 |

0,2 e 0,15 ficam com folga acima do ruído e abaixo da mudança gradual. Os cenários estão em `simulator/configs`:
`drift.yaml` é o `drift-control.yaml` com `traffic_trend: { change: 0.5 }` (a demanda cresce linearmente até +50% no
fim da simulação).

### O drift reflete no desempenho

Os dois cenários pelo caminho contínuo completo (Compose, detector, monitor), com a versão `1.0.0` do `development`:

| Simulação | Eventos detectados | Alertas | Falsos | Precision | Recall | F1 | Falsos por célula e dia | Variáveis com drift |
|---|---|---|---|---|---|---|---|---|
| `drift-control` | 238 de 240 | 304 | 63 | 0,79 | 0,99 | 0,88 | 0,11 | nenhuma |
| `drift` | 239 de 240 | 1054 | 814 | 0,23 | 1,00 | 0,37 | 1,45 | 8: as seis features de tráfego, latência e perda; os indicadores `prb_utilization` e `active_connections` |

O detector continua achando os eventos, mas o tráfego maior vira desvio sazonal alto e alerta falso: o drift avisa
antes de alguém olhar a precision. A resposta é retreinar com dados recentes e promover a versão nova.

### Evidently

Não foi necessário (decisão 31 do plano). PSI e KS são algumas dezenas de linhas com NumPy e SciPy, que o analytics já
usa. O Evidently traria uma dependência grande para gerar relatórios HTML, e aqui o resultado precisa ir para o banco
e para o Prometheus, não para um arquivo.

| Rota | Papel | Faz |
|---|---|---|
| `PUT /drift-reports` | operador | Substitui os relatórios de uma análise. `alert` precisa bater com `value ≥ threshold` |
| `GET /drift-reports` | leitura | Por versão, análise ou só os com alerta |

Coberto por testes unitários (`analytics/tests/test_monitoring.py`, `backend/tests/test_model_monitoring.py`) e de
integração (`integration/tests/test_monitoring.py`): o começo do dataset do treino sai como `seen` e sem drift de
tráfego; a mesma rede com o tráfego +60% no fim do mês sai como `unseen`, com drift em `prb_utilization` e
`active_connections`.

### Limitações

- **O gabarito vem do simulador.** Em uma rede real não há gabarito; a avaliação contínua só existe aqui porque os
  dados são sintéticos. O drift não depende dele.
- **A referência é o período de treino inteiro**, com todas as horas e dias. Um período atual curto (poucas horas)
  tem outra mistura de horários e pode acusar drift no indicador sem mudança real; as features descontam a sazonalidade
  e são o sinal mais confiável.
- **O monitor processa cada análise uma vez.** Uma análise relida (por exemplo, depois de apagar o estado do detector)
  é outra análise, e é avaliada de novo.
