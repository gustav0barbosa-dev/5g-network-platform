# Analytics

Detecção de anomalias, classificação dos alertas, risco e explicações nos datasets do simulador (pacote
`network_analytics`). Lê as pastas geradas por `network_simulator generate`, não acessa o banco e não importa código
do backend nem do simulador. Só o comando `publish` fala com a API, por HTTP.

Resultados: [`ANOMALY_DETECTION.md`](../docs/ml/ANOMALY_DETECTION.md) (detecção) e
[`OPERATIONAL_INTELLIGENCE.md`](../docs/ml/OPERATIONAL_INTELLIGENCE.md) (classificação, risco e incidentes).

## Uso

Python 3.12. No PowerShell, dentro de `analytics`:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

# datasets (em ..\simulator): development para treino, holdout para o teste final
python -m network_analytics train --dataset ../simulator/output/development --output artifacts/development
python -m network_analytics evaluate --artifact artifacts/development --dataset ../simulator/output/development --split test
python -m network_analytics evaluate --artifact artifacts/development --dataset ../simulator/output/holdout --new-network
python -m network_analytics detect --artifact artifacts/development --dataset ../simulator/output/mixed --output output/mixed --new-network
```

Para gerar os datasets: `python -m network_simulator generate --config configs/development.yaml --output
output/development` dentro de `simulator` (o mesmo para `holdout` e `mixed`).

| Comando | Faz | Lê o gabarito (`events.json`) |
|---|---|---|
| `train` | Ajusta no treino (60%), escolhe limiares, hiperparâmetros e detector na validação (20%). Não lê o teste | Até o fim da validação |
| `evaluate --split test` | Mede todos os detectores nos 20% finais do dataset do treino | Sim |
| `evaluate --new-network` | Rede nova: referência sazonal nos primeiros 60% do próprio dataset, sem rótulos; mede nos 40% finais | Sim |
| `detect` | Grava `scores.parquet` (pontuação por medição) e `alerts.json` (alertas explicados) | Não |

`evaluate --report arquivo.json` grava o resultado completo. `--train-share` e `--validation-share` mudam a divisão.
`detect` em células que não estavam no treino exige `--new-network`, que só pontua depois dos primeiros 60%: antes
disso a referência conteria o futuro. O `mixed` tem células `SIM-*`, fora do `development`.

Erros de entrada (pasta, arquivo ou coluna ausente, medição repetida, total de linhas diferente do manifesto,
artefato incompatível) aparecem como `Erro: ...`, sem stack trace, com código de saída 1.

### Artefato

`model.joblib` (referência sazonal e detectores) e `metadata.json`: versão, detector escolhido, limiares,
hiperparâmetros e todas as combinações testadas, features, `simulation_run_id` e SHA-256 dos arquivos de treino,
períodos, métricas de validação e versões das bibliotecas. Nenhum arquivo contém a hora da execução: o mesmo
dataset gera os mesmos bytes. Ao carregar, formato, versões de numpy, scipy, scikit-learn e joblib e o SHA-256 do
modelo são conferidos antes de abri-lo.

> **Atenção:** abrir um arquivo joblib executa código contido nele. Só carregue artefatos que você mesmo gerou. O
> SHA-256 detecta arquivo corrompido ou trocado por engano, não um arquivo malicioso.

## Features

Para cada célula, indicador e medição, sem `availability` (ela serve à regra de outage):

1. **Referência sazonal**, só com o treino e sem rótulos: mediana e MAD por célula, hora local e tipo de dia (útil
   ou fim de semana). Grupo com menos de 12 medições usa célula e hora; se ainda faltar, a célula inteira.
2. **z-score robusto**: `(valor - mediana) / max(1,4826 × MAD, escala mínima)`, limitado a ±10.
3. **Média dos últimos 30 minutos** do z-score, incluindo a medição atual. Janela de tempo, não de linhas:
   medições ausentes simplesmente não entram.

| Limite | Valor | Por quê |
|---|---|---|
| Escala mínima | rsrp 0,5 dB; sinr 0,5 dB; throughput_dl 10 e throughput_ul 1,5 Mbps; latência 0,5 ms; perda 0,01 p.p.; PRB 1 p.p.; conexões 5; handover 0,3 p.p. | Um grupo quase constante (MAD perto de zero) faria qualquer oscilação virar z enorme |
| z limitado | ±10 | Além disso não há informação nova, e um pico isolado dominaria a média de 30 minutos |

Medições em outage (`availability = 0`) não entram em nenhuma feature, referência ou janela. `handover_success_rate`
nulo é desvio desconhecido: fica fora da média de desvios e vira 0 só na entrada dos modelos.

Cortar o dataset em um instante T não muda nada até T: as janelas usam somas acumuladas desde o início da célula.

## Detectores

Interface comum: `fit` no treino (sem rótulos), `score` (maior = mais anômalo), `calibrate` (limiar de maior F1 na
validação) e `detect` (`score >= limiar`; pontuação desconhecida nunca é detectada).

| Detector | Pontuação |
|---|---|
| `threshold` | Um indicador bruto, em um sentido, com um limiar, iguais para todas as células; os três escolhidos na validação |
| `rolling_zscore` | z em relação à média e ao desvio padrão das 24 h anteriores da célula, sem a medição atual (mínimo de 12); média dos módulos, suavizada em 30 min |
| `seasonal_deviation` | Média dos módulos das features |
| `isolation_forest` | Isolation Forest sobre as features; 12 combinações de hiperparâmetros |
| `isolation_forest_raw` | O mesmo, sobre os indicadores brutos, com os hiperparâmetros escolhidos para `isolation_forest`; só para comparação |
| `lof` | Local Outlier Factor (`novelty=True`) sobre as features, ajustado em amostra fixa de 5.000 medições do treino |

Outage é uma regra à parte, `availability = 0`, fora dos modelos e das métricas dos demais. Seed fixa em tudo;
`n_jobs=1` no Isolation Forest, porque com threads a soma muda no último dígito.

## Protocolo e métricas

1. Ajuste no treino do `development` (60%).
2. Limiares e hiperparâmetros na validação (20%), pelo F1 por medição.
3. Detector final na validação: o mais simples que fique a menos de 0,01 do melhor F1 (ordem: `threshold`,
   `rolling_zscore`, `seasonal_deviation`, `lof`, `isolation_forest`).
4. Teste do `development` (20% finais), uma vez, com todos os detectores.
5. `holdout` uma vez, como rede nova.

Alerta: medições detectadas na mesma célula, unidas quando separadas por até 15 minutos, com no mínimo 2. Evento
detectado: algum alerta o cruza; atraso: do início do evento à segunda medição detectada do primeiro alerta que o
cruza (zero se o alerta já existia). Alerta falso: não cruza nenhum evento. Alerta que só cruza outage não conta como
certo nem falso. Eventos contam na partição em que começam; medições, na partição em que estão. Intervalos de 95%:
2.000 reamostras de células (não de medições), as mesmas para todos os detectores.

## Inteligência operacional

```powershell
python -m network_analytics train-classifier --artifact artifacts/development --dataset ../simulator/output/development --output artifacts/operational
python -m network_analytics evaluate-classifier --artifact artifacts/operational --dataset ../simulator/output/development --split test --report report.json
python -m network_analytics evaluate-classifier --artifact artifacts/operational --dataset ../simulator/output/replica --new-network
python -m network_analytics analyze --artifact artifacts/operational --dataset ../simulator/output/mixed --output output/mixed --new-network
python -m network_analytics publish output/mixed --api-url http://127.0.0.1:8001/api/v1
```

| Comando | Faz | Lê o gabarito |
|---|---|---|
| `train-classifier` | Transforma os alertas do detector do artefato em exemplos, treina `rules`, `xgboost` e `rules_filtered` no treino e escolhe cortes e abordagem na validação. Não reajusta o detector | Até o fim da validação |
| `evaluate-classifier` | Mede as três abordagens, o risco e a perda de eventos; rode uma vez por dataset | Sim |
| `analyze` | Grava `analysis.json`: alertas, classe, risco e explicações nos dois momentos | Não |
| `publish` | Envia `analysis.json` para `POST /analyses`; repetir não duplica | Não |
| `register` | Registra o artefato na API como versão candidata, com o dataset de treino, a validação e a política de risco; `--promote` a torna ativa | Não |
| `drift-reference` | Grava `drift-reference.json` em um artefato treinado antes da Etapa 7, depois de conferir que o dataset é o do treino. `train-classifier` já o grava | Não |
| `monitor` | Roda até ser parado (ou `--once`): avalia cada análise concluída contra o gabarito da simulação, separando dados vistos e não vistos no treino, e mede o drift contra o período de treino. Grava pela API | Sim, pela API |

O artefato operacional é autocontido: o detector vai copiado para `detector/`, os modelos XGBoost ficam no formato
JSON nativo (`*.json`, sem pickle) e o `metadata.json` guarda o SHA-256 de todos os arquivos, as tentativas e as
versões das bibliotecas, inclusive xgboost. O `detector/model.joblib` continua sujeito ao aviso acima. O
`analysis.json` não depende da hora da execução: a mesma entrada gera os mesmos IDs (uuid5) e os mesmos bytes.

Versões, promoção e troca do modelo em uso: [`MODEL_MONITORING.md`](../docs/ml/MODEL_MONITORING.md).

`publish`, `register`, `stream` e `monitor` entram na API com `API_USER` e `API_PASSWORD`, de um usuário operador. `publish` sem API acessível, com timeout ou com resposta de erro termina com `Erro: ...` e código 1.

## Detecção contínua

```powershell
python -m network_analytics stream --artifact artifacts/operational --api-url http://127.0.0.1:8001/api/v1 --state output/state
```

Consome `network-metrics`, avalia cada instante quando a marca d'água passa dele e publica as avaliações em
`analysis-results`. Roda até ser parado. Usa o artefato sem reajuste e chega ao resultado de `analyze`. Busca período,
fuso e células da simulação na API, e nunca o gabarito. `--tolerance-minutes` (padrão: 10) é o atraso aceito. No
Compose é o serviço `detector`, no perfil de mesmo nome. Ao ver uma simulação nova, publica na API a referência
sazonal do artefato, de onde sai a faixa esperada dos gráficos; `publish --artifact` faz o mesmo para uma análise em lote.
Com `--artifacts PASTA`, segue a versão ativa da API (consultada a cada `--model-check-seconds`, padrão 30) e passa a
usá-la nas simulações novas, sem reiniciar; `--artifact` vale enquanto nenhuma estiver ativa
([`MODEL_MONITORING.md`](../docs/ml/MODEL_MONITORING.md#troca-sem-reiniciar-o-detector)). Funcionamento, garantias e limitações:
[`STREAMING.md`](../docs/architecture/STREAMING.md).

O detector envia a latência de inferência por versão à API a cada minuto e, com `--metrics-port`, serve `/metrics` no
formato Prometheus (latência, medições, versão em uso, atraso por partição). `stream` e `monitor` dão sinal de vida à
API a cada 15 s e, com `LOG_FORMAT=json`, escrevem uma linha JSON por registro
([`OPERATIONS.md`](../docs/runbooks/OPERATIONS.md)).

## Testes

```powershell
ruff check . ; ruff format --check . ; python -m pytest
```

Os testes constroem datasets pequenos com resposta conhecida (`tests/conftest.py`) e não dependem dos datasets
grandes. Os de vazamento estão em `tests/test_training.py`, `tests/test_features.py` e `tests/test_detectors.py`.

## Limitações

- Dados sintéticos: os números valem para o simulador, não para redes reais. O classificador aprende as regras do
  simulador.
- A referência sazonal precisa de semanas de histórico por célula; em rede nova, os primeiros 60% do período só
  servem de referência.
- Um evento que dura mais que a janela não muda a referência, mas uma degradação permanente durante o treino
  entraria na mediana como normal.
- Feriados, mudança de tráfego ao longo do tempo e células vizinhas não são considerados.
