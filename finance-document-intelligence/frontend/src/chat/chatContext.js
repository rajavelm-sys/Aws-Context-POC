import { createContext, useContext } from 'react'

export const ChatContext = createContext(null)

/** The conversation shared by every screen: { messages, pending, ask, retry, clear }. */
export function useChat() {
  const value = useContext(ChatContext)
  if (!value) throw new Error('useChat must be used inside <ChatProvider>')
  return value
}
