# Monitoramento de modelos (Etapa 7)

Qual modelo está rodando, de onde ele veio e como trocá-lo. A avaliação contínua (7.2) e o drift (7.3) entram neste
documento quando forem implementados.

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
| `validation` | Período de validação; precision, recall, F1, precisão média, recall por evento, atraso mediano e alertas falsos por célula e dia do detector escolhido; F1 macro do classificador em confirmation e final |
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
