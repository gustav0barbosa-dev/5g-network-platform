# Inteligência operacional: classificação, risco, explicações e incidentes (Etapa 4)

Fluxo: dataset → detector (LOF, da Etapa 3, sem reajuste) → alertas → classificação → risco → explicação →
`publish` → API → incidentes. `analytics` calcula classe, risco e explicação; o backend valida, grava e aplica as
regras de incidente. Os dois não compartilham código.

**Os dados são sintéticos.** O classificador aprende as regras do simulador, que injeta cada tipo de degradação com
uma assinatura fixa nos indicadores. Os números abaixo mostram que o pipeline funciona e permitem comparar as
abordagens entre si; não indicam o desempenho em uma rede real.

## Alertas como exemplos

Cada alerta do LOF é avaliado em dois momentos, cada um só com dados até aquele instante:

| Momento | Quando |
|---|---|
| confirmation | Na segunda medição detectada, quando o alerta passa a existir |
| final | 15 minutos depois da última medição detectada, quando se sabe que ele terminou |

Variáveis: média do desvio sazonal com sinal de cada um dos 9 indicadores nas medições detectadas até o momento,
maior pontuação do detector, quantidade de medições detectadas e minutos desde o início. Não entram célula, data,
hora nem nada do gabarito. Rótulo, só para treino e avaliação: o evento com maior sobreposição; sem evento,
`normal_variation`; alerta que só cruza outage fica de fora. Outage continua por regra (`availability = 0`).

Treino: alertas do treino do `development` (60%; 349 em confirmation, 84 falsos). Validação: 168 alertas (78
falsos). Nos alertas do treino, a referência sazonal é a do próprio período, o que deixa os desvios um pouco menores
que em dados novos.

## Classificação

| Abordagem | Como decide |
|---|---|
| `rules` | Regra legível, sem treino. Congestionamento: PRB e conexões acima do esperado; interferência: SINR e handover abaixo; backhaul: latência acima sem PRB alto (desvio de PRB abaixo de 2). O tipo é o de maior força; vira `normal_variation` se a força for menor que um mínimo ou a duração curta |
| `xgboost` | `XGBClassifier` multiclasse com as 4 classes |
| `rules_filtered` | O XGBoost decide só entre alerta real e `normal_variation`; o tipo vem da regra |

Protocolo: ajuste no treino; na validação, os cortes, os hiperparâmetros, a estrutura (um modelo por momento ou um só
com o momento como variável) e a abordagem. O corte de descarte é o que descarta mais alertas falsos **mantendo pelo
menos 95% dos alertas reais** da validação: para a regra, o par (força mínima, minutos mínimos); para os outros, a
probabilidade mínima de `normal_variation`. A abordagem é a de maior F1 macro médio nos dois momentos, salvo se uma
mais simples ficar a menos de 0,01 (ordem: `rules`, `rules_filtered`, `xgboost`). Depois, uma única vez cada: teste
do `development`, `replica` e `acceptance` (os dois últimos como rede nova).

Grade do XGBoost: `max_depth` 2, 4 ou 6; `n_estimators` 100 ou 300; `learning_rate` 0,05 ou 0,2. São 12 combinações
de hiperparâmetros; com as duas estruturas, 24 configurações por abordagem, todas registradas no `metadata.json`.

### Validação

| Abordagem | Escolhida | F1 macro confirmation | F1 macro final | Corte (confirmation / final) |
|---|---|---|---|---|
| rules | sem treino | 0,652 | 0,731 | força ≥ 1,0 / força ≥ 1,75 e 30 min |
| rules_filtered | um modelo; depth 2, 300 árvores, 0,05 | 0,615 | 0,800 | P(normal) ≥ 0,795 / ≥ 0,469 |
| **xgboost** | um modelo; depth 2, 300 árvores, 0,2 | **0,696** | **0,802** | P(normal) ≥ 0,888 / ≥ 0,631 |

Escolha: `xgboost` (média 0,749, contra 0,707 e 0,691), com um único modelo e o momento como variável.

### Resultados (executados uma vez cada)

F1 macro com IC 95% por reamostragem de células; "reais mantidos" e "falsos descartados" com IC 95%.

