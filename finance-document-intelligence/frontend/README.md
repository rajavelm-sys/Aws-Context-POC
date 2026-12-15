# Finance Document Intelligence: frontend

React 19 + Vite 8 (JavaScript). Talks only to the FastAPI backend; it never calls AWS directly and
holds no AWS credentials.

Libraries: React Router, Axios, Recharts, React Flow (`@xyflow/react`), Lucide icons.

## Run (PowerShell, from this folder)

```powershell
npm install
npm run dev        # http://localhost:5173
npm test           # 117 unit tests (Markdown parser, graph layout, formatting, errors, filtering, preview links)
npm run lint
npm run build      # production build into dist/
```

Screens: Overview, Documents, AI Assistant, Knowledge Graph (see the project `README.md` for what each one shows).

Browser checks (start `npm run dev` first): `npm run e2e`, `npm run e2e:recorded`, `npm run e2e:live`, `npm run contract`,
`npm run scan`, `npm run docs`. See `e2e/README.md`.

The dev server is pinned to port 5173 (`strictPort`) because the backend only allows that origin (CORS).
The backend URL defaults to `http://127.0.0.1:8000`; override it with `VITE_API_BASE_URL` in `frontend/.env`
(see `.env.example`).

See the project `README.md` in the parent folder for the full setup.
