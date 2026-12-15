// Where the end-to-end checks look for things. Nothing here is a secret.
import { existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

// The two addresses are fixed on purpose: the backend allows only this frontend origin (CORS),
// and the frontend talks to this backend address by default.
export const APP = 'http://localhost:5173'
export const API = 'http://127.0.0.1:8000'

const here = dirname(fileURLToPath(import.meta.url))
export const E2E_DIR = join(here, '..')
export const FRONTEND_DIR = join(E2E_DIR, '..')
export const PROJECT_DIR = join(FRONTEND_DIR, '..')
export const FIXTURES_DIR = join(E2E_DIR, 'fixtures')

// Results and screenshots go here. The folder is git-ignored and safe to delete.
export const OUT_DIR = process.env.E2E_OUT || join(E2E_DIR, '.out')

const EDGE_CANDIDATES = [
  process.env.EDGE_PATH,
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
].filter(Boolean)

/** Path of Microsoft Edge. Set EDGE_PATH to use a different install. */
export function findEdge() {
  const found = EDGE_CANDIDATES.find((path) => existsSync(path))
  if (!found) {
    throw new Error(`Microsoft Edge was not found. Looked in: ${EDGE_CANDIDATES.join('; ')}. Set the EDGE_PATH environment variable.`)
  }
  return found
}
