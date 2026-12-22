# frontend

Dashboard em React, TypeScript, MUI, React Query e Recharts. Uso das telas: [`DEMO.md`](../docs/runbooks/DEMO.md).

```
npm install
npm run dev
```

Abre em http://localhost:5173 e encaminha `/api` para o backend em http://127.0.0.1:8000. No Compose, o serviço
`frontend` serve a versão compilada em http://localhost:3000, com nginx.

Se a API estiver em outra porta, copie `.env.example` para `.env`, ajuste `BACKEND_URL` (por exemplo,
`http://127.0.0.1:8001`) e reinicie o `npm run dev`.

## Organização

| Caminho | Papel |
|---|---|
| `src/api/` | Tipos gerados, cliente HTTP, consultas (React Query) e eventos ao vivo |
| `src/auth/` | Login, token e papel do usuário |
| `src/analysis/` | De que análise as telas falam; "Mais recente" acompanha a simulação ao vivo |
| `src/layout/`, `src/theme.ts`, `src/ui/` | Navegação, temas claro e escuro, e peças comuns |
| `src/charts/` | Gráficos |
| `src/pages/` | Uma página por rota, carregada sob demanda |
| `e2e/` | Playwright contra o Compose completo |

## Convenções

- **Nenhum formato da API é escrito à mão.** Mudou a API? `python scripts/export_contracts.py`, na raiz, e
  `npm run generate:api`. A CI falha se `src/api/schema.d.ts` estiver desatualizado.
- **Toda consulta passa por `unwrap`**, que lança `ApiError`, e é mostrada com `QueryState`: carregando, erro com "Tentar
  de novo", vazio ou dados.
- **Risco, classe e severidade vêm prontos da API.** A tela não calcula nem reclassifica.
- **Horários** aparecem no fuso da rede (São Paulo), qualquer que seja o do navegador.
- **Cor nunca informa sozinha:** severidade tem nome, e todo gráfico tem tabela ou texto equivalente.
- **Ao vivo:** `/events` (SSE) invalida as consultas afetadas. É lido com `fetch`, porque o `EventSource` do navegador não
  envia o cabeçalho `Authorization`. Sem a conexão, as telas consultam a cada 5 s.
- O token fica em `sessionStorage`: some ao fechar a aba. O papel esconde botões, mas quem recusa é a API.

## Testes

```
npm run lint
npm test
npm run test:e2e   # com o Compose no ar; veja DEMO.md
```