| Dataset | Momento | Abordagem | F1 macro | Tipo certo (reais) | Reais mantidos | Falsos descartados | Eventos perdidos | Falsos/célula/dia |
|---|---|---|---|---|---|---|---|---|
| teste do `development` (107 reais, 65 falsos) | confirmation | rules | 0,669 (0,603–0,726) | 86,0% | 94,4% (88,7–98,9) | 32,3% (21,8–43,1) | 6/106 | 0,271 → 0,183 |
| | | rules_filtered | 0,605 (0,536–0,662) | 86,9% | 97,2% | 18,5% | 3/106 | 0,271 → 0,221 |
| | | **xgboost** | 0,751 (0,697–0,799) | 93,5% | 97,2% (93,9–100) | 43,1% (32,7–52,4) | 3/106 | 0,271 → 0,154 |
| | final | rules | 0,789 (0,735–0,840) | 90,7% | 93,5% (89,1–97,3) | 55,4% (44,9–66,1) | 7/106 | 0,271 → 0,121 |
| | | rules_filtered | 0,841 (0,792–0,887) | 95,3% | 99,1% | 64,6% | 1/106 | 0,271 → 0,096 |
| | | **xgboost** | 0,867 (0,821–0,907) | 98,1% | 99,1% (97,0–100) | 66,2% (55,2–76,0) | 1/106 | 0,271 → 0,092 |
| `replica` (196 reais, 124 falsos) | confirmation | rules | 0,683 (0,633–0,732) | 92,9% | 97,4% | 25,0% (16,7–33,3) | 5/193 | 0,258 → 0,194 |
| | | rules_filtered | 0,727 (0,692–0,766) | 92,3% | 96,9% | 37,9% | 5/193 | 0,258 → 0,160 |
| | | **xgboost** | 0,776 (0,733–0,819) | 93,4% | 95,4% (92,3–98,2) | 47,6% (38,9–57,3) | 8/193 | 0,258 → 0,135 |
| | final | rules | 0,771 (0,719–0,820) | 91,8% | 93,4% | 47,2% (36,3–57,7) | 12/193 | 0,256 → 0,135 |
| | | rules_filtered | 0,856 (0,822–0,890) | 96,9% | 99,0% | 65,0% | 2/193 | 0,256 → 0,090 |
| | | **xgboost** | 0,884 (0,855–0,912) | 98,5% | 99,0% (97,3–100) | 69,1% (63,1–75,6) | 2/193 | 0,256 → 0,079 |
| `acceptance` (91 reais, 77 falsos) | confirmation | rules | 0,636 (0,568–0,698) | 92,3% | 95,6% | 22,1% (12,9–30,7) | 3/88 | 0,321 → 0,250 |
| | | rules_filtered | 0,654 (0,583–0,721) | 92,3% | 97,8% | 28,6% | 2/88 | 0,321 → 0,229 |
| | | **xgboost** | 0,701 (0,637–0,764) | 93,4% | 95,6% (91,1–98,9) | 37,7% (30,6–45,5) | 4/88 | 0,321 → 0,200 |
| | final | rules | 0,704 (0,639–0,761) | 83,5% | 84,6% (78,3–91,1) | 48,1% (39,4–56,5) | 11/88 | 0,321 → 0,167 |
| | | rules_filtered | 0,830 (0,764–0,891) | 92,3% | 96,7% | 72,7% (61,7–83,2) | 2/88 | 0,321 → 0,087 |
| | | **xgboost** | 0,845 (0,786–0,903) | 97,8% | 97,8% (94,9–100) | 67,5% (53,8–79,5) | 1/88 | 0,321 → 0,104 |

"Eventos perdidos": eventos que algum alerta detectava e que deixam de ser detectados porque todos os alertas que os
cruzam foram descartados. "Tipo certo" conta, entre os alertas reais, os que receberam a classe do evento.

Matriz de confusão do `xgboost` no `acceptance`, momento final (linhas: rótulo; colunas: previsto):

