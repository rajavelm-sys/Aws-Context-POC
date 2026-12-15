import axios from 'axios'
import { normalizeError as normalize } from './errors.js'

// Base URL of the FastAPI backend. Override with VITE_API_BASE_URL in frontend/.env.
export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '')

// How long the browser waits for each kind of request. The backend caps its own AWS calls
// (Bedrock: 120 s per attempt), so the assistant gets the longest limit.
export const TIMEOUTS = {
  default: 30_000,
  graph: 90_000, // the first load reads every entity and relationship from AWS Context (about 25 s)
  assistant: 150_000,
  upload: 120_000, // the backend checks the PDF (up to 15 s) and S3 confirms it before the answer is sent
}

export const api = axios.create({
  baseURL: `${API_BASE_URL}/api`,
  timeout: TIMEOUTS.default,
  headers: { Accept: 'application/json' },
})

/** Convert any failed request into { status, code, message, details }. See errors.js. */
export const normalizeError = (error) => normalize(error, API_BASE_URL)
