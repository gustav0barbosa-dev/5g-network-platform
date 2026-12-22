# Demonstração pela interface

Do banco vazio ao incidente tratado, sem linha de comando depois de subir os serviços. Leva cerca de 5 minutos.

## Antes de começar

1. **Artefato do detector.** Ele não vem no repositório. Se `analytics/artifacts/operational` não existir, treine-o uma
   vez, com Python 3.12. No PowerShell, a partir da raiz:

   ```powershell
   pip install -r simulator/requirements.txt -r analytics/requirements.txt
   cd simulator
   python -m network_simulator generate --config configs/development.yaml --output output/development
   cd ../analytics
   python -m network_analytics train --dataset ../simulator/output/development --output artifacts/development
   python -m network_analytics train-classifier --artifact artifacts/development --dataset ../simulator/output/development --output artifacts/operational
   cd ..
   ```

   O detector só avalia as células com que foi treinado, e `SIMULATOR_NETWORK` (em `.env`) precisa ser essa mesma rede.
   O padrão dos dois lados é `development`. Para um treino mais rápido, use `mixed` nos dois (10 células), com
   `DETECTOR_ARTIFACT` apontando para o artefato, como faz o job `e2e` da [CI](../../.github/workflows/ci.yml).

2. **Serviços**, incluindo o detector, o monitor do modelo e os painéis:

   ```powershell
   docker compose --profile detector --profile monitoring up -d --build --wait
   ```

3. **Registrar o modelo**, uma vez, para a avaliação contínua e o drift (o detector funciona sem isso):

   ```powershell
   cd analytics
   $env:API_USER = "servico"; $env:API_PASSWORD = "servico-demo"
   python -m network_analytics register --artifact artifacts/operational --api-url http://127.0.0.1:8000/api/v1 --promote
   cd ..
   ```

   Um artefato treinado antes da Etapa 7 precisa antes do `drift-reference.json`:
   `python -m network_analytics drift-reference --artifact artifacts/operational --dataset ../simulator/output/development`.

4. Abra http://localhost:3000 e entre com um dos usuários criados na primeira subida:

   | Usuário | Senha | Pode |
   |---|---|---|
   | `operador` | `operador-demo` | Tudo: iniciar, injetar, parar e tratar incidentes |
   | `leitura` | `leitura-demo` | Consultar |

   As senhas são públicas e servem só para uso local. Para trocá-las, defina `OPERATOR_PASSWORD`, `READER_PASSWORD` e
   `SERVICE_PASSWORD` em `.env` **antes** da primeira subida, e `JWT_SECRET` para as sessões sobreviverem a um reinício.

## Roteiro

| Passo | Onde | O que fazer | O que se vê |
|---|---|---|---|
| 1. Escolher região e célula | Monitoramento | Filtros `Região` e `Célula`. Com o banco vazio, faça antes o passo 2, que cria a rede | A escolha fica no endereço da página e pode ser compartilhada |
| 2. Iniciar a rede normal | Monitoramento, painel "Simulação ao vivo" | `Velocidade` 300x e `Iniciar simulação` | A situação passa a "Em andamento" |
| 3. Ver os dados chegando | Monitoramento | Nada: os gráficos se atualizam a cada 2 s | Dez indicadores, com a faixa esperada para o horário em cinza |
| 4. Degradar uma célula | Monitoramento | Degradação de backhaul, intensidade forte, 120 minutos, `Injetar degradação` | A latência sai da faixa |
| 5. Ver a detecção | Qualquer tela | Aguarde o aviso "Novo incidente" | O trecho anômalo fica marcado nos gráficos |
| 6. Consultar o risco | Visão geral e Risco | — | Score, severidade e de onde vêm os pontos |
| 7. Entender o alerta | Anomalias, detalhe | Abra a anomalia | Frase explicativa, observado contra esperado e os fatores do modelo |
| 8. Tratar o incidente | Incidentes, detalhe | `Reconhecer`, com uma nota | O histórico registra quem, quando e a nota |
| 9. Desempenho do modelo e drift | Grafana, http://127.0.0.1:3002 | `Parar simulação` e aguarde até um minuto | O monitor avalia a análise concluída: F1, precision e recall da versão, drift por variável e a latência de inferência ([operação](OPERATIONS.md)) |

Ao terminar, use `Parar simulação`. Os dados continuam consultáveis, e o seletor `Análise`, no topo, volta a qualquer
análise anterior.

A 300x, uma hora simulada passa em 12 segundos. O detector espera o atraso tolerado e a confirmação antes de alertar;
nas medições desta etapa, o aviso chegou entre 10 e 30 segundos depois da injeção. Uma anomalia só abre incidente com
score a partir de 25, então degradações leves podem aparecer em Anomalias sem gerar incidente.

## Se algo não funcionar

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| "O simulador não responde há mais de 30 segundos" | Serviço `simulator` parado | `docker compose logs simulator`; pare a simulação e inicie outra |
| Os gráficos andam, mas nenhuma anomalia aparece | Detector fora do ar, ou treinado em outra rede | `docker compose --profile detector ps` e `docker compose logs detector` |
| "Reconectando" no topo | Conexão de eventos perdida | Nada: a tela consulta a cada 5 s até a conexão voltar |
| Volta sozinho para o login | Sessão de 8 h vencida, ou API reiniciada sem `JWT_SECRET` fixo | Entre de novo |
| "Usuário ou senha inválidos" após trocar a senha no `.env` | Usuários já existentes não são alterados | Crie outro usuário ([como](../../backend/README.md#usuários-e-papéis)) |

## Teste automático

O roteiro inteiro é o teste [`frontend/e2e/demo.spec.ts`](../../frontend/e2e/demo.spec.ts), que roda na CI contra o
Compose completo. Para executá-lo aqui, com os serviços no ar:

```powershell
cd frontend
npm ci
npx playwright install chromium
npm run test:e2e
```

Ele inicia uma simulação e, se houver outra em andamento, **a interrompe**. Para refazer as capturas do README:
`$env:SCREENSHOTS = '../docs/images'` antes do último comando, e `$env:BASE_URL` se a porta não for a 3000.
