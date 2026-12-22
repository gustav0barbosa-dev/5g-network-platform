# simulator

Gera datasets de indicadores 5G com degradações injetadas e o gabarito delas, e os envia para a API do backend.

**Os dados são sintéticos.** Nenhum valor foi medido em rede real nem ajustado a uma. Servem para desenvolver e
avaliar o pipeline; um bom resultado aqui não indica desempenho em uma operadora.

É um projeto separado do backend: não importa código dele nem acessa o banco.

## Uso

No PowerShell, dentro de `simulator`:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt

python -m network_simulator generate --config configs/mixed.yaml --output output/mixed
python -m network_simulator publish output/mixed --api-url http://127.0.0.1:8000/api/v1 --create-cells
```

Ajuste a porta da API se necessário (por exemplo, 8001). `publish`, `stream` e `serve` entram na API com `API_USER` e
`API_PASSWORD`, de um usuário operador (no Compose: `servico` e `servico-demo`). Testes: `python -m pytest`.

| Opção de `generate` | Efeito |
|---|---|
| `--format csv` | Grava CSV em vez de Parquet, com os mesmos valores |
| `--force` | Aceita uma pasta com conteúdo. Remove só `manifest.json`, `events.json`, `disturbances.json` e `metrics-NNNN`; outros arquivos ficam |

| Opção de `publish` | Efeito |
|---|---|
| `--create-cells` | Cria a região e as células que faltam, sem alterar as existentes. Sem ela, célula ausente é erro e nada é enviado |
| `--timeout` | Segundos por requisição (padrão: 120) |

O envio segue a ordem células, simulação com gabarito, métricas. Pode ser repetido à vontade: se for interrompido,
rode de novo, e o que já foi recebido aparece como `duplicated`. Linha rejeitada interrompe o envio com os motivos e
código de saída 1.

### Transmitir pelo Kafka

```powershell
python -m network_simulator stream output/development --api-url http://127.0.0.1:8000/api/v1 --create-cells --speed 60x --hours 12
```

Registra células, simulação e gabarito pela API e transmite as medições em ordem de tempo. Só termina depois de o
Kafka confirmar cada uma. Interrompido, pode ser repetido: o `event_id` é o mesmo.

| Opção de `stream` | Efeito |
|---|---|
| `--speed` | `realtime`, `max` ou um fator, como `60x` (padrão): 1 minuto simulado por segundo |
| `--start`, `--hours` | Transmite só um trecho do dataset |
| `--scenario`, `--output` | Injeta as degradações de um YAML ([exemplo](scenarios/backhaul.yaml)), contadas do início da transmissão, e grava o dataset resultante com o gabarito |
| `--duplicate`, `--delay`, `--delay-minutes`, `--out-of-order` | Defeitos de entrega em uma fração dos eventos, para testar os consumidores |
| `--bootstrap-servers`, `--topic` | Padrão: `KAFKA_BOOTSTRAP_SERVERS` ou `127.0.0.1:29092`, e `network-metrics` |

Com `--scenario`, é outra simulação, com outro id. Fora das janelas injetadas, os valores são os do dataset original
(`keep_events: false` também retira as degradações dele).

### Modo serviço

```powershell
python -m network_simulator serve --config configs/development.yaml --api-url http://127.0.0.1:8000/api/v1
```

É o serviço `simulator` do Compose. Espera comandos no tópico `simulation-commands` (iniciar, injetar, parar), executa
uma transmissão por vez e informa o andamento pela API. A configuração define a rede; os eventos dela são retirados, e a
simulação começa normal.

A injeção não cria outra simulação: vale a partir da próxima medição ainda não enviada, muda só a janela e a célula
pedidas, e entra no gabarito antes da primeira medição alterada. Duas injeções sobrepostas na mesma célula são recusadas.
Se o serviço cair, a sessão termina como falha, e é preciso iniciar outra.

## Arquivos gerados

| Arquivo | Conteúdo |
|---|---|
| `manifest.json` | ID da simulação, versão do gerador, configuração completa, período, células e total de linhas |
| `events.json` | Gabarito: célula, tipo, severidade, início (inclusivo) e fim (exclusivo) |
| `disturbances.json` | Perturbações normais e medições ausentes. Só para diagnóstico: não vai para a API |
| `metrics-0001.parquet`, ... | Métricas no [contrato v1](../docs/data-dictionary/network-metrics.md), até 50.000 linhas por arquivo |

Os arquivos de métricas não têm rótulo nem pista do gabarito ou das perturbações. Não use os demais como entrada de
modelo: o manifesto tem a configuração dos eventos, e `disturbances.json` diz o que é oscilação normal.

Nem todo instante tem linha: cerca de 0,5% das medições se perdem, e `total_rows` conta as que existem.

## Configurações prontas

| Arquivo | Uso |
|---|---|
| `normal`, `congestion`, `interference`, `outage`, `backhaul` | Desenvolvimento, com um comportamento por vez |
| `mixed` | Verificações rápidas e calibração do simulador: severidade 0,3 a 0,7 e duração de 60 a 240 min |
| `development` | Treino, validação e teste da Etapa 3: igual a `mixed`, com 40 células (`DEV`) e seed 314 |
| `holdout` | **Somente o teste final.** Não use em treino, ajuste de parâmetros nem escolha de limiares |

`holdout` tem outra seed, outro período, outras células e faixas ausentes de `mixed` e `development`: 6 eventos leves e curtos
(0,1 a 0,25; 15 a 45 min) e 2 fortes e longos (0,75 a 1; 300 a 480 min) por célula e tipo. Olhar o resultado nele e voltar a ajustar o
modelo já o torna parte do treino.

## Configuração

```yaml
scenario: exemplo
seed: 42
start: 2026-01-05T00:00:00-03:00 # fuso obrigatório
duration_days: 7
interval_minutes: 5 # precisa dividir o dia em partes iguais
timezone: America/Sao_Paulo # define o horário de pico
region: { name: Simulação, state: SP } # latitude e longitude são opcionais
cells: { count: 5, prefix: SIM } # SIM-001 a SIM-005
events:
  explicit:
    - cell_code: SIM-001
      event_type: congestion # ou interference, outage, backhaul_degradation
      severity: 0.6 # maior que 0, até 1
      started_at: 2026-01-06T18:00:00-03:00
      ended_at: 2026-01-06T20:00:00-03:00
  random:
    - event_type: outage
      count_per_cell: 2
      severity: { min: 0.3, max: 0.7 }
      duration_minutes: { min: 60, max: 240 }
