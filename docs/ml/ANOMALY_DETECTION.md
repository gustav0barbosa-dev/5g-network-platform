# Detecção de anomalias: relatório do experimento (Etapa 3)

**Pergunta:** quanto a detecção contextual e o Isolation Forest acrescentam a um limiar simples, sem usar informação
do futuro?

**Resposta curta:** a referência sazonal é o que faz a diferença. Com ela, o F1 por medição sobe de 0,42 (limiar
único) para 0,69 no teste do `development`, e de 0,49 para 0,72 no `holdout`. O Isolation Forest **não superou** a
estatística sazonal: ficou 0,041 abaixo no teste (IC 95% de -0,063 a -0,020) e empatou no `holdout` (+0,009, IC de
-0,004 a +0,024). O detector escolhido pelo protocolo foi o LOF, melhor no teste (0,751), mas no `holdout` ficou
igual à estatística sazonal (0,729 contra 0,724). Os dados são sintéticos: os resultados valem para este simulador,
não para redes reais.

Como usar e definições de features, detectores e métricas: [`analytics/README.md`](../../analytics/README.md).

## Dados

| Dataset | Uso | Células | Linhas | Eventos | Período |
|---|---|---|---|---|---|
| `development` (seed 314) | Treino 60%, validação 20%, teste 20% | 40 | 343.833 | 640 | 05/01 a 04/02/2026 |
| `holdout` (seed 7919) | Rede nova: referência nos 60% iniciais, avaliação nos 40% finais | 10 | 85.974 | 320 | 04/05 a 03/06/2026 |
| `mixed` | Só `detect`, como exemplo | 10 | 85.946 | 160 | 05/01 a 04/02/2026 |

`development` repete o `mixed` (severidade 0,3 a 0,7, de 60 a 240 min), com 40 células. O `holdout` tem eventos
fora dessas faixas: leves e curtos (0,1 a 0,25; 15 a 45 min) e fortes e longos (0,75 a 1; 300 a 480 min).

## Validação: combinações testadas

F1 por medição na validação do `development` (67.696 medições, 2.554 em evento, 90 eventos sem outage).

| Detector | Hiperparâmetros | F1 |
|---|---|---|
| threshold | `latency_ms` acima de 20,93 | 0,5100 |
| rolling_zscore | 24 h, mínimo de 12 medições | 0,4113 |
| seasonal_deviation | - | 0,6204 |
| isolation_forest | 100 árvores; max_samples 256; max_features 0,5 / 1,0 | 0,5634 / 0,5756 |
| isolation_forest | 100 árvores; max_samples 1024; max_features 0,5 / 1,0 | 0,5402 / 0,5504 |
| isolation_forest | 100 árvores; max_samples 4096; max_features 0,5 / 1,0 | 0,5230 / 0,5573 |
| isolation_forest | 300 árvores; max_samples 256; max_features 0,5 / **1,0** | 0,5486 / **0,5844** |
| isolation_forest | 300 árvores; max_samples 1024; max_features 0,5 / 1,0 | 0,5285 / 0,5635 |
| isolation_forest | 300 árvores; max_samples 4096; max_features 0,5 / 1,0 | 0,5073 / 0,5545 |
| isolation_forest_raw | os escolhidos acima | 0,4295 |
| lof (amostra de 5.000) | n_neighbors 5 / 25 / 75 / 250 / **750** | 0,0779 / 0,0732 / 0,1658 / 0,5763 / **0,6593** |

| Detector | Precision | Recall | F1 (IC 95%) | AP | Eventos | Falsos por célula e dia |
|---|---|---|---|---|---|---|
| threshold | 0,548 | 0,477 | 0,510 (0,431 a 0,578) | 0,303 | 64/90 | 1,06 |
| rolling_zscore | 0,429 | 0,395 | 0,411 (0,364 a 0,457) | 0,350 | 64/90 | 0,59 |
| seasonal_deviation | 0,581 | 0,665 | 0,620 (0,563 a 0,670) | 0,611 | 87/90 | 0,45 |
| **lof** | 0,639 | 0,681 | **0,659** (0,609 a 0,702) | 0,572 | 89/90 | 0,33 |
| isolation_forest | 0,596 | 0,574 | 0,584 (0,522 a 0,638) | 0,599 | 80/90 | 0,39 |
| isolation_forest_raw | 0,413 | 0,447 | 0,429 (0,368 a 0,482) | 0,358 | 77/90 | 1,13 |

Escolha: LOF, com F1 0,039 acima do segundo, mais que a margem de 0,01 que favoreceria o mais simples.

### Ajuste da grade do LOF, feito antes do teste

A grade inicial do LOF era 20, 100 e 300 vizinhos sobre 20.000 medições. O melhor (300, F1 0,186) estava na borda,
então a grade foi ampliada, olhando só a validação, até o ganho ficar abaixo de 0,01:

