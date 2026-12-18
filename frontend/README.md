# frontend

Dashboard React + TypeScript. Hoje contém apenas a base (rotas, cliente HTTP e React Query); as páginas são
a Etapa 6 do [roadmap](../docs/architecture/IMPLEMENTATION_ROADMAP.md).

```
npm install
npm run dev
```

Abre em http://localhost:5173 e encaminha `/api` para o backend em http://127.0.0.1:8000.

Se a API estiver em outra porta, copie `.env.example` para `.env`, ajuste `BACKEND_URL` (por exemplo,
`http://127.0.0.1:8001`) e reinicie o `npm run dev`.
