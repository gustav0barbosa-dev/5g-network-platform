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

Ajuste a porta da API se necessário (por exemplo, 8001). Testes: `python -m pytest`.

| Opção de `generate` | Efeito |
|---|---|
| `--format csv` | Grava CSV em vez de Parquet, com os mesmos valores |
| `--force` | Aceita uma pasta com conteúdo. Remove só `manifest.json`, `events.json` e `metrics-NNNN`; outros arquivos ficam |

| Opção de `publish` | Efeito |
|---|---|
| `--create-cells` | Cria a região e as células que faltam, sem alterar as existentes. Sem ela, célula ausente é erro e nada é enviado |
| `--timeout` | Segundos por requisição (padrão: 120) |

O envio segue a ordem células, simulação com gabarito, métricas. Pode ser repetido à vontade: se for interrompido,
rode de novo, e o que já foi recebido aparece como `duplicated`. Linha rejeitada interrompe o envio com os motivos e
código de saída 1.

## Arquivos gerados

| Arquivo | Conteúdo |
|---|---|
| `manifest.json` | ID da simulação, versão do gerador, configuração completa, período, células e total de linhas |
| `events.json` | Gabarito: célula, tipo, severidade, início (inclusivo) e fim (exclusivo) |
| `metrics-0001.parquet`, ... | Métricas no [contrato v1](../docs/data-dictionary/network-metrics.md), até 50.000 linhas por arquivo |

Os arquivos de métricas não têm rótulo nem pista do gabarito. O manifesto tem a configuração dos eventos: não o use
como entrada de modelo.

## Configurações prontas

| Arquivo | Uso |
|---|---|
| `normal`, `congestion`, `interference`, `outage`, `backhaul` | Desenvolvimento, com um comportamento por vez |
| `mixed` | Treino e ajuste: severidade 0,3 a 0,7 e duração de 60 a 240 min |
| `holdout` | **Somente o teste final.** Não use em treino, ajuste de parâmetros nem escolha de limiares |

`holdout` tem outra seed, outro período, outras células e faixas ausentes de `mixed`: eventos leves e curtos
(0,1 a 0,25; 15 a 45 min) e fortes e longos (0,75 a 1; 300 a 480 min). Olhar o resultado nele e voltar a ajustar o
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
```

- A quantidade de eventos sorteados é **por célula**. Se fosse um total a distribuir, acrescentar células mudaria os
  eventos das que já existem.
- Eventos da mesma célula não se sobrepõem. Se um não couber, ou se um explícito cair sobre um sorteado, a geração
  falha com a explicação; o sorteado não muda de lugar.
- Campo desconhecido, data sem fuso e data numérica são rejeitados.

## Reprodutibilidade

- A mesma configuração, com a mesma versão do gerador, produz os mesmos arquivos. `simulation_run_id` é um UUID
  derivado das duas, e os demais IDs derivam dele.
- Cada célula e cada finalidade (perfil, ruído de um indicador, evento) tem um fluxo aleatório próprio, obtido de
  seed e `cell_code` com SHA-256. Acrescentar células não altera as existentes, e acrescentar um evento só altera
  valores dentro da janela dele. Nos sorteados, acrescente ao fim da lista `random`.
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
| `congestion` | Soma demanda: PRB, conexões, latência e perda sobem; throughput cai; SINR cai um pouco, pela carga |
| `interference` | SINR cai até 16 dB; throughput cai; perda sobe; handover piora |
| `backhaul_degradation` | Latência sobe até 70 ms; perda sobe; throughput cai; rádio e PRB iguais |
| `outage` | `availability = 0` e demais indicadores nulos, do início ao fim. A severidade é registrada, mas não muda o efeito |

Fora `outage`, a intensidade sobe nos primeiros 25% da duração e desce nos últimos 25%.

### Simplificações

- As células são independentes: a queda de uma não leva tráfego nem interferência às vizinhas.
- Degradações não se combinam na mesma célula, e a recuperação termina junto com a janela do evento.
- Não há feriados, crescimento de tráfego, manutenção programada, falhas de coleta nem medições atrasadas.
- A interferência não aumenta o PRB, embora na prática sejam necessários mais recursos para o mesmo tráfego.
- Os coeficientes foram escolhidos para dar ordens de grandeza plausíveis, e não calibrados.
- Um modelo treinado aqui aprende estas fórmulas. `holdout` reduz esse viés, mas não o elimina.