| Amostra | Vizinhos | F1 validação |
|---|---|---|
| 20.000 | 20 / 100 / 300 | 0,073 / 0,075 / 0,186 |
| 20.000 | 1.000 / 2.000 / 3.000 | 0,600 / 0,647 / 0,659 |
| 20.000 | 5.000 / 8.000 / 12.000 | 0,664 / 0,668 / 0,669 |
| 5.000 | 5 / 25 / 75 / 250 / 750 / 1.250 | 0,078 / 0,073 / 0,166 / 0,576 / 0,659 / 0,665 |

Com poucos vizinhos, as próprias degradações da amostra de treino (que não tem rótulos) formam grupos densos e
parecem normais. O que importa é a fração da amostra usada como vizinhança, perto de 15%. Foi adotada a amostra de
5.000 com 750 vizinhos: mesmo F1 que 20.000 com 3.000, com um modelo de 30 MB em vez de 150 MB. Ao todo o LOF teve
16 configurações avaliadas na validação, contra 12 do Isolation Forest (o limite do protocolo); isso favorece um
pouco o LOF na escolha. A grade do Isolation Forest também tem o melhor valor na borda (`max_samples` 256, o menor),
mas não foi ampliada para respeitar o limite de 12 combinações.

## Teste do `development` (executado uma vez)

67.975 medições, 3.252 em evento, 107 eventos, 40 células, 6 dias.

| Detector | Precision | Recall | F1 (IC 95%) | AP | Eventos | Atraso mediano | Falsos | Falsos por célula e dia |
|---|---|---|---|---|---|---|---|---|
| threshold | 0,529 | 0,342 | 0,415 (0,347 a 0,484) | 0,233 | 64/107 | 35 min | 271 | 1,13 |
| rolling_zscore | 0,483 | 0,387 | 0,430 (0,365 a 0,490) | 0,404 | 75/107 | 40 min | 148 | 0,62 |
| seasonal_deviation | 0,727 | 0,663 | 0,693 (0,662 a 0,722) | 0,723 | 101/107 | 35 min | 94 | 0,39 |
| **lof** (escolhido) | 0,806 | 0,704 | **0,751** (0,725 a 0,777) | 0,764 | 106/107 | 35 min | 65 | 0,27 |
| isolation_forest | 0,760 | 0,572 | 0,653 (0,606 a 0,692) | 0,709 | 91/107 | 35 min | 71 | 0,30 |
| isolation_forest_raw | 0,466 | 0,442 | 0,453 (0,398 a 0,504) | 0,399 | 90/107 | 35 min | 288 | 1,20 |

| Diferença de F1 | Valor | IC 95% |
|---|---|---|
| rolling_zscore - threshold | +0,015 | -0,062 a +0,092 |
| seasonal_deviation - threshold | +0,278 | +0,212 a +0,348 |
| lof - threshold | +0,336 | +0,273 a +0,402 |
| isolation_forest - threshold | +0,237 | +0,162 a +0,316 |
| isolation_forest_raw - threshold | +0,038 | -0,032 a +0,113 |
| isolation_forest - seasonal_deviation | -0,041 | -0,063 a -0,020 |

Recortes (eventos detectados; entre parênteses, recall por medição):

| Recorte | Eventos | threshold | seasonal_deviation | lof | isolation_forest |
|---|---|---|---|---|---|
| backhaul_degradation | 31 | 30 (0,619) | 28 (0,580) | 31 (0,700) | 22 (0,383) |
| congestion | 34 | 31 (0,494) | 34 (0,818) | 34 (0,781) | 34 (0,788) |
| interference | 42 | 3 (0,006) | 39 (0,599) | 41 (0,644) | 35 (0,538) |
| severidade 0,25 a 0,40 | 23 | 15 (0,259) | 21 (0,576) | 23 (0,653) | 17 (0,446) |
| severidade 0,40 a 0,55 | 52 | 26 (0,316) | 48 (0,649) | 51 (0,695) | 44 (0,570) |
| severidade 0,55 a 0,70 | 32 | 23 (0,433) | 32 (0,742) | 32 (0,752) | 30 (0,661) |
| até 60 min | 5 | 3 (0,383) | 5 (0,583) | 5 (0,617) | 5 (0,483) |
| 60 a 120 min | 29 | 16 (0,377) | 25 (0,602) | 28 (0,669) | 22 (0,509) |
| 120 a 180 min | 37 | 24 (0,366) | 36 (0,654) | 37 (0,687) | 31 (0,559) |
| 180 a 240 min | 36 | 21 (0,310) | 35 (0,692) | 36 (0,732) | 33 (0,606) |

Outage, pela regra `availability = 0`: 27/27 eventos, atraso mediano de 5 minutos, nenhum alerta falso.

## `holdout`, rede nova (executado uma vez)

Modelos, limiares e hiperparâmetros do `development`, sem reajuste; só a referência sazonal vem dos 60% iniciais do
próprio `holdout`, sem rótulos. 33.588 medições, 2.007 em evento, 93 eventos, 10 células, 12 dias.