| | congestion | interference | backhaul | normal |
|---|---|---|---|---|
| congestion | 37 | 0 | 0 | 0 |
| interference | 0 | 31 | 0 | 1 |
| backhaul_degradation | 0 | 0 | 21 | 1 |
| normal_variation | 11 | 3 | 11 | 52 |

Os alertas falsos que sobram são classificados principalmente como congestionamento ou backhaul: picos normais de
tráfego e de latência que o simulador injeta parecem degradações curtas.

Recortes do `xgboost` no `acceptance`, momento final (alertas reais: total, mantidos, tipo certo): severidade até
0,25: 10, 10, 10; 0,25 a 0,40: 20, 20, 20; 0,40 a 0,55: 22, 21, 21; 0,55 a 0,70: 17, 17, 17; 0,70 a 1: 22, 21, 21.
Duração até 60 min: 20, 20, 20; mais de 240 min: 22, 21, 21. Em confirmation, 2 dos 20 alertas de 0,25 a 0,40 são
descartados.

### Os dois lados

- **Ganho:** o XGBoost descarta de 66% a 69% dos alertas falsos em final, contra 47% a 55% da regra, e acerta o tipo
  de 98% dos alertas reais. Em `replica`, os alertas falsos por célula e dia caem de 0,256 para 0,079.
- **Custo:** os eventos leves. No protótipo, o XGBoost descartou parte dos eventos leves do `holdout`. Aqui, no
  `acceptance`, os poucos alertas de eventos leves que o LOF produz são mantidos em final (10 de 10 até 0,25), mas
  isso diz pouco: o gargalo está antes, no detector, que perde a maioria dos eventos leves e curtos (Etapa 3). Em
  confirmation o descarte é maior e perde de 3 a 8 eventos por dataset.
- `rules_filtered` fica perto do `xgboost` em final (dentro dos intervalos) e é mais fácil de explicar; em
  confirmation é a pior das três no `development`.
- Comparação com o protótipo (`replica`, só ordem de grandeza): tipo certo em final 98,5% (protótipo 98%), falsos
  descartados em final 69% (94%), tipo certo em confirmation 93% (89%), falsos descartados em confirmation 48% (85%).
  O corte de 95% de alertas reais mantidos é mais conservador que o do protótipo: descarta menos alertas falsos.

## Risco operacional

Score de 0 a 100 por uma **política explícita, não por um modelo**. Pesos, divisores e faixas são decisão de projeto
e não foram ajustados com os resultados. Ficam em `analytics/network_analytics/risk.py`, com a versão `risk-v1`
gravada em cada análise, e numa cópia em `backend/app/modules/analyses/risk_policy.py`. Os dois lados testam
[`risk_policy_examples.json`](risk_policy_examples.json).

| Componente | Definição | Peso |
|---|---|---|
| deviation | Média dos desvios sazonais desfavoráveis nas medições detectadas, dividida por 10 | 0,35 |
| affected_indicators | Indicadores com desvio desfavorável médio de 3 ou mais, dividido por 9 | 0,15 |
| persistence | Minutos desde o início, dividido por 240, até 1 | 0,20 |
| user_impact | Conexões esperadas para a célula e a hora, sobre a maior conexão esperada dela na semana | 0,20 |
| spread | Outras células da região com alerta já confirmado e aberto no instante, sobre o total de outras | 0,10 |

- Desfavorável: abaixo do esperado em RSRP, SINR, throughput e handover; acima em latência, perda, PRB e conexões.
  Desvio favorável conta zero: carga abaixo do esperado não aumenta o risco.
- Outage: deviation e affected_indicators valem 1, e o score nunca fica abaixo de 50.
- Spread nulo (célula única na região): os pesos restantes são redistribuídos na proporção.
- Faixas: LOW abaixo de 25; MEDIUM de 25 a menos de 50; HIGH de 50 a menos de 75; CRITICAL de 75 ou mais.

Justificativas: o desvio é o sinal mais direto de degradação e leva o maior peso; persistência e impacto em usuários
distinguem um pico curto de madrugada de uma degradação longa no horário de pico; o espalhamento pesa pouco porque o
simulador gera células independentes.

Verificação no teste do `development`, sem ajustar os pesos depois (momento final, alertas do LOF):

