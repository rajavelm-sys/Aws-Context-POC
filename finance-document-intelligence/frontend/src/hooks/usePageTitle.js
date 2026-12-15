import { useEffect } from 'react'

const APP_NAME = 'Finance Document Intelligence'

/** Put the name of the current screen in the browser tab and in the history list. */
export function usePageTitle(title) {
  useEffect(() => {
    document.title = title ? `${title} \u00b7 ${APP_NAME}` : APP_NAME
  }, [title])
}