| Detector | Precision | Recall | F1 (IC 95%) | AP | Eventos | Atraso mediano | Falsos por célula e dia |
|---|---|---|---|---|---|---|---|
| threshold | 0,621 | 0,404 | 0,490 (0,306 a 0,604) | 0,415 | 22/93 | 42,5 min | 0,99 |
| rolling_zscore | 0,498 | 0,399 | 0,443 (0,386 a 0,498) | 0,405 | 33/93 | 45 min | 0,57 |
| seasonal_deviation | 0,737 | 0,712 | 0,724 (0,664 a 0,772) | 0,766 | 50/93 | 25 min | 0,42 |
| **lof** (escolhido) | 0,750 | 0,710 | 0,729 (0,663 a 0,780) | 0,771 | 47/93 | 30 min | 0,38 |
| isolation_forest | 0,794 | 0,681 | 0,733 (0,682 a 0,771) | 0,763 | 47/93 | 30 min | 0,32 |
| isolation_forest_raw | 0,531 | 0,588 | 0,558 (0,469 a 0,653) | 0,557 | 36/93 | 25 min | 1,29 |

Diferenças de F1: seasonal_deviation - threshold +0,234 (+0,149 a +0,360); lof - threshold +0,240 (+0,151 a
+0,376); isolation_forest - threshold +0,243 (+0,153 a +0,383); isolation_forest - seasonal_deviation +0,009
(-0,004 a +0,024). Com 10 células, os intervalos são largos.

| Recorte (lof) | Eventos | Detectados | Recall por medição |
|---|---|---|---|
| leves e curtos (até 0,25; até 60 min) | 72 | 26 | 0,240 |
| fortes e longos (0,70 a 1; mais de 240 min) | 21 | 21 | 0,842 |
| backhaul_degradation leve | 23 | 1 | 0,038 |
| interference leve | 23 | 6 | 0,208 |
| congestion leve | 26 | 19 | 0,432 |

Outage: 33/33 eventos, atraso mediano de 5 minutos, nenhum alerta falso.

## Erros mais comuns

- **Eventos leves e curtos.** No `holdout`, os eventos de 15 a 45 minutos com severidade até 0,25 são a quase
  totalidade dos perdidos (46 dos 46 eventos perdidos pelo LOF). A média de 30 minutos dilui um evento de 15 minutos,
  e a degradação fica dentro da variação normal. No diagnóstico do simulador, até o classificador supervisionado
  reconhecia só 8% a 9% das medições dos leves de interferência e de backhaul.
- **Alertas falsos em perturbações normais.** No teste do `development`, o LOF deu 65 alertas falsos (mediana de 25
  min); o indicador de maior desvio foi `packet_loss` em 19 deles e `prb_utilization` em 13. Cerca de 29 se sobrepõem
  a picos normais injetados pelo simulador (`loss_spike`, `latency_spike`, `sinr_dip`, `traffic_surge`). No
  `holdout`, 45 falsos, 21 sobrepostos a essas perturbações.
- **Limiar único e interferência.** O melhor indicador único foi latência acima de 20,93 ms, que pega backhaul e
  congestionamento, mas só 3 de 42 interferências: elas afetam SINR e handover, e um limiar fixo não as separa da
  variação entre células e horários.
- **z-score das 24 h anteriores.** Não supera o limiar único (+0,015; IC de -0,062 a +0,092): uma degradação longa
  entra na própria média móvel, e o ciclo diário vira desvio. O ganho vem da referência por hora, não do z-score.
- **Features contra indicadores brutos.** O mesmo Isolation Forest cai de 0,653 para 0,453 no teste sem as features
  sazonais.

## Conclusão

1. Contexto sazonal (célula, hora e tipo de dia) é o que mais acrescenta: +0,28 de F1 no teste e +0,23 no `holdout`,
   com intervalos longe de zero, e menos de metade dos alertas falsos do limiar único.
2. O Isolation Forest não superou a estatística sazonal: perdeu no teste e empatou no `holdout`.
3. O LOF, escolhido pelo protocolo, foi o melhor no teste do `development` (0,751), mas em rede nova empatou com a
   estatística sazonal. Parte da vantagem no teste pode vir de ele ter tido mais configurações comparadas na
   validação e de o teste ter as mesmas células e faixas do treino.
4. **Recomendação:** para a Etapa 4, usar o desvio sazonal (`seasonal_deviation`) como detector de referência e
   fonte das explicações: é tão bom quanto os modelos em rede nova, não exige treino além da referência e explica
   cada alerta diretamente. O LOF fica no artefato como o detector escolhido pelo protocolo; trocar exige repetir a
   escolha na validação, não o teste.
5. Para eventos leves e curtos, nenhum método funciona bem; isso exige outra abordagem (janelas menores ou
   supervisão), e não mais ajuste destes detectores.

O critério da Etapa 3, superar o limiar único e medir por tipo, por severidade e por evento com outage separado, foi
atingido. Nenhum F1 passou de 0,85; o maior foi 0,751. Os dados são sintéticos, e os detectores aprenderam o
comportamento do simulador.

## Reprodução

Em `simulator`: `python -m network_simulator generate --config configs/development.yaml --output
output/development` (e `holdout`). Em `analytics`, os comandos de [`analytics/README.md`](../../analytics/README.md#uso).
`train` levou 70 segundos e produz arquivos idênticos byte a byte a cada execução.