disturbances: # opcional; sem a seção, ou sem um dos tipos, a perturbação fica desligada
  loss_spike:
    per_day: 1.5 # média por célula
    magnitude: { min: 0.15, max: 0.8 }
    duration_minutes: { min: 5, max: 15 } # no mínimo uma medição
  missing:
    fraction: 0.005
```

- A quantidade de eventos sorteados é **por célula**. Se fosse um total a distribuir, acrescentar células mudaria os
  eventos das que já existem.
- Eventos da mesma célula não se sobrepõem. Se um não couber, ou se um explícito cair sobre um sorteado, a geração
  falha com a explicação; o sorteado não muda de lugar.
- As perturbações são `loss_spike`, `latency_spike`, `sinr_dip`, `traffic_surge` e `missing`. As configurações prontas
  usam todas, com os mesmos valores.
- Campo desconhecido, data sem fuso e data numérica são rejeitados.

## Reprodutibilidade

- A mesma configuração, com a mesma versão do gerador, produz os mesmos arquivos. `simulation_run_id` é um UUID
  derivado das duas, e os demais IDs derivam dele.
- Cada célula e cada finalidade (perfil, ruído de um indicador, evento, perturbação) tem um fluxo aleatório próprio, obtido de
  seed e `cell_code` com SHA-256. Acrescentar células não altera as existentes, e acrescentar um evento só altera
  valores dentro da janela dele. As perturbações são as mesmas com ou sem eventos. Nos sorteados, acrescente ao fim da lista `random`.
- **Ao mudar o modelo, aumente `GENERATOR_VERSION`.** Sem isso, dados diferentes teriam os mesmos IDs, e a API os
  trataria como repetidos. O teste `test_known_values` falha para lembrar.
- As versões das dependências são fixas porque o NumPy pode mudar seus geradores entre versões. Em outro
  processador, a última casa decimal de um valor pode diferir.

## Modelo dos indicadores

Cada célula sorteia um perfil: capacidade, carga média, horário de pico, RSRP, SINR, latência e perda de base.
Todo ruído é AR(1): o valor atual depende do anterior, com memória de 20 a 240 minutos conforme o indicador.

| Indicador | Como é obtido |
|---|---|
| Demanda | Ciclo diário no horário local (madrugada baixa, platô comercial, pico à noite), mais leve no fim de semana |
| `prb_utilization` | Demanda com saturação suave: aproxima-se de 100% sem chegar lá |
| `active_connections` | Proporcional à demanda |
| `rsrp` | Perfil da célula e ruído lento; não depende da carga |
| `sinr` | Perfil e parte do ruído do RSRP, menos até 4 dB por ocupação |
| `throughput_dl`, `throughput_ul` | Por usuário: pico × eficiência espectral (Shannon) × parcela livre da célula |
| `latency_ms` | Sobe pouco com a ocupação e de forma quadrática acima de 80% de PRB |
| `packet_loss` | Base, sobrecarga acima de 80% de PRB e SINR baixo |
| `handover_success_rate` | Nulo quando não houve tentativa, o que depende do número de usuários |
| `availability` | 100, com perdas pequenas e raras |

| Evento | Efeito, proporcional à severidade |
|---|---|
| `congestion` | Leva a demanda a pelo menos 0,80 da capacidade em qualquer horário, mais até 0,35 pela severidade. PRB, conexões, latência e perda sobem; throughput cai; SINR cai um pouco, pela carga |
| `interference` | SINR cai até 9 dB; throughput cai; perda sobe até 0,35 ponto, além do efeito do SINR; handover piora |
| `backhaul_degradation` | Latência sobe até 26 ms; perda sobe até 0,35 ponto; throughput cai até 40%; rádio e PRB iguais |
| `outage` | `availability = 0` e demais indicadores nulos, do início ao fim. A severidade é registrada, mas não muda o efeito |

Fora `outage`, a intensidade sobe nos primeiros 25% da duração e desce nos últimos 25%.

### Perturbações normais

Oscilações do dia a dia que **não são anomalias** e não entram no gabarito. Existem para que um valor alto isolado não
baste para apontar um evento.

| Perturbação | Frequência por célula | Efeito |
|---|---|---|
| `loss_spike` | 1,5 por dia | +0,15 a +0,8 ponto de perda, por 5 a 15 min |
| `latency_spike` | 1,5 por dia | +5 a +35 ms, por 5 a 15 min |
| `sinr_dip` | 1,5 por dia | -2 a -7 dB, por 5 a 15 min, com reflexo em throughput e perda |
| `traffic_surge` | 0,2 por dia | Demanda +0,15 a +0,25, por 60 a 180 min, sem passar de 0,72 por causa dela |
| `missing` | 0,5% das medições | A linha não existe no arquivo. Todo evento mantém ao menos uma medição |

Duas perturbações do mesmo tipo podem se cruzar; vale a maior. O que separa `traffic_surge` de `congestion` é a
sobrecarga: a primeira para em cerca de 70% de PRB, e a segunda passa de 80% (com severidade abaixo de 0,12, fica
pouco abaixo disso).

## Dificuldade dos dados

```powershell
python tools/difficulty.py output/mixed
```

Mede o quanto os eventos se destacam, com o F1 por medição no melhor limiar de cada pontuação:

- **A, limiar único:** o melhor entre todos os indicadores, nos dois sentidos. Por tipo, compara só as medições daquele
  tipo com as normais.
- **B, desvio contextual:** z-score robusto por célula, hora local e tipo de dia; média móvel dos últimos 30 minutos;
  média dos valores absolutos.
- **C, referência supervisionada:** `HistGradientBoostingClassifier` com as variáveis de B, treinado nos primeiros 70%
  do período e avaliado nos 30% finais.

**Não são resultados de detecção.** A e B escolhem o limiar olhando o gabarito, C escolhe o limiar nos 30% em que é
avaliado, e os z-scores usam a mediana do período inteiro, inclusive o futuro. Um detector real não tem nada disso. O
relatório deixa `outage` de fora, porque `availability = 0` já o identifica.

### Calibração

Na versão 1.0.0, `packet_loss > 0,33` sozinho atingia 0,79 no `mixed`. A versão 2.0.0 foi ajustada somente no `mixed`:

| Tentativa | A | A por tipo (maior) | B | C |
|---|---|---|---|---|
| Meta | 0,40 a 0,60 | até 0,65 | A + 0,08 | 0,75 a 0,92 |
| Valores iniciais | 0,539 | 0,582 | 0,551 | 0,781 |
| 1: latência do backhaul de 16 para 26 ms; teto do `traffic_surge` de 0,40 para 0,30 | 0,540 | 0,582 | 0,594 | 0,803 |
| 2: teto do `loss_spike` de 1,2 para 0,8; do `traffic_surge` de 0,30 para 0,25 | 0,540 | 0,582 | 0,631 | 0,805 |

Um teste mantém o `mixed` dentro das metas. O `holdout` foi medido uma única vez, depois de tudo definido, e não
motivou nenhum ajuste: A 0,607, B 0,730 e C 0,800. Aqui C treina no próprio `holdout`; na Etapa 3 o modelo foi treinado no
`development` ([resultado](../docs/ml/ANOMALY_DETECTION.md)). Nos eventos leves de `interference` e `backhaul_degradation`, C reconhece só 8% a
9% das medições: eles ficam perto do limite do que é possível detectar.

### Simplificações

- As células são independentes: a queda de uma não leva tráfego nem interferência às vizinhas.
- Degradações não se combinam na mesma célula, e a recuperação termina junto com a janela do evento.
- Não há feriados, crescimento de tráfego, manutenção programada nem medições atrasadas. As ausentes são
  independentes entre si, sem quedas longas da coleta.
- A interferência não aumenta o PRB, embora na prática sejam necessários mais recursos para o mesmo tráfego.
- Os coeficientes foram escolhidos para dar ordens de grandeza plausíveis, e não calibrados.
- Um modelo treinado aqui aprende estas fórmulas. `holdout` reduz esse viés, mas não o elimina.