| Faixa | Reais | Falsos |
|---|---|---|
| CRITICAL | 0 | 0 |
| HIGH | 24 | 0 |
| MEDIUM | 73 | 34 |
| LOW | 10 | 31 |

Correlação de Spearman entre o score final e a severidade injetada: **0,19** (107 alertas reais; no protótipo, a
pontuação do LOF sozinha dava 0,32). Dos 20 alertas de maior risco, 20 são reais. A correlação é modesta, como
esperado: a severidade injetada não inclui duração nem impacto, que pesam 40% do score. Em `replica`: 0,23 e 19 dos
20 maiores são reais; em `acceptance`, que tem eventos fortes: 0,46 e 19 de 20. Nenhum alerta do LOF chega a
CRITICAL em final nesses três datasets; as faixas CRITICAL observadas vêm dos outages.

## Explicações

Cada alerta leva dois níveis em cada momento:

- **Detecção** (`seasonal_deviation`): os 3 indicadores de maior desvio sazonal médio, com observado, esperado e se
  o desvio é desfavorável.
- **Classificação**: se a classe veio do XGBoost, os 3 maiores valores SHAP para a classe escolhida, calculados pelo
  próprio XGBoost (`pred_contribs=True`, exatos; a soma com o valor base é a margem do modelo, conferida em teste).
  Se veio da regra, os desvios que a satisfizeram ou o motivo do descarte.

Frase montada por modelo de texto, sem LLM. Exemplo real (`mixed`, SIM-010): "Ocupação de PRB 53,1%, contra 25,3%
esperados para a célula neste horário, e conexões ativas 199,4 contra 99,8: compatível com congestionamento."

## Incidentes

Aplicadas pelo backend em ordem cronológica por célula, ao registrar a análise:

1. Uma avaliação justifica incidente quando a classe não é `normal_variation` e o score é 25 ou mais.
2. O incidente abre no `assessed_at` da primeira avaliação que o justifique; se confirmation não justificar e final
   justificar, ele abre em final.
3. Uma anomalia com a mesma classe que comece até 60 minutos depois do fim da anterior entra no mesmo incidente.
4. Severidade e risk_score do incidente são os maiores já observados; a classe é a da avaliação mais recente, e a
   mudança entra no histórico (`reclassified`).
5. Se final virar `normal_variation` e nenhuma outra anomalia sustentar o incidente, o sistema o muda para
   `DISMISSED`.
6. Toda mudança gera um registro em `incident_events`, com `occurred_at` no tempo dos dados para o sistema e no tempo
   real para o operador.

Estados: OPEN → ACKNOWLEDGED → RESOLVED; OPEN → RESOLVED; OPEN ou ACKNOWLEDGED → DISMISSED. RESOLVED e DISMISSED
são finais. O sistema nunca marca RESOLVED sozinho: o fim da anomalia fica no histórico (`anomaly_ended`), e a decisão
é do operador. Incidentes pertencem a uma análise; outro modelo sobre os mesmos dados cria outro conjunto, e
reenviar uma análise idêntica não desfaz o que o operador mudou.

No `mixed` (rede nova, 40% finais, 10 células), a análise gerou 106 alertas (17 de outage) e 71 incidentes, 2 deles
descartados pelo sistema.

## Limitações

- Dados sintéticos: o classificador aprende as assinaturas do simulador. Não há evidência de desempenho em rede real.
- Poucos exemplos: 349 alertas de treino e 168 de validação. As escolhas de corte e de abordagem variam com poucas
  dezenas de alertas, e os intervalos são largos.
- O classificador só vê o que o detector entrega: eventos leves e curtos que o LOF não detecta não chegam a ele.
- Os pesos do risco são uma decisão de projeto, não uma estimativa. A severidade injetada não é uma medida de risco
  operacional.
- O spread considera uma região por dataset, como o simulador gera; o backend não recalcula o spread.
- Na análise em lote, as regras de incidente rodam uma vez, no registro. Na contínua, a cada avaliação, com o mesmo
  resultado ([`STREAMING.md`](../architecture/STREAMING.md)).
