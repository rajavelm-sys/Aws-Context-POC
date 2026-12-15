// Error handling that does not depend on axios or the browser, so it can be unit tested.

/**
 * Convert any failed request into one predictable shape:
 * { status, code, message, details }
 *
 * The backend answers every error with { error: { code, message, details } }.
 */
export function normalizeError(error, apiBaseUrl = '') {
  const payload = error?.response?.data?.error
  if (payload && typeof payload === 'object') {
    return {
      status: error.response.status,
      code: payload.code || 'error',
      message: payload.message || 'The request failed.',
      details: payload.details || {},
    }
  }
  if (error?.response) {
    // An answer that is not in our error format, for example from a proxy.
    const status = error.response.status
    return {
      status,
      code: `http_${status}`,
      message: `The backend answered HTTP ${status} without an error description.`,
      details: {},
    }
  }
  if (error?.code === 'ECONNABORTED' || error?.code === 'ETIMEDOUT') {
    return {
      status: null,
      code: 'timeout',
      message: 'The request timed out. The backend or AWS took too long to answer.',
      details: {},
    }
  }
  if (error?.request) {
    return {
      status: null,
      code: 'network_error',
      message: `Cannot reach the backend${apiBaseUrl ? ` at ${apiBaseUrl}` : ''}. Check that it is running.`,
      details: {},
    }
  }
  return { status: null, code: 'client_error', message: error?.message || 'Unexpected error.', details: {} }
}

const TITLES = {
  network_error: 'Cannot reach the backend',
  timeout: 'The request took too long',
  aws_credentials_unavailable: 'AWS credentials are not available',
  aws_access_denied: 'AWS denied the request',
  aws_throttled: 'AWS is throttling requests',
  aws_timeout: 'AWS took too long to answer',
  aws_service_error: 'AWS returned an error',
  not_found: 'Not found',
  validation_error: 'The request was not valid',
  conflict: 'Conflicting data',
  rate_limited: 'Too many requests',
  upload_busy: 'Another upload is in progress',
  host_not_allowed: 'This address is not allowed',
  origin_not_allowed: 'This web site is not allowed',
  client_not_allowed: 'Only this computer can use the application',
}

const HINTS = {
  network_error: 'Start the backend (see the README) and try again.',
  aws_credentials_unavailable: 'Sign in to AWS again in the terminal, for example with "aws login", then try again.',
  aws_throttled: 'Wait a moment and try again.',
  host_not_allowed: 'Open the application from this computer, using its localhost address.',
  origin_not_allowed: 'Open the application from its own address on this computer, not from another web site.',
  client_not_allowed: 'The backend only answers requests from the computer it runs on, and without proxy headers.',
}

export function errorTitle(error) {
  return TITLES[error?.code] || 'Something went wrong'
}

export function errorHint(error) {
  // The backend says how long to wait (details.retry_after_seconds); the screen does not choose a number.
  if (error?.code === 'rate_limited' || error?.code === 'upload_busy') {
    const seconds = error?.details?.retry_after_seconds
    if (Number.isInteger(seconds) && seconds > 0) return `Wait about ${seconds} ${seconds === 1 ? 'second' : 'seconds'}, then try again.`
    return 'Wait a moment, then try again.'
  }
  return HINTS[error?.code] || null
}

/** The IAM permission AWS says is missing, when the backend reports one. */
export function missingPermission(error) {
  const value = error?.details?.missing_permission
  return typeof value === 'string' && value ? value : null
}
